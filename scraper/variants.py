"""
Handle mods that offer the same content in several versions.

Texture mods often come as "4x tga", "4x tpc" and "2x tpc" downloads, or as
S, M and L. They are alternatives: installing more than one leaves clashing
copies of every texture in the game, and the .tga copy of a bump map stops the
game with an "Invalid Bumpmap" message. So only one member of such a family is
ever used. The player picks which; the one the build guide recommends is the
default.
"""
import re
from typing import Callable, Optional

_FORMAT_RE = re.compile(r"(?<![a-z0-9])(tga|tpc)(?![a-z0-9])")
_SCALE_RE = re.compile(r"(?<![a-z0-9])(\d{1,2}x|[1248]k)(?![a-z0-9])")
_RELEASE_RE = re.compile(r"(?<![a-z0-9])(v\d+(?:\.\d+)*)(?![a-z0-9])")
_EDITION_RE = re.compile(r"(?<![a-z0-9])(full|lite)(?![a-z0-9])")
# A lone letter only means a size at the very end: "Cockpit Skyboxes XL".
_SIZE_RE = re.compile(r"(?<![a-z0-9])(small|medium|large|s|m|l|xl)$")
_SIZES = {"small": "s", "medium": "m", "large": "l"}
_MARKERS = (_SCALE_RE, _FORMAT_RE, _RELEASE_RE, _EDITION_RE, _SIZE_RE)
_ARCHIVE_RE = re.compile(r"\.(?:zip|7z|rar|exe)$")
# Nexus adds "-<mod id>-<version>-<upload time>" to every file name.
_NEXUS_TAIL_RE = re.compile(r"-\d+(?:-[a-z0-9]+)*-\d{9,}$")
_ADD_ON_RE = re.compile(r"patch|fix|add-?on|optional|compat")

# (the versions of one thing, the recommended one) -> the one to use, or None
# when the install was stopped before anyone could choose.
Choose = Callable[[list[str], str], Optional[str]]


def plain_name(filename: str) -> str:
    """A download's lower-cased name without its archive suffix or Nexus ids."""
    return _NEXUS_TAIL_RE.sub("", _ARCHIVE_RE.sub("", filename.lower().strip()))


def variant_tokens(text: str) -> list[str]:
    """The version markers in a text, e.g. ['2x', 'tpc']."""
    low = text.lower().strip()
    found = [t for pattern in _MARKERS for t in pattern.findall(low)]
    return list(dict.fromkeys(_SIZES.get(t, t) for t in found))


def recommended_tokens(clause: str) -> list[str]:
    """The markers in a guide's advice, e.g. "the Medium texture option"."""
    low = clause.lower()
    found = _SCALE_RE.findall(low) + _FORMAT_RE.findall(low)
    found += re.findall(r"\b(small|medium|large|full|lite)\s+(?:texture\s+)?"
                        r"(?:version|option|variant|size|file)\b", low)
    found += re.findall(r"\b(v\d+(?:\.\d+)*)\s+(?:version|option|file)\b", low)
    return list(dict.fromkeys(_SIZES.get(t, t) for t in found))


def _family(filename: str) -> str:
    """What is left of a name once its version markers are taken out."""
    name = plain_name(filename)
    for pattern in reversed(_MARKERS):
        name = pattern.sub(" ", name)
    name = re.sub(r"\b(?:version|format|file ?type)\b", " ", name)
    return re.sub(r"[^a-z0-9]", "", name)


def _words(filename: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _FORMAT_RE.sub(" ", plain_name(filename)))) - {"version"}


def families(names: list[str]) -> list[list[str]]:
    """Groups of names that are versions of the same content."""
    names = list(dict.fromkeys(names))
    # "Darth sapiens Nihilus.rar" next to "Sapiens Nihilus TPC.7z": with only two
    # files on the page, a format marker on one is enough to tell.
    if len(names) == 2:
        a, b = names
        marked = [bool(_FORMAT_RE.search(plain_name(n))) for n in names]
        wa, wb = _words(a), _words(b)
        if (marked[0] != marked[1] and wa and wb and (wa <= wb or wb <= wa)
                and not any(_ADD_ON_RE.search(plain_name(n)) for n in names)):
            return [names]
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(_family(n), []).append(n)
    # "X.7z" next to "X_1k.7z" is a version too, but plain names alone are not.
    return [g for g in groups.values()
            if len(g) > 1 and len({tuple(variant_tokens(plain_name(n))) for n in g}) > 1]


def with_versions(kept: list[str], names: list[str]) -> list[str]:
    """`kept` plus the other versions of those same files."""
    more = {n for g in families(names) if set(g) & set(kept) for n in g}
    return [n for n in names if n in more or n in kept]


def narrow(names: list[str], wanted: list[str]) -> list[str]:
    """Keep the names carrying each wanted marker, ignoring markers none have."""
    for token in wanted:
        def matches(n: str) -> bool:
            have = variant_tokens(plain_name(n))
            # "V2" also means "v2.0"; .tga is what an unmarked texture file holds.
            return (token in have or any(h.startswith(token + ".") for h in have)
                    or (token == "tga" and "tpc" not in have))
        names = [n for n in names if matches(n)] or names
    return names


def recommended(members: list[str], wanted: "list[str] | None" = None,
                prefer: "list[str] | None" = None) -> str:
    """The version to use when the player has no opinion: what the guide advises,
    then a .tpc one, the latest release, a medium size and the smaller scale."""
    best = narrow(members, wanted or [])
    best = [n for n in best if n in (prefer or [])] or best
    if "tga" not in (wanted or []):
        best = narrow(best, ["tpc"])

    def rank(n: str):
        low = plain_name(n)
        release = _RELEASE_RE.findall(low)
        size = [_SIZES.get(s, s) for s in _SIZE_RE.findall(low)]
        scale = _SCALE_RE.findall(low)
        return ([-int(p) for p in release[0][1:].split(".")] if release else [],
                ["m", "s", "l", "xl"].index(size[0]) if size else 0,
                int(scale[0][:-1]) if scale else 0)
    return min(best, key=rank)


def one_per_family(names: list[str], wanted: "list[str] | None" = None,
                   prefer: "list[str] | None" = None,
                   choose: Optional[Choose] = None) -> list[str]:
    """
    Drop all but one version of the same content. Other names are untouched.
    Without `choose` the recommended version is kept. Returns [] when `choose`
    gave no answer.
    """
    dropped: set[str] = set()
    for members in families(names):
        best = recommended(members, wanted, prefer)
        if choose is not None:
            answer = choose(members, best)
            if answer is None:
                return []
            best = answer
        dropped |= set(members) - {best}
    return [n for n in names if n not in dropped]
