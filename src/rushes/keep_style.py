"""Keep the choices from a finished video as my style (``rushes keep``; the studio's "Keep any of this for your next
video?").

When a finished video is accepted, the person is asked once what of it they want next time. The proposals come from
the rules of ``rushes profile learn`` (``rushes.style_learn``), read on this one video; they are checked, locked and
written like every other profile proposal (``rushes.profile_proposal``), so the old profile goes into its history.

Accepted means: the video is made, its checks passed, and cut, look and package are signed off for the stages as they
last ran (``rushes.signoff``).

Invariants:

- Only what the person decided (``by`` = ``person`` in the run's log, ``rushes.origin``) and what is still in
  ``edits.json``. The last one to set a value decides whose it is. An edit with no known author is not offered.
- Nothing about this video's subject: a setting is offered only when its value is on or off, a number, or one of a
  closed list of words (``general``). Text, lists, a track's name and what belongs to one recording or one computer
  never are. An edit of one shot (a move, a card's length) counts only when it was made on ``REPEATS`` of them.
- Nothing is written without an answer. Closing the question writes no profile. Either way it is not asked again for
  this video; ``question`` still answers when it is opened later.
- A locked key is not offered. A built-in profile is never written: the answer names a new profile.
- What is written names neither the take nor the video.
- An agent session cannot answer.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from . import origin, profile_proposal, signoff, style_learn, style_rules, style_say
from .artifacts import read_artifact, write_artifact
from .contract import RushesError
from .decision_id import digest
from .review_pack import canon
from .util import jload

FILE = "keep.json"
ANSWERS = ("always", "video", "again")
REPEATS = style_learn.MIN_TAKES  # the same edit on this many shots is how they want it, not a fix of one shot
PROVENANCE = "you kept this from a finished video"
OF_THE_RECORDING = ("ingest", "rushes", "hardware")  # the files of one recording, or this computer
MUSIC = ("auto", "none")  # sound.music also takes the name of one track
# Sections whose settings a picture can show; whether it does is measured on the frames themselves (``picture``).
VISIBLE = ("captions", "picture", "bokeh", "skin", "matte", "camoverlay", "graphics", "moves", "chapters", "layout", "screen")
SCENES = 9  # moments looked at for the one that shows the change best
SHOWS = 0.0015  # the least share of the picture that must look clearly different
HEIGHT = 540
DIR = "work/keep"


# ------------------------------------------------------------------------------------------------ what counts
def general(key: str, value: Any) -> bool:
    """Whether ``key = value`` says something about how videos are made, and can hold nothing of this one."""
    from .schema import SPEC  # noqa: PLC0415

    sec, _, name = key.partition(".")
    if sec in OF_THE_RECORDING or name not in (SPEC.get(sec) or {}):
        return False
    if key == "sound.music":
        return value in MUSIC
    kind, _text, extra = SPEC[sec][name]
    kinds = kind if isinstance(kind, list) else [kind]
    if isinstance(value, dict):  # how one kind of transition looks: a style and a length
        return sec == "transitions"
    if isinstance(value, bool):
        return "boolean" in kinds
    if isinstance(value, (int, float)):
        return bool({"number", "integer"} & set(kinds))
    return isinstance(value, str) and value in (extra.get("enum") or ())


def _read(path: Path, name: str) -> dict:
    return read_artifact(path, name) if path.is_file() else {}


def _settings(edits: dict, log: dict, made_with: dict) -> dict[str, Any]:
    """The per-take values in use that the person set: whoever last set the value ``edits.json`` holds now. A value
    applied after the last run (``made_with``, the values that run recorded) is not in the finished video yet."""
    rows = log.get("settings") or []
    out = {}
    for key, value in (edits.get("profile") or {}).items():
        if made_with and made_with.get(key) != value:
            continue
        last = next((r for r in reversed(rows) if r["key"] == key and r["value"] == value), None)
        if last and last.get("by") == origin.PERSON and general(key, value):
            out[key] = value
    return out


def _shots(edits: dict, log: dict) -> list[dict]:
    """The person's edits of single shots that are still in place, each counted once, of a kind made on at least
    ``REPEATS`` shots."""
    seen: set[str] = set()
    kinds: dict[tuple, int] = {}
    found = []
    for row in reversed(log.get("applied") or []):
        for c in row.get("changes") or []:
            v, items = c.get("value"), edits.get(c["path"])
            if c["path"] not in ("moves", "graphics", "transitions") or not isinstance(v, dict) or not isinstance(items, list):
                continue
            shot = canon([c["path"], {k: x for k, x in v.items() if k in ("kind", "t", "sid", "k", "end", "join", "insert")}])
            if shot in seen or not any(v.items() <= item.items() for item in items if isinstance(item, dict)):
                continue
            seen.add(shot)  # the newest edit of a shot is the one that counts, whoever made it
            if row.get("by") != origin.PERSON:
                continue
            if c["path"] == "transitions":
                what = (c["path"], "layout" if v["join"].startswith("layout") else v["join"], v["style"])
            else:
                what = (c["path"], v.get("kind") if c["path"] == "moves" else "hold" in v, bool(v.get("hide")))
            kinds[what] = kinds.get(what, 0) + 1
            found.append((what, {**row, "changes": [c]}))
    return [row for what, row in reversed(found) if kinds[what] >= REPEATS]


def _height(ctx: Any) -> int | None:
    """The height of this video in pixels, so a size reads as what was seen."""
    try:
        made = jload(Path(ctx.outdir) / "out" / "master.json").get("height")
    except (OSError, ValueError):
        made = None
    return int(made) if isinstance(made, int) and made > 0 else None


def _words(prof: Any, row: dict, which: str, height: int | None) -> str:
    key, pair = row["key"], [row["current"], row["proposed"]]
    if key.startswith("transitions.") and isinstance(row[which], dict):
        return style_say.join_words(key, row[which], prof)
    height = None if key == "captions.position" else height  # beside its name, the height is a share of the frame
    exact = len({style_say.value(key, v, height=height) for v in pair}) == 1
    return style_say.value(key, row[which], height=height, exact=exact)


def _repeated(ctx: Any, prof: Any) -> dict[str, dict]:
    """key -> the row ``rushes profile learn`` has for it, where this video is one of those that showed it."""
    take = Path(ctx.take)
    d = style_learn.propose(prof, style_learn.find_takes(take.parent, prof.name))
    return {
        r["key"]: r for r in [*d["rows"], *d["blocked_by_lock"]] if r["rule"] != "answer" and take.name in r["evidence"]["takes"]
    }


def _why(row: dict) -> str:
    if row["rule"] == "profile":
        return "You set this while editing"
    n = len(row["evidence"]["decisions"])
    if row["rule"] == "transitions":
        return f"You changed {n} of these transitions"
    return f"You took out {n} of these moves" if row["rule"] == "moves" else f"You changed how long {n} cards stay"


# ------------------------------------------------------------------------------------------------ the question
def finished(ctx: Any) -> bool:
    """The video is made and its checks passed."""
    from .pipeline import load_state  # noqa: PLC0415

    stages = load_state(ctx)["stages"]
    done = all((stages.get(n) or {}).get("status") in ("done", "skipped") for n in ("render", "qa"))
    return done and (Path(ctx.outdir) / "out" / "master.mp4").is_file()


def _own(prof: Any) -> bool:
    try:
        return bool(profile_proposal.target(prof))
    except RushesError:
        return False


def question(ctx: Any, prof: Any) -> dict:
    """What the person could keep from this finished video, in plain words; writes nothing. ``prof`` is the profile
    without the take's own values. ``ask``: it is time to ask (accepted, something to keep, not answered or closed)."""
    run = Path(ctx.outdir)
    if not finished(ctx):
        raise RushesError(
            "usage",
            f"there is no finished video in {run}",
            fix=f"finish it first: rushes run {signoff.where(ctx)}",
        )
    edits = _read(Path(ctx.take) / "edits.json", "edits")
    log = _read(run / "feedback_log.json", "feedback_log")
    made_with = jload(run / "state.json").get("profile_values") or {}  # as written: load_state puts today's values there
    record = {"take": Path(ctx.take).name, "profile": _settings(edits, log, made_with), "log": _shots(edits, log)}
    found, _invalid = style_learn.changes_for(prof, [record], 1, 0.0)
    again = _repeated(ctx, prof)
    found += [r for k, r in again.items() if k not in {x["key"] for x in found} and general(k, r["proposed"])]
    height = _height(ctx)
    rows, blocked = profile_proposal.locked(prof, style_rules.explained(prof, found, height=height))
    before = _read(run / FILE, "keep")
    given = before.get("answers") or {}
    for r in rows:
        r |= {"was": _words(prof, r, "current", height), "now": _words(prof, r, "proposed", height), "why": _why(r)}
        if (seen := again.get(r["key"])) is not None:
            r["repeated"] = {"times": len(seen["evidence"]["takes"]), "of": seen["evidence"]["of"]}
            r["why"] = "You made this change in {times} of {of} videos with this style".format(**r["repeated"])
        del r["evidence"]  # names the take
        old = given.get(r["key"]) or {}
        r["answer"] = old.get("answer") if old.get("value") == r["proposed"] else None
    accepted = not signoff.holding(ctx)
    shown = [r["key"] for r in rows if r["key"].partition(".")[0] in VISIBLE]
    return {
        "profile": prof.name,
        "own": _own(prof),
        "copy_name": free_name(prof),
        "accepted": accepted,
        "answered": bool(before),
        "ask": bool(rows) and accepted and not before,
        "rev": digest([prof.name, [[r["key"], r["current"], r["proposed"]] for r in rows]])[:16],
        "rows": rows,
        "blocked_by_lock": [r["key"] for r in blocked],
        "locked": [{"key": r["key"], "label": r["label"], "says": r["says"]} for r in blocked],
        "picture": bool(shown and _before(run, edits, shown)),
    }


