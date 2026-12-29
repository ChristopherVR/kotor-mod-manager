"""Authentication and downloading from deadlystream.com."""

import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote

import keyring
import requests
from bs4 import BeautifulSoup

from scraper.variants import Choose, one_per_family, with_versions

SERVICE_NAME = "kotor_mod_installer_ds"
CSRF_RE = re.compile(r'"csrfKey"\s*:\s*"([a-f0-9]+)"', re.IGNORECASE)
# Also try meta tag
CSRF_META_RE = re.compile(r'data-csrfkey="([a-f0-9]+)"', re.IGNORECASE)
# Fallback: the key appears as a URL param on links (csrfKey=<hex>), possibly
# HTML-encoded as &amp;csrfKey=<hex>.
CSRF_PARAM_RE = re.compile(r'csrfKey=([a-f0-9]{16,})', re.IGNORECASE)

BASE = "https://deadlystream.com"
LOGIN_URL = f"{BASE}/login/"


def _parse_content_disposition(cd: str) -> str:
    """
    Pull a human-readable filename out of a Content-Disposition header.

    DeadlyStream sends percent-encoded names (e.g.
    filename="JC%27s%20Jedi%20Tailor.zip" or the RFC 5987 extended
    filename*=UTF-8''JC%27s%20Jedi%20Tailor.zip). Both must be percent-decoded,
    otherwise the archive - and the folder it extracts into - keeps the encoded
    name. That breaks TSLPatcher mods whose tslpatchdata is then looked up under
    a path that doesn't exist, and it bloats nested paths past Windows limits.

    Returns the decoded filename, or "" if none was present.
    """
    if not cd:
        return ""
    # Prefer the RFC 5987 extended form: filename*=UTF-8''<percent-encoded>.
    ext = re.search(r"filename\*\s*=\s*([^;\r\n]+)", cd, re.IGNORECASE)
    if ext:
        value = ext.group(1).strip().strip('"\'')
        # Strip the optional "<charset>'<lang>'" prefix (e.g. UTF-8'').
        value = re.sub(r"^[\w-]*'[^']*'", "", value)
        decoded = unquote(value).strip()
        if decoded:
            return decoded
    # Fall back to the plain form: filename="<maybe percent-encoded>".
    plain = re.search(r'filename\s*=\s*"?([^";\r\n]+)"?', cd, re.IGNORECASE)
    if plain:
        return unquote(plain.group(1).strip().strip('"\'')).strip()
    return ""


_ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar")


def _norm_stem(name: str) -> str:
    """A file name without its extension, lower-cased with punctuation removed."""
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return re.sub(r"[^a-z0-9]", "", stem.lower())


def exact_keep_matches(names: list[str], keep_names: list[str]) -> list[str]:
    """The names that ARE one of the "download only X" files, as opposed to
    merely containing its name (an add-on 'X_Yavin4.7z' is not 'X.7z')."""
    stems = {_norm_stem(k) for k in keep_names if _norm_stem(k)}
    return [n for n in names if _norm_stem(n) in stems]


def download_name_matches(record_name: str, keep_names: list[str],
                          strict: bool = False) -> bool:
    """
    Whether a download record matches one of the build guide's "download only X"
    filenames. Comparison ignores case, punctuation, and the file extension so
    'hd_twilek_female.rar' matches a record shown as 'HD Twilek Female' etc.
    Empty keep_names means "keep everything".

    strict: only an exact match counts. Without it, a name that merely contains
    the wanted one also matches, which pulls in a whole family of add-ons.
    """
    if not keep_names:
        return True
    if strict:
        return bool(exact_keep_matches([record_name], keep_names))

    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())

    rn = norm(record_name)
    if not rn:
        return False
    for k in keep_names:
        stem = k.rsplit(".", 1)[0] if "." in k else k
        kn = norm(stem) or norm(k)
        if kn and (kn in rn or rn in kn):
            return True
    return False


def download_name_excluded(filename: str, ignore_names: list[str]) -> bool:
    """
    Whether a filename should be skipped because it matches a build guide
    "do not download X" instruction. Handles extension-only entries (e.g.
    ".tga" skips any .tga file), named archives and quoted name fragments.
    Empty ignore_names means "exclude nothing".
    """
    if not ignore_names:
        return False
    fn = filename.lower()

    fn_norm = _norm_stem(fn)
    for ign in ignore_names:
        il = ign.lower().strip()
        if il.startswith(".") and fn.endswith(il):
            return True
        ign_norm = _norm_stem(il)
        # Skipping "Carth Onasi.rar" must still allow "Carth Onasi (new clothes).rar".
        if il.endswith(_ARCHIVE_SUFFIXES):
            if ign_norm and fn_norm == ign_norm:
                return True
            continue
        if ign_norm and fn_norm and (ign_norm in fn_norm or fn_norm in ign_norm):
            return True
    return False


