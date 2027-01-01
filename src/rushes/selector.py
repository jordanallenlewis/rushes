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
from .direct.select import MAX_LABELS, select
from .direct.select.signals import TICK_S, bridge, sections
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


TARGET_BAND = 0.9  # with cut.selector_target_s: each section keeps between this share of its runtime share and all of it


def estimated_runtime(sents: list[dict], kept: set[int], max_pause: float) -> tuple[float, float]:
    """(speech seconds, estimated edit seconds) of the kept sentences: their own time plus each pause between two kept
    neighbours, tightened to ``max_pause`` as the cut does."""
    rows = sorted((s for s in sents if s["id"] in kept), key=lambda s: float(s["t0"]))
    speech = sum(max(0.0, float(s["t1"]) - float(s["t0"])) for s in rows)
    pauses = sum(min(max(0.0, float(b["t0"]) - float(a["t1"])), max_pause) for a, b in zip(rows, rows[1:]))
    return speech, speech + pauses


def windowed(secs: list, sents: list[dict], baseline: set[int], target_s: float, max_pause: float) -> list:
    """The sections with a runtime window that brings the edit to about ``target_s`` (``cut.selector_target_s``): the
    target is turned into speech time at the baseline's speech-to-runtime ratio and shared out over the sections by
    their length, each kept between ``TARGET_BAND`` of its share and its share. A baseline already under the target
    gets no window."""
    from dataclasses import replace  # noqa: PLC0415

    speech, runtime = estimated_runtime(sents, baseline, max_pause)
    if runtime <= target_s or speech <= 0:
        return secs
    want = speech * target_s / runtime  # speech seconds the target leaves room for
    total = sum(u.ticks for sec in secs for u in sec.units) or 1
    out = []
    for sec in secs:
        share = sum(u.ticks for u in sec.units) / total
        hi = max(1, round(want * share / TICK_S))
        out.append(replace(sec, min_ticks=round(hi * TARGET_BAND), max_ticks=hi))
    return out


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

    target = float(ctx.p("cut.selector_target_s", 0) or 0)
    max_pause = float(ctx.p("cut.max_pause", 0.9))

    def choose(baseline: set[int]) -> set[int]:
        secs = sections(
            sents, baseline, salience=salience, keep=keep_ids, chapter_starts={int(c["id"]) for c in chapters}, density=density
        )
        if target > 0:
            secs = windowed(secs, sents, baseline, target, max_pause)
        from .native.exact import pick, select_sections  # noqa: PLC0415

        chosen["sel"] = pick("select_sections", lambda: select_sections(secs, max_labels=MAX_LABELS), lambda: select(secs))
        return set(chosen["sel"].drop_sentences)

    baseline, drops, kept = bridge(ids, run_decide, choose)
    inputs = {
        "transcript": _digest([[s["id"], s["t0"], s["t1"], s.get("text", "")] for s in sents]),
        "policy": _digest({"selector": "earned-value", "density": density, **({"target_s": target} if target > 0 else {})}),
        "edits": _digest({k: v for k in ("cut", "keep", "keep_trims", "cold_open") if (v := ctx.edits().get(k))}),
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
