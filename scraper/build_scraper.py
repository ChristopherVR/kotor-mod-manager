"""
Scrape ordered mod lists from kotor.neocities.org build pages.
Returns mods in their recommended installation order with variant hints.
"""
import re
import time
from urllib.parse import urlparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup, NavigableString

from installer.mod_ids import guide_id, slugify

DS_RE = re.compile(r"deadlystream\.com/files/file/(\d+)-([^\s\"'<>#/?]+)", re.I)

# Hosts the app can download from unattended. Verified against the KOTOR 1
# Spoiler-Free build rather than assumed:
#   deadlystream - signed in with the player's own account
#   mega         - public links carry their own decryption key, no account
#   github       - release assets are plain file URLs
#   googledrive  - works once the large-file confirm token is followed
#   direct       - a plain file URL on an author's own site
#   nexus        - Premium downloads unattended; a free account needs one click
#                  on "Mod manager download" per mod, which the app then acts on
# GameFront is not automatic: its pages and file server are behind a bot check, so
# the player downloads the file and adds it to the mod folder.
AUTO_HOSTS = frozenset({"local", "deadlystream", "nexus", "mega", "github", "googledrive", "direct", "dropbox", "ntcore"})

_HOST_PATTERNS = (
    ("deadlystream", "deadlystream.com"),
    ("nexus", "nexusmods.com"),
    ("mega", "mega.nz"),
    ("mega", "mega.co.nz"),
    ("gamefront", "gamefront.com"),
    ("googledrive", "drive.google.com"),
    ("github", "github.com"),
    ("dropbox", "dropbox.com"),
)

# Human-facing names, so the UI does not have to know about our keys.
HOST_LABELS = {
    "deadlystream": "DeadlyStream",
    "nexus": "Nexus Mods",
    "mega": "MEGA",
    "gamefront": "GameFront",
    "googledrive": "Google Drive",
    "github": "GitHub",
    "direct": "Direct download",
    "dropbox": "Dropbox",
    "ntcore": "NTCore",
    "local": "Your computer",
    "unknown": "Unknown",
}


def host_of(url: str) -> str:
    """Classify a download URL by where it is hosted."""
    low = (url or "").lower()
    if not low:
        return "unknown"
    parsed = urlparse(low)
    hostname = parsed.hostname or ""
    if parsed.scheme not in ("http", "https"):
        return "unknown"
    for key, needle in _HOST_PATTERNS:
        if hostname == needle or hostname.endswith("." + needle):
            return key
    if hostname in ("ntcore.com", "www.ntcore.com") and (
            parsed.path.rstrip("/") == "/4gb-patch" or
            (parsed.path in ("", "/") and "page_id=371" in parsed.query.split("&"))):
        return "ntcore"
    # A bare file URL from an author's own site is still fetchable directly.
    if re.search(r"\.(zip|7z|rar|exe)(\?|$)", low):
        return "direct"
    return "unknown"

BUILD_URLS = {
    "k1_full":        "https://kotor.neocities.org/modding/mod_builds/k1/full",
    "k1_spoilerfree": "https://kotor.neocities.org/modding/mod_builds/k1/spoiler-free",
    "k1_full_mobile": "https://kotor.neocities.org/modding/mod_builds/k1/full_mobile",
    "k1_spoilerfree_mobile": "https://kotor.neocities.org/modding/mod_builds/k1/spoiler-free_mobile",
    "k2_full":        "https://kotor.neocities.org/modding/mod_builds/k2/full",
    "k2_full_mobile": "https://kotor.neocities.org/modding/mod_builds/k2/full_mobile",
    "k2_spoilerfree_mobile": "https://kotor.neocities.org/modding/mod_builds/k2/spoiler-free_mobile",
    "k2_spoilerfree": "https://kotor.neocities.org/modding/mod_builds/k2/spoiler-free",
}

