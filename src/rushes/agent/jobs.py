"""Long tool calls in the background: start one, ask how far it is, pause, resume or stop it (``rushes_progress``,
``rushes_job``).

A job is an ordinary tool call (``tools.call_tool``) in a thread of the server, with the run's event stream written to a
private file. Progress is read from that file and is names of steps, states and numbers only: the messages of a step can
quote the recording. The result of an ended job is the envelope ``call_tool`` returned, checked like any other.

Invariants:
- Progress never holds a message of the run. Test: tests/test_agent_jobs.py::test_progress_holds_only_steps_and_numbers
- A job ends with the server. Test: tests/test_agent_jobs.py::test_a_job_ends_with_the_server
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import jsonschema

from ..contract import RushesError, envelope
from . import procs, studio_tools, tools

STOP_S = procs.GRACE_S + 4.0  # a stop answers when the run is over, so the next call finds the project free
TIMEOUT_S = 24 * 3600.0  # a job may stand paused over night
KEEP = 50


@dataclass
class Job:
    id: str
    tool: str
    args: dict
    events: Path
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    state: str = "running"  # running | paused | done | waits for sign-off | failed | stopped
    proc: Any = None
    result: tuple[dict, str] | None = None  # the envelope and the text beside it
    lock: threading.Lock = field(default_factory=threading.Lock)


def _steps(path: Path) -> dict:
    """Where the event stream stands: the steps under way and how many are over."""
    from ..pipeline import STAGE_NAMES  # noqa: PLC0415

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    of, over, now = 0, set(), {}
    pictures = None
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue  # the last line may be half written
        kind, name = e.get("type"), e.get("stage")
        if kind == "run_start":
            of, over, now = len(e.get("stages") or []), set(), {}
        elif kind == "storyboard" and e.get("step") == "picture":
            if isinstance(e.get("versions"), int) and isinstance(e.get("now"), int):
                current = {"step": "picture"}
                if isinstance(e.get("share"), (int, float)):
                    current["part_done"] = round(e["share"], 2)
                ended = e.get("state") in ("done", "stopped", "failed")
                count = e.get("finished") if isinstance(e.get("finished"), int) else max(0, e["now"] - 1)
                pictures = {"steps_done": count, "steps": e["versions"], "now": [] if ended else [current]}
        elif name not in STAGE_NAMES:
            continue
        elif kind == "start":
            now[name] = {"step": name}
        elif kind == "progress" and name in now:
            got = {"part_done": e.get("fraction"), "seconds_left": e.get("eta_s")}
            now[name] |= {k: round(float(v), 2) for k, v in got.items() if isinstance(v, (int, float))}
        elif kind in ("done", "error"):
            now.pop(name, None)
            over.add(name)
        elif kind == "held":  # it waits for a person: neither under way nor over
            now.pop(name, None)
    return pictures or {"steps_done": len(over), "steps": of, "now": list(now.values())}


class Jobs:
    def __init__(self, root: Path, beside: Callable[[str, dict, dict], str]) -> None:
        """``beside(tool, args, envelope)``: the text the server adds to a result."""
        self.root, self.beside = root, beside
        self._jobs: dict[str, Job] = {}
        self._folder: Path | None = None
        self._lock = threading.Lock()

    def start(self, tool: str, args: dict) -> dict:
        """Start the call; its arguments are checked now, so a wrong one is an answer and not a job."""
        a = {k: v for k, v in args.items() if k != "background"}
        tools.checked_args(tool, a, self.root)
        with self._lock:
            if self._folder is None:
                self._folder = Path(tempfile.mkdtemp(prefix="rushes-jobs-"))
            job_id = f"job-{len(self._jobs) + 1}"
            job = self._jobs[job_id] = Job(job_id, tool, a, self._folder / f"{job_id}.ndjson")
            for old in [j for j in self._jobs.values() if j.ended is not None][:-KEEP]:
                old.result = None  # the numbering goes on; only the newest results stay in memory
        threading.Thread(target=self._work, args=(job,), daemon=True, name=job_id).start()
        return self.view(job) | {"follow": f"rushes_progress with job {job_id}"}

    def _work(self, job: Job) -> None:
        def started(p: Any) -> None:
            with job.lock:
                job.proc = p
                if job.state == "stopped":  # stopped before its process was there
                    threading.Thread(target=procs.stop_group, args=(p,), daemon=True).start()

        # a draft has steps of its own and streams none: its view is the state and the time
        extra = () if job.args.get("tier") == "draft" else (f"--events={job.events}",)
        try:
            env = tools.call_tool(job.tool, job.args, root=self.root, timeout=TIMEOUT_S, on_start=started, extra=extra)
            text = self.beside(job.tool, job.args, env)
        except Exception as e:  # noqa: BLE001 - whatever it was, the job is over: nobody may wait for it for ever
            error = RushesError("internal", f"it could not be run ({type(e).__name__})", fix="run the same command in a terminal")
            env, text = envelope(job.tool, False, {}, error), ""
        with job.lock:
            job.result, job.ended = (env, text), time.monotonic()
            if job.state != "stopped":
                held = "held" in ((env.get("data") or {}).get("stages") or {}).values()
                job.state = "done" if env.get("ok") else "waits for sign-off" if held else "failed"

    def view(self, job: Job) -> dict:
        return {
            "job": job.id, "tool": job.tool, "take": job.args.get("take"), "state": job.state,
            "seconds": round((job.ended or time.monotonic()) - job.started, 1), **_steps(job.events),
        }  # fmt: skip

    def views(self) -> list[dict]:
        return [self.view(j) for j in list(self._jobs.values())[-KEEP:]]

    def started(self, job_id: str) -> tuple[str, dict]:
        """The tool and the arguments of a job, as the agent gave them."""
        return self._jobs[job_id].tool, dict(self._jobs[job_id].args)

    def _get(self, job_id: str) -> Job:
        if job_id not in self._jobs:
            have = ", ".join(list(self._jobs)[-5:])
            fix = (
                f"the runs of this connection are {have}"
                if self._jobs
                else "no run was started in this connection: start one with background"
            )
            raise RushesError("usage", f"there is no job {job_id[:100]!r} in this connection", fix=fix)
        return self._jobs[job_id]

    def progress(self, job_id: str | None = None, wait: float = 0) -> tuple[dict, str]:
        """``({jobs} or one job with its ``result`` once it ended, the text beside that result)``."""
        if job_id is None:
            return {"jobs": self.views()}, ""
        job, until = self._get(job_id), time.monotonic() + wait
        first = job.state
        while job.ended is None and time.monotonic() < until and job.state == first:
            time.sleep(0.25)
        out = self.view(job)
        if job.ended is None:
            return out, ""
        if job.result is None:
            return out | {"result": None}, ""
        return out | {"result": job.result[0]}, job.result[1]

    def control(self, job_id: str, do: str) -> dict:
        job = self._get(job_id)
        with job.lock:
            if job.ended is not None or job.state == "stopped":
                raise RushesError(
                    "usage", f"{job_id} is over ({job.state})", fix="read its result with rushes_progress, or start a new run"
                )
            if do == "stop":
                job.state = "stopped"
                if job.proc is not None:
                    threading.Thread(target=procs.stop_group, args=(job.proc,), daemon=True).start()
            elif job.proc is None:
                raise RushesError("usage", f"{job_id} is just starting", fix="try again in a second")
            elif not procs.hold(job.proc, do == "pause"):  # pragma: no cover - Windows
                raise RushesError("usage", "a run cannot be paused on Windows", fix="stop it: finished steps are kept")
            else:
                job.state = "paused" if do == "pause" else "running"
        if do == "stop":
            until = time.monotonic() + STOP_S
            while job.ended is None and time.monotonic() < until:
                time.sleep(0.1)
        return self.view(job)

    def call(self, tool: str, args: dict) -> tuple[dict, str]:
        """One of the two server tools: its data and the text beside it."""
        try:
            jsonschema.validate(args, studio_tools.SERVER_TOOLS[tool]["inputSchema"])
        except jsonschema.ValidationError as e:
            fix = tools.takes(tool, studio_tools.SERVER_TOOLS[tool]["inputSchema"])
            raise RushesError("usage", f"{tool}: {e.message[:400]}", fix=fix) from None
        if tool == "rushes_job":
            return self.control(args["job"], args["do"]), ""
        return self.progress(args.get("job"), float(args.get("wait", 0)))

    def close(self) -> None:
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
