"""What an agent session may sign off in a person's place (#1033).

``rushes mcp --sign-off`` says it once for the whole session, and no tool can change it:

- ``own`` (the default): the storyboard and the sign-offs of the projects an agent session started itself;
- ``all``: also those of the person's projects;
- ``none``: nothing. The person looks, and the final video of an agent session waits for that.

One rule answers who may sign, what counts as signed, and which video may be put in place:

- ``persons``: the sign-offs of a project are the person's when they asked for them there (hands-on in the studio, ``--set
  review.signoff=true``), when its style asks, or when the session keeps them all. Whenever that was: also after an agent
  started the project.
- An agent signs (``may_sign``) what an agent session started (``project.json`` ``started_by``) and is not the person's. Its
  signature counts (``signoff.counted``) for as long as it could give it. It is recorded as ``agent``.
- A video is signed for the steps it was made from (``video_steps``), whatever was made since. Where the sign-offs are the
  person's, an agent puts no other video in place (``check_video``): not by a run, not from the results that are kept, not
  from an earlier version and not from the trash.

Invariants:
- Who may sign, what is shown and what counts is one answer. Test: tests/test_agent_rights.py::test_who_may_sign_and_what_counts_is_one_answer
- An agent puts no video in place that the person did not sign. Test: tests/test_signed_versions.py::test_an_agent_reverts_to_no_version_the_person_did_not_sign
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
OWN_ASK = "agent_asks_sign_off"  # in project.json: the last run held for sign-offs is an agent's that asked for them itself
KEYS = ("review.storyboard", "review.signoff")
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


def note_own_request(run: Path, own: bool) -> None:
    """Whether the last run that waits for sign-offs waits because an agent wanted it to: that is no request of a person."""
    doc = _doc(run)
    if (doc.get(OWN_ASK) is True) != own:
        _save(run, {**doc, OWN_ASK: True} if own else {k: v for k, v in doc.items() if k != OWN_ASK})


def asked_itself(run: Path) -> bool:
    return _doc(run).get(OWN_ASK) is True


def run_folders(run: Path) -> list[tuple[Path, str]]:
    """The folder and every project folder it lies in, each with the name of its style ("": it is not in a take). What is
    kept inside a project (its versions, its draft, the trash) belongs to it."""
    out, run = [], Path(run).resolve()
    for f in (run, *run.parents):
        if f.parent.name == "_rushes":
            return [*out, (f, f.name)]
        if f.parent.name == ".trash" and f.parent.parent.name == "_rushes":
            return [*out, (f, f.name.partition("~")[0])]
        out.append((f, ""))
    return out


def style_asks(name: str) -> bool:
    """Whether the style of this name asks for the sign-offs, whatever a run was told once. One that is there and cannot be
    read counts as yes; a name that is no style as no."""
    from . import profiles  # noqa: PLC0415

    if not profiles.is_bare(name):
        return False  # a name from a file somebody sent: it is never opened as a path
    try:
        return profiles.load(name, validate_it=False).get("review.signoff") is True
    except profiles.ProfileNotFound:
        return False
    except (profiles.ProfileError, OSError, ValueError):
        return True


def persons(take: Path, prof: Any, run: Path) -> bool:
    """The rule: whether what is made here is the person's to sign. ``prof``: the style, or only its name."""
    return reserved() or _person_asks(take, prof, run)


def _person_asks(take: Path, prof: Any, run: Path) -> bool:
    from . import signoff  # noqa: PLC0415
    from .storyboard import approve  # noqa: PLC0415

    name = prof if isinstance(prof, str) else prof.name
    if signoff.asked(take, name, run) or approve.asked_by_person(take, name) == "ask":
        return True
    if isinstance(prof, str):
        return False
    if not origin.guarded() and prof.get("review.signoff"):
        return True  # a person's own run that asks for them
    return any(prof.get(k) in ("ask", True) and prof.source.get(k) != "--set" for k in KEYS)


def agents(run: Path, take: Path | None = None, prof: Any = None) -> bool:
    """Whether the project is an agent session's own: it started it, and its sign-offs are not the person's."""
    run = Path(run)
    if take is None:
        take = run.parent.parent if run.parent.name == "_rushes" else run.parent
    name = run.name if prof is None else prof if isinstance(prof, str) else prof.name
    return started_by_agent(run, take, name) and not persons(take, name if prof is None else prof, run)


def agent_may_sign(run: Path, take: Path | None = None, prof: Any = None) -> bool:
    """What an agent session with the rights of this one may do."""
    return mode() == "all" or mode() == "own" and agents(run, take, prof)


def may_sign(run: Path, take: Path | None = None, prof: Any = None) -> bool:
    """Whether this session may decide in the person's place here."""
    return not origin.guarded() or agent_may_sign(run, take, prof)


def hands_on_fits(prof: Any) -> bool:
    """Whether an agent's run may ask to look first (``hands_on``): not against a lock of the person's style."""
    from . import profiles  # noqa: PLC0415

    want = {k: v for k, v in zip(KEYS, ("ask", True)) if prof.get(k) != v}
    return not profiles._locked(want, prof.get("locks") or [])  # noqa: SLF001


