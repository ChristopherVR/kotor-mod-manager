"""
Lasting ids for mods.

DeadlyStream mods have a number. Mods hosted anywhere else have none, and used to
be known by their position on the guide page ("guide:16"). That broke as soon as
the guide gained an entry, and the same number meant different mods in different
builds. They are now known by name ("guide:ultimate-character-overhaul"), so one
mod has one id in every build, custom builds included.
"""

import re

_MAX = 60


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:_MAX]


def guide_id(name: str) -> str:
    """Id of a mod that is not on DeadlyStream. Some guide entries link the mod's
    patch in the title ("JAO and Patch"); that is still the same mod."""
    return "guide:" + re.sub(r"-and-patch$", "", slugify(name))


def is_position_id(ref: str) -> bool:
    """True for the old "guide:16" kind."""
    return bool(re.fullmatch(r"guide:\d+", ref or ""))


def current_id(ref: str, name: str) -> str:
    """The id used now for a mod recorded by any version of the app."""
    return guide_id(name) if is_position_id(ref) and slugify(name) else ref
