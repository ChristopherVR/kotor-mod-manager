"""
Turn the build guide's free-text per-mod instructions into structured,
actionable install directives.

The kotor.neocities.org build pages carry a lot of nuance in prose: which
TSLPatcher option to pick, which files to copy, which download to grab, whether
a patch must run first, and so on (see scripts/dump_build_instructions.py for
the raw audit). This module parses that prose into a small, conservative set of
directives the installer can act on.

Design rule: only emit a directive when the text is explicit enough to act on
safely. When in doubt we emit nothing, and the installer keeps its existing
behaviour (install the default option / copy everything). Acting wrongly could
break someone's game, so silence beats a guess.
"""

import re
from dataclasses import dataclass, field

from scraper.variants import recommended_tokens

# Tokens that identify a "compatible with the community patch" install option.
# The builds ALWAYS install the K1 Community Patch / TSLRCM first, so whenever a
# later mod offers a compatible option, that is the one to pick.
# Use the adjective "compatible" (as in "K1CP Compatible version"), NOT the
# broader "compatib" stem. "compatib" also matches a mod's own cosmetic add-on
# named "...Compatibility Patch" (e.g. JC's Jedi Tailor "100% Brown Compatibility
# Patch"), which is a secondary patch that must run after the main install and
# must never be auto-selected as the primary option. "compatible" is not a
# substring of "compatibility", so this keeps the community-patch matches while
# excluding those add-ons.
_COMPAT_TOKENS = ["community patch", "k1cp", "tslrcm", "k2cp", "compatible"]

# Phrases that introduce a recommended / required option choice.
_RECO_RE = re.compile(
    r"\b(?:i (?:personally )?recommend(?:ed)?(?: using)?|"
    r"recommend(?:ed)?|select|choose|use|install|apply)\b"
    r"\s+(?:the\s+|using\s+|one of\s+|your\s+)?"
    r'''["']?([A-Za-z0-9][\w '.'/&+-]{2,60}?)["']?'''
    r"\s+(?:install(?:ation)?|option|version|variant|patch|folder)\b",
    re.I,
)

# "... instead" marks the NON-recommended alternative; we must not prefer it.
_INSTEAD_RE = re.compile(r"\binstead\b", re.I)

# Filenames with a KOTOR-ish extension, e.g. N_AdmrlSaulKar.mdl, p_visasbb.tpc,
# forcecage_updated_1.1.0.zip (dotted version segments are kept whole).
_FILENAME_RE = re.compile(
    r"\b([\w\-]+(?:\.[\w\-]+)*\.(?:mdl|mdx|tpc|tga|dds|2da|gui|txi|utc|uti|utp|"
    r"uts|utt|dlg|ncs|nss|mod|rim|erf|wav|mp3|bik|lip|tlk|jpg|png|rar|7z|zip))\b",
    re.I,
)


def _is_real_filename(fn: str) -> bool:
    """Reject pure-numeric stems (version-number artifacts like '0.zip')."""
    stem = fn.rsplit(".", 1)[0]
    return not stem.replace(".", "").isdigit()

# Quoted phrases (folder names, file labels) - both straight and curly quotes.
_QUOTED_RE = re.compile(r'''["']([^"']{2,60})["']''')

_IMG_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")

# "copy X ... rename ... to Y" - copy a file under a new name in addition to the original.
# Handles: "make a copy of N_Duros02.tga, rename to N_Duros04.tga",
#           "copy the file 'LDA_EHawk01' ... Rename this duplicate to 'M36_EHawk01.tga'",
#           "Make a copy of N_CommM0801 ... Rename that duplicate file to 'N_CommM08.tga'".
_RENAME_COPY_RE = re.compile(
    r"(?:make\s+(?:a\s+)?(?:copy|duplicate)\s+of\s+|copy\s+(?:the\s+)?(?:file\s+)?)"
    r"['\"]?([A-Za-z0-9_.-]+)['\"]?"
    r".{0,300}?"
    r"(?:rename\b.{0,60}?\bto\s+|creating\s+)"  # flexible: "rename ... to" or "creating"
    r"['\"]?([A-Za-z0-9_.-]+\.[a-z0-9]+)['\"]?",
    re.I | re.S,
)

# "repeat with SRC creating DST" - additional copy-rename pair after the first.
_RENAME_REPEAT_RE = re.compile(
    r"repeat\s+with\s+['\"]?([A-Za-z0-9_.-]+\.[a-z0-9]+)['\"]?"
    r"\s+creating\s+['\"]?([A-Za-z0-9_.-]+\.[a-z0-9]+)['\"]?",
    re.I,
)

# "creating X and Y" - second destination name attached to a preceding source.
_RENAME_AND_RE = re.compile(
    r"creating\s+['\"]?([A-Za-z0-9_.-]+\.[a-z0-9]+)['\"]?"
    r"\s+and\s+['\"]?([A-Za-z0-9_.-]+\.[a-z0-9]+)['\"]?",
    re.I,
)

# "rename copies to BASENAME retaining file extensions" - copy all files, replacing stem.
_RENAME_BASE_RE = re.compile(
    r"rename\s+copies?\s+to\s+([A-Za-z0-9_-]+)\s+retaining\s+(?:file\s+)?extensions?",
    re.I,
)

# "rename it/this/the file FILENAME" - copy all files under this new stem.
# Used when the source is vague ("the file") but the destination is named.
_RENAME_IT_RE = re.compile(
    r"\brename\s+(?:it|this|the\s+(?:file|copy|duplicate))\s+(?:to\s+|as\s+)?"
    r"['\"]?([A-Za-z0-9_-]+)(?:\.[a-z0-9]+)?['\"]?",
    re.I,
)

