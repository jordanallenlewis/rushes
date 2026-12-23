"""Which devices could have helped a run's long steps and did not, each with the reason.

Fast hardware that waits is a defect of Rushes or of its set-up, so the run says so by name instead of leaving it to a
utilisation figure nobody reads. Read from what the run already wrote: the stage records and ``work/utilization.json``.

Invariants:
- Every paired computer is named, with what it did or why it did nothing. Test: tests/test_idle.py::test_every_paired_computer_is_named
- A device is named only with a reason read from the run, never a guess. Test: tests/test_idle.py::test_each_idle_device_is_named_with_the_reason_the_run_recorded
"""

from __future__ import annotations

from typing import Any

LONG_S = 60.0  # shorter steps are not worth another device
BUSY_PCT = 50.0  # a paired GPU under this in the steady part of a step it worked for was waiting
FULL_CPU = 0.75  # share of this computer's threads in use from which it is the one that holds a step up
PAIRED_GPU, PAIRED_CPU = "the paired computer's graphics card", "the paired computer's processor"
ON_WORKER_GPU = ("transcribe", "matte", "skin", "bokeh")  # steps with an engine a worker's GPU runs
IN_PIECES = ("qa", "thumbnails", "render", "shorts")  # independent pieces of processor work that only run here so far


def _mean(row: dict, key: str) -> float | None:
    v = (row.get(f"{key}_steady") or row.get(key) or {}).get("mean")
    return float(v) if isinstance(v, (int, float)) else None


def _went(rec: dict) -> bool:
    return any(str(e.get("backend") or "").startswith("remote:") for e in rec.get("engines") or [])


def _reason_unused(rec: dict) -> str:
    """Why a step that could use the paired GPU ran here, in the words its record has."""
    for e in rec.get("fallbacks") or []:
        if str(e.get("from") or "").find("remote") >= 0:
            return str(e.get("error") or e.get("kind") or "it stopped answering")
    for e in rec.get("engines") or []:
        for n in e.get("notices") or []:
            if n.get("reason"):
                return str(n["reason"])
    return str((rec.get("shared") or {}).get("why") or "the run did not record why")


def find(state: dict[str, dict], utilization: dict, desc: dict, paired: bool) -> list[dict[str, Any]]:
    """``state``: the stage records of this run; ``desc``: `rushes.devices.describe`; ``paired``: a worker is set up."""
    rows = utilization.get("stages") or {}
    out: list[dict[str, Any]] = []

    def add(step: str, device: str, seconds: float, why: str, busy: float | None = None) -> None:
        out.append({"step": step, "device": device, "seconds": round(seconds, 1), "busy_pct": busy, "why": why})

    long_ = {s: r for s, r in rows.items() if float(r.get("duration_s") or 0) >= LONG_S and s in state}
    for step, row in long_.items():
        rec, secs = state[step], float(row["duration_s"])
        cpu, threads = _mean(row, "cpu_busy_cores"), int(row.get("allotted_cores") or 0)
        full = cpu is not None and threads > 0 and cpu >= FULL_CPU * threads
        if paired and step in ON_WORKER_GPU:
            busy = _mean(row, "remote_gpu_busy_pct")
            if not _went(rec):
                add(step, PAIRED_GPU, secs, _reason_unused(rec))
            elif busy is not None and busy < BUSY_PCT:
                why = "this computer's processor, which prepares and finishes the pieces, was at its limit"
                add(step, PAIRED_GPU, secs, why if full else "it waited for pieces from this computer", round(busy, 1))
        if paired and step in IN_PIECES:
            add(step, PAIRED_CPU, secs, "Rushes cannot hand pieces of this step to another computer yet")
        finished = next((e["finished"] for e in rec.get("engines") or [] if isinstance(e.get("finished"), dict)), None)
        if paired and step == "matte" and _went(rec) and not (finished or {}).get("worker"):
            why = "it was never free while a piece waited" if finished else "it is switched off or runs an older Rushes"
            add(step, PAIRED_CPU, secs, why)
    here = [(s, float(r["duration_s"])) for s, r in long_.items() if s in ON_WORKER_GPU and not _went(state[s])]
    for g in desc.get("gpus") or []:
        if here and not g.get("usable") and g.get("why"):
            name = g["kind"] if g["name"] == g["kind"] else f"{g['kind']}: {g['name']}"
            add(", ".join(s for s, _ in here), name, sum(t for _, t in here), str(g["why"]).rstrip("."))
    return out


TOO_SLOW = "too_slow"
CACHED = "already_made"
NO_WORK = "no_work"


def _unused(step: str, rec: dict, row: dict) -> dict[str, Any]:
    """Why a computer that could take pieces of ``step`` made none."""
    fell = next((f for f in rec.get("fallbacks") or [] if str(f.get("from") or "").find("remote") >= 0), None)
    if fell is not None:
        return {"code": "stopped", "why": f"{step} moved to another device ({fell.get('error') or fell.get('kind')})", "fix": ""}
    cache = rec.get("range_cache") or {}
    if cache.get("hits") and not cache.get("misses"):
        return {"code": CACHED, "why": "every piece was ready from an earlier run", "fix": ""}
    return {"code": TOO_SLOW, "why": f"{row['name']} would have finished a piece after the others were through", "fix": ""}


def computers(state: dict[str, dict], paired: list[dict[str, str]]) -> list[dict[str, Any]]:
    """For every computer in ``paired`` (``id``, ``name``): ``did``, the steps it worked for with its pieces, frames and
    seconds, and ``idle``, the steps it could have helped with a ``code``, the ``why`` and the ``fix`` (and ``models``)
    that `rushes.engines.remote.left_out` recorded. ``state``: the stage records of this run (``mesh``)."""
    out = []
    for c in paired:
        did, idle, name = [], [], c["name"]
        for step, rec in state.items():
            row = (rec.get("mesh") or {}).get(c["id"])
            if not row:
                continue
            name = row.get("name") or name
            made = {e: n for e, n in (row.get("engines") or {}).items() if n.get("pieces")}
            for engine, n in made.items():
                did.append({"step": step, "engine": engine, **n})
            for engine, why in (row.get("left_out") or {}).items():
                idle.append({"step": step, "engine": engine, **why})
            if not made and not row.get("left_out"):
                idle.append({"step": step, "engine": next(iter(row.get("engines") or {}), ""), **_unused(step, rec, row)})
        if not did and not idle:
            idle.append({"step": "", "engine": "", "code": NO_WORK, "why": "no step of this run had work for it", "fix": ""})
        out.append({"id": c["id"], "name": name, "did": did, "idle": idle})
    return out


def computer_lines(rows: list[dict[str, Any]]) -> list[str]:
    out = []
    for r in rows:
        parts = [f"{d['step']} {d['pieces']} piece(s), {d['frames']} frames" for d in r["did"]]
        for i in r["idle"]:
            where = f"idle during {i['step']}: " if i["step"] else "idle: "
            parts.append(where + i["why"] + (f" ({i['fix']})" if i.get("fix") else ""))
        out.append(f"{r['name']}: " + "; ".join(parts))
    return out


def lines(rows: list[dict[str, Any]]) -> list[str]:
    def one(r: dict[str, Any]) -> str:
        busy = f" ({r['busy_pct']:g} % busy)" if r.get("busy_pct") is not None else ""
        return f"idle: {r['device']}{busy} during {r['step']}: {r['why']}"

    return [one(r) for r in rows]
