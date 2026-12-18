"""The opt-in earned-value selector in the cut (``cut.selector = "earned-value"``, words engine only).

The selector chooses drops only from the frozen baseline (today's kept set, after every edge pass and privacy drop);
its drops go in before user keeps, the edge passes re-run, and the result is intersected with the baseline
(``rushes.direct.select.signals.bridge``, INV-49). ``work/selection.json`` records the drop set and the digests of
what it was computed from. The screen-tutorial profile ignores the flag until the cut knows screen-state dependencies.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from .artifacts import read_artifact, write_artifact
from .direct.select import select
from .direct.select.signals import bridge, sections
from .util import log

if TYPE_CHECKING:
    from .pipeline import Ctx

VERSION = "1"
NOT_FOR = ("screen-tutorial",)  # profiles (or profiles extending them) that never use the selector yet


def _digest(x: object) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


def enabled(ctx: Ctx, engine: str) -> bool:
    if ctx.p("cut.selector", "off") != "earned-value" or engine != "words":
        return False
    chain = {ctx.profile.name, *(p.stem for p in ctx.profile.chain)}
    if chain & set(NOT_FOR):
        log("cut: cut.selector is ignored for screen recordings until the cut knows what is on screen")
        return False
    return True


def apply(
    ctx: Ctx,
    sents: list[dict],
    cut: set[int],
    warn_edges: list[str],
    decide: Callable[[set[int]], tuple[set[int], list[str]]],
    keep_ids: set[int],
) -> tuple[set[int], list[str]]:
    """The cut set and edge warnings with the selector's drops applied against the baseline ``cut``."""
    ids = {s["id"] for s in sents}
    sal_p, plan_p = ctx.w("salience.json"), ctx.w("plan.json")
    salience = read_artifact(sal_p, "salience")["sentences"] if sal_p.exists() else []
    chapters = read_artifact(plan_p, "plan").get("chapters", []) if plan_p.exists() else []
    density = float(ctx.p("cut.selector_density", 0.015))
    warns: list[str] = warn_edges
    chosen: dict = {}

    def run_decide(selected: set[int]) -> set[int]:
        nonlocal warns
        if not selected:
            return cut  # the baseline was already decided
        c, warns = decide(selected)
        return c

    def choose(baseline: set[int]) -> set[int]:
        secs = sections(
            sents, baseline, salience=salience, keep=keep_ids, chapter_starts={int(c["id"]) for c in chapters}, density=density
        )
        chosen["sel"] = select(secs)
        return set(chosen["sel"].drop_sentences)

    baseline, drops, kept = bridge(ids, run_decide, choose)
    inputs = {
        "transcript": _digest([[s["id"], s["t0"], s["t1"], s.get("text", "")] for s in sents]),
        "policy": _digest({"selector": "earned-value", "density": density}),
        "edits": _digest(ctx.edits()),
        "salience": _digest(salience),
        "selector": VERSION,
    }
    write_artifact(ctx.w("selection.json"), "selection", {**chosen["sel"].to_json(), "inputs": inputs})
    log(
        f"cut: earned-value selector dropped {len(baseline - kept)} of {len(baseline)} kept sentences "
        f"({len(drops)} chosen; {sorted(baseline - kept)[:20]})"
    )
    if baseline - kept:
        ctx.events.decided(
            "earned-value selection",
            f"dropped sentences {sorted(baseline - kept)}: their earned value did not pay for their screen time",
            chosen=sorted(baseline - kept),
            rejected=["keep every sentence of the baseline"],
            confidence=1.0,
        )
    return ids - kept, warns
