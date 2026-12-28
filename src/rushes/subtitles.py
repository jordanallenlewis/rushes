"""Whether a video shows its subtitles in the picture: ``captions.subtitles`` = auto, on or off (#1210).

One setting for the person, two that the stages read. ``settle`` turns the choice into ``captions.burn`` (and takes back
``captions.mode = "off"``) when a profile is loaded and again when a video's own values are laid over it, so every stage,
check and cache key goes on seeing a plain true or false:

- ``auto``: an upright picture has them, a wide or square one has none. Shorts are upright, so they have them.
- ``on`` / ``off``: in the wide video and in its Shorts. File settings are independent.
- ``as_set``: ``captions.mode`` and ``captions.burn`` decide, as before there was a choice. No person picks it: it is what a
  layer means that sets one of the two without saying ``subtitles``, a style of the person's own that sets anything under
  ``[captions]``, and a project that was made before the choice existed.

Invariants:
- A wide video has no subtitles in the picture and an upright one has them, with nothing set. Test: tests/test_subtitles.py::test_automatic_follows_the_shape
- A person's own style that sets captions keeps what it had. Test: tests/test_subtitles.py::test_a_style_of_ones_own_keeps_its_captions
- So does a project from before the choice. Test: tests/test_subtitles.py::test_a_project_from_before_keeps_its_subtitles
- A temporary setting leaves the project default alone. Test: tests/test_subtitles.py::test_one_run_does_not_change_the_project_default
- A locked choice holds burn and mode. Test: tests/test_subtitles.py::test_a_locked_choice_holds_burn_and_mode
- A locked ``captions.burn`` or ``captions.mode`` also locks the choice. Test: tests/test_subtitles.py::test_a_lock_on_the_captions_holds_the_choice_too
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cache import read_text_shared

if TYPE_CHECKING:
    from .profiles import Profile

KEY = "captions.subtitles"
MODE, BURN = "captions.mode", "captions.burn"
CONTROLS = {KEY, MODE, BURN}
AS_SET = "as_set"
PRESERVED = "as this profile had it"
DERIVED = "captions.subtitles = "  # how the source of a value reads that came from the choice


def upright(prof: Any) -> bool:
    return int(prof.get("render.height") or 0) > int(prof.get("render.width") or 0)


def whole(prof: Any) -> bool:
    """Whether the video shows subtitles."""
    choice = str(prof.get(KEY) or AS_SET)
    if choice == "auto":
        return upright(prof)
    if choice == AS_SET:
        return bool(prof.get(BURN, True)) and str(prof.get(MODE, "running")) != "off"
    return choice == "on"


def in_shorts(prof: Any) -> bool:
    """Whether its Shorts show them. Before there was a choice only ``captions.mode = "off"`` took them away there."""
    choice = str(prof.get(KEY) or AS_SET)
    return str(prof.get(MODE, "running")) != "off" if choice == AS_SET else choice != "off"


def said(prof: Any) -> str:
    """The choice in effect as a person would make it: what ``as_set`` comes to is one of the three, too."""
    choice = str(prof.get(KEY) or AS_SET)
    if choice != AS_SET:
        return choice
    return "on" if whole(prof) else "auto" if in_shorts(prof) and not upright(prof) else "off"


def legacy(prof: Any) -> str:
    """The old caption settings may have no equivalent among the three choices."""
    if prof.get(KEY, AS_SET) != AS_SET:
        return ""
    return "on" if whole(prof) else "shorts" if in_shorts(prof) else "off"


@functools.cache
def _warn_beta() -> None:
    from .util import log  # noqa: PLC0415

    log("Ignoring captions.subtitle_parts. Subtitles now apply to the whole video.")


def discard_beta(values: dict, key: str = "captions.subtitle_parts") -> None:
    if key in values:
        del values[key]
        _warn_beta()


def replaces(new: Iterable[str]) -> set[str]:
    """A picture choice replaces the old controls. Either old control returns to mode and burn together."""
    for key in reversed(tuple(new)):
        if key == KEY:
            return {MODE, BURN}
        if key in (MODE, BURN):
            return {KEY}
    return set()


def merge(old: dict, new: dict) -> dict:
    """Merge edits in the order they were made, keeping unrelated settings."""
    out = old.copy()
    for key, value in new.items():
        for gone in replaces([key]):
            out.pop(gone, None)
        out[key] = value
    return out


def layer(
    flat: dict[str, Any], source: dict[str, str], keys: Iterable[str], label: str, *, chosen: bool, style: bool = False
) -> bool:
    """What a layer that was just laid over ``flat`` says about the choice; whether somebody has chosen by now. ``style``:
    a style of the person's own, where any caption setting means "captions as I set them"."""
    own = [k for k in keys if k.startswith("captions.")]
    gone = replaces(own)
    if KEY in gone or (style and own and not chosen and not gone):
        flat[KEY], source[KEY] = AS_SET, label
    return chosen or KEY in own


