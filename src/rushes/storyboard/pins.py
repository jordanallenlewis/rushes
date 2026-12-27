"""What the approved storyboard asks of one step, and what the step says it did (#849).

The gate writes ``work/pins/<step>.json`` (``rushes.pins/1``) once the storyboard is settled: one row per thing asked, with
a ``key`` that names it. The step reads its own file, does it, and writes ``work/followed/<step>.json``
(``rushes.followed/1``): one row per key, ``followed``, ``adjusted`` or ``not_possible``, the last two with a reason in plain
words. Without an approved storyboard neither file exists and a step's inputs, key and work are what they were.

Invariants:
- What a step does not record is a fault, never silence. Test: tests/test_storyboard_check.py::test_an_ignored_part_is_found
- A step's pins are among its inputs only while they exist. Test: tests/test_storyboard_bind.py::test_pins_change_only_the_steps_they_are_for
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..artifacts import read_artifact, write_artifact
from ..util import jsonable

if TYPE_CHECKING:
    from ..pipeline import Ctx

DIR, DONE = "pins", "followed"
STATES = ("followed", "adjusted", "not_possible")
FILE = "storyboard.json"  # the approved storyboard, in the run folder


def run_folder(ctx: Ctx) -> Path:
    """The run folder; for the draft, which works in a folder of its own inside it, the run it is a draft of."""
    out = Path(ctx.outdir)
    return out.parent.parent if (out.name, out.parent.name) == ("draft", "work") else out


def approved_by_somebody(ctx: Ctx) -> bool:
    """Somebody looked at the approved storyboard: it was not only the profile."""
    p = run_folder(ctx) / FILE
    return p.is_file() and read_artifact(p, "storyboard_approved").get("by") not in (None, "profile")


def places(ingest: dict) -> dict[str, float]:
    """Recording name -> what to add to its own time to get take time, for every recording the take is made of."""
    offsets = ingest.get("offsets") or {}
    out = {Path(ingest[r]).name: -float(offsets.get(r) or 0.0) for r in ("audio_file", "cam", "main") if ingest.get(r)}
    out |= {name: out[Path(ingest[r]).name] for r, name in (ingest.get("originals") or {}).items() if ingest.get(r)}
    if ingest.get("clips"):
        out |= {c["file"]: float(c["t0"]) + out[Path(ingest["main"]).name] for c in ingest["clips"]}
    return out


def shown_without_words(ctx: Ctx, add: dict[str, float]) -> list[tuple[float, float]]:
    """The stretches without words that somebody saw in the storyboard they approved, on the take's clock: a loud moment, or
    speech nobody understood. Those that are not in it were left out knowingly. ``add``: recording -> its place in the take
    (``places``)."""
    if not approved_by_somebody(ctx):
        return []
    rows = read_artifact(run_folder(ctx) / FILE, "storyboard_approved").get("without_words") or {}
    return [(a + add[name], b + add[name]) for name, spans in rows.items() if name in add for a, b in spans]


def path(work: Path, step: str) -> Path:
    return Path(work) / DIR / f"{step}.json"


def asks(ctx: Ctx, step: str) -> list[dict]:
    """What the approved storyboard asks of ``step``, or [] when it asks nothing or nothing was approved."""
    p = path(ctx.work, step)
    return read_artifact(p, "pins")["asks"] if p.is_file() else []


def on_disk(work: Path) -> dict[str, list[dict]]:
    """Step -> what the approved storyboard asks of it, as the last run wrote it."""
    return {p.stem: read_artifact(p, "pins")["asks"] for p in sorted((Path(work) / DIR).glob("*.json"))}


def record(ctx: Ctx, step: str, rows: list[dict]) -> None:
    """Say what was done with every ask. Without rows an older record goes."""
    p = Path(ctx.work) / DONE / f"{step}.json"
    if rows:
        p.parent.mkdir(parents=True, exist_ok=True)
        write_artifact(p, "followed", {"step": step, "rows": rows})
    else:
        p.unlink(missing_ok=True)


def row(ask: dict, state: str = "followed", why: str = "", **more: Any) -> dict:
    """One answer. ``more``: what the check on the finished files needs to look at (times on the output clock)."""
    if state not in STATES or (state != "followed") != bool(why):
        raise ValueError(f"{ask['key']}: {state!r} needs a reason exactly when it is not 'followed'")
    return {"key": ask["key"], "id": ask.get("id", ""), "state": state, "why": why, **more}


def write(work: Path, wanted: dict[str, list[dict]]) -> None:
    """The pins of every step, each file rewritten only when what it asks changed (its content keys the step)."""
    folder = Path(work) / DIR
    if folder.is_dir():
        for p in folder.glob("*.json"):
            if not wanted.get(p.stem):
                p.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()
    for step, rows in wanted.items():
        if not rows:
            continue
        p = folder / f"{step}.json"
        try:
            if p.is_file() and read_artifact(p, "pins")["asks"] == jsonable(rows):
                continue
        except Exception:  # noqa: BLE001 - an unreadable one is written again
            pass
        folder.mkdir(parents=True, exist_ok=True)
        write_artifact(p, "pins", {"step": step, "asks": rows})