def _taken(name: str, folder: Path) -> bool:
    from . import profiles as P  # noqa: PLC0415

    try:
        P.find(name, [str(folder)])
    except P.ProfileError:
        return False
    return True


def _folder(prof: Any) -> Path:
    """Where a new profile goes: beside the person's own one (its ``extends`` resolves there), else their folder."""
    from .profile_builder import user_profiles_dir  # noqa: PLC0415

    return Path(prof.path).resolve().parent if _own(prof) else user_profiles_dir()


def free_name(prof: Any) -> str:
    base = prof.name if prof.name.startswith("my-") else f"my-{prof.name}"
    name, n = base, 1
    while _taken(name, _folder(prof)):
        n += 1
        name = f"{base}-{n}"
    return name


# ------------------------------------------------------------------------------------------------ the answer
def _check(q: dict, choices: dict[str, str], rev: str | None) -> None:
    if rev is not None and rev != q["rev"]:
        raise RushesError("usage", "the choices changed since they were shown", fix="look at them again, then answer")
    offered = {r["key"] for r in q["rows"]}
    if bad := sorted(set(choices) - offered):
        raise RushesError(
            "usage",
            f"not offered: {', '.join(bad)}",
            fix="answer the keys of rushes keep: " + (", ".join(sorted(offered)) or "none"),
        )
    if bad := sorted(k for k, v in choices.items() if v not in ANSWERS):
        raise RushesError("usage", f"{', '.join(bad)}: the answer is always, video or again", fix="pick one of the three")