# Filename markers for per-language patch files that some submissions bundle
# next to the main mod (e.g. K1 Community Patch ships German/French/Russian
# translation patches as separate downloads). Grouped by the game language
# they apply to, so a player's own language is never filtered out.
LANGUAGE_NAME_TOKENS = {
    "de": ["deutsch", "german", "ubersetzung", "übersetzung"],
    "fr": ["francais", "français", "french", "traduction"],
    "ru": ["russian", "russkogo", "russkij", "perevod", "русск"],
    "es": ["espanol", "español", "spanish", "castellano", "traduccion"],
    "it": ["italiano", "italian", "traduzione"],
    "pl": ["polski", "polish", "spolszczenie"],
    "pt": ["portugues", "português", "portuguese"],
}


def select_keep_matches(names: list[str], keep_names: list[str]) -> list[str]:
    """
    Pick which of `names` a "download only X" instruction keeps, preferring
    EXACT (normalised-stem) matches over substring matches.

    Substring matching alone is too greedy for variant families: keeping
    'HQSkyboxesII_K1.7z' must not also keep 'HQSkyboxesII_K1_1k_BOSSR.7z',
    whose stem merely starts with the wanted one. Returns [] when nothing
    matches (callers fall back to keeping everything).
    """
    if not keep_names:
        return list(names)

    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", s.lower())

    def stem(s: str) -> str:
        return norm(s.rsplit(".", 1)[0] if "." in s else s)

    exact = exact_keep_matches(names, keep_names)
    if exact:
        return exact
    return [n for n in names if download_name_matches(n, keep_names)]


