"""The Shorts to choose from and the ones chosen, for the studio and the command line (#1074).

Apart from ``rushes.shorts_choice``, which the stages use: this one reads the edit history, and a step is made again when
the code it imports changes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import edit_log
from .artifacts import read_artifact
from .pipeline import Ctx
from .shorts_choice import places, windows


def overview(ctx: Ctx) -> dict:
    """What the studio and ``rushes edits shorts`` show: the ``sentences`` where they play in the finished video, what is
    ``chosen`` (as ``shorts_choice.windows`` says it), whether the Shorts that were made are of another choice (``changed``), and
    ``off``: this style leaves the step out, so nothing chosen is made."""
    take = Path(ctx.take)
    known = (take / edit_log.LOG).exists() or (take / "edits.json").exists()
    choices = list(edit_log.document(edit_log.snapshot(take)).get("shorts") or []) if known else []
    out: dict[str, Any] = {"sentences": [], "chosen": [dict(c) for c in choices], "changed": False}
    out["off"] = "shorts" in (ctx.p("stages.skip") or [])
    made = ctx.o("shorts.json")
    done = read_artifact(made, "shorts", unwrap=False).get("chosen") or [] if made.is_file() else []
    out["changed"] = done != choices
    if ctx.w("edl.json").is_file() and ctx.w("sentences.json").is_file():
        edl, sents = read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("sentences.json"), "sentences")
        out["sentences"] = places(edl, sents)
        out["chosen"] = windows(choices, out["sentences"], sents)
    return out