# Generic words that must never drive namespace selection on their own.
_PREF_STOPWORDS = {
    "only", "main", "file", "files", "this", "that", "mods", "mod", "content",
    "contents", "resolution", "installer", "patcher", "tslpatcher", "holopatcher",
    "compatches", "against", "using", "from the", "files from the", "non-english",
    "a non-english mod", "the same", "your preference", "preference",
    # Any add-on is called this; which one is meant depends on the other mods.
    "compatibility",
}


@dataclass
class Directives:
    # Ordered keywords for choosing a TSLPatcher/HoloPatcher namespace. The
    # installer tries each against the mod's real option names; first hit wins.
    namespace_preferences: list[str] = field(default_factory=list)
    # The guide leaves the choice of option to the player ("which robe style you
    # would like to use"). Any recommendation it makes is shown with the question.
    player_choice: bool = False
    # Whether the mod offers a community-patch-compatible option we should take.
    prefer_compatible: bool = False
    # Download record name substrings to keep; empty means "take all".
    download_only: list[str] = field(default_factory=list)
    # Download record name substrings to skip.
    download_ignore: list[str] = field(default_factory=list)
    # Version markers the guide recommends ("2x", "tpc") for a mod that offers
    # the same content in several versions. See scraper/variants.py.
    download_variant: list[str] = field(default_factory=list)
    # The entry stands for the compatibility patches on another mod's page: get
    # only those for mods the player has, never the page's main file.
    companion_files: bool = False
    # Patches to leave out: [(mod the patch is for, only if this mod is used)].
    # An empty condition means always.
    companion_skip: list = field(default_factory=list)
    # Files to leave out when another mod is used: [(that mod, [files])].
    file_except_if: list = field(default_factory=list)
    # Name of the guide's "cleanlist" of files other mods already cover.
    cleanlist: str = ""
    # Additional packs paired with the player's chosen resolution and frame rate.
    resolution_companions: list[str] = field(default_factory=list)
    # Loose-file selection: keep only files matching these substrings ...
    file_only: list[str] = field(default_factory=list)
    # ... and/or drop files matching these (explicit names / folders).
    file_except: list[str] = field(default_factory=list)
    # Files to install from folders next to the mod's Override folder, as
    # "Folder/NAME*". Only the Override folder is copied otherwise.
    also_copy: list[str] = field(default_factory=list)
    # Folders with an optional extra, such as other eyes for a face. The player is
    # asked about each one, and it is left out unless they want it.
    optional_folders: list[str] = field(default_factory=list)
    # Extras of a patcher mod that belong together, asked as one question each:
    # [(question, what it is without an extra, [(answer, option name), ...]), ...].
    # The mod's other extras are then not offered.
    option_questions: list = field(default_factory=list)
    # Extras of a patcher mod that are never run or offered, by name.
    option_except: list[str] = field(default_factory=list)
    # The folder inside the download that is the game folder itself, for a mod that a
    # new, empty folder starts from. "{language}" is the player's language.
    game_base: str = ""
    # Files in Override this mod would replace, but that have to stay as they are.
    keep_existing: list[str] = field(default_factory=list)
    # Files in the download to copy to Override after a patcher mod is installed, by
    # name or folder: ones its patcher cannot place, or a loose extra for it.
    copy_after: list[str] = field(default_factory=list)
    # Mods (ids) this one is an alternative to. The player picks whose textures to
    # keep where they have the same ones.
    alternative_to: list[str] = field(default_factory=list)
    # The bundled patch component must be applied BEFORE the main mod.
    patch_first: bool = False
    # A bundled/linked patch must be installed for the mod to work correctly.
    requires_patch: bool = False
    # Mod needs the patcher run more than once (compatibility / optional parts).
    multi_run: bool = False
    # Free-text cautions we surface to the user but cannot fully automate.
    manual_notes: list[str] = field(default_factory=list)
    # File copy-and-rename pairs: [(src_filename, dst_filename), ...].
    # Installer creates an additional copy of src under the dst name.
    rename_copies: list = field(default_factory=list)
    # When set, copy all files in the mod under this stem (keeping extensions).
    # e.g. "PLC_CompPnl_b" → PLC_CompPnl.tpc becomes PLC_CompPnl_b.tpc as well.
    rename_base_copies: str = ""
    # Ordered list of TSLPatcher/HoloPatcher option names to run in sequence.
    # Non-empty implies multi_run; each entry is matched via match_option_index.
    multi_run_options: list[str] = field(default_factory=list)
    # Options to run instead when another mod is not installed: (its id, [options]).
    options_without: tuple = ()
    # Files to delete from Override/Modules AFTER the mod installs successfully.
    # Populated from "delete X from Override" instructions in the build guide.
    post_install_delete: list[str] = field(default_factory=list)
    # Files to delete from the game's Override/Modules folder BEFORE this mod
    # installs. Build guides say "delete X before install" to clear old texture
    # versions that would otherwise shadow the replacement.
    pre_install_delete: list[str] = field(default_factory=list)
    # Mod name keywords: skip this mod if any appear in the current install batch.
    # Handles "skip if using X" mutual exclusions (e.g. 4GB Patcher skips when
    # 3C-FD Patcher is present because 3C-FD already applies the same patch).
    skip_if: list[str] = field(default_factory=list)

    # ---- Curated build-guide fields (see installer/build_overrides.py) ----
    # These express guide instructions the free-text parser cannot safely infer.
    # Mods that must already be installed, as build-guide entry ids. The pipeline
    # holds a mod back (rather than installing it wrongly) when one is missing.
    requires: list[str] = field(default_factory=list)
    # Files to RENAME in place inside Override after the mod installs:
    # [(current_name, new_name), ...]. Distinct from rename_copies, which keeps
    # the original as well. HQ Blasters needs w_ionrfl_04.mdl -> w_ionrfl_004.mdl.
    rename_after: list = field(default_factory=list)
    # Files to delete from the mod's OWN tslpatchdata before the patcher runs
    # (e.g. HQ Blasters ships keblastore.utm, which must not be applied).
    pre_patch_delete: list[str] = field(default_factory=list)
    # The mod's patcher is expected to report an error; do not fail the install.
    tolerate_patcher_errors: bool = False
    # Copy files only where the destination does not already exist. "Pretty
    # Good! Icons" says explicitly: do not overwrite when prompted.
    no_overwrite: bool = False
    # Install layer from the build guide's ordering (lower installs first).
    layer: int = 0
    # Force a mod to manual with an explanation instead of installing it (e.g.
    # the 4GB Patcher breaks the Steam executable unless widescreen was applied).
    manual_only: bool = False
    manual_reason: str = ""
    # An edit of the game's program file (swkotor.exe) done by the app itself:
    # "laa" (4GB) or "hrmenus" (high resolution menus). Run together, once, at
    # the end of the install, in the order that works. See installer/exe_setup.py.
    # "lowercase" (file names for iPhone and iPad) comes after everything else.
    tool_step: str = ""
    raw: str = ""

    @property
    def only_named_files(self) -> bool:
        """The guide lists individual files, with no folders or patterns."""
        return bool(self.file_only) and all(_FILENAME_RE.fullmatch(e) for e in self.file_only)

    def is_empty(self) -> bool:
        return not any([
            self.namespace_preferences, self.prefer_compatible, self.player_choice,
            self.download_only, self.download_ignore,
            self.file_only, self.file_except, self.also_copy, self.optional_folders,
            self.options_without, self.option_questions, self.option_except,
            self.alternative_to, self.game_base, self.keep_existing,
            self.copy_after,
            self.patch_first, self.requires_patch, self.multi_run,
            self.manual_notes, self.rename_copies, self.rename_base_copies,
            self.multi_run_options, self.post_install_delete,
            self.pre_install_delete, self.skip_if,
            self.requires, self.rename_after, self.pre_patch_delete,
            self.tolerate_patcher_errors, self.no_overwrite, self.manual_only,
            self.tool_step, self.download_variant, self.companion_files,
            self.companion_skip, self.file_except_if, self.cleanlist,
        ])

    def summary(self) -> str:
        """A short, player-readable note about the special handling applied."""
        bits: list[str] = []
        if self.player_choice:
            bits.append("asks which option you want")
        elif self.prefer_compatible:
            bits.append("picks the community-patch-compatible option")
        elif self.namespace_preferences:
            bits.append(f"picks the '{self.namespace_preferences[0]}' option")
        if self.option_questions:
            bits.append("asks which extras you want")
        if self.alternative_to:
            bits.append("asks which mod's effects to keep where they overlap")
        if self.companion_files:
            bits.append("installs only the patches for mods you use")
        if self.cleanlist:
            bits.append("leaves out files your other mods already cover")
        if self.download_only or self.download_variant:
            bits.append("downloads only the recommended file")
        if self.file_only or self.file_except:
            bits.append("copies only the recommended files")
        if self.patch_first:
            bits.append("applies the patch first")
        if self.requires_patch:
            bits.append("installs the required patch")
        if self.multi_run_options:
            bits.append(f"runs the patcher {len(self.multi_run_options)} times "
                        f"({', '.join(self.multi_run_options[:2])}"
                        f"{', ...' if len(self.multi_run_options) > 2 else ''})")
        elif self.multi_run:
            bits.append("runs the patcher more than once")
        return "; ".join(bits)