BUILD_GAME = {
    "k1_full": "KOTOR1",
    "k1_spoilerfree": "KOTOR1",
    "k1_full_mobile": "KOTOR1",
    "k1_spoilerfree_mobile": "KOTOR1",
    "k2_full": "KOTOR2",
    "k2_spoilerfree": "KOTOR2",
    "k2_full_mobile": "KOTOR2",
    "k2_spoilerfree_mobile": "KOTOR2",
}

# Builds for phones. They go into a copy of the game on the computer first.
MOBILE_BUILDS = frozenset({"k1_full_mobile", "k1_spoilerfree_mobile",
                           "k2_full_mobile", "k2_spoilerfree_mobile"})
# The start of the KOTOR 2 ones, and the file that stands in for the game program.
_MOBILE_TSLRCM, _STAND_IN_EXE = "1801", "1321"


@dataclass
class BuildMod:
    install_order: int
    file_id: str
    slug: str
    name: str
    url: str
    game: str             # "KOTOR1" or "KOTOR2"
    section: str          # h2 section heading
    category: str         # h3/h4 category
    note: str             # surrounding text from build page
    option_hint: str      # e.g. "pc_response_moderation", "restoration"
    install_method_hint: str  # e.g. "loose", "tslpatcher", "holopatcher" (from page text)
    build_key: str
    # Full structured detail parsed from the build page's per-mod block. The
    # build guide puts the real, often critical, install nuance here (which
    # patcher option to pick, which files to copy, multi-run steps, required
    # patches) - see installer/build_directives.py for how it's acted on.
    instructions: str = ""    # "Installation Instructions" / "Download Instructions" text
    warnings: str = ""        # "Usage Warning" / "Known Bugs" / "Compatibility Warning" text
    install_method: str = ""  # the page's "Installation Method:" line (free text)
    description: str = ""      # the page's "Description:" line
    author: str = ""
    # Position of this mod on the build page, counting every entry including
    # ones hosted off DeadlyStream. install_order only counts the mods we can
    # download, so the two diverge; the curated rules in build_overrides.py are
    # keyed on this page position for non-DeadlyStream mods.
    guide_index: int = 0
    # Where the mod is hosted. This decides whether the app can fetch it on its
    # own, so it is worth showing rather than leaving the player to find out
    # when a download silently does not happen.
    source_host: str = "deadlystream"
    # Explicit "Patch" links are additional payloads, never mirrors of the main mod.
    patch_urls: list[str] = field(default_factory=list)
    # The player's own install choices for this mod in a custom build, as
    # {Directives field: value}. They win over everything read from the guide.
    rules: dict = field(default_factory=dict)

    @property
    def auto_downloadable(self) -> bool:
        """Whether the app can fetch this without the player doing anything."""
        return self.source_host in AUTO_HOSTS and all(
            host_of(url) in AUTO_HOSTS for url in self.patch_urls)

    @property
    def ds_url(self) -> str:
        return f"https://deadlystream.com/files/file/{self.file_id}-{self.slug}/"

    @property
    def directives(self):
        """
        Actionable install directives for this mod (lazy).

        The page text is parsed first, then the hand-verified rules in
        installer/build_overrides.py are overlaid. The curated layer wins,
        because a regex reading of the guide's prose is a best guess whereas
        those entries were checked against the guide line by line. What the
        player set for their own build comes last, so it always counts.
        """
        from installer.build_directives import parse_directives
        from installer.build_overrides import apply as apply_overrides, apply_rule
        dirs = parse_directives(self.instructions, self.warnings, self.install_method)
        return apply_rule(apply_overrides(dirs, self.build_key, self.file_id), self.rules)


# Anchor text that is NOT a mod name (download links, mirrors, etc.)
_GENERIC_LINK_TEXT = {
    "download", "download here", "here", "link", "this", "this one", "mirror",
    "click here", "get it here", "dl", "file", "page", "mod", "read more",
    "deadlystream", "nexus", "nexusmods", "source", "official",
}


