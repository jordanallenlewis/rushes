"""What the cut tells the agent panel: everything it took out and why, each in the sentence every other place shows
(``rushes.why_cut``). It only tells: how the review pack is written is no reason to cut again, so this module is left out of the
fingerprints of the steps (``rushes.cache``)."""

from __future__ import annotations

from typing import Any

from . import review_pack


def say(ctx: Any, only: set[int] | None = None) -> None:
    """One ``decided`` event for each cut, in the order of the recording. ``only``: these sentences and nothing else."""
    said = review_pack.build(ctx.outdir, take=ctx.take, cuts_only=True)
    rows = [*said["removed"], *(t for t in said["trims"] if t["action"] == "cut")] if only is None else said["removed"]
    joins = {i: g["out0"] for g in said["gaps"] for i in g["of"]}
    for e in sorted(rows, key=lambda e: e["src0"]):
        if only is not None and e.get("sid") not in only:
            continue
        at = f" at {joins[e['id']]:.2f} s" if e["id"] in joins else ""
        ctx.events.decided(f"cut{at}", e["says"], chosen=e["text"] or "a part without words", decision_id=e["id"])
