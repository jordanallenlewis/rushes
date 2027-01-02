"""Re-run a Nightly, Fresh install or Desktop release run when its only failures are hosted jobs that never got a runner.

GitHub sometimes cancels a hosted job (the macOS legs, most often) with "The job was not acquired by Runner of type
hosted even after multiple attempts". The tests never ran, so the run says nothing about the code, yet it goes red.
This script re-runs the failed jobs, and only when:
  - fewer than `MAX_RERUNS` re-runs were made: a shortage of macOS runners outlasted three attempts on 2026-12-22, and
  - every job that did not pass or skip was cancelled with that no-runner message, and
  - the run is one of `RUNS`, and younger than `MAX_AGE`: later the files of its other jobs are gone.
From the second re-run on it waits `WAIT_S` first, so the attempts are spread over more than an hour.
Any real failure, a cancel for another reason, or a shortage that outlasts every re-run leaves the run red. After the last
re-run one line in the summary says how to go on by hand.

  python .github/scripts/no_runner_retry.py <run_id> <run_attempt>    (GH_TOKEN, GITHUB_REPOSITORY set)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

GAVE_UP = "gave up after"
NO_RUNNER = "was not acquired by Runner"
PASSED = {"success", "skipped", "neutral"}
MAX_RERUNS = 4  # no-runner-retry.yml's own attempt check must allow as many
WAIT_S = 20 * 60
MAX_AGE = timedelta(days=13)  # desktop-release.yml keeps the engine's package and the installers for 14
# workflow: the events and the refs it is re-run for
RUNS = {
    "Nightly": ({"schedule", "push"}, "main"),
    "Fresh install": ({"schedule", "push"}, "main"),
    "Desktop release": ({"workflow_dispatch"}, r"main|nightly|v\d+\.\d+\.\d+(\.\d+|[-.]?[a-z]+[.\d]*)?"),
}


def covered(run: dict) -> bool:
    events, refs = RUNS.get(run.get("name") or "", (set(), ""))
    return run.get("event") in events and re.fullmatch(refs, run.get("head_branch") or "") is not None


def should_retry(jobs: list[dict], notes: dict[int, list[str]], attempt: int) -> tuple[bool, str]:
    """Decide from the attempt's jobs and each job's annotation messages."""
    bad = [j for j in jobs if j.get("conclusion") not in PASSED]
    if not bad:
        return False, "no failed job"
    for j in bad:
        if j.get("conclusion") != "cancelled":
            return False, f"{j.get('name')}: {j.get('conclusion')} (a real result)"
        if not any(NO_RUNNER in m for m in notes.get(j["id"], [])):
            return False, f"{j.get('name')}: cancelled, but not for want of a runner"
    names = ", ".join(j.get("name", "?") for j in bad)
    if attempt > MAX_RERUNS:
        return False, f"{GAVE_UP} {MAX_RERUNS} re-runs: GitHub had no machine for {names}. Nothing else failed."
    return True, "only no-runner cancels: " + names


def gh(*args: str) -> str:
    return subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout


def the_run(repo: str, run_id: str) -> dict:
    return json.loads(gh(f"repos/{repo}/actions/runs/{run_id}"))


def restarted(repo: str, run_id: str, attempt: int) -> bool:
    now = the_run(repo, run_id)["run_attempt"]
    if now > attempt:
        print(f"already re-run: attempt {now}", flush=True)
    return now > attempt


def main(argv: list[str]) -> int:
    run_id, attempt = str(int(argv[0])), int(argv[1])
    repo = os.environ["GITHUB_REPOSITORY"]
    run = the_run(repo, run_id)
    if not covered(run):
        print(f"no re-run: {run.get('name')} ({run.get('event')}, {run.get('head_branch')}) is not one of ours", flush=True)
        return 0
    for _ in range(40):  # the run that asks for this is still ending
        if run["status"] == "completed" or run["run_attempt"] > attempt:
            break
        time.sleep(15)
        run = the_run(repo, run_id)
    else:
        raise SystemExit(f"run {run_id} has not ended")
    if datetime.now(UTC) - datetime.fromisoformat(run["created_at"]) > MAX_AGE:
        print(f"no re-run: the run is older than {MAX_AGE.days} days, start a new one", flush=True)
        return 0
    jobs = json.loads(gh(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"))["jobs"]
    notes = {}
    for j in jobs:
        if j.get("conclusion") == "cancelled":
            ann = json.loads(gh(f"repos/{repo}/check-runs/{j['id']}/annotations"))
            notes[j["id"]] = [a.get("message", "") for a in ann]
    ok, why = should_retry(jobs, notes, attempt)
    print(("re-running failed jobs: " if ok else "no re-run: ") + why, flush=True)
    if why.startswith(GAVE_UP):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(f"{run['name']} on {run['head_branch']} {why} Go on by hand: `gh run rerun {run_id} --failed`\n")
    if ok:
        if attempt > 1:
            time.sleep(WAIT_S)
        # Someone may have re-run it since, before or during the wait: GitHub then refuses a second re-run.
        if restarted(repo, run_id, attempt):
            return 0
        try:
            gh("-X", "POST", f"repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs")
        except subprocess.CalledProcessError as e:
            if not restarted(repo, run_id, attempt):
                print(e.stderr or "", file=sys.stderr)
                raise
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