def _slug_to_name(slug: str) -> str:
    return re.sub(r"\s+", " ", slug.replace("-", " ").replace("_", " ")).strip().title()


def _clean_mod_name(el, slug: str) -> str:
    """
    Derive a reliable mod name. The anchor text is preferred, but many build
    pages use generic link text ("Download", "here") or wrap the name in a
    nearby heading/bold - fall back to those, then to the slug.
    """
    raw = el.get_text(" ", strip=True)
    raw = re.sub(r"https?://\S+", "", raw).strip()
    norm = raw.lower().strip(" :–-•|")

    def usable(s: str) -> bool:
        n = s.lower().strip(" :–-•|")
        return bool(n) and len(n) >= 3 and n not in _GENERIC_LINK_TEXT and not n.isdigit()

    if usable(raw):
        return raw[:120]

    # Look for a nearby strong/b/heading inside the same list item / row.
    for ancestor in el.parents:
        atag = getattr(ancestor, "name", None)
        if atag in ("li", "tr", "p", "td", "div"):
            for cand in ancestor.find_all(["strong", "b", "h3", "h4", "h5"]):
                txt = cand.get_text(" ", strip=True)
                if usable(txt):
                    return txt[:120]
            # The leading text of the container before the link often is the name.
            lead = ancestor.get_text(" ", strip=True)
            lead = re.split(r"\b(download|here|mirror|link)\b", lead, 1, flags=re.I)[0].strip(" :–-•|")
            if usable(lead) and len(lead) <= 90:
                return lead[:120]
            break

    return _slug_to_name(slug)[:120]


def _extract_option_hint(note: str) -> str:
    t = note.lower()
    if "pc response moderation" in t or "moderation version" in t:
        return "pc_response_moderation"
    if "corrections only" in t:
        return "corrections_only"
    if "restoration" in t and "ambush" in t:
        return "restoration"   # default to restoration when both mentioned
    if "restoration" in t:
        return "restoration"
    if "ambush" in t:
        return "ambush"
    return ""


def _extract_install_method_hint(note: str) -> str:
    t = note.lower()
    if "holopatcher" in t:
        return "holopatcher"
    if "tslpatcher" in t:
        return "tslpatcher"
    if "loose-file" in t or "loose file" in t:
        return "loose"
    return ""


# Labels used in the build pages' per-mod blocks (a <p> like
# "<strong>Author:</strong> ...").
_FIELD_LABELS = {
    "author": "author",
    "description": "description",
    "category & tier": "category_tier",
    "category": "category_tier",
    "non-english functionality": "non_english",
    "installation method": "install_method",
}


def _is_name_p(el) -> bool:
    """A '<p><strong>Name:</strong> ...</p>' block anchor."""
    if getattr(el, "name", None) != "p":
        return False
    if not el.find("strong"):
        return False
    return el.get_text(" ", strip=True).lower().startswith("name:")


