"""What the routed AI jobs did: the measured order of services, and each run's list of attempts in its report.

A leaf on purpose: ``pipeline`` needs it, and what ``pipeline`` imports is in the key of every stage. The routing itself
(``rushes.roles``) stays out of those keys."""

from __future__ import annotations

import json
from pathlib import Path

from .artifacts import read_artifact, write_artifact
from .util import jload, jsave

STAGE_JOBS = {
    "retakes": ("retakes",),
    "plan": ("plan", "ideas"),
    "package": ("package",),
    "thumbnails": ("concept", "judge"),
    "shorts": ("shorts",),
}

BENCHMARK = Path(__file__).parent / "data" / "job-order.json"


def measurements() -> dict:
    try:
        data = json.loads(BENCHMARK.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def recommendations() -> dict:
    return measurements().get("order", {})


def attempts(ctx) -> list[dict]:
    """Every attempt behind the current edit: this run's, and the earlier ones of jobs whose stage was cached now, so a
    re-run never hides what was sent. Kept in ``work/ai_jobs.json``."""
    rows = known(ctx)
    if rows or ctx.w("ai_jobs.json").exists():
        _save(ctx.w("ai_jobs.json"), rows)
    return rows


def _save(path: Path, rows: list[dict]) -> None:
    # An absent field on disk is reserved for old runs that never collected evidence.
    saved = [{"skills": [], **row} if row["outcome"] in USED and not row.get("legacy") else row for row in rows]
    jsave(path, saved)


def _kept(path: Path) -> list[dict]:
    rows = jload(path) if path.exists() else []
    for row in rows:
        if row["outcome"] in USED and "skills" not in row:
            row["legacy"] = True  # predates the evidence, unlike an explicit empty list
    return rows


def known(ctx) -> list[dict]:
    """The same list, only read. The questions of the storyboard this edit came from are part of it."""
    from .pipeline import load_state  # noqa: PLC0415

    now = ctx._shared.get("ai_jobs", [])
    asked = {a["job"] for a in now} | {"storyboard", "review"}
    if "copilot" not in ctx._shared:
        asked.update(("copilot", "critic"))
    ran = ctx._shared.get("ran", set())
    stages = load_state(ctx)["stages"]
    for stage, jobs in STAGE_JOBS.items():
        status = stages.get(stage, {}).get("status")
        if stage in ran or (status != "done" and (stages or ctx.p("llm.provider") == "none")):
            asked.update(jobs)
    before = [a for a in _kept(ctx.w("ai_jobs.json")) if a["job"] not in asked]
    before.extend(_kept(ctx.w("storyboard") / "work" / "ai_jobs.json"))
    return sorted([*before, *now], key=lambda a: a["job"])


def write_own(ctx) -> None:
    """The attempts of a storyboard, which has a work folder of its own: this making's only."""
    _save(ctx.w("ai_jobs.json"), ctx._shared.get("ai_jobs", []))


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
        _save(path, [*(a for a in old if a["job"] != "notes"), *notes])


USED = ("accepted", "sent", "replayed")  # outcomes whose reply went into the edit


def extracting(row: dict) -> bool:
    """Closed questions about a request carry no editorial guidance."""
    return row.get("job") == "notes" and row.get("request_field") in ("kind", "setting", "value", "pieces", "keep_only", "remove")


def without_skills(rows: list[dict]) -> list[str]:
    """The jobs a model did without the editing skills they have. It must be empty: ``skill_guides.select`` never lets
    such a request out."""
    from .skill_guides import JOBS, matches_assignment  # noqa: PLC0415

    bad = (
        a["job"]
        for a in rows
        if a["outcome"] in USED
        and JOBS.get(a["job"])
        and not extracting(a)
        and ("skills" in a or not a.get("legacy"))
        and not matches_assignment(a["job"], a.get("skills") or [])
    )
    return list(dict.fromkeys(bad))


def finish_report(ctx) -> list[str]:
    """Join parallel attempts after derivatives finish, even when QA itself was a cache hit. Returns the jobs that ran
    without their editing skills: the report then fails the tool proof."""
    rows = attempts(ctx)
    path = ctx.o("qa.json")
    if not path.exists():
        return []
    report = read_artifact(path, "qa")
    report.pop("copilot", None)
    if "copilot" in ctx._shared:
        report["copilot"] = ctx._shared["copilot"]
    left_out = getattr(ctx._shared.get("storyboard"), "left_out", None)
    report.setdefault("info", {}).pop("storyboard_left_out", None)
    if left_out:  # the check itself may be from an earlier run
        report["info"]["storyboard_left_out"] = left_out
    lost = without_skills(rows)
    if ctx.p("llm.routing") or "copilot" in report or any("skills" in row for row in rows):
        report["ai_jobs"] = rows
    else:
        report.pop("ai_jobs", None)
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
        if "failed_checks" in report:
            report["failed_checks"] = [c for c in report["failed_checks"] if c["id"] != "first_choice"]
    if not lost:
        return
    report["info"] = {**info, "skills": {"jobs": ", ".join(lost), "fix": SKILLS_FIX}}
    report["gates"] = {**report.get("gates", {}), "first_choice": False}
    into = report.setdefault("failed" if fails else "warned", [])
    if "first_choice" not in into:
        into.append("first_choice")
    report["pass"] = not report.get("failed")
    if fails and not any(c["id"] == "first_choice" for c in report.get("failed_checks", [])):
        from .toolreport import failed_check  # noqa: PLC0415 - its wording must not be in the key of every stage

        report.setdefault("failed_checks", []).extend(failed_check(report["info"]["skills"]))
