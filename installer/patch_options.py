"""
Work out what the names of a patcher's options mean.

A TSLPatcher or HoloPatcher mod can offer several options. Some are alternatives
(robe colours: pick one), others are add-ons to be run after the main option (a
compatibility patch for another mod). Guides mention both loosely, so this
compares names rather than relying on rules written for one mod.

Deciding which options to run is done in one place, Pipeline._patch_runs.
"""
import re

from installer.build_directives import _COMPAT_TOKENS, TASTE_RE

_ADDON_RE = re.compile(r"\b(?:compat|compatibility|compatch(?:es)?)\b", re.I)
_ADDON_WORDS = re.compile(r"\b(?:compat|compatibility|compatch(?:es)?|patch(?:es)?|for|the|option|optional|"
                          r"extras?|add on|adds?|install(?:ation)?|version)\b")
# "[Optional] Upscaled Textures", "OPTION: Add Visible Forcefield", "Extra: ..."
_EXTRA_NAME_RE = re.compile(r"^\W*(?:optional|extras?|add-?on)\b|^\W*option\s*:|[\[(]\s*optional\s*[\])]", re.I)
_MAIN_PART = r"(?:rest|main|base|basic|standard)\b"
_EXTRA_ABOUT_RE = re.compile(
    rf"\bafter (?:you have )?install(?:ing|ed)? the {_MAIN_PART}"
    rf"|\brequires? the (?:installation\b|{_MAIN_PART}).{{0,60}}?\bfirst\b"
    rf"|\b(?:must|need to|have to) (?:first )?install the {_MAIN_PART}", re.I)
_OPTION_LABEL_RE = re.compile(r"^\s*option\s+\w{1,2}\s*[-:.]\s*", re.I)


def plain(text: str) -> str:
    """Lower case words only: "JC's Robes (No Gloves)" -> "jc robe no glove"."""
    low = re.sub(r"['\u2018\u2019]s\b", "", text.lower().replace("100%", "all"))
    low = re.sub(r"[^a-z0-9]+", " ", low).strip()
    return re.sub(r"(?<=[a-z]{3})(?<!s)s\b", "", low)


