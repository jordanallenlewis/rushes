"""Re-run a Nightly or Fresh install run on main when its only failures are hosted jobs that never got a runner.

GitHub sometimes cancels a hosted job (the macOS legs, most often) with "The job was not acquired by Runner of type
hosted even after multiple attempts". The tests never ran, so the run says nothing about the code, yet it goes red.
This script re-runs the failed jobs, and only when:
  - fewer than `MAX_RERUNS` re-runs were made: a shortage of macOS runners outlasted three attempts on 2026-12-22, and
  - every job that did not pass or skip was cancelled with that no-runner message.
From the second re-run on it waits `WAIT_S` first, so the attempts are spread over more than an hour.
Any real failure, a cancel for another reason, or a shortage that outlasts every re-run leaves the run red.

  python .github/scripts/no_runner_retry.py <run_id> <run_attempt>    (GH_TOKEN, GITHUB_REPOSITORY set)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

NO_RUNNER = "was not acquired by Runner"
PASSED = {"success", "skipped", "neutral"}
MAX_RERUNS = 4  # no-runner-retry.yml's own attempt check must allow as many
WAIT_S = 20 * 60


def should_retry(jobs: list[dict], notes: dict[int, list[str]], attempt: int) -> tuple[bool, str]:
    """Decide from the attempt's jobs and each job's annotation messages."""
    if attempt > MAX_RERUNS:
        return False, f"attempt {attempt}: re-run {MAX_RERUNS} times already"
    bad = [j for j in jobs if j.get("conclusion") not in PASSED]
    if not bad:
        return False, "no failed job"
    for j in bad:
        if j.get("conclusion") != "cancelled":
            return False, f"{j.get('name')}: {j.get('conclusion')} (a real result)"
        if not any(NO_RUNNER in m for m in notes.get(j["id"], [])):
            return False, f"{j.get('name')}: cancelled, but not for want of a runner"
    return True, "only no-runner cancels: " + ", ".join(j.get("name", "?") for j in bad)


def gh(*args: str) -> str:
    return subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout


def restarted(repo: str, run_id: str, attempt: int) -> bool:
    now = json.loads(gh(f"repos/{repo}/actions/runs/{run_id}"))["run_attempt"]
    if now > attempt:
        print(f"already re-run: attempt {now}", flush=True)
    return now > attempt


def main(argv: list[str]) -> int:
    run_id, attempt = argv[0], int(argv[1])
    repo = os.environ["GITHUB_REPOSITORY"]
    jobs = json.loads(gh(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"))["jobs"]
    notes = {}
    for j in jobs:
        if j.get("conclusion") == "cancelled":
            ann = json.loads(gh(f"repos/{repo}/check-runs/{j['id']}/annotations"))
            notes[j["id"]] = [a.get("message", "") for a in ann]
    ok, why = should_retry(jobs, notes, attempt)
    print(("re-running failed jobs: " if ok else "no re-run: ") + why, flush=True)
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