def new_profile(prof: Any, name: str) -> Any:
    """An empty profile ``name`` that builds on ``prof``. Refuses a name that exists anywhere profiles are looked for."""
    from . import profiles as P  # noqa: PLC0415
    from .profile_builder import profile_slug  # noqa: PLC0415

    slug, folder = profile_slug(name), _folder(prof)
    if _taken(slug, folder):
        raise RushesError("usage", f"there is already a profile named {slug}", fix="choose another name")
    path = P.new(slug, prof.name, folder)
    return P.load(str(path), [str(folder)])


def answer(
    ctx: Any,
    prof: Any,
    choices: dict[str, str],
    *,
    name: str | None = None,
    rev: str | None = None,
    close: bool = False,
) -> dict:
    """Record the answers (``{key: always | video | again}``; a row left out is ``again``) and write the ``always``
    rows into the profile in use, or into a new one called ``name``. ``close``: answer nothing. Returns ``{profile,
    file, written, undo, answers}``; ``undo`` is the version in the profile's history from before this."""
    from . import profile_history  # noqa: PLC0415
    from .cache import RunLock  # noqa: PLC0415
    from .util import now  # noqa: PLC0415

    if origin.guarded():
        raise RushesError("usage", "an agent session cannot choose what you keep", fix="answer it yourself: rushes keep")
    if close and choices:
        raise RushesError("usage", "closing the question answers nothing", fix="drop --close, or drop the answers")
    run = Path(ctx.outdir)
    with RunLock(run):
        q = question(ctx, prof)
        _check(q, choices, rev)
        rows = [r for r in q["rows"] if choices.get(r["key"]) == "always"]
        out: dict[str, Any] = {"profile": prof.name, "file": None, "written": [], "undo": None}
        if name is not None and not rows:
            raise RushesError("usage", "a new profile needs a choice to keep", fix="answer always for one of them")
        if rows:
            if name is None and not q["own"]:
                raise RushesError(
                    "usage",
                    f"{prof.name} is built in, so it is not changed",
                    fix=f"save a copy under a name of your own: --as {q['copy_name']}",
                )
            to = prof if name is None else new_profile(prof, name)
            try:
                path = profile_proposal.write(to, rows, provenance=PROVENANCE, reason="kept from a finished video")
            except BaseException:
                if name is not None:
                    Path(to.path).unlink(missing_ok=True)
                raise
            out |= {"profile": to.name, "file": str(path), "written": [r["key"] for r in rows]}
            if name is None:
                out["undo"] = len(profile_history.versions(path))
        kept = (_read(run / FILE, "keep").get("answers") or {}) if close else {}
        for r in [] if close else q["rows"]:
            a = choices.get(r["key"], "again")
            kept[r["key"]] = {"answer": a, "value": r["proposed"], **({"profile": out["profile"]} if a == "always" else {})}
        write_artifact(run / FILE, "keep", {"at": now(), "answers": kept})
        if said := [r["key"] for r in q["rows"] if r.get("repeated") and choices.get(r["key"]) in ("always", "video")]:
            from .profiles import load  # noqa: PLC0415

            fresh = load(str(prof.path)) if out["written"] and name is None else prof
            style_learn.settle(fresh, style_learn.find_takes(Path(ctx.take).parent, prof.name), said)
    return {**out, "answers": {k: v["answer"] for k, v in kept.items()}}


