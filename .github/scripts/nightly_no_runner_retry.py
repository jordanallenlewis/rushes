"""Re-run a scheduled Nightly once when its only failures are hosted jobs that never got a runner.

GitHub sometimes cancels a hosted job (the macOS legs, most often) with "The job was not acquired by Runner of type
hosted even after multiple attempts". The tests never ran, so the run says nothing about the code, yet it fails the
Nightly. This script re-runs the failed jobs once, and only when:
  - it is the run's first attempt, and
  - every job that did not pass or skip was cancelled with that no-runner message.
Any real failure, a second no-runner cancel, or a cancel for another reason leaves the run red as before.

  python .github/scripts/nightly_no_runner_retry.py <run_id> <run_attempt>    (GH_TOKEN, GITHUB_REPOSITORY set)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

NO_RUNNER = "was not acquired by Runner"
PASSED = {"success", "skipped", "neutral"}


def should_retry(jobs: list[dict], notes: dict[int, list[str]], attempt: int) -> tuple[bool, str]:
    """Decide from the attempt's jobs and each job's annotation messages."""
    if attempt != 1:
        return False, f"attempt {attempt}: retried once already"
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
    print(("re-running failed jobs: " if ok else "no re-run: ") + why)
    if ok:
        gh("-X", "POST", f"repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