def _gather_block(link_el) -> dict:
    """
    Collect the full per-mod block around a DeadlyStream link and pull out the
    labelled fields (Author/Description/Installation Method) plus the free-text
    Installation Instructions and Warning/Known-Bugs sections.

    The build pages format each mod as a 'Name:' paragraph followed by sibling
    paragraphs/divs; the old scraper only saw the link's own paragraph, dropping
    every instruction. We only walk forward when the anchor really is a 'Name:'
    block so prose links (e.g. the intro Amazon fix) don't swallow neighbours.
    """
    anchor = link_el if _is_name_p(link_el) else None
    for anc in link_el.parents:
        if anchor is not None:
            break
        if getattr(anc, "name", None) == "p":
            anchor = anc
            break
    if anchor is None:
        anchor = link_el.find_parent(["li", "div", "td", "tr"]) or link_el

    els = [anchor]
    if _is_name_p(anchor):
        sib = anchor.next_sibling
        while sib is not None:
            if getattr(sib, "name", None):
                if _is_name_p(sib) or sib.name in ("h2", "h3", "h4"):
                    break
                els.append(sib)
            sib = sib.next_sibling

    fields: dict[str, str] = {}
    instructions: list[str] = []
    warnings: list[str] = []
    for el in els:
        name = getattr(el, "name", None)
        if name == "p":
            strong = el.find("strong")
            if strong:
                label = strong.get_text(" ", strip=True).rstrip(":").strip().lower()
                key = _FIELD_LABELS.get(label)
                if key:
                    txt = el.get_text(" ", strip=True)
                    val = txt.split(":", 1)[1].strip() if ":" in txt else txt
                    fields[key] = val
        if name in ("div", "blockquote", "aside"):
            t = el.get_text(" ", strip=True)
            if not t:
                continue
            low = t.lower()
            if "instruction" in low[:40]:
                instructions.append(t)
            elif any(w in low[:40] for w in ("warning", "known bug", "note", "caution")):
                warnings.append(t)
            else:
                instructions.append(t)

    full = " ".join(e.get_text(" ", strip=True) for e in els if getattr(e, "name", None))
    return {
        "author": fields.get("author", ""),
        "description": fields.get("description", ""),
        "install_method": fields.get("install_method", ""),
        "instructions": " ".join(instructions).strip(),
        "warnings": " ".join(warnings).strip(),
        "note": full,
    }


