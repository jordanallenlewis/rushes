"""Which devices could have helped a run's long steps and did not, each with the reason.

Fast hardware that waits is a defect of Rushes or of its set-up, so the run says so by name instead of leaving it to a
utilisation figure nobody reads. Read from what the run already wrote: the stage records and ``work/utilization.json``.

Invariants:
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


def lines(rows: list[dict[str, Any]]) -> list[str]:
    def one(r: dict[str, Any]) -> str:
        busy = f" ({r['busy_pct']:g} % busy)" if r.get("busy_pct") is not None else ""
        return f"idle: {r['device']}{busy} during {r['step']}: {r['why']}"

    return [one(r) for r in rows]
