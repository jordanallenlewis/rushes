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
  signature counts (``signoff.counted``) for as long as it could give it. It is recorded as ``agent``. One it gave with the
  person's leave (``all``) counts later too, but not in a session that keeps every sign-off for the person (``none``).
- A video is signed for the steps it was made from (``video_steps``), whatever was made since. Where the person
  asked for the sign-offs (``videos_wait``), an agent puts no other video in place (``check_video``): not by a run, not from the results that are kept, not
  from an earlier version and not from the trash.

Invariants:
- Who may sign, what is shown and what counts is one answer. Test: tests/test_agent_rights.py::test_who_may_sign_and_what_counts_is_one_answer
- An agent puts no video in place that the person did not sign. Test: tests/test_signed_versions.py::test_an_agent_reverts_to_no_version_the_person_did_not_sign
- Parallel steps finishing later cannot erase the sound effects from a version. Test: tests/test_history.py::test_parallel_stages_do_not_change_the_effects_a_version_records
- An agent signs a person's project only where the person said so. Test: tests/test_agent_rights.py::test_a_persons_project_stays_theirs
- With ``none`` an agent signs nothing and its final video waits. Test: tests/test_agent_rights.py::test_none_keeps_every_sign_off
"""

from __future__ import annotations

import hashlib
import json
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
    from .projects import save  # noqa: PLC0415

    Path(run).mkdir(parents=True, exist_ok=True)
    save(run, doc)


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
    from .storyboard import approve  # noqa: PLC0415

    name = prof if isinstance(prof, str) else prof.name
    return _asks_sign_offs(take, prof, run) or approve.asked_by_person(take, name) == "ask" or _in_style(prof, KEYS[0])


def _in_style(prof: Any, key: str) -> bool:
    return not isinstance(prof, str) and prof.get(key) in ("ask", True) and prof.source.get(key) != "--set"


def _asks_sign_offs(take: Path, prof: Any, run: Path) -> bool:
    from . import signoff  # noqa: PLC0415

    if signoff.asked(take, prof if isinstance(prof, str) else prof.name, run) or _in_style(prof, KEYS[1]):
        return True
    return not isinstance(prof, str) and not origin.guarded() and bool(prof.get(KEYS[1]))  # a person's own run that asks


def videos_wait(take: Path, prof: Any, run: Path) -> bool:
    """Whether finished videos wait for the person here: they asked for the sign-offs, not only to see the storyboard."""
    return reserved() or _asks_sign_offs(take, prof, run)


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
# What says nothing about the picture or the sound of a video: where and how it is made, checked and shared, and words
# about the style itself. Every other setting counts, also one no agent may set: another style of the person can have it.
_NOT_IN_IT = tuple(
    f"{s}."
    for s in (
        "thumbnails", "package", "hardware", "qa", "publish", "review", "llm", "models", "cache", "scan", "lint", "style",
        "provenance", "share", "plugins", "keep", "notify",
    )
)  # fmt: skip
_ABOUT_IT = frozenset({"name", "description", "changelog", "locks", "extends", "brand"})


def _video_setting(key: str) -> bool:
    return key not in _ABOUT_IT and not key.startswith(_NOT_IN_IT)


def settings(values: dict[str, Any]) -> dict[str, str]:
    """The settings that make the final video, and those of the vertical cuts alone, each as one digest."""
    rows = {k: v for k, v in values.items() if _video_setting(k)}
    main = {k: v for k, v in rows.items() if not k.startswith("shorts.")}
    return {"settings": _digest(main), "vertical cuts": _digest({k: v for k, v in rows.items() if k not in main})}


def note_settings(
    state: dict[str, Any], stage: str, status: str, key: Any, before: Any, values: dict[str, Any], source: dict | None = None
) -> None:
    """Keep in ``state.json`` what a sign-off given now is about: the settings of the person's last run, or of the run that
    last made a step they look at anew. An agent's run that was only held changes nothing of it."""
    from . import signoff  # noqa: PLC0415

    if stage == "sfx" and status == "done":
        state["stages"][stage]["settings"] = settings(values)["settings"]
    looked_at = any(stage in g for g in signoff.GROUPS.values())
    if not origin.guarded() or looked_at and status == "done" and key != before:
        state["made_with"] = settings(values)
        # profile_values follows even a held run. Keep enough to name a one-run setting without giving its value.
        state["video_overrides"] = {
            k: _digest(values[k]) for k, src in (source or {}).items() if src == "--set" and k in values and _video_setting(k)
        }