def scrape_build(build_key: str, session: Optional[requests.Session] = None,
                 url: Optional[str] = None, game: Optional[str] = None,
                 notes: Optional[list] = None) -> list[BuildMod]:
    """
    Read a build guide. notes, when given, collects messages for the player
    about anything on the page that could not be used.
    """
    custom = url is not None
    # url/game are supplied for user-added custom builds; built-in builds resolve
    # from the BUILD_URLS / BUILD_GAME tables.
    url = url or BUILD_URLS[build_key]
    game = game or BUILD_GAME.get(build_key, "KOTOR1")
    s = session or requests.Session()
    s.headers.setdefault("User-Agent", "Mozilla/5.0")

    r = s.get(url, timeout=30)
    r.raise_for_status()
    # Build pages are UTF-8 but don't always declare a charset; requests then
    # falls back to latin-1 and curly quotes turn into mojibake in mod names
    # and instructions.
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "latin-1"):
        r.encoding = r.apparent_encoding or "utf-8"
    soup = BeautifulSoup(r.text, "lxml")
    main = soup.find("main") or soup

    if custom and not any(_is_name_p(p) for p in main.find_all("p")):
        return _scrape_plain_list(main, game, build_key)

    mods: list[BuildMod] = []
    seen: set[str] = set()
    order = 0
    # Counts every "Name:" block on the page, not just the DeadlyStream ones,
    # so guide_index lines up with the mod's real position in the guide.
    guide_index = 0
    h2 = h3 = h4 = ""

    for el in main.descendants:
        if isinstance(el, NavigableString):
            continue
        tag = getattr(el, "name", None)
        if not tag:
            continue

        if tag == "p" and _is_name_p(el):
            guide_index += 1

        if tag == "h2":
            h2 = el.get_text(" ", strip=True)
            h3 = h4 = ""
        elif tag == "h3":
            h3 = el.get_text(" ", strip=True)
            h4 = ""
        elif tag == "h4":
            h4 = el.get_text(" ", strip=True)
        elif tag == "a" and el.get("href"):
            m = DS_RE.search(el["href"])
            if not m:
                continue
            fid, slug = m.group(1), m.group(2)
            if fid in seen:
                continue
            seen.add(fid)
            order += 1

            # Pull the full per-mod block: labelled fields + the actual
            # Installation Instructions / Warning sections the guide relies on.
            block = _gather_block(el)
            instructions = block["instructions"]
            warnings = block["warnings"]
            # Hints are derived from the real instructions, not just the name.
            hint_source = " ".join([instructions, warnings, block["note"]])

            name = _clean_mod_name(el, slug)

            category = h4 or h3 or ""
            section = h2

            mods.append(BuildMod(
                install_order=order,
                file_id=fid,
                slug=slug,
                name=name[:120],
                url=f"https://deadlystream.com/files/file/{fid}-{slug}/",
                game=game,
                section=section,
                category=category,
                note=block["note"][:800],
                option_hint=_extract_option_hint(hint_source),
                install_method_hint=_extract_install_method_hint(
                    block["install_method"] or hint_source),
                build_key=build_key,
                instructions=instructions[:2500],
                warnings=warnings[:1500],
                install_method=block["install_method"][:200],
                description=block["description"][:600],
                author=block["author"][:120],
                guide_index=guide_index,
                source_host="deadlystream",
            ))

    # ---- Mods hosted somewhere other than DeadlyStream --------------------
    # Roughly a quarter of the K1 Spoiler-Free build lives on Nexus, MEGA,
    # GitHub and the authors' own sites, including every area texture pack.
    # Only DeadlyStream anchors are matched above, so those entries used to
    # vanish from the list entirely - the guide asks for 191 mods and the app
    # showed 149, with no indication anything was missing.
    mods.extend(_scrape_other_hosts(main, game, build_key,
                                    {m.guide_index for m in mods}))

    # DeadlyStream patch links already have their own entries. External patches
    # must travel with the primary entry, including when its main host is DS.
    blocks = [p for p in main.find_all("p") if _is_name_p(p)]
    for idx, block in enumerate(blocks, 1):
        entries = [m for m in mods if m.guide_index == idx]
        if entries:
            entries[0].patch_urls = _patch_links(block)

    if build_key in MOBILE_BUILDS:
        _join_mobile_tslrcm(mods)

    # Page order across every host, then renumber so install_order stays a
    # dense 1..N sequence the UI can rely on.
    mods.sort(key=lambda m: m.guide_index)
    for i, m in enumerate(mods, 1):
        m.install_order = i
    _make_ids_unique(mods)
    if custom and notes is not None:
        used = {u for m in mods for u in (m.url, *m.patch_urls)}
        text = " ".join(m.note for m in mods)
        left = {a["href"] for a in main.find_all("a", href=True)
                if _mod_link(a["href"]) and a["href"] not in used
                and not DS_RE.search(a["href"])
                and a.get_text(" ", strip=True) not in text}
        if left:
            notes.append(f"{len(left)} link(s) on this page do not belong to a \"Name:\" "
                         f"entry, so they were left out: {', '.join(sorted(left)[:5])}"
                         + (" ..." if len(left) > 5 else ""))
    return mods


def _join_mobile_tslrcm(mods: list[BuildMod]) -> None:
    """
    The mobile guide for KOTOR 2 first mentions Mobile TSLRCM in its introduction, and
    links a stand-in for the game program in its instructions. The app's own patcher does
    not need that file, so make this one entry, with the patch that belongs to it.
    """
    base = next((m for m in mods if m.file_id == _MOBILE_TSLRCM), None)
    exe = next((m for m in mods if m.file_id == _STAND_IN_EXE), None)
    if not (base and exe):
        return
    mods.remove(exe)
    base.name = "Mobile TSLRCM (The Sith Lords Restored Content Mod)"
    base.patch_urls = exe.patch_urls or base.patch_urls
    for part in ("guide_index", "section", "category", "author", "description", "install_method"):
        setattr(base, part, getattr(exe, part) or getattr(base, part))


def _make_ids_unique(mods: list[BuildMod]) -> None:
    """Two different entries can share a name; the second then gets a suffix."""
    seen: dict[str, int] = {}
    for m in mods:
        n = seen[m.file_id] = seen.get(m.file_id, 0) + 1
        if n > 1:
            m.file_id = f"{m.file_id}-{n}"