def settle(prof: "Profile") -> "Profile":
    """Write the choice into the values the stages read. Changes and returns ``prof``; doing it again changes nothing."""
    choice, values = str(prof.values.get(KEY) or AS_SET), prof.values
    if choice == AS_SET:
        if prof.source.get(BURN, "").startswith(DERIVED):  # the choice was taken back: burn is the built-in's again
            values[BURN], prof.source[BURN] = True, prof.source.get(KEY, "")
        return prof
    shape = f" ({'upright' if upright(prof) else 'wide'} video)" if choice == "auto" else ""
    values[BURN] = whole(prof)
    prof.source[BURN] = f"{DERIVED}{choice}{shape}"
    if values.get(MODE) == "off":
        values[MODE], prof.source[MODE] = "running", prof.source[BURN]
    return prof


def to_keep(path: Path, keys: Iterable[str]) -> str:
    """What to write as ``captions.subtitles`` beside ``keys`` when Rushes changes a profile file: a new caption size must
    not also put the subtitles into the picture, as it would in a file its owner wrote by hand. Empty: nothing."""
    from .profiles import BUILTIN, ProfileError, load  # noqa: PLC0415

    new = {k for k in keys if k.startswith("captions.")}
    if not new or replaces(new):
        return ""
    try:
        prof = load(str(path), [str(path.parent)])
    except ProfileError:
        return ""  # what is wrong with the file is said where it is read
    choice = str(prof.get(KEY) or AS_SET)
    return choice if prof.source.get(KEY) == str((BUILTIN / "base.toml").resolve()) else ""


def with_locks(locks: Iterable[str]) -> set[str]:
    """The locked keys and what they hold besides: the choice decides what a locked ``burn`` or ``mode`` is."""
    got = set(locks)
    if got & {KEY, "captions"}:
        got |= {BURN, MODE}
    if got & {BURN, MODE}:
        got.add(KEY)
    return got


def lock_reason(prof: Any) -> str:
    for lock in prof.get("locks") or ():
        if KEY in with_locks([lock]):
            return f"Subtitles are locked by the profile ({lock})"
    return ""


def made_before(state: dict) -> bool:
    """Remember the old default before the first run with a subtitle choice replaces the profile values."""
    values = state.get("profile_values")
    return state.get("legacy_subtitles") is True or (
        isinstance(values, dict)
        and bool(values)
        and KEY not in values
        and values.get(BURN, True) is not False
        and values.get(MODE) != "off"
    )


def _made_before(outdir: Path) -> bool:
    if outdir.parent.name == "work" and outdir.name in ("draft", "storyboard") and not (outdir / "state.json").exists():
        outdir = outdir.parent.parent
    try:
        return made_before(json.loads(read_text_shared(outdir / "state.json")))
    except (OSError, ValueError, AttributeError, RecursionError):
        return False


def keep_as_made(prof: "Profile", outdir: Path) -> "Profile":
    """``prof``, or for a project from before the choice existed the same profile with its captions as they were. Only
    where nobody chose: a choice in a style, with ``--set`` or for this video counts."""
    from .profiles import BUILTIN, Profile  # noqa: PLC0415

    where = prof.source.get(KEY, "")
    default = where == str((BUILTIN / "base.toml").resolve()) or prof.provenance.get(KEY) == PRESERVED
    if prof.values.get(KEY) != "auto" or not default or not _made_before(outdir):
        return prof
    out = Profile(**{**vars(prof), "values": dict(prof.values), "source": dict(prof.source)})
    out.values[KEY], out.source[KEY] = AS_SET, "this project was made before the choice existed"
    return settle(out)


def for_video(prof: "Profile", take: Path, outdir: Path) -> "Profile":
    """``prof`` as this video has it: its own values, and what it had before there was a choice."""
    from .artifacts import read_artifact  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415
    from .profiles import with_take_values  # noqa: PLC0415

    f = Path(take) / "edits.json"
    try:
        if f.exists():
            prof = with_take_values(prof, read_artifact(f, "edits").get("profile") or {}, "edits.json")
    except (OSError, ValueError, RushesError):
        pass  # the run says what is wrong with the file; here the style's own choice is shown
    return keep_as_made(prof, outdir)