def different_overrides(run: Path, prof: Any, changed: list[str]) -> tuple[list[str], list[str]]:
    """One-run settings of the signed edit that differ now, and those this run could leave out."""
    overrides = recorded(run, "state.json").get("video_overrides") or {}
    keys = [
        k for k in prof.values if _video_setting(k) and ("vertical cuts" if k.startswith("shorts.") else "settings") in changed
    ]
    signed = [k for k in keys if k in overrides and overrides[k] != _digest(prof.values[k])]
    return sorted(signed), [k for k in keys if prof.source.get(k) == "--set"]


def steps(run: Path, take: Path | None, values: dict[str, Any] | None = None) -> dict[str, str | None]:
    """What the last run made, step by step (``signoff.fingerprints``), and what else makes a video of it
    (``signoff.BESIDE``). ``values``: the settings of the run that asks, else those of ``note_settings``."""
    from . import signoff  # noqa: PLC0415

    state = _state(run)
    stages, out = state["stages"], {}
    for n in ("broll", "cards", "layout", "moves"):
        s = stages.get(n) or {}
        out[n] = (
            str(s["key"]) if s.get("status") == "done" and s.get("key") else "skipped" if s.get("status") == "skipped" else None
        )
    out["effects"] = _effects(run, state)
    out["effects made with"] = stages.get("sfx", {}).get("settings")
    noted = state.get("made_with")
    out |= settings(values) if values is not None else noted if isinstance(noted, dict) else {}
    edits = recorded(take, "edits.json") if take else {}
    out["redactions"] = _digest(edits.get("redact") or [])
    if out.get("vertical cuts") and edits.get("shorts"):  # chosen for this video, sentence by sentence
        out["vertical cuts"] = _digest([out["vertical cuts"], edits["shorts"]])
    return {**signoff.fingerprints(stages), **out}


def _effects(run: Path, state: dict[str, Any]) -> str | None:
    """Fingerprint the events placed. The stage key itself depends on which other steps the run includes."""
    from .pipeline import stage_graph  # noqa: PLC0415
    from .profiles import Profile  # noqa: PLC0415
    from .sched import ancestors  # noqa: PLC0415

    sound = state["stages"].get("sfx", {})
    if sound.get("status") not in ("done", "skipped"):
        return None
    if later := _made_after(state["stages"], str(sound.get("at") or "")):
        # Captions can finish after sfx in the same run. Only steps upstream of sfx can make its placements stale.
        profile = Profile(str(state.get("profile") or ""), run / "state.json", state.get("profile_values") or {})
        try:
            if later & ancestors(stage_graph(profile), "sfx"):
                return None
        except (AttributeError, TypeError, ValueError):  # damaged settings leave the dependencies unknown
            return None
    return _digest(recorded(run, "work/sfx.json").get("events") or [])


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _turns(run: Path) -> list[dict[str, Any]]:
    turns = recorded(run, "history.json").get("turns")
    return [t for t in turns if isinstance(t, dict)] if isinstance(turns, list) else []


def _stamps(run: Path, kind: str) -> list:
    """The files of this kind that are in place: the finished video, or the vertical cuts."""
    out = []
    for p in sorted((Path(run) / "out").glob("master.mp4" if kind == "main" else "short_*.mp4")):
        if not p.name.endswith(".part.mp4"):
            st = p.stat()
            out.append([f"out/{p.name}", [st.st_size, st.st_mtime_ns]])
    return out