def _dedupe(seq: list[str]) -> list[str]:
    out: list[str] = []
    for s in seq:
        s = s.strip()
        if s and s.lower() not in {x.lower() for x in out}:
            out.append(s)
    return out


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


# "If you'd like it plain": a condition only the player can answer.
_TASTE = (r"\b(?:if|unless) you(?:'d| would| do not| don't)?(?: also| really| still)? "
          r"(?:like|prefer|want|wish|rather)\b|\bif (?:desired|preferred)\b"
          r"|\b(?:your|personal) (?:own )?preference\b")
TASTE_RE = re.compile(_TASTE, re.I)
_PLAYER_CHOICE_RE = re.compile(
    r"(?<!if )\byou(?:'d| would) like to use\b|\b(?:is|to|of|it's|;|,) your (?:own )?(?:choice|preference)\b"
    r"|\b(?:is|are|entirely) up to you\b|\byour (?:desired|preferred) (?:install|option|version)\b"
    r"|\bpersonal preference\b"
    # "but if you'd like it plain, choose B instead", "If you'd like X, install A. Otherwise, B"
    rf"|(?:{_TASTE})[^.;]*(?:\binstead\b(?! of)|[.;][\"\u201d]?\s+otherwise\b)", re.I)
_OPTION_NUMBER_RE = re.compile(
    r"\b(?:recommend(?:ed|ation)?|select|choose|use|install|pick)\b[^.;]{0,40}?"
    r"\boptions?\s+(\d{1,2}|[A-H])\b(\s*(?:,|/|&|or\b|and\b)\s*(?:\d{1,2}|[A-H])\b)?", re.I)


def _parse_option_choice(text: str, dirs: Directives) -> None:
    """"I recommend option 2", and choices the guide leaves to the player."""
    text = re.sub(r"\([^)]*\)", " ", text.replace("\u2019", "'"))
    if _PLAYER_CHOICE_RE.search(text):
        dirs.player_choice = True
    for sent in _split_sentences(text):
        # "If using options 2 or 3 of <another mod>" is not about this mod.
        if re.search(r"\b(?:if|unless|not|don't|never|avoid|ignore)\b", sent, re.I):
            continue
        m = _OPTION_NUMBER_RE.search(sent)
        if m:
            dirs.namespace_preferences.append(f"option {m.group(1)}")
            if m.group(2):          # "option 2 or 3": either will do
                dirs.player_choice = True
    dirs.namespace_preferences = _dedupe(dirs.namespace_preferences)