# ------------------------------------------------------------------------------------------ which video is a signed one
def _main(run: Path) -> list[int] | None:
    try:
        st = (Path(run) / "out" / "master.mp4").stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def _last_turn(run: Path) -> dict[str, Any]:
    turns = recorded(run, "history.json").get("turns")
    return turns[-1] if isinstance(turns, list) and turns and isinstance(turns[-1], dict) else {}


def _is_its_video(run: Path, turn: dict[str, Any]) -> bool:
    """Whether the finished video that is in place is the one of this version."""
    cards = [c for c in turn.get("outputs") or [] if isinstance(c, dict) and c.get("kind") == "main"]
    return bool(cards) and cards[0].get("stamp") is not None and cards[0]["stamp"] == _main(run)


def _made_after(stages: dict[str, Any], at: str) -> bool:
    """Whether a step a sign-off covers was made after ``at``."""
    from . import signoff  # noqa: PLC0415

    rows = [stages.get(n) or {} for g in signoff.GROUPS.values() for n in g]
    return any(str(r.get("at") or "") > at for r in rows if isinstance(r, dict))


def _stages(run: Path) -> dict[str, Any]:
    got = recorded(run, "state.json").get("stages")
    return got if isinstance(got, dict) else {}


def video_steps(run: Path) -> dict[str, str]:
    """The steps the finished video in place was made from, each with its key: what a sign-off of this video covers.
    Empty when nobody can say (a version of an older Rushes, a file put there by hand)."""
    from . import signoff  # noqa: PLC0415

    turn = _last_turn(run)
    if _is_its_video(run, turn) and ("keys" in turn or "reverted_to" in turn):
        return turn.get("keys") or {}
    stages = _stages(run)
    made = stages.get(signoff.GATED_STAGE) or {}
    if made.get("status") != "done" or _made_after(stages, str(made.get("at") or "")):
        return {}
    return {n: k for n, k in signoff.fingerprints(stages).items() if k}


def put_back_steps(run: Path) -> dict[str, str] | None:
    """After somebody went back to an earlier version: the steps of the video that is there, until a step is made anew.
    None: nobody did, so what the last run made is what there is to sign."""
    turn, stages = _last_turn(run), _stages(run)
    if not turn.get("reverted_to") or not _is_its_video(run, turn):
        return None
    at = str(turn.get("at") or "")
    if _made_after(stages, at) or str((stages.get("render") or {}).get("at") or "") > at:
        return None
    return turn.get("keys") or {}


def signed(run: Path, take: Path, prof: Any, steps: dict[str, str]) -> bool:
    """Whether a video made from ``steps`` has every sign-off, each one of those that count here."""
    from . import signoff  # noqa: PLC0415

    doc = signoff.count(signoff.load(run), agents=agents(run, take, prof))
    return bool(steps) and all(r["state"] == "signed" for r in signoff.group_status(doc, steps))


def may_put(run: Path, take: Path, prof: Any, steps: dict[str, str]) -> bool:
    """Whether this session may put a video made from ``steps`` in place: a person always, an agent where the sign-offs are
    not the person's, and a signed one."""
    return not origin.guarded() or not persons(take, prof, run) or signed(run, take, prof, steps)


def check_video(run: Path, take: Path, prof: Any, steps: dict[str, str], what: str) -> None:
    if not may_put(run, take, prof, steps):
        raise RushesError(
            "usage",
            f"an agent cannot {what}: the sign-offs are the person's here, and they did not sign that video",
            fix="ask the person to do it in the studio, or make the change again and let them sign it",
        )


def claim(take: Path, run: Path, prof: Any) -> None:
    """Note that an agent session starts this project, where nobody has worked yet."""
    from .storyboard import approve  # noqa: PLC0415

    run = Path(run)
    if not origin.guarded() or approve.asked_by_person(take, prof.name) is not None:
        return
    if _person_asks(take, prof, run):
        return
    if any((run / n).exists() for n in ("state.json", "project.json", approve.FILE, "work/storyboard/proposal.json")):
        return
    inside = run.resolve().is_relative_to(Path(take).resolve())
    _save(run, {"started_by": origin.AGENT, "profile": prof.name, **({} if inside else {"take": Path(take).name})})


def hand_over(run: Path) -> None:
    """A person asked to decide in this project: from now on it is theirs."""
    if not origin.guarded() and started_by_agent(run):
        _save(run, {k: v for k, v in _doc(run).items() if k != "started_by"})


def refusal(run: Path, what: str, take: Path | None = None, prof: Any = None) -> RushesError | None:
    """Why this session may not ``what`` (None: it may). A person always may."""
    if may_sign(run, take, prof):
        return None
    why = "the person keeps every sign-off" if mode() == "none" else "this project is the person's"
    return RushesError(
        "usage",
        f"an agent cannot {what} here: {why}",
        fix="ask the person to do it in the studio, or to start the server with `rushes mcp --sign-off all`",
    )


def check(run: Path, what: str, take: Path | None = None, prof: Any = None) -> None:
    if err := refusal(run, what, take, prof):
        raise err