def _is_in_place(run: Path, turn: dict[str, Any], kind: str = "main") -> bool:
    """Whether what is in place of this kind is what this version has."""
    cards = [[c.get("path"), c.get("stamp")] for c in turn.get("outputs") or [] if isinstance(c, dict) and c.get("kind") == kind]
    return bool(cards) and sorted(cards, key=str) == sorted(_stamps(run, kind), key=str)


def _made_after(stages: dict[str, Any], at: str) -> set[str]:
    """The steps a sign-off covers that were made after ``at``."""
    from . import signoff  # noqa: PLC0415

    return {n for g in signoff.GROUPS.values() for n in g if str(stages.get(n, {}).get("at") or "") > at}


def _state(run: Path) -> dict[str, Any]:
    state = recorded(run, "state.json")
    got = state.get("stages")
    state["stages"] = {n: s for n, s in got.items() if isinstance(s, dict)} if isinstance(got, dict) else {}
    return state


def video_steps(run: Path, take: Path | None = None, kind: str = "main") -> dict[str, str] | None:
    """The steps the finished video in place was made from, each with its key: what a sign-off of this video covers
    (``kind`` vertical: the same of the vertical cuts). Empty when nobody can say (a version of an older Rushes, a file put
    there by hand); None: there is none."""
    if not _stamps(run, kind):
        return None
    turn = (_turns(run) or [{}])[-1]
    field = "keys" if kind == "main" else "cut_keys"
    if _is_in_place(run, turn, kind) and (field in turn or "reverted_to" in turn):
        return turn.get(field) or {}
    stages = _state(run)["stages"]
    made = stages.get("render" if kind == "main" else "shorts") or {}
    if made.get("status") != "done" or not made.get("key") or _made_after(stages, str(made.get("at") or "")):
        return {}  # without a key it is a version somebody went back to, and what the other steps say is about another video
    made_of = steps(run, take)
    if kind == "main":
        made_of.pop("vertical cuts", None)
    return {n: k for n, k in made_of.items() if k}


def put_back_steps(run: Path) -> dict[str, str] | None:
    """After somebody went back to an earlier version: the steps of the video that is there, until a step is made anew.
    None: nobody did, so what the last run made is what there is to sign."""
    turns, stages = _turns(run), _state(run)["stages"]
    if not turns or not _is_in_place(run, turns[-1]):
        return None
    same = lambda t: [c.get("stamp") for c in t.get("outputs") or [] if c.get("kind") == "main"]  # noqa: E731
    for turn in reversed(turns):  # new thumbnails or vertical cuts since then are versions with the same video
        if same(turn) != same(turns[-1]):
            return None
        if turn.get("reverted_to"):
            at = str(turn.get("at") or "")
            if _made_after(stages, at) or str((stages.get("render") or {}).get("at") or "") > at:
                return None
            return turn.get("keys") or {}
    return None


def version_steps(turn: dict[str, Any]) -> list[dict[str, str] | None]:
    """The steps of each video a version has: the main cut, the vertical cuts."""
    kinds = {c.get("kind") for c in turn.get("outputs") or []}
    return [turn.get(field) or {} if kind in kinds else None for kind, field in (("main", "keys"), ("vertical", "cut_keys"))]


def signed(run: Path, take: Path, prof: Any, videos: list[dict[str, str] | None]) -> bool:
    """Whether every one of these videos, each given by its steps, has every sign-off that counts here (None: no video)."""
    from . import signoff  # noqa: PLC0415

    try:
        doc = signoff.count(signoff.load(run), agents=agents(run, take, prof))
    except RushesError:
        return False  # a damaged record says nothing
    made = [v for v in videos if v is not None]
    return bool(made) and all(v and all(r["state"] == "signed" for r in signoff.group_status(doc, v)) for v in made)


def may_put(run: Path, take: Path, prof: Any, videos: list[dict[str, str] | None]) -> bool:
    """Whether this session may put these videos in place: a person always, an agent where no video waits for the person,
    and signed ones."""
    return not origin.guarded() or not videos_wait(take, prof, run) or signed(run, take, prof, videos)


def check_video(run: Path, take: Path, prof: Any, videos: list[dict[str, str] | None], what: str) -> None:
    if not may_put(run, take, prof, videos):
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
