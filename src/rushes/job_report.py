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
    rows = known(ctx)
    jsave(ctx.w("ai_jobs.json"), rows)
    return rows


def _kept(path: Path) -> list[dict]:
    return jload(path) if path.exists() else []


def known(ctx) -> list[dict]:
    """The same list, only read. The questions of the storyboard this edit came from are part of it."""
    now = ctx._shared.get("ai_jobs", [])
    asked = {a["job"] for a in now}
    before = [a for a in _kept(ctx.w("ai_jobs.json")) if a["job"] not in asked]
    if board := _kept(ctx.w("storyboard") / "work" / "ai_jobs.json"):
        before = [a for a in before if a["job"] != "storyboard"] + board
    return sorted([*before, *now], key=lambda a: a["job"])


def write_own(ctx) -> None:
    """The attempts of a storyboard, which has a work folder of its own: this making's only."""
    jsave(ctx.w("ai_jobs.json"), ctx._shared.get("ai_jobs", []))


NOTES_MOST = 500  # attempts of a conversation that are kept, the newest


def keep_notes(ctx) -> None:
    """Add what a note or a message asked a model, outside any run. A conversation has many calls: each keeps its row."""
    rows = ctx._shared.get("ai_jobs", [])
    mine = [a for a in rows if a["job"] == "notes"]
    if mine:
        rows[:] = [a for a in rows if a["job"] != "notes"]
        path = ctx.w("ai_jobs.json")
        old = _kept(path)
        notes = [*(a for a in old if a["job"] == "notes"), *mine][-NOTES_MOST:]
        jsave(path, [*(a for a in old if a["job"] != "notes"), *notes])


USED = ("accepted", "sent", "replayed")  # outcomes whose reply went into the edit


def without_skills(rows: list[dict]) -> list[str]:
    """The jobs a model did without the editing skills they have. It must be empty: ``skill_guides.select`` never lets
    such a request out."""
    from .skill_guides import JOBS  # noqa: PLC0415

    bad = (
        a["job"]
        for a in rows
        if a["outcome"] in USED
        and JOBS.get(a["job"])
        and (not a.get("skills") or any(s.get("form") not in ("full", "short") for s in a["skills"]))
    )
    return list(dict.fromkeys(bad))


def finish_report(ctx) -> list[str]:
    """Join parallel attempts after derivatives finish, even when QA itself was a cache hit. Returns the jobs that ran
    without their editing skills: the report then fails the tool proof."""
    path = ctx.o("qa.json")
    if not path.exists():
        return []
    report = read_artifact(path, "qa")
    previous = report.pop("copilot", None)
    if "copilot" in ctx._shared:
        report["copilot"] = ctx._shared["copilot"]
    guided = any(a.get("skills") for a in [*report.get("ai_jobs", []), *known(ctx)])
    if ctx.p("llm.routing") or "copilot" in report or (guided and ctx.p("llm.provider") != "none"):
        report["ai_jobs"] = attempts(ctx)
    else:
        _only_notes(ctx.w("ai_jobs.json"))
        if report.pop("ai_jobs", None) is None and previous is None:
            return []
    lost = without_skills(report.get("ai_jobs", []))
    fails = bool(lost) and "first_choice" not in (ctx.p("qa.warn_only") or [])
    _prove(report, lost, fails)
    write_artifact(path, "qa", report)
    return lost if fails else []


SKILLS_FIX = "re-run it, so that the model gets the editing skills"


def _prove(report: dict, lost: list[str], fails: bool) -> None:
    """Put the jobs without skills into the gate ``first_choice`` of a finished report. QA itself may be cached, so what
    an earlier run put there is taken out first: a job that has its skills again must not stay failed."""
    info = report.get("info", {})
    if info.pop("skills", None) and "first_choice" not in info:
        report["gates"]["first_choice"] = True
        for key in ("failed", "warned"):
            report[key] = [g for g in report.get(key, []) if g != "first_choice"]
        report["pass"] = not report["failed"]
    if not lost:
        return
    report["info"] = {**info, "skills": {"jobs": ", ".join(lost), "fix": SKILLS_FIX}}
    report["gates"] = {**report.get("gates", {}), "first_choice": False}
    into = report.setdefault("failed" if fails else "warned", [])
    if "first_choice" not in into:
        into.append("first_choice")
    report["pass"] = not report.get("failed")


def _only_notes(path: Path) -> None:
    """No model works on the runs any more: what stays is the record of the conversations."""
    notes = [a for a in _kept(path) if a["job"] == "notes"]
    if notes:
        jsave(path, notes)
    else:
        path.unlink(missing_ok=True)