def _parse_namespace(text: str, dirs: Directives) -> None:
    low = text.lower()
    # 1. Community-patch-compatible option (deterministic for these builds).
    if re.search(r"compatib\w*\s+(install|installation|option|patch)", low) or \
       re.search(r"(community patch|k1cp|tslrcm|k2cp)[ -]?compatible", low):
        dirs.prefer_compatible = True
        dirs.namespace_preferences.extend(
            ["community patch", "tslrcm", "k1cp", "k2cp", "compatible"]
        )

    # 2. Explicit recommendation, clause by clause so a rejected alternative in
    #    the same sentence ("...recommend Ambush, but choose Restoration instead")
    #    doesn't suppress the recommendation.
    clauses: list[str] = []
    for sent in _split_sentences(text):
        clauses.extend(re.split(r";|,?\s+but\s+|\s+however\s+|,\s+whereas\s+",
                                sent, flags=re.I))
    for sent in clauses:
        if _INSTEAD_RE.search(sent):
            # This clause names the rejected alternative - skip it.
            continue
        for m in _RECO_RE.finditer(sent):
            opt = m.group(1).strip(" '\"''"".")
            # Reject filler captures (articles, stopwords, and the trailing
            # keywords themselves so "use the patch" doesn't yield "the").
            if len(opt) < 3 or opt.lower() in {
                "main", "mod", "file", "files", "it", "this", "that", "default",
                "executable", "patcher", "installer", "contents", "above", "below",
                "the", "a", "an", "your", "its", "their", "one", "both", "either",
                "patch", "option", "version", "variant", "install", "folder",
                "following", "other", "same", "first", "second", "third",
            }:
                continue
            dirs.namespace_preferences.append(opt)
            # Also add a short tail token (e.g. "Senni Vek's Ambush" -> "ambush").
            tail = opt.split()[-1].strip("''s")
            if tail and tail.lower() != opt.lower():
                dirs.namespace_preferences.append(tail)

    dirs.namespace_preferences = _dedupe(dirs.namespace_preferences)


_NEG_RE = re.compile(r"\b(do not|don't|dont|ignore|not any|avoid|never|except)\b", re.I)
# An affirmative imperative to grab a specific download, e.g. "download the X",
# "download just the main file", "download both ...". Excludes descriptive
# mentions like "the version from the 'X.rar' download".
_DL_AFFIRM_RE = re.compile(r"\bdownload(?:ing)?\s+(?:the|just|only|both|your)\b", re.I)


def _clauses(text: str) -> list[str]:
    out: list[str] = []
    for sent in _split_sentences(text):
        out.extend(c.strip() for c in re.split(r"[;,]", sent) if c.strip())
    return out


def _parse_download_choice(text: str, dirs: Directives) -> None:
    # "Ignore the txi.rar file" - but not "unless ..., skip X.zip", which depends
    # on something only the player knows.
    for sent in _split_sentences(text):
        if re.search(r"\b(?:unless|if|in which case)\b", sent, re.I):
            continue
        for fn in re.findall(
            r"\b(?:ignore|skip)\s+(?:the\s+)?['\"]?([\w\-]+(?:[ .][\w\-]+)*?\.(?:rar|zip|7z|exe))\b",
            sent, re.I,
        ):
            dirs.download_ignore.append(fn)

    if "download" not in text.lower():
        dirs.download_ignore = _dedupe(dirs.download_ignore)
        return

    # ---- EXCLUSIONS ----

    # "do not download the .tga file" → ignore that extension.
    for m in re.finditer(
        r"do\s+not\s+download\s+(?:the\s+)?(\.[a-z0-9]+)\s+(?:file|version|variant)",
        text, re.I,
    ):
        dirs.download_ignore.append(m.group(1).lower())

    # "do not download X.rar" / "don't download X.zip" → ignore named file.
    _DONOT_DL_RE = re.compile(r"do\s+not\s+download\s+|don't\s+download\s+", re.I)
    for clause in _clauses(text):
        if not _DONOT_DL_RE.search(clause):
            continue
        tail = clause[_DONOT_DL_RE.search(clause).end():]
        for fn in _FILENAME_RE.findall(tail):
            if not fn.lower().endswith(_IMG_EXTS) and _is_real_filename(fn):
                dirs.download_ignore.append(fn)
        # Quoted name like the "stunbaton 2025" file
        for q in re.findall(r"['\"]([^'\"]{3,60})['\"]", tail):
            if q and not q.lower().endswith(_IMG_EXTS):
                dirs.download_ignore.append(q)

    # ---- INCLUSIONS ----

    # "only download 'Stun baton HD'" (only before download, quoted name).
    _ONLY_DL_RE = re.compile(r"\bonly\s+download\b", re.I)
    for clause in _clauses(text):
        if not _ONLY_DL_RE.search(clause):
            continue
        # A negation earlier in the clause (e.g. "do not download X; only download Y")
        # means THIS part is a valid affirmative instruction.
        tail = clause[_ONLY_DL_RE.search(clause).start():]
        for fn in _FILENAME_RE.findall(tail):
            if not fn.lower().endswith(_IMG_EXTS) and _is_real_filename(fn):
                dirs.download_only.append(fn)
        for q in re.findall(r"['\"]([^'\"]{3,60})['\"]", tail):
            if q and not q.lower().endswith(_IMG_EXTS) and "." not in q:
                dirs.download_only.append(q)

    # "download the/just/both X" (original: download verb before qualifier).
    # Skips negation clauses - they describe what to AVOID, not what to keep.
    for clause in _clauses(text):
        if not _DL_AFFIRM_RE.search(clause) or _NEG_RE.search(clause):
            continue
        # Filenames after the download verb (skip preview images).
        tail = clause[_DL_AFFIRM_RE.search(clause).start():]
        for fn in _FILENAME_RE.findall(tail):
            if not fn.lower().endswith(_IMG_EXTS) and _is_real_filename(fn):
                dirs.download_only.append(fn)
        for paren in re.findall(r"\(([^)]*\.(?:7z|zip|rar)[^)]*)\)", tail, re.I):
            for fn in _FILENAME_RE.findall(paren):
                if _is_real_filename(fn):
                    dirs.download_only.append(fn)
        # Quoted name without extension
        for q in re.findall(r"['\"]([^'\"]{3,60})['\"]", tail):
            if q and not q.lower().endswith(_IMG_EXTS) and "." not in q:
                dirs.download_only.append(q)

    dirs.download_only = _dedupe(dirs.download_only)
    dirs.download_ignore = _dedupe(dirs.download_ignore)


