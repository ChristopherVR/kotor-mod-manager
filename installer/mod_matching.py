"""
Work out whether the player has a mod that a guide mentions in passing.

Guides, patch archives and cleanup lists all refer to mods loosely: "HD Male
Clothing by Dark Hope" is listed as "NPC Clothing M", "K1CP" as "KOTOR Community
Patch". This compares the meaningful words of both, using the author as well.
"""
import re
from dataclasses import dataclass

from scraper.variants import plain_name


@dataclass(frozen=True)
class KnownMod:
    name: str
    author: str = ""
    slug: str = ""


# Words that say nothing about which mod is meant.
_NOISE = {
    "the", "a", "an", "and", "or", "for", "of", "by", "with", "to", "hd", "mod", "mods",
    "kotor", "tsl", "k1", "k2", "patch", "compatch", "compat", "compatibility",
    "compatible", "version", "upscale", "upscaled", "tga", "tpc", "pack", "s",
    "option", "optional", "download", "file", "variou", "multiple", "author",
}
# Nicknames and spellings the guides use for the same thing.
_REWRITES = (
    (re.compile(r"\bhigh quality\b"), "hq"),
    (re.compile(r"\b(?:k1cp|k2cp)\b|\bkotor (?:1 |2 )?community patch\b"
                r"|\bk[12] community patch\b|\btsl community patch\b"), "communitypatch"),
    (re.compile(r"\bthe sith lords restored content(?: mod)?\b"), "tslrcm"),
    (re.compile(r"\bjcarter426\b"), "jcarter426 jc"),
    (re.compile(r"\bhk ?47\b"), "hk"),
    # Listed under names that share no word with what others call them.
    (re.compile(r"\bastromechhd\b"), "cleaning droid"),
    (re.compile(r"\bvlc\b"), "visa reduced clipping"),
)
_MALE, _FEMALE = {"male", "m"}, {"female", "f"}


def words(text: str) -> set[str]:
    low = re.sub(r"['\u2019\u2018`]", "", text.lower())
    low = re.sub(r"(?<=[a-z])s\b(?<!ss)", "", re.sub(r"[^a-z0-9]+", " ", low))
    for pattern, replacement in _REWRITES:
        low = pattern.sub(replacement, low)
    out = {"male" if w in _MALE else "female" if w in _FEMALE else w
           for w in low.split()}
    return {w for w in out if w not in _NOISE and not w.isdigit()}


def _same_mod(wanted: set[str], authors: set[str], mod: KnownMod) -> bool:
    if not wanted:
        return False
    have, by = words(mod.name), words(mod.author)
    if {"male", "female"} <= (wanted | have) and not {"male", "female"} <= (wanted & have):
        return False
    if authors and by and not _overlap(authors, by):
        return False
    # At least one word must come from the mod's name: an author's other mods
    # are not the mod in question.
    if not wanted & have:
        return False
    hits = len(wanted & (have | by))
    return hits / len(wanted) >= 0.66 or (bool(authors and by) and have - by <= wanted)


def _overlap(a: set[str], b: set[str]) -> bool:
    return any(x == y or (min(len(x), len(y)) > 5 and (x.startswith(y) or y.startswith(x)))
               for x in a for y in b)


def find(reference: str, mods: "list[KnownMod]") -> "KnownMod | None":
    """The mod a loose reference points at, or None when the player lacks it.

    Understands "X by Author" and alternatives ("X and/or Y by A/B", "X OR Y").
    """
    reference = re.sub(r"^.*\bmodule of the\b", "", reference, flags=re.I)
    parts = re.split(r"\s+(?:and/or|or)\s+", reference, flags=re.I)
    last_author = re.split(r"\s+by\s+", parts[-1])[1:]
    for part in parts:
        name, *author = re.split(r"\s+by\s+", part)
        author = author or last_author
        for mod in mods:
            if _same_mod(words(name), words(" ".join(author)), mod):
                return mod
    return None


# ---------------------------------------------------------------------------
# Add-on files on a mod's own page ("optional files")
# ---------------------------------------------------------------------------

_PATCH_RE = re.compile(r"(?<![a-z])(?:patch(?:es)?|compatch(?:es)?|compatib\w*|compat)(?![a-z])")


def patch_subject(name: str) -> str:
    """The mod a compatibility patch is for, or '' for a mixed bag of patches."""
    low = _PATCH_RE.sub(" ", plain_name(name).replace("_", " "))
    low = re.sub(r"\b(?:misc|miscellaneous|various|other|all)\b", " ", low)
    # Keep "Community Patch" recognisable after taking "patch" out.
    low = re.sub(r"\bcommunity\b", "community patch", low)
    return low if words(low) else ""


def is_patch(name: str) -> bool:
    return bool(_PATCH_RE.search(plain_name(name).replace("_", " ")))


def _excluded(subject: str, skips: list, mods: "list[KnownMod]") -> bool:
    for target, condition in skips:
        if find(target, [KnownMod(subject)]) and (not condition or find(condition, mods)):
            return True
    return False


def wanted_patches(names: list[str], skips: list, mods: "list[KnownMod]",
                   guide_text: str = "") -> list[str]:
    """
    The patches to install out of a page's optional files: those for a mod the
    player has, minus the ones the guide says to skip, in the guide's order.
    A mixed archive is kept; its folders are checked when it is installed.
    """
    out = []
    for n in names:
        subject = patch_subject(n)
        if not is_patch(n) or (subject and (_excluded(subject, skips, mods)
                                            or not find(subject, mods))):
            continue
        out.append(n)

    # The order is given after the guide points at the "optional files" section.
    steps = re.split(r"optional files", guide_text, maxsplit=1, flags=re.I)[-1]
    guide = re.split(r"(?<=\w)[,;.(]|\band then\b", steps)

    def position(n: str) -> int:
        subject = patch_subject(n)
        if not subject:
            return len(guide) + 1
        return next((i for i, part in enumerate(guide)
                     if words(subject) <= words(part)), len(guide))
    return sorted(out, key=position)


_PLAIN_FOLDERS = {"override", "main", "data", "texture", "install", "misc",
                  "miscellaneous", "various", "npc", "replacement"}


def unwanted_folder(rel_path: str, skips: list, mods: "list[KnownMod]") -> bool:
    """Whether a file in a mixed patch archive is for a mod the player lacks."""
    named = [patch_subject(p) for p in rel_path.split("/")[:-1]]
    named = [s for s in named if words(s) - _PLAIN_FOLDERS]
    if any(_excluded(s, skips, mods) for s in named):
        return True
    return bool(named) and not any(find(s, mods) for s in named)
