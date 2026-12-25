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
MODES = ("own", "all", "none")


def mode() -> str:
    value = os.environ.get(ENV, "own")
    return value if value in MODES else "none"


def reserved() -> bool:
    """Whether this is an agent session whose person keeps every sign-off."""
    return origin.guarded() and mode() == "none"


def _doc(run: Path) -> dict[str, Any]:
    from .projects import PROJECT_FILE, _read_json  # noqa: PLC0415

    return _read_json(Path(run) / PROJECT_FILE)


def _save(run: Path, doc: dict[str, Any]) -> None:
    from .projects import PROJECT_FILE, PROJECT_SCHEMA  # noqa: PLC0415
    from .util import jsave  # noqa: PLC0415

    path = Path(run) / PROJECT_FILE
    if path.is_symlink():
        raise RushesError("usage", f"{path} is a link", fix="remove it by hand")
    path.parent.mkdir(parents=True, exist_ok=True)
    jsave(path, {**doc, "schema": PROJECT_SCHEMA})


def started_by_agent(run: Path) -> bool:
    return _doc(run).get("started_by") == origin.AGENT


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
    _save(run, {"started_by": origin.AGENT})


def hand_over(run: Path) -> None:
    """A person asked to decide in this project: from now on it is theirs."""
    if not origin.guarded() and started_by_agent(run):
        _save(run, {k: v for k, v in _doc(run).items() if k != "started_by"})


def refusal(run: Path, what: str) -> RushesError | None:
    """Why this session may not ``what`` (None: it may). A person always may."""
    if not origin.guarded() or mode() == "all" or (mode() == "own" and started_by_agent(run)):
        return None
    why = "the person keeps every sign-off" if mode() == "none" else "this project is the person's"
    return RushesError(
        "usage",
        f"an agent cannot {what} here: {why}",
        fix="ask the person to do it in the studio, or to start the server with `rushes mcp --sign-off all`",
    )


def check(run: Path, what: str) -> None:
    if err := refusal(run, what):
        raise err