def _parse_download_variant(text: str, dirs: Directives) -> None:
    """"I recommend the 2x version", "MAKE SURE it is the .tpc file version"."""
    text = re.sub(r"\(\s*not\b[^)]*\)", " ", _FILENAME_RE.sub(" ", text), flags=re.I)
    for clause in _clauses(text):
        if (re.search(r"\b(?:recommend|download|make sure|get|grab|use)\b", clause, re.I)
                and re.search(r"\b(?:version|format|file ?type|option)\b", clause, re.I)
                and not re.search(r"\b(?:against|whether|your choice)\b", clause, re.I)
                and not _NEG_RE.search(clause)):
            dirs.download_variant.extend(recommended_tokens(clause))
    dirs.download_variant = _dedupe(dirs.download_variant)


_NUMBERED_RE = re.compile(r"^(.*?)(\d+)$")


def _listed_files(text: str) -> list[str]:
    """File names in a list, with "N_CommM01 - 06" written out in full."""
    out: list[str] = []
    for m in re.finditer(
            r"\b(\w*_\w*\d)(\.\w{3})?(?:\s*(?:-|\u2013|through|to)\s*(\w*\d)(?:\.\w{3})?\b)?", text):
        first, ext, last = m.group(1), m.group(2) or ".*", m.group(3)
        names = [first]
        if last:
            a, b = _NUMBERED_RE.match(first), _NUMBERED_RE.match(last)
            if a and b and int(a[2]) <= int(b[2]) < int(a[2]) + 100:
                names = [f"{a[1]}{i:0{len(a[2])}d}" for i in range(int(a[2]), int(b[2]) + 1)]
        out += [n + ext for n in names]
    return out


def _parse_companion_files(text: str, dirs: Directives) -> None:
    """An entry made of the compatibility patches on another mod's page."""
    if not (re.search(r"[\"']?optional files[\"']?\s+section", text, re.I)
            and re.search(r"\bcompatch", text, re.I)):
        return
    dirs.companion_files = True
    # Files to delete here come out of the patches. Copies that other mods put
    # in the game are the ones to keep.
    dirs.file_except.extend(dirs.pre_install_delete)
    dirs.pre_install_delete = []

    condition = r"(?:,?\s+if\s+(?:you\s+chose\s+to\s+use|you(?:'re| are)\s+using|using)\s+([^,;.)]+))?"
    subject = r"([A-Z][\w'\u2019 -]*?)"
    for m in re.finditer(
            r"\b(?:[Ss]kip(?:ping)?|against using)\s+(?:the\s+)?(?:(?:compatch|patch)\s+for\s+)?"
            + subject + condition + r"\s*(?=[,;.)])", text):
        dirs.companion_skip.append((m.group(1).strip(), (m.group(2) or "").strip()))

    for m in re.finditer(r"\bdelete\b((?:(?!\bdelete\b|\.\s).){3,200}?),?\s+if\s+using\s+([^,;.)]+)",
                         text, re.I):
        files = _listed_files(m.group(1))
        folder = re.search(r"\bfrom\s+the\s+([\w' -]+?)\s+folder\b", m.group(1), re.I)
        if folder:
            files = [f"{folder.group(1)}/{f}" for f in files]
        if files:
            dirs.file_except_if.append((m.group(2).strip(), files))
    for m in re.finditer(r"\bif\s+(?:using|utilizing)\s+([^,;.]+),\s+(?:also\s+)?delete\s+"
                         r"(.{3,300}?)(?=\.\s|$)", text, re.I):
        files = _listed_files(m.group(2))
        if files:
            dirs.file_except_if.append((m.group(1).strip(), files))
            dirs.file_except = [f for f in dirs.file_except
                                if f.lower() not in {x.lower() for x in files}]

    for m in re.finditer(r"\bexclude\s+the\s+files\s+in\s+the\s+([\w' -]+?)\s+folder\b", text, re.I):
        dirs.file_except.append(m.group(1))
    dirs.file_except = _dedupe(dirs.file_except)


