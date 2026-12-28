"""
Work out what the names of a patcher's options mean.

A TSLPatcher or HoloPatcher mod can offer several options. Some are alternatives
(robe colours: pick one), others are add-ons to be run after the main option (a
compatibility patch for another mod). Guides mention both loosely, so this
compares names rather than relying on rules written for one mod.

Deciding which options to run is done in one place, Pipeline._patch_runs.
"""
import re

from installer.build_directives import _COMPAT_TOKENS

_ADDON_RE = re.compile(r"\b(?:compat|compatibility|compatch(?:es)?)\b", re.I)
_ADDON_WORDS = re.compile(r"\b(?:compat|compatibility|compatch(?:es)?|patch(?:es)?|for|the|option|"
                          r"install(?:ation)?|version)\b")


def plain(text: str) -> str:
    """Lower case words only: "JC's Robes (No Gloves)" -> "jc robe no glove"."""
    low = re.sub(r"['\u2018\u2019]s\b", "", text.lower().replace("100%", "all"))
    low = re.sub(r"[^a-z0-9]+", " ", low).strip()
    return re.sub(r"(?<=[a-z]{3})(?<!s)s\b", "", low)


def _has(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def is_addon(name: str) -> bool:
    """An option that goes on top of the main one, like "100% Brown Compatibility
    Patch". "K1CP Compatible" is a full version of the mod, so it is not one."""
    low = name.lower()
    return bool(_ADDON_RE.search(low)) and not any(t in low for t in _COMPAT_TOKENS)


def addon_subject(name: str) -> str:
    """What an add-on is for: "100% Brown Compatibility Patch" -> "all brown"."""
    return " ".join(_ADDON_WORDS.sub(" ", plain(name)).split())


def mentions(text: str, mod_name: str) -> bool:
    """Whether a text names this mod. One word is too little to go by."""
    name = plain(mod_name)
    return len(name.split()) > 1 and _has(plain(text), name)


def same_choice(names: "list[str]", chosen: "list[str]") -> "int | None":
    """
    Which of `names` stands for an option chosen in another mod, or None.

    Folders and patches repeat an option's name with small differences: "All
    Brown" for "100% Brown (No Gloves)". Every word has to agree otherwise, as
    "Brown-Red-Blue" and "Brown-Red-Blue Alternative" are different robes.
    """
    wanted = {frozenset(plain(re.sub(r"\([^)]*\)", " ", c)).split()) for c in chosen}
    wanted |= {frozenset(plain(c).split()) for c in chosen}
    found = [i for i, n in enumerate(names) if frozenset(plain(n).split()) in wanted - {frozenset()}]
    return found[0] if len(found) == 1 else None


_ADVICE_RE = re.compile(r"\b(?:recommend(?:ed|ation)?|select|choose|pick|use|install)\b", re.I)
_NOT_ADVICE_RE = re.compile(
    r"\b(?:if|unless|otherwise|instead|not|don't|never|avoid|ignore|except|either|whether|untested)\b", re.I)
_GENERIC = {"install", "installation", "option", "main", "version", "mod", "patch", "basic",
            "full", "default", "standard", "normal", "regular"}


def recommended(names: "list[str]", guide: str) -> "int | None":
    """
    The option a guide recommends by its own name ("I strongly recommend the
    Brown-Red-Blue Alternative"). None when it names none, or more than one, or
    only under a condition: then it is not for the app to say.
    """
    plains = [plain(n) for n in names]
    hits: set[int] = set()
    text = re.sub(r"\([^)]*\)", " ", guide.replace("\u2019", "'"))
    for part in re.split(r"(?<=[.!?])\s+|;", text):
        if not _ADVICE_RE.search(part) or _NOT_ADVICE_RE.search(part):
            continue
        said = plain(part)
        here = [i for i, n in enumerate(plains) if len(n) > 3 and (
            _has(said, n) if set(n.split()) - _GENERIC
            else any(_has(said, f"{n} {w}") for w in ("install", "option", "version", "installation")))]
        # The longest name wins: "... Alternative" contains the plain one.
        hits |= {i for i in here
                 if not any(i != j and _has(plains[j], plains[i]) for j in here)}
    return hits.pop() if len(hits) == 1 else None
