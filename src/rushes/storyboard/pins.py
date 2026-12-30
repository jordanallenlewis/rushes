"""What the approved storyboard asks of one step, and what the step says it did (#849).

The gate writes ``work/pins/<step>.json`` (``rushes.pins/1``) once the storyboard is settled: one row per thing asked, with
a ``key`` that names it. The step reads its own file, does it, and writes ``work/followed/<step>.json``
(``rushes.followed/1``): one row per key, with the reason in plain words where it could not. Whether it is as approved is
judged from what was made (``check``), never from this. Without an approved storyboard neither file exists and a step's inputs, key and work are what they were.

Invariants:
- An approved item gets one second try, over all steps of making it. Test: tests/test_approved_drawing.py::test_a_recovered_source_probe_leaves_no_extra_draw_attempt
- What a step does not record is a fault, never silence. Test: tests/test_storyboard_check.py::test_an_ignored_part_is_found
- A step's pins are among its inputs only while they exist. Test: tests/test_storyboard_bind.py::test_pins_change_only_the_steps_they_are_for
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping, Set
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from ..artifacts import read_artifact, write_artifact
from ..decision_id import decision_key
from ..util import jsonable, log

if TYPE_CHECKING:
    from ..pipeline import Ctx

DIR, DONE = "pins", "followed"
WAITED = "it was not made, because something before it could not be made"
FILE = "storyboard.json"  # the approved storyboard, in the run folder


# What an item of a part is: its kind, its file or words, and its moment. Nothing here depends on its neighbours.
_OWN = ("kind", "file", "from", "start", "t", "at", "text", "sub", "heard", "write", "title", "scene")


def identity(part: dict, kind: str, item: dict | None = None) -> str:
    """The name of one approved thing, the same in every file of a run and in edits.json."""
    if item is not None:
        kind = decision_key(kind, [[k, jsonable(item[k])] for k in _OWN if item.get(k)])
    return f"{part['id']}/{kind}"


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
    if p.is_file() and (asks := _read(p)):
        return asks
    if (run_folder(ctx) / FILE).is_file():
        bind = _by_name("bind")
        approved = read_artifact(run_folder(ctx) / FILE, "storyboard_approved")
        bind.require({step: bind.items(approved).get(step, {})}, {})
    return []


def _by_name(module: str) -> Any:
    """A module of the gate. It says whether a step may start and what is missing, and changes nothing a step makes, so it is
    not among the imports that key the results of every step: a new version of it does not cut a video again."""
    return importlib.import_module(f".{module}", __package__)


def _read(p: Path) -> list[dict]:
    doc = read_artifact(p, "pins")
    return doc["asks"] if doc["step"] == p.stem else []


def on_disk(work: Path) -> dict[str, list[dict]]:
    """Step -> what the approved storyboard asks of it, as the last run wrote it."""
    return {p.stem: _read(p) for p in sorted((Path(work) / DIR).glob("*.json"))}


def record(
    ctx: Ctx, step: str, asks: list[dict], why: Mapping[str, str] = MappingProxyType({}), made: Set[str] | None = None,
    more: Mapping[str, dict] = MappingProxyType({}), broken: Set[str] = frozenset(),
) -> None:  # fmt: skip
    """Say of every ask why it is not as approved, or nothing. ``made``: what is there; anything else waited for something
    before it. ``more``: key -> what a person has to know (``note``), or the check. ``broken``: keys a missing file or a failed
    tool is the reason for; any other reason is the step's own rule. Without asks an older record goes."""
    p = Path(ctx.work) / DONE / f"{step}.json"
    if not asks:
        p.unlink(missing_ok=True)
        return
    rows = []
    for a in asks:
        key = a["key"]
        gone = why.get(key) or ("" if made is None or key == "only" or key in made else WAITED)
        row = {"key": key, "id": a.get("id", ""), "why": gone, **more.get(key, {})}
        rows.append(row | ({"broken": True} if gone and key in broken else {}))
    p.parent.mkdir(parents=True, exist_ok=True)
    write_artifact(p, "followed", {"step": step, "rows": rows})


class Impossible(Exception):
    """Why an approved item cannot be made, in plain words."""


class Making:
    """One second try for the whole making of each approved item, whatever step of it failed: reading its source, drawing,
    trimming or counting its frames. Raises ``Impossible`` when that is used up, or when no second try can help."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx, self.again = ctx, set()

    def __call__(self, key: str | None, make: Callable[[], Any], why: str, at: float | None = None) -> Any:
        """``make()``, which starts from nothing each time. ``key``: the approved item, None for anything else, which gets no
        second try. ``why``: what to say when the failure has no words for people."""
        from ..engines.ports import EngineError  # noqa: PLC0415

        while True:
            try:
                return make()
            except Exception as exc:
                said = exc.message if isinstance(exc, EngineError) else why
                kind = getattr(exc, "kind", "")
                if not key or isinstance(exc, Impossible) or self.ctx._shared.get("cancelled") or "cancelled" in said:
                    raise
                if kind in ("protocol", "bad_input") or not getattr(exc, "fallback", True):
                    raise
                log(f"{key}: {said} ({type(exc).__name__}: {str(exc)[:200]})")
                if key in self.again or kind == "unavailable":
                    raise Impossible(said) from exc
            self.again.add(key)
            self.ctx.events.notice("warning", f"{said.rstrip('.')}. Trying it once more.", video_t=at)


def write(work: Path, wanted: dict[str, list[dict]], approved: dict | None = None) -> None:
    """The pins of every step, each file rewritten only when what it asks changed (its content keys the step)."""
    folder = Path(work) / DIR
    stamp = folder / ".approval"
    if folder.is_dir():
        if not wanted:
            stamp.unlink(missing_ok=True)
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
            if p.is_file() and _read(p) == jsonable(rows):
                continue
        except Exception:  # noqa: BLE001 - an unreadable one is written again
            pass
        folder.mkdir(parents=True, exist_ok=True)
        write_artifact(p, "pins", {"step": step, "asks": rows})
    if wanted and folder.is_dir():
        from ..cache import atomic_write

        approve = _by_name("approve")
        # Bind the whole set last. A changed title must not invalidate the cut's cache key.
        board = approved or approve.load(work.parent)
        if board:
            rev = approve.said_rev(board)
            if not stamp.is_file() or stamp.read_text(encoding="utf-8") != rev:
                with atomic_write(stamp) as tmp:
                    tmp.write_text(rev, encoding="utf-8")