def _parse_file_selection(text: str, dirs: Directives) -> None:
    low = text.lower()

    # ---- EXCLUSIONS ----

    # "except X.tga, Y.tga" or "except for the Effix folder" - capture filenames and
    # folder names after the word "except".
    if "except" in low:
        after = text[low.index("except"):]
        # Filenames (known extensions)
        names = [n for n in _FILENAME_RE.findall(after)
                 if not n.lower().endswith(_IMG_EXTS)]
        dirs.file_except.extend(names)
        # Folder names: "except for the X folder" / "except the X folder"
        for m in re.finditer(r"except\s+(?:for\s+)?(?:the\s+)?([A-Za-z][A-Za-z0-9 _-]{2,40}?)\s+folder", after, re.I):
            dirs.file_except.append(m.group(1).strip())

    # "delete X" instructions split into three cases based on context:
    #   "delete X from Override/Modules/game" -> post-install cleanup (handled below)
    #   "delete X from [mod subfolder]"       -> skip that file from the archive (file_except)
    #   "delete X" with no "from" clause      -> pre-install: remove from game Override first
    _DEL_FROM_GAME_RE = re.compile(
        r"\bdelete\b.{0,80}?\bfrom\s+(?:the\s+)?(?:override|your\s+override|modules|the\s+game)\b",
        re.I,
    )
    _DEL_FROM_ANY_RE = re.compile(r"\bdelete\b.{0,80}?\bfrom\b", re.I)
    for sent in _split_sentences(text):
        sl = sent.lower()
        if "delete" not in sl:
            continue
        if re.search(r"\bdo\s+not\s+delete\b|\bdon't\s+delete\b", sl):
            continue
        if _DEL_FROM_GAME_RE.search(sent):
            continue  # "delete X from Override" - handled by post_install_delete below
        fns = [fn for fn in _FILENAME_RE.findall(sent)
               if not fn.lower().endswith(_IMG_EXTS) and _is_real_filename(fn)]
        if not fns:
            continue
        if _DEL_FROM_ANY_RE.search(sent):
            # "delete X from [mod subfolder]" - exclude these files from the archive copy
            dirs.file_except.extend(fns)
        else:
            # No "from" clause - delete these from the game's Override before installing
            dirs.pre_install_delete.extend(fns)

    # "do not move/install/use X.tga" - explicit single-file negation.
    for m in re.finditer(
        r"do\s+not\s+(?:move|install|include|use|overwrite)\s+"
        r"['\"]?([A-Za-z0-9_.-]+\.(?:tga|tpc|dds|mdl|mdx|2da|wav|mp3|utm))['\"]?",
        text, re.I,
    ):
        fn = m.group(1).strip()
        if _is_real_filename(fn):
            dirs.file_except.append(fn)

    # "ignore the MacOS folder / skip the Optional folder / never apply the X folder"
    # "DO NOT USE the content of the 'Korriban Fix' folder"
    # Scan full sentences that contain ignore/skip/never-apply verbs for ALL folder names.
    _FOLDER_STOPWORDS = {"all", "any", "other", "these", "those", "following", "each"}
    _FOLDER_VERB_RE = re.compile(
        r"\b(?:ignore|skip|do\s+not\s+(?:use|install|include)|never\s+apply)\b", re.I)
    for sent in _split_sentences(text):
        if not _FOLDER_VERB_RE.search(sent):
            continue
        for m in re.finditer(
            r"(?:ignore|skip|do\s+not\s+(?:use|install|include)|never\s+apply|and)\s+"
            r"(?:the\s+)?(?:content\s+of\s+(?:the\s+)?)?"
            r"['\"]?([A-Za-z][A-Za-z0-9 _-]{2,40}?)['\"]?\s+(?:sub)?folder",
            sent, re.I,
        ):
            name = m.group(1).strip()
            if name.lower() not in _FOLDER_STOPWORDS:
                dirs.file_except.append(name)

    # "but NOT the 'X' folder" - parenthetical exclusion inside a sentence that
    # describes what TO apply (so the main verb isn't ignore/skip).
    for m in re.finditer(
        r"\bnot\s+(?:the\s+)?['\"]?([A-Za-z][A-Za-z0-9 _-]{2,50}?)['\"]?\s+(?:sub)?folder",
        text, re.I,
    ):
        name = m.group(1).strip()
        if name.lower() not in _FOLDER_STOPWORDS:
            dirs.file_except.append(name)

    # "delete X.tpc, Y.tpc from Override" - post-install cleanup.
    # These files must be removed AFTER install so a newer .dds or replacement wins.
    for m in re.finditer(
        r"\bdelete\b(.{5,300}?)\bfrom\s+(?:the\s+)?(?:override|your\s+override"
        r"|the\s+override)\b",
        text, re.I,
    ):
        for fn in _FILENAME_RE.findall(m.group(1)):
            if not fn.lower().endswith(_IMG_EXTS) and _is_real_filename(fn):
                dirs.post_install_delete.append(fn)
    dirs.post_install_delete = _dedupe(dirs.post_install_delete)

    # ---- INCLUSIONS ----

    # "only move/copy the .dds files" - extension-based whitelist.
    for m in re.finditer(
        r"only\s+(?:move|copy|install|use)[^.]*?(\.(?:dds|tga|tpc|mdl|mdx|2da))\b",
        text, re.I,
    ):
        dirs.file_only.append(m.group(1).lower())

    # "only move/use the files from/in 'QuotedFolder'" - quoted subfolder name.
    if re.search(r"only\s+(?:move|copy|install|use)\s+the\s+files?\s+(?:from|in)\b", low):
        for q in _QUOTED_RE.findall(text):
            if not q.lower().endswith(_IMG_EXTS):
                dirs.file_only.append(q)

    # "only use the files in/from the X subfolder" (unquoted folder name).
    for m in re.finditer(
        r"only\s+(?:use|move|install|copy)\s+(?:the\s+)?(?:files?\s+)?(?:in|from)\s+"
        r"(?:the\s+)?['\"]?([A-Za-z][A-Za-z0-9 _-]{2,40}?)['\"]?\s+(?:sub)?folder",
        text, re.I,
    ):
        name = m.group(1).strip()
        if name.lower() not in {"base", "the", "a", "this", "that", "same"}:
            dirs.file_only.append(name)

    # "navigate to the X folder and move" - explicit subfolder navigation instruction.
    for m in re.finditer(
        r"(?:navigate|go)\s+(?:in)?to\s+(?:the\s+)?['\"]?([A-Za-z][A-Za-z0-9 _-]{2,40}?)['\"]?"
        r"\s+(?:sub)?folder\s+(?:and|inside|within)\s+(?:move|copy|install)",
        text, re.I,
    ):
        name = m.group(1).strip()
        if name.lower() not in {"base", "the", "a", "this", "that"}:
            dirs.file_only.append(name)

    dirs.file_only = _dedupe(dirs.file_only)
    dirs.file_except = _dedupe(dirs.file_except)


