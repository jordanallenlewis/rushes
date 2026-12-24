"""Nightly and Fresh install re-run only runner-less hosted cancels, a few times (.github/scripts/no_runner_retry.py)."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

from .clock import sleep_here

_p = Path(__file__).resolve().parents[1] / ".github/scripts/no_runner_retry.py"
_spec = importlib.util.spec_from_file_location("no_runner_retry", _p)
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)

NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"


def job(i, name, conclusion):
    return {"id": i, "name": name, "conclusion": conclusion}


def test_only_no_runner_cancels_retry():
    jobs = [job(1, "test (ubuntu)", "success"), job(2, "test-other (macos)", "cancelled"), job(3, "docs", "skipped")]
    ok, why = R.should_retry(jobs, {2: [NO_RUNNER]}, 1)
    assert ok and "test-other (macos)" in why


def test_a_shortage_is_retried_a_bounded_number_of_times():
    jobs = [job(2, "test-other (macos)", "cancelled")]
    assert [R.should_retry(jobs, {2: [NO_RUNNER]}, n)[0] for n in range(1, 7)] == [True] * 4 + [False] * 2


def test_the_first_rerun_is_at_once_and_later_ones_wait(monkeypatch):
    slept, posted = [], []

    def gh(*args):
        if "-X" in args:
            posted.append(args[-1])
            return ""
        if args[0].endswith("/runs/7"):
            return '{"run_attempt": 1}'
        return (
            '[{"message": "%s"}]' % NO_RUNNER
            if "annotations" in args[0]
            else '{"jobs": [{"id": 2, "name": "m", "conclusion": "cancelled"}]}'
        )

    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(R, "gh", gh)
    sleep_here(monkeypatch, slept.append)
    assert R.main(["7", "1"]) == 0 and slept == []
    assert R.main(["7", "3"]) == 0 and slept == [R.WAIT_S]
    assert R.main(["7", "5"]) == 0 and slept == [R.WAIT_S]
    assert posted == ["repos/o/r/actions/runs/7/rerun-failed-jobs"] * 2


def test_a_run_someone_else_restarted_is_no_failure(monkeypatch):
    def run(attempts, refuse):
        seen, posted = iter(attempts), []

        def gh(*args):
            if "-X" in args:
                posted.append(1)
                if refuse:
                    raise subprocess.CalledProcessError(1, "gh", stderr="already running")
                return ""
            if args[0].endswith("/runs/7"):
                return '{"run_attempt": %d}' % next(seen)
            return (
                '[{"message": "%s"}]' % NO_RUNNER
                if "annotations" in args[0]
                else '{"jobs": [{"id": 2, "name": "m", "conclusion": "cancelled"}]}'
            )

        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        monkeypatch.setattr(R, "gh", gh)
        return R.main(["7", "1"]), len(posted)

    assert run([2], refuse=False) == (0, 0)  # restarted before we got to it
    assert run([1, 2], refuse=True) == (0, 1)  # restarted at the same moment
    with pytest.raises(subprocess.CalledProcessError):  # refused for another reason
        run([1, 1], refuse=True)


def test_the_workflow_covers_both_and_never_a_pull_request():
    import yaml

    w = yaml.safe_load((_p.parents[1] / "workflows/no-runner-retry.yml").read_text())
    assert w[True]["workflow_run"]["workflows"] == ["Nightly", "Fresh install"]
    rule, job_ = w["jobs"]["retry"]["if"], w["jobs"]["retry"]
    assert f"run_attempt <= {R.MAX_RERUNS}" in rule and "head_branch == 'main'" in rule and '["schedule", "push"]' in rule
    assert job_["timeout-minutes"] * 60 > R.WAIT_S + 120


def test_a_real_failure_alongside_stays_red():
    jobs = [job(1, "test (ubuntu)", "failure"), job(2, "test-other (macos)", "cancelled")]
    assert not R.should_retry(jobs, {2: [NO_RUNNER]}, 1)[0]


def test_a_cancel_for_another_reason_stays_red():
    jobs = [job(2, "test-other (macos)", "cancelled")]
    assert not R.should_retry(jobs, {2: ["The operation was canceled."]}, 1)[0]
    assert not R.should_retry(jobs, {}, 1)[0]


def test_timed_out_job_is_a_real_result():
    jobs = [job(2, "test-other (macos)", "timed_out")]
    assert not R.should_retry(jobs, {2: [NO_RUNNER]}, 1)[0]


def test_nothing_failed_means_no_retry():
    assert not R.should_retry([job(1, "a", "success")], {}, 1)[0]