# ------------------------------------------------------------------------------------------------ before and after
def _before(run: Path, edits: dict, shown: list[str]) -> Path | None:
    """The newest kept version of the video from before any of these choices (its own ``edits.json`` says so; the
    clock is too coarse), or None."""
    from . import history  # noqa: PLC0415

    now = edits.get("profile") or {}
    lists = {k.partition(".")[0] for k in shown if k not in now}  # made shot by shot: graphics, moves
    for v in reversed(history.versions(run)):
        folder = run / v["version"]
        if not (folder / "out" / "master.mp4").is_file():
            continue
        then = _read(folder / "edits.json", "edits")
        old = then.get("profile") or {}
        if all(old.get(k) != now[k] for k in shown if k in now) and all(then.get(s) != edits.get(s) for s in lists):
            return folder / "out"
    return None


def _moments(run: Path, before: Path) -> list[tuple[float, float]]:
    """``(before, now)`` times that show the same moment in both videos: the same time when the length is the same,
    else the middle of a caption both of them hold. Neither (the cut changed and nobody speaks): none."""
    import pysubs2  # noqa: PLC0415

    from .media import duration  # noqa: PLC0415

    def cues(out: Path) -> dict[str, float]:
        srt = out / "captions.srt"
        if not srt.is_file():
            return {}
        rows = [
            (" ".join(e.plaintext.split()).lower(), (e.start + e.end) / 2000) for e in pysubs2.load(str(srt), encoding="utf-8")
        ]
        said = [t for t, _ in rows]
        return {t: at for t, at in rows if said.count(t) == 1}

    a, b = cues(before), cues(run / "out")
    d0, d1 = duration(before / "master.mp4"), duration(run / "out" / "master.mp4")
    if abs(d0 - d1) < 0.1:
        spread = [d1 * (i + 0.5) / SCENES for i in range(SCENES)]
        spoken = sorted(b.values())
        return [(t, t) for t in [*spoken[:: max(1, len(spoken) // SCENES)][:SCENES], *spread]]
    both = [(a[t], b[t]) for t in b if t in a]
    return both[:: max(1, len(both) // SCENES)][:SCENES]


def picture(ctx: Any, prof: Any) -> dict | None:
    """One scene of this video before and after the choices: ``{t, before, after}`` with two run-relative pictures
    (``work/keep``), from the version kept before the first choice and the finished video. The moment where the two
    differ most; None when no such version is kept or no picture shows a difference."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    from .cache import atomic_write  # noqa: PLC0415
    from .serve.media import frame_png  # noqa: PLC0415

    run = Path(ctx.outdir)
    shown = [r["key"] for r in question(ctx, prof)["rows"] if r["key"].partition(".")[0] in VISIBLE]
    was = _before(run, _read(Path(ctx.take) / "edits.json", "edits"), shown) if shown else None
    if was is None:
        return None
    is_now = run / "out"
    st = (is_now / "master.mp4").stat()
    key = digest([was.relative_to(run).as_posix(), st.st_size, st.st_mtime_ns])[:12]
    for made in (run / DIR).glob(f"{key}-*-after.png"):  # found before, for the same two videos
        old = made.with_name(made.name.replace("-after", "-before"))
        if old.is_file():
            at_ms = int(made.name.split("-")[1])
            return {"t": at_ms / 1000, "before": f"{DIR}/{old.name}", "after": f"{DIR}/{made.name}"}

    def grey(video: Path, t: float) -> Any:
        image = Image.open(io.BytesIO(frame_png(video, t, 180))).convert("L").resize((320, 180))
        return np.asarray(image, dtype=np.int16)

    best, at = 0.0, None
    for t0, t1 in _moments(run, was):
        try:
            share = float((abs(grey(was / "master.mp4", t0) - grey(is_now / "master.mp4", t1)) > 32).mean())
        except RushesError:
            continue  # a moment past the last frame
        if share > best:
            best, at = share, (t0, t1)
    if at is None or best < SHOWS:
        return None
    out: dict[str, Any] = {"t": round(at[1], 3)}
    for view, video, t in (("before", was, at[0]), ("after", is_now, at[1])):
        rel = f"{DIR}/{key}-{round(at[1] * 1000)}-{view}.png"
        (run / rel).parent.mkdir(parents=True, exist_ok=True)
        with atomic_write(run / rel) as tmp:
            Path(tmp).write_bytes(frame_png(video / "master.mp4", t, HEIGHT))
        out[view] = rel
    return out


def text_report(d: dict) -> str:
    """The question for a terminal, or for the output of a command that only lists it."""
    if not d["rows"]:
        return "nothing to keep: you changed no setting in this video that would fit another one"
    lines = ["Keep any of this for your next video?"]
    lines += [
        f"  {n}. {r['says']}. {r['why']}." + "".join(f" {c['says']}" for c in r["conflicts"]) for n, r in enumerate(d["rows"], 1)
    ]
    if p := d.get("scene"):
        lines.append(f"  One scene before and after: {p['before']}  {p['after']}")
    return "\n".join(lines)