def _mod_link(url: str) -> bool:
    """Whether a link leads to a mod, rather than to a site that hosts some."""
    host = host_of(url)
    if host == "deadlystream":
        return bool(DS_RE.search(url))
    if host == "nexus":
        return bool(re.search(r"/mods/\d+", url))
    if host == "github":
        return bool(re.search(r"/releases|/archive/|/raw/|\.(?:zip|7z|rar)(?:\?|$)", url, re.I))
    return host != "unknown"


# Link text that means "the same mod from another site".
_MIRROR_TEXT = re.compile(
    r"^\W*(?:(?:from|on|via|alt(?:ernat(?:e|ive))?|or)\s+)*(?:mirror|download|backup|"
    + "|".join(re.escape(label.lower()) for label in HOST_LABELS.values())
    + r"|nexus|mega|github|gamefront|dropbox)(?:\s+(?:link|mirror|download|page))?\W*\d*\W*$", re.I)


def _is_plain_name(text: str) -> bool:
    t = text.lower().strip(" :-|.,()")
    return (3 <= len(t) <= 90 and t not in _GENERIC_LINK_TEXT and not t.isdigit()
            and not t.startswith("http") and not _MIRROR_TEXT.match(text))


def _plain_name(box, link, tail: str) -> str:
    """A mod's name on a plain list: the link's own text, else the words before
    it ("Cool Robes: Nexus"), else those after it, else the web address."""
    text = link.get_text(" ", strip=True)
    if _is_plain_name(text):
        return text[:120]
    before, after = [], []
    side = before
    for node in box.descendants:
        if node is link:
            side = after
        elif isinstance(node, NavigableString) and link not in node.parents:
            side.append(str(node))
    for words in (" ".join(before), re.split(r"[.;(]", " ".join(after))[0]):
        words = re.sub(r"\s+", " ", words).strip(" :-|,")
        if _is_plain_name(words):
            return words[:120]
    return _slug_to_name(tail)[:120]


def _scrape_plain_list(main, game: str, build_key: str) -> list[BuildMod]:
    """
    Read a page that is just a list of links, on any of the supported sites.

    Each list item, table row or paragraph is one mod, unless several of its
    links carry a mod name of their own. Text beside a link is kept as that
    mod's instructions, so "use the K1CP option" still has its effect.
    """
    entries: list[tuple] = []        # (container, first link, [urls])
    h2 = h3 = h4 = ""
    for el in main.descendants:
        tag = getattr(el, "name", None)
        if tag == "h2":
            h2, h3, h4 = el.get_text(" ", strip=True), "", ""
        elif tag == "h3":
            h3, h4 = el.get_text(" ", strip=True), ""
        elif tag == "h4":
            h4 = el.get_text(" ", strip=True)
        elif tag == "a" and _mod_link(el.get("href") or ""):
            box = el.find_parent(["li", "tr", "p"]) or el
            text = el.get_text(" ", strip=True)
            if entries and entries[-1][0] is box and not _is_plain_name(text):
                entries[-1][2].append(el["href"])
            else:
                entries.append((box, el, [el["href"]], h2, h4 or h3))

    mods: list[BuildMod] = []
    seen: set[str] = set()
    alone = {id(b): sum(e[0] is b for e in entries) == 1 for b, *_ in entries}
    for box, link, urls, section, category in entries:
        ds = next((m for m in map(DS_RE.search, urls) if m), None)
        url = (f"https://deadlystream.com/files/file/{ds[1]}-{ds[2]}/" if ds else
               next((u for u in urls if host_of(u) in AUTO_HOSTS - {"nexus"}), urls[0]))
        tail = ds[2] if ds else re.sub(r"\.\w{2,4}$", "", urlparse(url).path.rstrip("/").split("/")[-1])
        name = _plain_name(box, link, tail)
        file_id = ds[1] if ds else guide_id(name)
        # The same link twice is one mod; the same name on another link is not.
        if url in seen or (ds and file_id in seen):
            continue
        seen |= {url, file_id}
        note = box.get_text(" ", strip=True) if alone[id(box)] else ""
        order = len(mods) + 1
        mods.append(BuildMod(
            install_order=order, file_id=file_id, slug=ds[2] if ds else slugify(name),
            name=name, url=url, game=game, section=section, category=category,
            note=note[:800], option_hint=_extract_option_hint(note),
            install_method_hint=_extract_install_method_hint(note), build_key=build_key,
            instructions=note.replace(name, "", 1).strip(" :-")[:2500],
            guide_index=order, source_host=host_of(url)))
    _make_ids_unique(mods)
    return mods