def _has(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def is_patch(name: str, about: str = "") -> bool:
    """A patch for another mod, or for an option of one, to put on top of the main
    option. "K1CP Compatible" is a full version of the mod, so it is not one."""
    low = name.lower()
    if not _ADDON_RE.search(low) or re.search(r"\bcompat\w*\s+(?:install|version)", low):
        return False
    return (not any(t in low for t in _COMPAT_TOKENS) or bool(_EXTRA_ABOUT_RE.search(about))
            or ("compatible" not in low and bool(re.search(r"\bcompat\w*\s+patch|\bcompatch", low))))


def is_addon(name: str, about: str = "") -> bool:
    """An option that goes on top of the main one: a patch, or an optional extra."""
    return (is_patch(name, about) or bool(_EXTRA_NAME_RE.search(name))
            or bool(_EXTRA_ABOUT_RE.search(about)))


def is_uninstall(name: str) -> bool:
    return bool(re.search(r"\buninstall\b", name, re.I))


def addon_subjects(name: str) -> "list[str]":
    """What an add-on is for: "100% Brown Compatibility Patch" -> ["all brown"].
    One patch can serve several: "Some Mod/Other Mod Compatibility"."""
    found = (" ".join(_ADDON_WORDS.sub(" ", plain(part)).split()) for part in name.split("/"))
    return [f for f in found if f]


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
    chosen = [*chosen, *(_OPTION_LABEL_RE.sub("", c) for c in chosen)]
    wanted = {frozenset(plain(re.sub(r"\([^)]*\)", " ", c)).split()) for c in chosen}
    wanted |= {frozenset(plain(c).split()) for c in chosen}
    found = [i for i, n in enumerate(names) if frozenset(plain(n).split()) in wanted - {frozenset()}]
    return found[0] if len(found) == 1 else None


_ADVICE_RE = re.compile(r"\b(?:recommend(?:ed|ation)?|select|choose|pick|use|install)\b", re.I)
_REJECT_RE = re.compile(r"\b(?:not|don't|never|avoid|ignore|except|against|untested)\b", re.I)
_CONDITION_RE = re.compile(r"\b(?:if|unless|when using|instead|either|whether)\b", re.I)
_GENERIC = {"install", "installation", "option", "main", "version", "mod", "patch", "basic",
            "base", "full", "default", "standard", "normal", "regular"}


def _clauses(guide: str) -> "list[str]":
    text = re.sub(r"\([^)]*\)", " ", guide.replace("\u2019", "'"))
    return [c for c in re.split(r"(?<=[.!?])[\"\u201d]?\s+|;|,?\s+but\s+", text) if c.strip()]


def _named(names: "list[str]", text: str) -> "set[int]":
    """The options a piece of the guide mentions by name."""
    plains = []
    for n in names:
        w = plain(_OPTION_LABEL_RE.sub("", n)).split()
        while len(w) > 1 and w[-1] in _GENERIC and set(w[:-1]) - _GENERIC:
            w.pop()                 # the guide says "X", the mod "X version"
        plains.append(" ".join(w))
    said = plain(text)
    # A word such as "standard" is only a name when it is used as one.
    marked = {plain(q) for q in re.findall(r"[\"\u201c]([^\"\u201d]+)", text)}

    def is_named(n: str) -> bool:
        if set(n.split()) - _GENERIC:
            return len(n) > 3 and _has(said, n)
        return n in marked or _has(said, f"either {n} or") or any(
            _has(said, f"{n} {w}") for w in ("install", "option", "version", "installation"))
    here = {i for i, n in enumerate(plains) if n and is_named(n)}
    # The longest name wins: "... Alternative" contains the plain one.
    return {i for i in here if not any(
        i != j and plains[i] != plains[j] and _has(plains[j], plains[i])
        and said.count(plains[i]) <= said.count(plains[j]) for j in here)}


def recommended(names: "list[str]", guide: str) -> "int | None":
    """
    The option a guide recommends by its own name ("I strongly recommend the
    Brown-Red-Blue Alternative"). None when it names none, or more than one, or
    only under a condition: then it is not for the app to say.
    """
    hits: set[int] = set()
    for part in _clauses(guide):
        if _ADVICE_RE.search(part) and not _REJECT_RE.search(part) and not _CONDITION_RE.search(part):
            hits |= _named(names, part)
    return hits.pop() if len(hits) == 1 else None


def offered(names: "list[str]", guide: str) -> "tuple[bool, int | None]":
    """
    Whether the guide offers the player more than one of these options, and which
    one it means for a player with no wishes.

    "I recommend A, but if you'd like it plain, choose B instead" offers both.
    "If you use the community patch, install A; otherwise B" does not: that is
    settled by the mods the player has, not by taste.
    """
    usual: set[int] = set()
    by_taste: set[int] = set()
    either = False
    for part in _clauses(guide):
        here = _named(names, part)
        if TASTE_RE.search(part):
            by_taste |= here
        elif not _REJECT_RE.search(part) and not re.search(r"\b(?:if|unless|when using)\b", part, re.I):
            usual |= here
            either |= len(here) > 1 and bool(re.search(r"\bor\b", part, re.I))
    choice = either or (bool(by_taste) and len(by_taste | usual) > 1)
    return choice, next(iter(usual)) if choice and len(usual) == 1 else None


def extra_advice(name: str, guide: str) -> str:
    """
    What the guide says about an optional extra: "add" it, "ask" when it is a
    matter of taste ("if you would like it"), "suggest" when it is also
    recommended, or "" when it says nothing or only "if you use <another mod>".
    """
    subjects = [set(s.split()) for s in addon_subjects(name)]
    subjects = [s for s in subjects if s - _GENERIC]
    said = general = ""
    for sentence in re.split(r"(?<=[.!?])\s+|;", re.sub(
            r"\bor not\b", "", guide.replace("\u2019", "'"), flags=re.I)):
        taste = bool(TASTE_RE.search(sentence))
        fact = bool(re.search(r"\b(?:if|unless|when) using\b|\bif you use\b", sentence, re.I))
        for part in sentence.split(","):
            if _REJECT_RE.search(part):
                continue
            if any(s <= set(plain(part).split()) for s in subjects):
                if taste:
                    return "suggest" if re.search(r"\brecommend", guide, re.I) else "ask"
                if not fact and _ADVICE_RE.search(part):
                    said = "add"
        # Extras can be meant without being named: "run all three options".
        if fact or _REJECT_RE.search(sentence):
            continue
        if _ADVICE_RE.search(sentence) and re.search(
                r"\b(?:all|both)\b[^.]*\b(?:options|optionals)\b", sentence, re.I):
            general = "add"
        elif taste and re.search(r"\bre-?run\b", sentence, re.I):
            general = general or "ask"
    return said or general


def for_screen(names: "list[str]", screen: str) -> "int | None":
    """The first option made for a screen of this shape ("16:9 Display"), or None
    when the options are not about that or the size of the screen is not known."""
    size = re.fullmatch(r"(\d+)x(\d+)", screen or "")
    shapes = {i: int(m[1]) / int(m[2]) for i, n in enumerate(names)
              if (m := re.search(r"\b(\d{1,2}):([1-9]\d?)\b", n))}
    if not size or not int(size[2]) or len(set(shapes.values())) < 2:
        return None
    mine = int(size[1]) / int(size[2])
    return min(shapes, key=lambda i: (abs(shapes[i] - mine), i))