def _parse_order_and_deps(text: str, dirs: Directives) -> None:
    low = text.lower()
    if re.search(r"patch is (actually )?run first|run the patch first|"
                 r"for this specific mod[^.]*patch[^.]*first", low):
        dirs.patch_first = True
    if re.search(r"make sure to install (it|the patch|this patch)|"
                 r"make sure to (also )?(install|add) the (compatibility )?patch|"
                 r"you (must|need to) install the patch|"
                 r"install the patch after", low):
        dirs.requires_patch = True
    if re.search(r"re-?run the (patcher|installer|executable)|run (it )?(again|twice)|"
                 r"run the patcher \w+ times|multi-?run|run \d+ times|"
                 r"need to be run \d+ times", low):
        dirs.multi_run = True

    # Try to extract the exact ordered option names for a multi-run install
    # so the installer can run the patcher once per option automatically.
    # e.g. "run once selecting Kaevee Removal Part 1, once selecting Saedhe's Head"
    _OPTION_RUN_RE = re.compile(
        r"(?:once|each\s+time)\s+(?:selecting|choosing|for|with)\s+"
        r"['\"]?([A-Za-z][A-Za-z0-9 _',&-]{2,80}?)['\"]?"
        r"(?=\s*[,;.]|\s+and\b|\s+once\b|$)",
        re.I,
    )
    opts = [m.group(1).strip(" '\".,;") for m in _OPTION_RUN_RE.finditer(text)]
    if opts and len(opts) >= 2:
        dirs.multi_run_options = _dedupe(opts)
        dirs.multi_run = True

    # "Install the main mod, then re-run the patcher and select the X option"
    # The empty string marks the first (default/main) run; X is the compat run.
    if not dirs.multi_run_options:
        _MAIN_COMPAT_RE = re.compile(
            r"install\s+(?:the\s+)?main\s+mod[^,;.]*"
            r"[,;.]\s*then\s+re-?run[^,;.]*?"
            r"\bselect\s+(?:the\s+)?"
            r"([A-Za-z][A-Za-z0-9 _'\"&,-]{2,60}?)"
            r"\s+(?:install(?:ation)?\s+)?option",
            re.I,
        )
        mc = _MAIN_COMPAT_RE.search(text)
        if mc:
            compat_opt = mc.group(1).strip(" '\".,;")
            if compat_opt:
                dirs.multi_run_options = ["", compat_opt]
                dirs.multi_run = True


def _parse_rename_copies(text: str, dirs: Directives) -> None:
    """Parse copy-and-rename directives from build guide instructions."""
    pairs: list[tuple[str, str]] = []

    for src, dst in _RENAME_COPY_RE.findall(text):
        src, dst = src.strip(" '\""), dst.strip(" '\"")
        if src and dst and src.lower() != dst.lower():
            pairs.append((src, dst))

    # "repeat with SRC creating DST" - additional pair using a different source.
    for src, dst in _RENAME_REPEAT_RE.findall(text):
        src, dst = src.strip(" '\""), dst.strip(" '\"")
        if src and dst and src.lower() != dst.lower():
            pairs.append((src, dst))

    # "creating X and Y" - two destinations from a single preceding source.
    for m in _RENAME_AND_RE.finditer(text):
        name1, name2 = m.group(1).strip(), m.group(2).strip()
        src_for = next((s for s, d in pairs if d.lower() == name1.lower()), None)
        if src_for and not any(d.lower() == name2.lower() for _, d in pairs):
            pairs.append((src_for, name2))

    seen: set[str] = set()
    for src, dst in pairs:
        key = f"{src.lower()}\x00{dst.lower()}"
        if key not in seen:
            seen.add(key)
            dirs.rename_copies.append((src, dst))

    # Base-name rename: "rename copies to STEM retaining file extensions"
    m = _RENAME_BASE_RE.search(text)
    if m:
        dirs.rename_base_copies = m.group(1).strip()
    elif not dirs.rename_copies:
        # "rename it/this/the file FILENAME" - vague source means copy all files.
        m = _RENAME_IT_RE.search(text)
        if m:
            dirs.rename_base_copies = m.group(1).strip()


def _parse_manual_notes(text: str, dirs: Directives) -> None:
    for sent in _split_sentences(text):
        sl = sent.lower()
        if any(k in sl for k in ("do not overwrite", "do not move", "do not use",
                                 "do not apply", "brick", "hex edit", "manually",
                                 "do not download")):
            dirs.manual_notes.append(sent[:200])
    dirs.manual_notes = _dedupe(dirs.manual_notes)