def _patch_links(name_p) -> list[str]:
    return list(dict.fromkeys(
        a["href"] for a in name_p.find_all("a", href=True)[1:]
        if re.search(r"\bpatch\b", a.get_text(" ", strip=True), re.I)
        and not DS_RE.search(a["href"])))


def _scrape_other_hosts(main, game: str, build_key: str,
                        claimed: set) -> list[BuildMod]:
    """
    Build entries for the "Name:" blocks that hold no DeadlyStream link.

    `claimed` is the set of guide positions already emitted, so a block that
    produced a DeadlyStream mod (or several, where one entry bundles a mod and
    its patch) is not duplicated here.
    """
    out: list[BuildMod] = []
    idx = 0
    h2 = h3 = h4 = ""
    for el in main.descendants:
        if isinstance(el, NavigableString):
            continue
        tag = getattr(el, "name", None)
        if tag == "h2":
            h2, h3, h4 = el.get_text(" ", strip=True), "", ""
            continue
        if tag == "h3":
            h3, h4 = el.get_text(" ", strip=True), ""
            continue
        if tag == "h4":
            h4 = el.get_text(" ", strip=True)
            continue
        if tag != "p" or not _is_name_p(el):
            continue

        idx += 1
        if idx in claimed:
            continue

        raw = el.get_text(" ", strip=True)
        name = raw.split(":", 1)[1].strip() if ":" in raw else raw
        patches = _patch_links(el)
        links = [a["href"] for a in el.find_all("a", href=True)
                 if a["href"] not in patches]
        # Prefer a link that needs no account: a MEGA mirror beats a Nexus page,
        # which needs an API key (and Premium, or a click per mod).
        url = next((u for u in links if host_of(u) in AUTO_HOSTS - {"nexus"}),
                   next((u for u in links if host_of(u) == "nexus"),
                        links[0] if links else ""))

        block = _gather_block(el)
        hint_source = " ".join([block["instructions"], block["warnings"],
                                block["note"]])
        out.append(BuildMod(
            install_order=idx,
            # Distinct from DeadlyStream ids, and the key build_overrides.py
            # uses for these entries.
            file_id=guide_id(name),
            slug=slugify(name),
            name=name[:120],
            url=url,
            game=game,
            section=h2,
            category=h4 or h3 or "",
            note=block["note"][:800],
            option_hint=_extract_option_hint(hint_source),
            install_method_hint=_extract_install_method_hint(
                block["install_method"] or hint_source),
            build_key=build_key,
            instructions=block["instructions"][:2500],
            warnings=block["warnings"][:1500],
            install_method=block["install_method"][:200],
            description=block["description"][:600],
            author=block["author"][:120],
            guide_index=idx,
            source_host=host_of(url),
            patch_urls=patches,
        ))
    return out


def scrape_all_builds(session: Optional[requests.Session] = None) -> dict[str, list[BuildMod]]:
    s = session or requests.Session()
    s.headers.setdefault("User-Agent", "Mozilla/5.0")
    result = {}
    for key in BUILD_URLS:
        result[key] = scrape_build(key, s)
        time.sleep(0.3)
    return result
