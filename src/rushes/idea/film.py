"""From the script to the storyboard, and from the approved storyboard to the video, its vertical cut and a still.

Nothing here edits or renders. ``board`` brings the recordings in line with the script and makes the storyboard
(``rushes.storyboard.propose``); ``film`` starts ``rushes run`` as a command of its own, once per shape, and takes the still out
of a finished drawing.

Invariants:
- No pictures or speech before the script passes its checks. Test: tests/test_idea_pictures.py::test_missing_files_stop_the_script_before_any_picture_is_made
- Nothing is rendered before the storyboard is approved.
  Test: tests/test_idea_film.py::test_nothing_heavy_before_the_plan_is_good
- A full studio build also makes the still and vertical cut. Test: tests/test_serve_idea.py::test_building_an_approved_idea_also_makes_the_still_and_vertical_cut
- The vertical cut follows the storyboard that was approved, part by part, or it waits.
  Test: tests/test_idea_film.py::test_the_vertical_cut_is_what_was_approved
- The recordings do not change under a run. Test: tests/test_idea_faults.py::test_the_lines_stay_while_a_film_is_made
- The level says where it stops. Test: tests/test_idea_film.py::test_the_level_says_where_it_stops
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

from .. import agent_rights, origin
from ..cache import EditsLock, atomic_write
from ..contract import RushesError
from ..util import log
from . import pictures, script, speak

LEVELS = ("hands-off", "guided", "hands-on")
STOPS = {"hands-on": "script", "guided": "storyboard", "hands-off": "film"}
STILL = "still.png"


def joins(prof: Any) -> bool:
    """Whether a style joins the recordings of the lines."""
    import fnmatch  # noqa: PLC0415

    return fnmatch.fnmatch(script.FILES.format(script.STEP), str(prof.get("ingest.clips") or ""))


def fits(prof: Any) -> None:
    """Only a style that joins the recordings of the lines makes a video of them."""
    if not joins(prof):
        raise RushesError(
            "usage", f"The style {prof.name} is for recordings, not for a video from an idea.",
            fix='use the style idea, or one of your own with extends = "idea"',
        )  # fmt: skip


def level_of(prof: Any, asked: str | None) -> str:
    return asked or str(prof.get("review.level") or "") or "guided"


def take_level(take: Path, run: Path, prof: Any, level: str) -> None:
    """Remember who approves the storyboard of this project: a person, or nobody (hands-off)."""
    from ..storyboard import approve  # noqa: PLC0415

    if level == "hands-off":
        agent_rights.check(run, "leave the approval of the storyboard out")
        approve.remember(take, prof.name, "auto")
        return
    # an agent that stops for the storyboard asks for itself: the project stays its own, unless the person said otherwise
    approve.remember(take, prof.name, "ask", own=origin.guarded())


def board(take: Path, run: Path, prof: Any, tell: Callable[..., None] = lambda kind, **data: None) -> dict:
    """The recordings and the storyboard of the script as it is now."""
    from ..pipeline import Ctx  # noqa: PLC0415
    from ..storyboard import propose, scripted  # noqa: PLC0415

    doc = script.load(take)
    ctx = Ctx(take=take, outdir=run / "work" / "storyboard", profile=prof)
    with _nobody_films(take):
        script.refuse(doc, take, str(ctx.p("transcribe.language", "en")))
        got = pictures.make(ctx, doc)
        made = speak.make(ctx, doc, tell)
        scripted.keep(take, doc)
    notices = [*got["notices"], *made["notices"]]
    maker = propose.Maker(take, prof, run, tell)
    if maker.script is not None and notices:  # the page shows them with the storyboard
        maker.script["note"] = " ".join(filter(None, [maker.script.get("note"), *notices]))
    shown = maker.make(model=False)
    _newest(take, run, prof)
    notices += _forget(take, run, prof, doc)
    return {**made, "pictures": got["made"], "notices": notices, "board": shown}


@contextlib.contextmanager
def _nobody_films(take: Path) -> Generator[None]:
    """The recordings stay as they are while a video is made of them, and no video starts while they are being made."""
    lock = EditsLock(take, shared=False)
    try:
        lock.__enter__()
    except RushesError as e:
        if e.kind != "locked":
            raise
        raise RushesError(
            "locked", "A video of this project is being made right now, and it needs the lines as they are.",
            fix="wait for it to finish, then try again. Your script is saved.",
        ) from None  # fmt: skip
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _forget(take: Path, run: Path, prof: Any, doc: dict) -> list[str]:
    """Edits that hang on the words or the times of a line go when it says something else or is said by somebody else. What the
    edits were made on is written down after that, so a stop in between forgets nothing."""
    from ..storyboard import steer  # noqa: PLC0415

    ledger, p = speak.Ledger(take), take / speak.OWN / "edited.json"
    now = {str(ln["n"]): [ln["say"], ledger.heard(ln["n"])] for ln in doc["lines"]}
    try:
        was = dict(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        was = {}
    other = {script.FILES.format(int(n)) for n, x in now.items() if n in was and was[n] != x}
    names = steer.forget_words(take, run, prof, other) if other else []
    with atomic_write(p) as tmp:
        tmp.write_text(json.dumps(now, ensure_ascii=False), encoding="utf-8")
    if not names:
        return []
    who = "These lines are" if len(names) > 1 else "This line is"
    return [f"{who} said anew, so a new start, end or changed large words were taken back: {', '.join(f'“{n}”' for n in names)}."]


def _newest(take: Path, run: Path, prof: Any) -> None:
    """Edits made on an earlier storyboard go on with this one: the recordings the earlier one shows are not there any more."""
    from ..storyboard import steer  # noqa: PLC0415

    table = steer.Table(take, run, prof)
    if table.rev != table.newest:
        steer.change(take, run, prof, [{"do": "use_newest"}])


# ----------------------------------------------------------------------------------------------------------- the video
def _run(take: Path, prof: Any, flags: list[str]) -> dict:
    """``rushes run`` as a command of its own; its result, or the reason it stopped."""
    argv = [sys.executable, "-m", "rushes", "run", str(take), "--profile", prof.name, *flags, "--json"]
    done = subprocess.run(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, encoding="utf-8", check=False, env=os.environ
    )
    try:
        env = json.loads(done.stdout)
    except ValueError:
        env = {}
    if env.get("ok"):
        return env
    error = env.get("error") or {}
    raise RushesError(
        error.get("kind") or "stage_failed", str(error.get("message") or f"the run in {prof.name} ended with code {done.returncode}"),
        stage=error.get("stage"), fix=error.get("fix") or f"rushes run {take} --profile {prof.name}",
    )  # fmt: skip


def ready(take: Path, run: Path, prof: Any) -> None:
    """Stop here while the script, its recordings or the storyboard wait for something."""
    from ..pipeline import Ctx  # noqa: PLC0415
    from ..storyboard import approve, scripted  # noqa: PLC0415

    doc, where = script.load(take), f"{take} --profile {prof.name}"
    ctx = Ctx(take=take, outdir=run, profile=prof)
    script.refuse(doc, take, str(ctx.p("transcribe.language", "en")))
    got = approve.current(take, run, prof.name)
    if got is None or not scripted.shown(take, doc, got[0]) or not speak.current(ctx, doc):
        why = (
            "There is no storyboard yet."
            if got is None
            else "The script or a recording of it changed since its storyboard was made."
        )
        raise RushesError("gate_failed", why, fix=f"rushes idea make {where}")
    if approve.mode_of(ctx) == "auto":
        return  # hands-off: the run approves it
    board_, _, entries, said, _ = got
    state = approve.state(run, board_, entries, said)["state"]
    if state != "approved":
        why = "changed after it was approved" if state == "changed" else "is waiting for your approval"
        raise RushesError(
            "gate_failed", f"The storyboard {why}. Nothing heavy starts before that.",
            fix=f"look at it in the studio, or `rushes storyboard view {where}`, then `rushes storyboard approve {where}`",
        )  # fmt: skip


def film(take: Path, run: Path, prof: Any, tall: Any = None, flags: list[str] | None = None) -> dict:
    """The video of the approved storyboard. ``tall``: the style of its vertical cut, or None for none."""
    flags = flags or []
    ready(take, run, prof)
    _run(take, prof, flags)
    return finish(take, run, prof, tall, flags)


def finish(take: Path, run: Path, prof: Any, tall: Any, flags: list[str]) -> dict:
    """Make the still and vertical cut after the main run succeeds."""
    out: dict[str, Any] = {"video": str(run / "out" / "master.mp4"), "vertical": None, "still": None, "notices": []}
    if (still := make_still(run)) is not None:
        out["still"] = str(still)
    if tall is None:
        out["notices"].append(f"There is no style {prof.name}-tall, so no vertical cut was made.")
        return out
    side = run.with_name(tall.name)
    if why := follow(take, run, prof, side, tall):
        out["notices"].append(why)
        return out
    _run(take, tall, flags)
    out["vertical"] = str(side / "out" / "master.mp4")
    return out


def follow(take: Path, run: Path, prof: Any, side: Path, tall: Any) -> str:
    """Give the vertical cut the approval of the storyboard it is another shape of; "" or why it has to wait."""
    from ..storyboard import approve, propose  # noqa: PLC0415

    propose.Maker(take, tall, side).make(model=False)
    approved, got = approve.load(run), approve.current(take, side, tall.name)
    if approved is None or got is None:
        return "The vertical cut waits: the storyboard is not approved."
    doc, _, entries, said, _ = got
    mine = [(p["id"], p["rev"]) for p in approve.parts_of(doc, entries, said)]
    if mine != [(p["id"], p["rev"]) for p in approved["parts"]]:
        where = f"{take} --profile {tall.name}"
        return f"The vertical cut is not the storyboard you approved. Look at it: rushes storyboard view {where}"
    approve.approve(take, side, tall.name, by=str(approved["by"]), profile=tall)
    return ""


def make_still(run: Path) -> Path | None:
    """``out/still.png``: the last picture of one drawing, from its own layer, so that no caption lies on it: the one that says
    most of the title's words, then the richest. Without a drawing: the video where its last large words stand."""
    from ..media import count_frames  # noqa: PLC0415

    def read(name: str) -> dict:
        try:
            return json.loads((run / "work" / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    rows = [s for s in read("scenes.json").get("scenes") or [] if (run / str(s.get("clip"))).is_file()]
    dst = run / "out" / STILL
    if rows:
        from ..scenes import say  # noqa: PLC0415

        told = lambda text: {say.single(say.bare(w)) for w in str(text).split() if len(w) > 3}  # noqa: E731
        try:
            title = told(json.loads((run / "storyboard.json").read_text(encoding="utf-8")).get("title"))
        except (OSError, ValueError, AttributeError):
            title = set()
        best = max(rows, key=lambda s: (len(title & told(s.get("text"))), len(s.get("changes") or []), -s["f0"]))
        src = run / best["clip"]
        frame = max(0, count_frames(src) - 2)
    else:
        src, blocks = run / "out" / "master.mp4", read("type.json").get("groups") or []
        n = count_frames(src)
        frame = min(max(0, n - 2), max((int(b["f1"]) - 8 for b in blocks), default=n // 2))
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(src),
        "-vf",
        f"select=eq(n\\,{frame})",
        "-frames:v",
        "1",
        str(dst),
    ]
    done = subprocess.run(cmd, capture_output=True, check=False)
    if done.returncode or not dst.is_file():
        log(f"idea: no still was made ({done.stderr.decode(errors='replace')[-200:]})")
        return None
    if rows and best.get("style") == "icons":
        _centred(dst)
    return dst


def _centred(picture: Path) -> None:
    """Move a drawing on its plain ground to the middle: the video keeps room for captions below it, a still has none."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    with Image.open(picture) as im:
        a = np.asarray(im.convert("RGB"))
    drawn = np.flatnonzero((np.abs(a.astype(np.int16) - a[0, 0].astype(np.int16)).max(axis=2) > 12).any(axis=1))
    if not len(drawn):
        return
    down = (a.shape[0] - 1 - drawn[-1] - drawn[0]) // 2
    out = np.empty_like(a)
    out[:] = a[0, 0]
    out[drawn[0] + down : drawn[-1] + 1 + down] = a[drawn[0] : drawn[-1] + 1]
    Image.fromarray(out).save(picture)


def by_whom() -> str:
    return origin.AGENT if origin.who() == origin.AGENT else origin.PERSON
