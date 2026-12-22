"""What the routed AI jobs did: the measured order of services, and each run's list of attempts in its report.

A leaf on purpose: ``pipeline`` needs it, and what ``pipeline`` imports is in the key of every stage. The routing itself
(``rushes.roles``) stays out of those keys."""

from __future__ import annotations

import json
from pathlib import Path

from .artifacts import read_artifact, write_artifact
from .util import jload, jsave

BENCHMARK = Path(__file__).parent / "data" / "job-order.json"


def measurements() -> dict:
    try:
        data = json.loads(BENCHMARK.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def recommendations() -> dict:
    return measurements().get("order", {})


def attempts(ctx) -> list[dict]:
    """Every attempt behind the current edit: this run's, and the earlier ones of jobs whose stage was cached now, so a
    re-run never hides what was sent. Kept in ``work/ai_jobs.json``."""
    path = ctx.w("ai_jobs.json")
    now = ctx._shared.get("ai_jobs", [])
    asked = {a["job"] for a in now}
    before = [a for a in jload(path) if a["job"] not in asked] if path.exists() else []
    rows = sorted([*before, *now], key=lambda a: a["job"])
    jsave(path, rows)
    return rows


def finish_report(ctx) -> None:
    """Join parallel attempts after derivatives finish, even when QA itself was a cache hit."""
    path = ctx.o("qa.json")
    if not path.exists():
        return
    report = read_artifact(path, "qa")
    previous = report.pop("copilot", None)
    if "copilot" in ctx._shared:
        report["copilot"] = ctx._shared["copilot"]
    guided = any(a.get("skills") for a in [*report.get("ai_jobs", []), *ctx._shared.get("ai_jobs", [])])
    if ctx.p("llm.routing") or "copilot" in report or (guided and ctx.p("llm.provider") != "none"):
        report["ai_jobs"] = attempts(ctx)
    else:
        ctx.w("ai_jobs.json").unlink(missing_ok=True)
        if report.pop("ai_jobs", None) is None and previous is None:
            return
    write_artifact(path, "qa", report)