def match_option_index(option_names: list[str], dirs: "Directives",
                       legacy_hint: str = "") -> "int | None":
    """
    Pick the best install option (TSLPatcher namespace or TLK variant) for these
    directives. Returns an index into option_names, or None for "no opinion"
    (the caller then keeps its default, usually index 0).

    Order of preference:
      1. The community-patch-compatible option, when the mod offers one (the
         builds always install K1CP / TSLRCM, so this is the right pick).
      2. The page's recommended option(s), in order.
      3. A legacy single-string hint (back-compat).
    """
    if not option_names:
        return None

    def plain(s: str) -> str:   # The guide's "Option 3" is "Option-3" in the mod.
        return re.sub(r"[\s_-]+", " ", s.lower()).strip()
    low = [n.lower() for n in option_names]
    spaced = [plain(n) for n in option_names]

    if dirs.prefer_compatible:
        for i, n in enumerate(low):
            if any(tok in n for tok in _COMPAT_TOKENS):
                return i

    for pref in dirs.namespace_preferences:
        p = pref.lower().strip()
        # Ignore short or generic captures so a stray "the"/"file"/"only" can't
        # mis-select a namespace; only act on a specific option token.
        if len(p) < 4 or p in _PREF_STOPWORDS:
            continue
        numbered = re.fullmatch(r"option (\d{1,2}|[a-h])", plain(p))
        for i, n in enumerate(low):
            if p in n and not numbered:     # "option 2" is not "option 20"
                return i
        for i, n in enumerate(spaced):
            if re.search(rf"(?<!\w){re.escape(plain(p))}(?!\w)", n):
                return i
        # The guide counts, but the mod does not number its options itself.
        if (numbered and numbered[1].isdigit() and 1 <= int(numbered[1]) <= len(spaced)
                and not any(re.search(r"\boption \w{1,2}\b", n) for n in spaced)):
            return int(numbered[1]) - 1

    if legacy_hint:
        h = legacy_hint.replace("_", " ").lower().strip()
        for i, n in enumerate(low):
            if h and (h in n):
                return i
    return None


def _path_matches(rel_path: str, entry: str) -> bool:
    """Does a relative file path match a selection entry?

    Entries are either an extension ('.dds'), a folder name ('MacOS', 'Patch'),
    or a filename ('N_SithComM.mdl', 'N_CommM01.*' for any type, or 'PFBBL*' for
    every name that starts that way). 'Folder/file'
    limits a filename to one folder. Matching is case-insensitive and uses
    whole path components (not loose substrings) so 'Patch' can't match
    'patcher.exe'.
    """
    rp = rel_path.lower().replace("\\", "/")
    parts = rp.split("/")
    fname = parts[-1]
    e = entry.lower().strip()
    if not e:
        return False
    if e.startswith("."):
        return fname.endswith(e)
    if "/" in e:
        folder, e = e.rsplit("/", 1)

        def plain(s: str) -> str:   # "Aesthetics Improvements" = "Aesthetic Improvement"
            return re.sub(r"s\b|[^a-z0-9]", "", s)
        if plain(folder) not in [plain(p) for p in parts[:-1]]:
            return False
    if e.endswith(".*"):
        return fname.rsplit(".", 1)[0] == e[:-2]
    if e.endswith("*"):
        return fname.startswith(e[:-1])
    return e == fname or (e in parts[:-1] and not _FILENAME_RE.fullmatch(e))


def select_paths(rel_paths: list[str], dirs: "Directives") -> tuple[list[str], list[str]]:
    """
    Apply the build guide's file-selection directives to a list of relative
    paths. Returns (kept, dropped).

    A folder can disappear when an archive is unpacked. Keep the fallback for
    those selections. Exact filenames still apply to every component, even
    when one contains only unwanted clothes or portraits.
    """
    if not dirs.file_only and not dirs.file_except:
        return list(rel_paths), []
    kept, dropped = [], []
    for rp in rel_paths:
        if any(_path_matches(rp, e) for e in dirs.file_except):
            dropped.append(rp)
            continue
        if dirs.file_only and not any(_path_matches(rp, e) for e in dirs.file_only):
            dropped.append(rp)
            continue
        kept.append(rp)
    if dirs.file_only and not kept and not dirs.only_named_files:
        return list(rel_paths), []
    return kept, dropped


def _parse_skip_if(text: str, dirs: Directives) -> None:
    """Parse 'skip if using X' / 'not needed if X installed' mutual exclusion hints."""
    _SKIP_IF_RE = re.compile(
        r"\b(?:skip|not\s+needed|omit|unnecessary|already\s+applied|already\s+included)"
        r".{0,80}?\b(?:if|when)\b.{0,80}?"
        r"\b(?:using|installed?|have|applied|chose(?:n)?)\b\s+"
        r"(?:the\s+)?([A-Za-z0-9][A-Za-z0-9 _-]{2,50})(?=[,;.()\s]|$)",
        re.I,
    )
    _STOPWORDS = {
        "main", "mod", "this", "it", "default", "above", "below",
        "recommended", "option", "patcher", "installer", "following",
    }
    _TRAIL_RE = re.compile(
        r"\s+(?:installed?|applied|used?|enabled?|selected?|chosen?|present|active)\s*$",
        re.I,
    )
    for m in _SKIP_IF_RE.finditer(text):
        name = _TRAIL_RE.sub("", m.group(1)).strip(" .,'\"")
        if len(name) >= 3 and name.lower() not in _STOPWORDS:
            dirs.skip_if.append(name)
    dirs.skip_if = _dedupe(dirs.skip_if)


def parse_directives(instructions: str, warnings: str = "",
                     install_method: str = "") -> Directives:
    """Parse the build page's per-mod text into actionable install directives."""
    text = " ".join(t for t in (instructions, warnings) if t).strip()
    dirs = Directives(raw=text)
    if not text:
        return dirs
    # Strip the inline section headings ("Download Instructions", "Usage
    # Warning", etc.) so they don't glue onto the first sentence and confuse
    # clause-level negation checks.
    text = re.sub(
        r"\b(Download|Installation|Usage|Compatibility|Known)\s+"
        r"(Instructions|Warning|Bugs|Method)\b",
        ". ", text, flags=re.I,
    )
    _parse_namespace(text, dirs)
    _parse_option_choice(text, dirs)
    _parse_download_choice(text, dirs)
    _parse_download_variant(text, dirs)
    _parse_file_selection(text, dirs)
    _parse_order_and_deps(text, dirs)
    _parse_rename_copies(text, dirs)
    _parse_manual_notes(text, dirs)
    _parse_skip_if(text, dirs)
    _parse_companion_files(text, dirs)
    m = re.search(r"\bcleanlist[\w-]*\.txt\b", text, re.I)
    if m:
        dirs.cleanlist = m.group(0)
    return dirs
