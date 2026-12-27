"""A video from one sentence over HTTP (#904): the script of a project, a new one from an idea, and changes of its lines.

Writing the script, speaking it and making its storyboard is the child process of ``serve.storyboard.Makers`` with another
command (``rushes idea new`` or ``rushes idea make``), so progress, Stop and the end of the server work as they do there.
A change of the script is carried out inside this process, under the lock the command takes.

Invariants:
- The level decides where an idea stops. Test: tests/test_serve_idea.py::test_the_page_uses_the_chosen_level
- A project that holds recordings or has a script gets no new one. Test: tests/test_serve_idea.py::test_a_project_that_is_in_use_is_refused
- No path of this computer comes in through the page. Test: tests/test_serve_idea.py::test_a_recording_by_path_is_refused
- A change that is refused starts nothing and changes nothing. Test: tests/test_serve_idea.py::test_a_wrong_change_changes_nothing
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import origin
from ..cache import file_lock
from ..contract import RushesError
from . import guard
from . import storyboard as story_mod

if TYPE_CHECKING:
    from .runs import Runs

PROFILE = "idea"
IDEA_MOST = 2000
SECONDS = (5, 180)
CHANGES = ("say", "add", "remove", "picture", "title", "point", "why", "voice", "speak")  # not record: it names a path
NO_TEXT = re.compile("[\x00-\x08\x0e-\x1f\ud800-\udfff]")  # what no command line and no file can hold
_ONE = threading.Lock()  # look, change and start are one step


def _has(take: Path) -> bool:
    """Whether the project has a script of its own (a link out of the project is none)."""
    from ..idea import script  # noqa: PLC0415

    return script.there(take)


def show(take: Path, prof: str, dirs: list[str]) -> dict:
    from ..idea import script  # noqa: PLC0415

    if not _has(take):
        return {"state": "none"}
    return {"state": "ready", **script.view(script.load(take), take, _language(prof, dirs))}


def _language(prof: str, dirs: list[str]) -> str:
    p = story_mod._profile(prof, dirs)  # noqa: SLF001
    return str((p.get("transcribe.language") if p is not None else None) or "en")


def _strings(x: Any) -> Iterator[str]:
    if isinstance(x, str):
        yield x
    elif isinstance(x, (list, dict)):
        for y in x.items() if isinstance(x, dict) else x:
            yield from _strings(list(y) if isinstance(y, tuple) else y)


def _free(take: str, makers: story_mod.Makers, runs: Runs) -> None:
    if makers.going(take):
        raise RushesError("locked", "The storyboard is being made right now.", fix="Wait until it is done, or stop it.")
    if runs.live_for_take(take):
        raise RushesError("locked", "The video is being made right now.", fix="Wait until it is done, or stop it.")


def new(take: Path, name: str, prof: str, flags: list[str], body: dict, makers: story_mod.Makers, runs: Runs) -> dict:
    """Start with the person's sentence and stop where the chosen level says."""
    from ..idea import film, script  # noqa: PLC0415

    idea, seconds = body.get("idea"), body.get("seconds")
    level = body.get("level", "guided")
    if level not in film.LEVELS:
        raise RushesError("usage", "Choose Hands-on, Guided or Hands-off before starting the video.")
    if set(body) - {"idea", "seconds", "profile", "level"} or not isinstance(idea, str) or NO_TEXT.search(idea):
        raise RushesError("usage", "This is not an idea in words.", fix='send {"idea": "one sentence"}')
    idea = script.clean_idea(idea)
    if not idea:
        raise RushesError("usage", "The idea is empty.", fix="Say in one sentence what the video should be.")
    if len(idea) > IDEA_MOST:
        raise RushesError("usage", f"The idea is longer than {IDEA_MOST} characters.", fix="Say it shorter.")
    if seconds is not None and (
        isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not SECONDS[0] <= seconds <= SECONDS[1]
    ):
        raise RushesError(
            "usage", f"A video from an idea is {SECONDS[0]} to {SECONDS[1]} seconds long.", fix="Choose another length."
        )
    with _ONE:
        _free(name, makers, runs)
        if why := script.in_the_way(take):
            fix = "Change it in the storyboard, or make a new project." if _has(take) else "Make a new project for the idea."
            raise RushesError("usage", f"This project {why}.", fix=fix)
        what = ["idea", "new", name, f"--idea={idea}", "--level", level]
        what += [f"--seconds={seconds:g}"] if seconds is not None else []
        # the list of projects leaves out a folder without a recording or a run, and the page then says it is gone
        guard.confine(take, "_rushes", prof).mkdir(parents=True, exist_ok=True)
        return {"making": makers.start(name, prof, flags, what)}


def change(
    take: Path, name: str, prof: str, flags: list[str], dirs: list[str], body: dict, makers: story_mod.Makers, runs: Runs
) -> dict:
    """Carry out the page's changes, all or none, and optionally make the storyboard again."""
    from ..idea import script, speak  # noqa: PLC0415

    wanted = body.get("changes")
    make = body.get("make", True)
    if set(body) - {"changes", "profile", "make"} or not isinstance(wanted, list) or not isinstance(make, bool):
        raise RushesError(
            "usage", "Send the changes of the script.", fix='{"changes": [{"do": "say", "line": 1, "text": "..."}]}'
        )
    if odd := [c for c in wanted if not isinstance(c, dict) or c.get("do") not in CHANGES or "file" in c]:
        what = odd[0].get("do") if isinstance(odd[0], dict) else None
        why = (
            "A recording of your own cannot be named by a path here."
            if what == "record"
            else "This change is not one the page knows."
        )
        raise RushesError("usage", why, fix="Reload the page and try again. Nothing was changed.")
    if any(NO_TEXT.search(x) for x in _strings(wanted)):
        raise RushesError("usage", "The text holds signs that cannot be written.", fix="Type it again. Nothing was changed.")
    with _ONE:
        _free(name, makers, runs)
        if not _has(take):
            raise RushesError("usage", "This project has no script.", fix="Start a new project from an idea.")
        with file_lock(speak.folder(take) / "script.lock"):
            doc = script.load(take)
            said = script.change(doc, wanted, by=origin.at_page())
            script.save(take, doc)
        making = makers.start(name, prof, flags, ["idea", "make", name]) if make else None
    return {"changed": said, "script": show(take, prof, dirs), "making": making}


def again(take: Path, name: str, prof: str, makers: story_mod.Makers) -> list[str] | None:
    """What makes the storyboard of this project again when it comes from an idea; None: its recordings are the person's."""
    from ..idea import script  # noqa: PLC0415

    if _has(take):
        return ["idea", "make", name]
    last = makers.last(name, prof)  # it stopped before the script was written: the sentence is only there
    return last if last and not script.in_the_way(take) else None


def make(take: Path, name: str, prof: str, flags: list[str], makers: story_mod.Makers) -> Any:
    return makers.start(name, prof, flags, again(take, name, prof, makers))
