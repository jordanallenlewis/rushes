"""On-demand Hardware page readings. No sampler runs between requests."""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

from .. import devices, utilization
from ..engines import remote
from ..profiles import name_problem
from . import guard


def _row(key: str, values: dict, state: str = "ready") -> dict:
    row = {"id": key, "state": state, "doing": None, "since": None}
    for k in ("used_mib", "total_mib", "util", "temp_c"):
        v = values.get(k)
        row[k] = v if type(v) in (int, float) and 0 <= v < 2**53 and (k != "util" or v <= 100) else None
    return row


def _workers(rows: list[dict]) -> dict[str, str]:
    machines: dict[str, list[str]] = {}
    try:
        configs = remote.configs_from_env()
    except OSError:
        configs = remote.paired_configs()
    for cfg in configs:
        key = f"paired-{cfg.worker_id}" if cfg.worker_id else "worker"
        try:
            h = remote.Client(cfg).live_health()
            data = h.get("meters", {})
            state = "busy" if h.get("busy") else "ready"
            backends = sorted({b for e in h["engines"].values() for b in e.get("backends", []) if b != "cpu"})
            # The environment worker has one row. Paired workers have a row per backend.
            for b in (backends if cfg.worker_id else backends[:1]) or ["cpu"]:
                device = f"{key}-{b}" if cfg.worker_id else key
                rows.append(_row(device, data.get(b, {}), state))
                machines.setdefault(h.get("machine", ""), []).append(device)
            # A graphics worker also reports the host processor. It adds a meter, not a second graphics lane.
            if cfg.worker_id and backends and "cpu" in data:
                rows.append(_row(f"{key}-cpu", data["cpu"], state))
        except remote.WorkerBusy:
            rows.append(_row(key, {}, "busy"))
        except (remote.EngineError, OSError, KeyError, TypeError, AttributeError, ValueError):
            rows.append(_row(key, {}, "offline"))
    # Schedules identify remote lanes only by machine. Never guess between matching devices.
    return {name: ids[0] for name, ids in machines.items() if name and len(ids) == 1}


def _read(root: Path, path: str) -> dict:
    try:
        with os.fdopen(guard.open_beneath(root, path), "rb") as f:
            return json.loads(f.read(4 << 20))
    except (guard.Refused, OSError, ValueError, RecursionError):
        return {}


def _jobs(root: Path, machines: dict[str, str]) -> dict[str, list]:
    jobs: dict[str, list] = {}
    for run in root.glob("*/_rushes/*"):
        take = run.parent.parent.name
        if not guard.safe_name(take, spaces=True) or name_problem(run.name) is not None:
            continue
        prefix = run.relative_to(root).as_posix()
        try:
            sched = _read(root, f"{prefix}/work/schedule.json").get("stages", {})
            if not sched:
                continue
            state = _read(root, f"{prefix}/state.json").get("stages", {})
            for name, s, rec in devices.completed(sched, state):
                lane = s.get("lane", "cpu")
                if name in devices.EXPORT_STEPS:
                    doc = _read(root, f"{prefix}/out/{'master' if name == 'render' else 'shorts'}.json")
                    where = (doc.get("encoder") or {}).get("where") if isinstance(doc, dict) else None
                    lane = "remote:" + where.removeprefix("remote:") if where else devices._encoder_accel(doc) or "cpu"
                key = machines.get(lane[7:]) if lane.startswith("remote:") else devices.meter_id(lane.removeprefix("gpu:"))
                seconds = float(rec.get("secs") or s["end"] - s["start"])
                ended = float(s.get("end") or s["start"] + seconds)
                if key and math.isfinite(ended) and math.isfinite(seconds):
                    jobs.setdefault(key, []).append({"what": name, "project": take, "seconds": seconds, "ended": ended})
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            continue  # an incomplete or damaged run must not blank the meters
    return {k: sorted(v, key=lambda j: j["ended"], reverse=True)[:10] for k, v in jobs.items()}


def sample(root: Path) -> dict:
    rows = [_row(k, v) for k, v in utilization.meters().items()]
    machines = _workers(rows)
    return {"at": time.time(), "devices": rows, "jobs": _jobs(root, machines)}
