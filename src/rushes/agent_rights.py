"""What an agent session may sign off in a person's place (#1033).

``rushes mcp --sign-off`` says it once for the whole session, and no tool can change it:

- ``own`` (the default): the storyboard and the sign-offs of the projects an agent session started itself;
- ``all``: also those of the person's projects;
- ``none``: nothing. The person looks, and the final video of an agent session waits for that.

A project is the agent's own when an agent session started it (``project.json`` ``started_by``) and nobody had asked to
approve a storyboard or to sign off there before, neither in the studio nor in the style itself. It becomes the person's the moment a person asks to see the storyboard or the
sign-offs of it (hands-on in the studio, ``--set review.signoff=true``). What an agent signed is recorded as ``agent``.

Invariants:
- An agent signs a person's project only where the person said so. Test: tests/test_agent_rights.py::test_a_persons_project_stays_theirs
- With ``none`` an agent signs nothing and its final video waits. Test: tests/test_agent_rights.py::test_none_keeps_every_sign_off
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import origin
from .contract import RushesError

ENV = "RUSHES_AGENT_SIGN_OFF"
ASKS = "asks_sign_off"  # in project.json: a person wants to sign off what is made in this folder
MODES = ("own", "all", "none")


def mode() -> str:
    value = os.environ.get(ENV, "own")
    return value if value in MODES else "none"


def reserved() -> bool:
    """Whether this is an agent session whose person keeps every sign-off."""
    return origin.guarded() and mode() == "none"


def recorded(run: Path, name: str) -> dict[str, Any]:
    """A record of the run folder; empty when it is not there or cannot be read."""
    from .projects import _read_json  # noqa: PLC0415

    return _read_json(Path(run) / name)


def _doc(run: Path) -> dict[str, Any]:
    from .projects import PROJECT_FILE  # noqa: PLC0415

    return recorded(run, PROJECT_FILE)


def _save(run: Path, doc: dict[str, Any]) -> None:
    from .projects import PROJECT_FILE, PROJECT_SCHEMA  # noqa: PLC0415
    from .util import jsave  # noqa: PLC0415

    path = Path(run) / PROJECT_FILE
    if path.is_symlink():
        raise RushesError("usage", f"{path} is a link", fix="remove it by hand")
    path.parent.mkdir(parents=True, exist_ok=True)
    jsave(path, {**doc, "schema": PROJECT_SCHEMA})


def started_by_agent(run: Path, take: Path | None = None, prof: str | None = None) -> bool:
    """Whether an agent session started this project. With ``take`` and ``prof``: this folder as the project of them; a run
    of other recordings or in another style that is sent into the folder is not what the agent started."""
    doc, run = _doc(run), Path(run)
    if doc.get("started_by") != origin.AGENT:
        return False
    if prof is not None and doc.get("profile", run.name) != prof:
        return False
    if take is None or run.resolve().is_relative_to(Path(take).resolve()):
        return True
    return doc.get("take") == Path(take).name


def asks_sign_off(run: Path) -> bool:
    """Whether a person asked for the sign-offs of what is made in this folder."""
    return _doc(run).get(ASKS) is True


def note_request(run: Path, asks: bool) -> None:
    """Keep that request in the folder itself, so that it holds whatever style or recordings a run names with it."""
    doc = _doc(run)
    if (doc.get(ASKS) is True) != asks:
        _save(run, {**doc, ASKS: True} if asks else {k: v for k, v in doc.items() if k != ASKS})


def may_sign(run: Path, take: Path | None = None, prof: str | None = None) -> bool:
    """Whether this session may decide in the person's place here."""
    from . import signoff  # noqa: PLC0415

    if not origin.guarded() or mode() == "all":
        return True
    if mode() == "none" or not started_by_agent(run, take, prof):
        return False
    return take is None or prof is None or not signoff.asked(take, prof, run)


def claim(take: Path, run: Path, prof: Any) -> None:
    """Note that an agent session starts this project, where nobody has worked yet."""
    from . import signoff  # noqa: PLC0415
    from .storyboard import approve  # noqa: PLC0415

    run = Path(run)
    if not origin.guarded() or prof.name in approve._modes(take):  # noqa: SLF001
        return
    if signoff.asked(take, prof.name, run):
        return  # a person asked to sign off here
    if any(prof.get(k) in ("ask", True) and prof.source.get(k) != "--set" for k in ("review.storyboard", "review.signoff")):
        return  # the person's own style asks to look first
    if any((run / n).exists() for n in ("state.json", "project.json", approve.FILE, "work/storyboard/proposal.json")):
        return
    inside = run.resolve().is_relative_to(Path(take).resolve())
    _save(run, {"started_by": origin.AGENT, "profile": prof.name, **({} if inside else {"take": Path(take).name})})


def hand_over(run: Path) -> None:
    """A person asked to decide in this project: from now on it is theirs."""
    if not origin.guarded() and started_by_agent(run):
        _save(run, {k: v for k, v in _doc(run).items() if k != "started_by"})


def refusal(run: Path, what: str, take: Path | None = None, prof: str | None = None) -> RushesError | None:
    """Why this session may not ``what`` (None: it may). A person always may."""
    if may_sign(run, take, prof):
        return None
    why = "the person keeps every sign-off" if mode() == "none" else "this project is the person's"
    return RushesError(
        "usage",
        f"an agent cannot {what} here: {why}",
        fix="ask the person to do it in the studio, or to start the server with `rushes mcp --sign-off all`",
    )


def check(run: Path, what: str, take: Path | None = None, prof: str | None = None) -> None:
    if err := refusal(run, what, take, prof):
        raise err
