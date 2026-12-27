"""The Shorts to choose from and the ones chosen, for the studio and the command line (#1074).

Apart from ``rushes.shorts_choice``, which the stages use: this one reads the edit history, and a step is made again when
the code it imports changes."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import edit_log
from .artifacts import read_artifact
from .contract import RushesError
from .pipeline import Ctx
from .shorts_choice import edited_words, places, windows
from .util import cut_mark


def _read(path: Path, name: str, kind: type, **how: bool) -> Any:
    """A file a run made, as a ``kind``; an empty one without it. A damaged one counts as not made: the next run makes it again, and a choice
    that is saved already is no error."""
    try:
        doc = read_artifact(path, name, **how)
    except (OSError, ValueError, KeyError, RushesError):
        return kind()
    return doc if isinstance(doc, kind) else kind()


def overview(ctx: Ctx) -> dict:
    """What the studio and ``rushes edits shorts`` show: the ``sentences`` where they play in the finished video, what is
    ``chosen`` (as ``shorts_choice.windows`` says it), whether the Shorts that were made are of another choice or another cut
    (``changed``: the next run makes them again), and ``off``: this style leaves the step out, so nothing chosen is made."""
    take = Path(ctx.take)
    known = (take / edit_log.LOG).exists() or (take / "edits.json").exists()
    choices = list(edit_log.document(edit_log.snapshot(take)).get("shorts") or []) if known else []
    out: dict[str, Any] = {"sentences": [], "chosen": [dict(c) for c in choices], "changed": False}
    out["off"] = not ctx.shorts_enabled or "shorts" in (ctx.p("stages.skip") or [])
    made = ctx.o("shorts.json")
    done = _read(made, "shorts", dict, unwrap=False)
    out["changed"] = (done.get("chosen") or []) != choices or (made.is_file() and not done)
    edl, sents = _read(ctx.w("edl.json"), "edl", dict), _read(ctx.w("sentences.json"), "sentences", list)
    if edl and sents:
        try:
            words = edited_words(ctx.w("words.json").parent, edl)
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RushesError):
            out["message"] = "Rushes could not read the words of this cut."
            return out
        out["sentences"] = places(edl, sents, words)
        out["chosen"] = windows(choices, out["sentences"], sents)
        if choices and not out["changed"]:
            items = done.get("items") or []
            cut_hash = cut_mark(edl)
            out["changed"] = any(i.get("cut_hash") != cut_hash for i in items) or _passages(items) != _passages(
                c for c in out["chosen"] if "t0" in c
            )
    return out


def _passages(rows: Iterable[dict]) -> list[tuple]:
    return [(r.get("from"), r.get("to"), r.get("t0"), r.get("t1")) for r in rows]