_RES_RE = re.compile(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", re.I)


_FPS_RE = re.compile(r"(\d{2,3})\s*fps", re.I)


def resolution_variants(records: list[dict], companions=()) -> list[dict]:
    """
    The records that are the same content at different screen resolutions
    (a WxH marker in the name), or [] when there are fewer than two of them.
    """
    found = [r for r in records if _RES_RE.search(unquote(r.get("name") or ""))
             and not any(c.lower() in unquote(r.get("name") or "").lower() for c in companions)]
    return found if len(found) >= 2 else []


def records_for_resolution(records: list[dict], chosen: dict, companions=()) -> list[dict]:
    """Keep one main pack and its explicitly requested same-size/fps add-ons."""
    def signature(r):
        name = unquote(r.get("name") or "")
        res, fps = _RES_RE.search(name), _FPS_RE.search(name)
        return (res.groups(), fps.group(1) if fps else "") if res else None

    selected = [chosen]
    for marker in companions:
        matches = [r for r in records
                   if marker.lower() in unquote(r.get("name") or "").lower()
                   and signature(r) == signature(chosen)]
        if len(matches) != 1:
            raise DownloadError(f"Could not identify the matching {marker} add-on for {chosen['name']}.")
        selected.extend(matches)
    return [r for r in records if not signature(r) or any(r is s for s in selected)]


def variant_labels(variants: list[dict]) -> list[str]:
    """
    A plain description of each variant for the player to pick from, e.g.
    "1920 x 1080, 30 fps (15.43 GB)". Falls back to the file names when two
    variants would read the same.
    """
    labels = []
    for r in variants:
        name = unquote(r.get("name") or "")
        m = _RES_RE.search(name)
        label = f"{m.group(1)} x {m.group(2)}"
        fps = _FPS_RE.search(name)
        if fps:
            label += f", {fps.group(1)} fps"
        labels.append(label)
    if len(set(labels)) != len(labels):
        labels = [unquote(r.get("name") or "") for r in variants]
    return [f"{label} ({r['size']})" if r.get("size") else label
            for label, r in zip(labels, variants)]


def select_resolution_records(records: list[dict],
                              preferred: str = "1920x1080") -> list[dict]:
    """
    When a submission offers the same content at several screen resolutions
    (e.g. K1 Cutscenes Rescaled ships 15 GB movie packs at 1080p/1440p/4K),
    keep only the variant closest to the player's screen instead of
    downloading all of them. Records without a WxH marker in their name are
    always kept. With fewer than two resolution variants, nothing changes.
    Ties (e.g. 30fps vs 60fps at the same resolution) keep page order, which
    lists the guide-recommended option first.
    """
    def res_of(name: str):
        m = _RES_RE.search(unquote(name or ""))
        return (int(m.group(1)), int(m.group(2))) if m else None

    tagged = [(r, res_of(r.get("name", ""))) for r in records]
    with_res = [(r, wh) for r, wh in tagged if wh]
    if len(with_res) < 2:
        return records

    pm = _RES_RE.search(preferred or "")
    pw, ph = (int(pm.group(1)), int(pm.group(2))) if pm else (1920, 1080)
    best = min(with_res, key=lambda t: abs(t[1][0] - pw) + abs(t[1][1] - ph))[0]
    return [r for r, wh in tagged if wh is None or r is best]


def is_other_language_file(filename: str, language: str = "en") -> bool:
    """
    Whether a download record's filename looks like a translation patch for a
    language other than the player's. Percent-encoded names (stale caches)
    are decoded before matching.
    """
    name = unquote(filename).lower()
    lang = (language or "en").lower()[:2]
    for code, tokens in LANGUAGE_NAME_TOKENS.items():
        if code == lang:
            continue
        if any(t in name for t in tokens):
            return True
    return False


class AuthError(Exception):
    pass


class DownloadError(Exception):
    pass


def _login_http_problem(status: int) -> str:
    """A plain explanation for an error status the sign-in got back."""
    if status in (403, 429):
        return ("DeadlyStream is refusing sign-ins right now, usually after too "
                "many attempts. Wait a few minutes and try again.")
    if status >= 500:
        return "DeadlyStream is having trouble right now. Try again later."
    return f"DeadlyStream answered with an error ({status}). Try again later."


def _login_page_problem(html: str, form_missing: bool = False) -> str:
    """Why a sign-in didn't go through, from the page the site sent back.
    form_missing: the sign-in page itself came back without its form."""
    soup = BeautifulSoup(html, "lxml")
    msg = soup.select_one(".ipsMessage_error")
    if msg:
        text = " ".join(msg.get_text(" ").split())
        if text:
            return text[:300]
    low = html.lower()
    if "just a moment" in low or "cf-chl" in low or "attention required" in low:
        return ("DeadlyStream is asking for a browser check. Open deadlystream.com "
                "in your browser, then try again in a few minutes.")
    if any(k in low for k in ("two-step verification", "two-factor", "_mfa", "mfa_")):
        return ("Your DeadlyStream account uses two-step verification, which the "
                "app can't complete. Turn it off in your DeadlyStream account "
                "settings, or download the mods by hand.")
    if form_missing:
        return ("DeadlyStream's sign-in page didn't load properly. Try again in "
                "a few minutes.")
    return ("Sign-in failed. Check your username (or email) and password. If they "
            "work on deadlystream.com, open the site once in your browser to "
            "finish any steps it asks for, then try again.")


# DeadlyStream answers a burst of requests with 403 (or 429/5xx). Requests to it
# are paced across all downloads, and retried after a pause when it says so.
_MIN_REQUEST_GAP = 0.4
_RETRY_STATUSES = (403, 429, 502, 503, 504)
_RETRY_DELAYS = (5, 15, 30)


class DeadlyStreamClient:
    def __init__(self):
        self._session = requests.Session()
        self._session.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
        self._logged_in = False
        self._csrf_key: Optional[str] = None
        self._lock = threading.Lock()
        self._pace_lock = threading.Lock()
        self._next_request = 0.0
        # When the site last told us to slow down, every download waits it out:
        # one download pausing while the others carry on only prolongs the refusal.
        self._cooloff_until = 0.0

    # ------------------------------------------------------------------
    # Credential storage (uses Windows Credential Manager via keyring)
    # ------------------------------------------------------------------

    @staticmethod
    def save_credentials(username: str, password: str) -> None:
        keyring.set_password(SERVICE_NAME, username, password)
        keyring.set_password(SERVICE_NAME, "__last_user__", username)

    @staticmethod
    def load_credentials() -> tuple[str, str]:
        username = keyring.get_password(SERVICE_NAME, "__last_user__") or ""
        password = keyring.get_password(SERVICE_NAME, username) if username else ""
        return username, password or ""

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def _extract_csrf(self, html: str) -> Optional[str]:
        m = CSRF_RE.search(html)
        if m:
            return m.group(1)
        m = CSRF_META_RE.search(html)
        if m:
            return m.group(1)
        # BeautifulSoup fallback (hidden form input)
        soup = BeautifulSoup(html, "lxml")
        tag = soup.find("input", {"name": "csrfKey"})
        if tag and tag.get("value"):
            return tag["value"]
        # Last resort: the key appears as a URL param on many links/buttons,
        # e.g. ?do=download&amp;csrfKey=<hex>. Handle the &amp; HTML entity.
        m = CSRF_PARAM_RE.search(html)
        if m:
            return m.group(1)
        return None

    def _signed_in_member(self) -> bool:
        """Only a signed-in member gets a non-zero member id cookie. Guests
        get session cookies too, so those prove nothing."""
        return any("member_id" in c.name.lower() and c.value not in ("", "0")
                   for c in self._session.cookies)

    def login(self, username: str, password: str) -> None:
        with self._lock:
            try:
                resp = self._session.get(LOGIN_URL, timeout=20)
                resp.raise_for_status()

                csrf = self._extract_csrf(resp.text)
                if not csrf:
                    raise AuthError(_login_page_problem(resp.text, form_missing=True))

                payload = {
                    "_processLogin": "usernamepassword",
                    "auth": username,
                    "password": password,
                    "csrfKey": csrf,
                    "remember_me": "1",
                }
                resp = self._session.post(LOGIN_URL, data=payload, timeout=20,
                                          allow_redirects=True)
                resp.raise_for_status()
            except requests.Timeout:
                raise AuthError("DeadlyStream took too long to answer. Check your "
                                "internet connection and try again.")
            except requests.ConnectionError:
                raise AuthError("Couldn't reach DeadlyStream. Check your internet "
                                "connection and try again.")
            except requests.HTTPError as e:
                raise AuthError(_login_http_problem(e.response.status_code))
            except requests.RequestException:
                raise AuthError("Something went wrong talking to DeadlyStream. "
                                "Try again in a few minutes.")

            # Checked first: some accounts are signed in but land on a page
            # that still shows a sign-in form (issue #100).
            if self._signed_in_member():
                self._logged_in = True
                self._csrf_key = self._extract_csrf(resp.text)
                return

            # A rejected login re-shows the form with the site's reason.
            raise AuthError(_login_page_problem(resp.text))

    def ensure_logged_in(self, username: str = "", password: str = "") -> None:
        if self._logged_in:
            return
        if not username:
            username, password = self.load_credentials()
        if not username or not password:
            raise AuthError("No credentials provided and none saved.")
        self.login(username, password)

    # ------------------------------------------------------------------
    # CSRF key retrieval (refreshed from file page when needed)
    # ------------------------------------------------------------------

    @staticmethod
    def _file_page_url(file_id: str, slug: str = "") -> str:
        """
        Slugged file page URL. DeadlyStream (IPS/Invision) 404s on
        /files/file/{id}/ without the slug, which breaks CSRF extraction and
        the download links. Always prefer the {file_id}-{slug} form.
        """
        if slug:
            return f"{BASE}/files/file/{file_id}-{slug}/"
        return f"{BASE}/files/file/{file_id}/"   # legacy fallback (will 404 on DS)

    def _pace(self) -> None:
        """Space requests to the site at least _MIN_REQUEST_GAP apart, whichever
        download makes them."""
        while True:
            with self._pace_lock:
                now = time.monotonic()
                wait = max(self._next_request, self._cooloff_until) - now
                if wait <= 0:
                    self._next_request = now + _MIN_REQUEST_GAP
                    return
            # Several downloads may wake up late together. Recheck the gap and
            # any new pause requested by the site before starting a request.
            time.sleep(wait)

    def _get(self, url: str, **kw):
        """GET with the request pace, retrying after a pause when the site asks
        us to slow down. A refusal that keeps coming back is returned as is."""
        for attempt in range(len(_RETRY_DELAYS) + 1):
            self._pace()
            resp = self._session.get(url, **kw)
            if resp.status_code not in _RETRY_STATUSES or attempt == len(_RETRY_DELAYS):
                return resp
            delay = _RETRY_DELAYS[attempt]
            try:
                delay = max(delay, min(60, int(resp.headers.get("Retry-After", 0))))
            except (TypeError, ValueError):
                pass
            resp.close()
            with self._pace_lock:
                self._cooloff_until = max(self._cooloff_until, time.monotonic() + delay)
            time.sleep(delay)
        return resp

    def _get_csrf_for_file(self, file_id: str, slug: str = "") -> str:
        url = self._file_page_url(file_id, slug)
        resp = self._get(url, timeout=20)
        resp.raise_for_status()
        csrf = self._extract_csrf(resp.text)
        if not csrf:
            raise DownloadError(f"Could not extract CSRF key from file page {file_id}-{slug}.")
        return csrf

    def _get_file_info(self, file_id: str, slug: str = "") -> dict:
        """Fetch title, description, category from the mod page."""
        url = self._file_page_url(file_id, slug)
        resp = self._get(url, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        title_tag = soup.find("h1") or soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else f"Mod {file_id}"
        title = re.sub(r"\s*-\s*DeadlyStream.*$", "", title, flags=re.IGNORECASE).strip()

        desc_tag = soup.find("div", class_=re.compile("ipsType_richText|file_description", re.I))
        description = desc_tag.get_text(" ", strip=True)[:500] if desc_tag else ""

        csrf = self._extract_csrf(resp.text)

        return {"title": title, "description": description, "csrf": csrf, "file_id": file_id}

    # ------------------------------------------------------------------
    # Downloading
    # ------------------------------------------------------------------

    def download_file(
        self,
        file_id: str,
        dest_dir: Path,
        slug: str = "",
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
    ) -> Path:
        """
        Download a (single-file) submission from deadlystream.

        progress_callback(bytes_downloaded, total_bytes, filename)
        cancel_event: set() to abort mid-download
        pause_event: when provided, a CLEARED event pauses the download in place;
        setting it again resumes from where it left off (HTTP range request).
        Returns the local path of the downloaded file.
        """
        page_url = self._file_page_url(file_id, slug)
        with self._lock:
            csrf = self._get_csrf_for_file(file_id, slug)

        download_url = f"{page_url}?do=download&csrfKey={csrf}"
        return self._download_from_url(
            download_url, dest_dir, file_id,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            pause_event=pause_event,
            referer=page_url,
        )

    def get_file_info(self, file_id: str, slug: str = "") -> dict:
        return self._get_file_info(file_id, slug)

    # Real screenshots live under uploads/attachments; everything else
    # (avatars, the site logo, theme icons, emoticons) is filtered out.
    _IMG_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
    _IMG_EXCLUDE = (
        "avatar", "/profile", "profile_", "photo-thumb", "default_photo",
        "set_resources", "logo", "favicon", "/icon", "emoticon", "/style_",
        "themes/", "/theme/", "badge", "spinner", "sprite", "rank",
        "placeholder", "loading", "blank.", "/r/",
        # forum/site chrome that isn't a mod screenshot
        "/reactions/", "deadly_stream", "_banner", "/comment", "/uploads/monthly",
    )
    # The actual file screenshot gallery lives under /downloads/screens/.
    _IMG_SCREENSHOT_HINTS = ("/downloads/screens/",)
    _IMG_CONTENT_HINTS = ("/downloads/screens/", "/uploads/", "/gallery/", "screenshot", "/attachments/")

    @staticmethod
    def _norm_img_url(src: str) -> str:
        if src.startswith("//"):
            return "https:" + src
        if src.startswith("/"):
            return BASE + src
        return src

    @classmethod
    def _looks_like_screenshot(cls, url: str) -> bool:
        low = url.lower()
        if any(k in low for k in cls._IMG_EXCLUDE):
            return False
        # Must come from a real content area (uploads/attachments/gallery).
        return any(k in low for k in cls._IMG_CONTENT_HINTS)

    def _extract_screenshots(self, soup) -> list:
        urls: list[str] = []

        def add(src: str) -> None:
            if not src:
                return
            full = self._norm_img_url(src)
            if self._looks_like_screenshot(full) and full not in urls:
                urls.append(full)

        # 1. Attachment/lightbox image links = the full-size screenshots.
        for a in soup.find_all("a", href=True):
            cls = " ".join(a.get("class", [])).lower()
            ext = (a.get("data-fileext") or "").lower()
            if "ipsattachlink" in cls or "lightbox" in cls or ext in ("jpg", "jpeg", "png", "gif", "webp"):
                add(a["href"])
        # 2. Inline images (description + record gallery).
        for img in soup.find_all("img"):
            add(img.get("data-src") or img.get("src") or "")
        # 3. og:image last (often the site logo - only kept if it passes the filter).
        og = soup.find("meta", property="og:image")
        if og and og.get("content"):
            add(og["content"])

        # Prefer the file's real screenshot gallery (/downloads/screens/) when present;
        # only fall back to other content images if there are none.
        screens = [u for u in urls if any(h in u.lower() for h in self._IMG_SCREENSHOT_HINTS)]
        return (screens or urls)[:10]

    def get_mod_details(self, file_id: str, slug: str = "") -> dict:
        """
        Rich detail for a mod page: title, description, screenshot image URLs,
        author, and the canonical DeadlyStream URL. Best-effort (returns what it
        can parse).
        """
        page_url = self._file_page_url(file_id, slug)
        try:
            resp = self._get(page_url, timeout=20)
            resp.raise_for_status()
        except (requests.RequestException, OSError) as e:
            return {"error": str(e), "ds_url": page_url}

        soup = BeautifulSoup(resp.text, "lxml")

        title_tag = soup.find("h1") or soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else f"Mod {file_id}"
        title = re.sub(r"\s*-\s*DeadlyStream.*$", "", title, flags=re.IGNORECASE).strip()

        desc_tag = soup.find("div", class_=re.compile("ipsType_richText|file_description|cFileDescription", re.I))
        description = desc_tag.get_text("\n", strip=True)[:2000] if desc_tag else ""

        images = self._extract_screenshots(soup)

        author = ""
        a_tag = soup.find("a", href=re.compile(r"/profile/"))
        if a_tag:
            author = a_tag.get_text(strip=True)

        return {
            "file_id": file_id, "slug": slug, "title": title,
            "description": description, "images": images, "author": author,
            "ds_url": page_url,
        }

    # ------------------------------------------------------------------
    # Multi-file submissions
    # ------------------------------------------------------------------

    def list_download_records(self, file_id: str, slug: str = "") -> list[dict]:
        """
        Inspect a mod's download page and return every downloadable record.

        IPS/IPB stores multi-file submissions as separate records, each with a
        `&r=<id>` parameter on the download URL. Returns a list of
        {"name": str, "url": str, "record_id": str|None, "size": str}, where
        size is the text the page shows (e.g. "15.43 GB") or "". Always returns
        at least one entry (the primary download) so callers can iterate
        uniformly.
        """
        page_url = self._file_page_url(file_id, slug)
        with self._lock:
            csrf = self._get_csrf_for_file(file_id, slug)

        # The /?do=download page (without confirm) lists individual files when
        # a submission has more than one. Send the file page as Referer.
        list_url = f"{page_url}?do=download"
        records: list[dict] = []
        try:
            resp = self._get(list_url, timeout=20, stream=True,
                             headers={"Referer": page_url})
            resp.raise_for_status()
            # Single-file submissions can serve the archive itself here; don't
            # pull megabytes into memory just to look for a record list.
            ctype = resp.headers.get("Content-Type", "").lower()
            if ctype and "text/html" not in ctype:
                resp.close()
                raise requests.RequestException("not an HTML record list")
            soup = BeautifulSoup(resp.text, "lxml")

            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "do=download" not in href or "r=" not in href:
                    continue
                rmatch = re.search(r"[?&]r=(\d+)", href)
                record_id = rmatch.group(1) if rmatch else None
                # Build absolute URL with our fresh csrf
                if href.startswith("/"):
                    href = BASE + href
                if "csrfKey=" not in href:
                    sep = "&" if "?" in href else "?"
                    href = f"{href}{sep}csrfKey={csrf}"
                # Every button reads "Download"; the real file name sits in
                # the title of the row the button belongs to.
                row = a.find_parent("li")
                title = row.select_one(".ipsDataItem_title") if row else None
                name = ((title.get_text(strip=True) if title else "")
                        or a.get_text(strip=True)
                        or f"file_{record_id or len(records)}")
                meta = row.select_one(".ipsDataItem_meta") if row else None
                size = meta.get_text(strip=True) if meta else ""
                if not any(r["record_id"] == record_id for r in records):
                    records.append({"name": name, "url": href,
                                    "record_id": record_id, "size": size})
        except (requests.RequestException, OSError):
            pass

        if not records:
            # Single-file submission - fall back to the primary download URL.
            records.append({
                "name": f"mod_{file_id}",
                "url": f"{page_url}?do=download&csrfKey={csrf}",
                "record_id": None,
                "size": "",
            })
        return records

    def download_all_files(
        self,
        file_id: str,
        dest_dir: Path,
        slug: str = "",
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        keep_names: Optional[list[str]] = None,
        ignore_names: Optional[list[str]] = None,
        pause_event: Optional[threading.Event] = None,
        language: str = "",
        screen_resolution: str = "",
        choose_variant: Optional[Callable[[list[dict]], Optional[dict]]] = None,
        resolution_companions: Optional[list[str]] = None,
        variant: Optional[list[str]] = None,
        choose_version: Optional[Choose] = None,
    ) -> list[Path]:
        """
        Download files in a (possibly multi-file) submission.

        keep_names: if set (from a build guide "download only X" instruction),
        only records matching one of those filenames are fetched. If the filter
        matches nothing, every file is downloaded (so we never download nothing
        because a name didn't line up).

        ignore_names: if set (from a "do not download X" instruction), records
        matching any of these are skipped. Applied after keep_names filtering.

        language: the player's game language ("en", "de", ...). In multi-file
        submissions, bundled translation patches for OTHER languages are
        skipped so e.g. a Russian credits font never lands in an English game.
        If that would filter out every file, the filter is dropped.

        choose_variant: when the submission offers the same content at several
        resolutions (WxH in the record names), this is called with those
        records and returns the one to download - these packs can be 15+ GB
        each, and which one is wanted is the player's call. Returning None
        downloads nothing at all.

        screen_resolution: only used when there is no choose_variant. The
        variant closest to this is downloaded.

        variant: version markers the guide recommends ("2x", "tpc"). Of several
        versions of the same content, only one is downloaded.

        choose_version: called with the versions' file names and the recommended
        one; returns the one to download. None downloads nothing. Without it the
        recommended version is used.

        Returns the list of downloaded local paths in page order.
        """
        records = self.list_download_records(file_id, slug)
        names = [unquote(r.get("name") or "") for r in records]
        kept = select_keep_matches(names, keep_names or []) or names
        offered = [n for n in with_versions(kept, names)
                   if not download_name_excluded(n, ignore_names or [])]
        single = one_per_family(offered, variant, kept, choose_version)
        if offered and not single:
            return []
        if len(single) < len(offered):
            if keep_names and kept != names:
                # The names are known, and the player may prefer another version
                # than the one the guide names.
                records = [r for r, n in zip(records, names) if n in single]
                keep_names = None
            else:
                gone = set(offered) - set(single)
                records = [r for r, n in zip(records, names) if n not in gone]
        companions = resolution_companions or []
        variants = [] if keep_names else resolution_variants(records, companions)
        if variants and choose_variant:
            chosen = choose_variant(variants)
            if chosen is None:
                return []
            records = records_for_resolution(records, chosen, companions)
        elif variants and screen_resolution:
            chosen = select_resolution_records(variants, screen_resolution)[0]
            records = records_for_resolution(records, chosen, companions)
        elif companions and not keep_names:
            mains = [r for r in records if _RES_RE.search(r.get("name", ""))
                     and not any(c.lower() in r.get("name", "").lower() for c in companions)]
            if len(mains) == 1:
                records = records_for_resolution(records, mains[0], companions)
            elif not mains:
                raise DownloadError("The cutscene download lists add-ons but no main movie pack.")
        referer = self._file_page_url(file_id, slug)

        def _fetch(recs, names, excl, lang="", strict=False):
            out: list[Path] = []
            taken: set = set()
            for rec in recs:
                if cancel_event and cancel_event.is_set():
                    raise DownloadError("Download cancelled.")
                path = self._download_from_url(
                    rec["url"], dest_dir, file_id,
                    progress_callback=progress_callback,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                    fallback_name=rec["name"],
                    referer=referer,
                    keep_names=names,
                    ignore_names=excl,
                    taken_names=taken,
                    language=lang,
                    strict_keep=strict,
                )
                if path is not None:
                    out.append(path)
            return out

        # DeadlyStream's download page rarely exposes per-file names, so we
        # decide from the real filename in each download's headers (see
        # _download_from_url). If a filter ends up matching nothing, fall back
        # to downloading everything rather than nothing.
        if len(records) > 1:
            if keep_names:
                # Look for the exact file first, so add-ons and variants whose
                # names merely start the same way are not downloaded at all.
                paths = _fetch(records, keep_names, ignore_names, language, strict=True)
                if not paths:
                    paths = _fetch(records, keep_names, ignore_names, language)
                if paths:
                    # The per-record substring match can keep a whole variant
                    # family (X, X_1k, X_BOSSR...); narrow to exact matches
                    # when any exist.
                    kept = select_keep_matches([p.name for p in paths], keep_names)
                    return [p for p in paths if p.name in kept] or paths
            if language:
                paths = _fetch(records, None, ignore_names, language)
                if paths:
                    return paths
        return _fetch(records, None, ignore_names)

    def _explain_html(self, html: str) -> str:
        """Say what a web page, received instead of a file, is about."""
        low = html.lower()
        m = re.search(r'ipsMessage_(?:error|warning)[^>]*>\s*([^<]{5,200})', html)
        if m:
            return f"the site said: {m.group(1).strip()}"
        if "just a moment" in low or "cf-chl" in low or "attention required" in low:
            return "the site is asking for a browser check"
        if "_processLogin" in html or ("sign_out" not in low and "logout" not in low):
            state = "signed in" if self._logged_in else "not signed in"
            return f"it looks like a sign-in page, and the app thinks it is {state}"
        title = BeautifulSoup(html, "lxml").find("title")
        t = title.get_text(strip=True) if title else ""
        return f"page titled \"{t[:80]}\"" if t else "unrecognised page"

    def _download_from_url(
        self,
        download_url: str,
        dest_dir: Path,
        file_id: str,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        fallback_name: str = "",
        referer: str = "",
        keep_names: Optional[list[str]] = None,
        ignore_names: Optional[list[str]] = None,
        pause_event: Optional[threading.Event] = None,
        taken_names: Optional[set] = None,
        language: str = "",
        strict_keep: bool = False,
    ) -> "Path | None":
        headers = {"Referer": referer} if referer else {}

        def _paused() -> bool:
            return pause_event is not None and not pause_event.is_set()

        def _aborted() -> bool:
            return cancel_event is not None and cancel_event.is_set()

        resp = self._get(
            download_url, stream=True, timeout=60, allow_redirects=True, headers=headers
        )
        resp.raise_for_status()

        # Guard: a logged-out / bad-CSRF / confirm-interstitial response comes
        # back as HTML (HTTP 200). Don't write an HTML page into a .zip.
        ctype = resp.headers.get("Content-Type", "").lower()
        if "text/html" in ctype:
            reason = self._explain_html(resp.text)
            resp.close()
            raise DownloadError(
                f"Expected a file but received an HTML page ({reason}) "
                f"for {download_url}"
            )

        cd = resp.headers.get("Content-Disposition", "")
        filename = _parse_content_disposition(cd) or fallback_name or f"mod_{file_id}.zip"
        # Sanitise: strip directory separators / illegal chars, but keep the
        # decoded human name (spaces, apostrophes) so the extracted folder and
        # any tslpatchdata paths inside it stay valid on disk.
        filename = re.sub(r'[<>:"/\\|?*]', "_", filename)

        # "Download only X" filtering: the per-file name is only reliable here in
        # the response headers, so skip the body of files we were told to ignore.
        if keep_names and not download_name_matches(filename, keep_names, strict=strict_keep):
            resp.close()
            return None
        if ignore_names and download_name_excluded(filename, ignore_names):
            resp.close()
            return None
        # Skip translation patches for other languages (only ever set for
        # multi-file submissions, so the main mod is never filtered).
        if language and is_other_language_file(filename, language):
            resp.close()
            return None

        # Two records of the same submission can serve identical filenames
        # (e.g. an old and a new version). Without a rename the second would
        # silently overwrite the first and the mod would install twice from
        # one file.
        if taken_names is not None:
            base, dot, ext = filename.rpartition(".")
            n = 2
            while filename.lower() in taken_names:
                filename = f"{base} ({n}){dot}{ext}" if dot else f"{filename} ({n})"
                n += 1
            taken_names.add(filename.lower())

        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / filename
        # Stream into a .part file so a half-finished download is never mistaken
        # for a complete archive; rename to the real name only once it's done.
        part_path = dest_dir / (filename + ".part")

        total = int(resp.headers.get("Content-Length", 0))
        # A compressed body is delivered decoded, so its length is not comparable.
        if resp.headers.get("Content-Encoding"):
            total = 0
        downloaded = 0
        current = resp
        mode = "wb"
        # A partial file from an earlier run (the app was closed, or the
        # connection dropped): ask for the rest instead of starting over.
        have = part_path.stat().st_size if part_path.exists() else 0
        if have > 0 and total and have < total:
            try:
                rest = self._get(download_url, stream=True, timeout=60,
                                 allow_redirects=True,
                                 headers={**headers, "Range": f"bytes={have}-"})
            except (requests.RequestException, OSError):
                rest = None
            if (rest is not None and rest.status_code == 206
                    and "text/html" not in rest.headers.get("Content-Type", "").lower()):
                resp.close()
                current, downloaded, mode = rest, have, "ab"
            elif rest is not None:
                rest.close()
        from installer.fs_retry import with_lock_retry
        f = with_lock_retry(lambda: open(part_path, mode))
        # Throttle progress reports to ~3 per second so the WS bus doesn't
        # flood the frontend with hundreds of messages for a big archive.
        _last_report: float = 0.0
        try:
            while True:
                paused = False
                for chunk in current.iter_content(chunk_size=1024 * 512):
                    if _aborted():
                        f.close()
                        current.close()
                        # The partial file stays, so the download can carry on
                        # from here next time.
                        raise DownloadError("Download cancelled.")
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if progress_callback:
                            now = time.monotonic()
                            if now - _last_report >= 0.33:
                                progress_callback(downloaded, total, filename)
                                _last_report = now
                    # Check AFTER writing so `downloaded` is exact for the resume
                    # range request - we must not drop the chunk we just pulled.
                    if _paused():
                        paused = True
                        break
                current.close()
                if not paused:
                    break

                # Paused: flush what we have to disk, then wait to be resumed.
                f.flush()
                os.fsync(f.fileno())
                while _paused() and not _aborted():
                    pause_event.wait(timeout=0.25)
                if _aborted():
                    f.close()
                    raise DownloadError("Download cancelled.")

                # Resume: ask the server to continue from where we stopped.
                current = self._get(
                    download_url, stream=True, timeout=60, allow_redirects=True,
                    headers={**headers, "Range": f"bytes={downloaded}-"},
                )
                current.raise_for_status()
                # Same guard as the initial request: if the session or CSRF
                # expired while paused, the "resume" comes back as an HTML
                # login page with HTTP 200. Without this check that page would
                # be written into the archive and the corrupt file cached
                # forever as a completed download.
                if "text/html" in current.headers.get("Content-Type", "").lower():
                    f.close()
                    current.close()
                    part_path.unlink(missing_ok=True)
                    raise DownloadError(
                        "Session expired while the download was paused - "
                        "please sign in to DeadlyStream again and retry."
                    )
                if current.status_code != 206:
                    # Server ignored the range (sent the whole file again) - start
                    # over so we don't append a duplicate body onto the partial.
                    f.close()
                    f = open(part_path, "wb")
                    downloaded = 0
                    total = int(current.headers.get("Content-Length", total)) or total
        finally:
            if not f.closed:
                f.close()

        # A connection that dropped early ends the stream quietly. Do not accept
        # that as a finished archive; keep the partial so it can be continued.
        if total and downloaded != total:
            raise DownloadError(
                f"The download was cut short ({downloaded} of {total} bytes). "
                f"Press Install to continue it.")

        # Final progress ping so the UI always reaches 100 % even when the
        # last chunk happened to be sent within the throttle window.
        if progress_callback:
            progress_callback(downloaded, total or downloaded, filename)

        # Antivirus/indexer may briefly hold the freshly written file or an old
        # copy of the destination open (WinError 32); retry the rename past it.
        from installer.fs_retry import with_lock_retry
        with_lock_retry(lambda: os.replace(part_path, dest_path))
        return dest_path
