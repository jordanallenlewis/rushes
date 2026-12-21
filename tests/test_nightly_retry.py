"""The Nightly re-runs only runner-less hosted cancels, once (.github/scripts/nightly_no_runner_retry.py)."""

import importlib.util
from pathlib import Path

_p = Path(__file__).resolve().parents[1] / ".github/scripts/nightly_no_runner_retry.py"
_spec = importlib.util.spec_from_file_location("nightly_no_runner_retry", _p)
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)

NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"


def job(i, name, conclusion):
    return {"id": i, "name": name, "conclusion": conclusion}


def test_only_no_runner_cancels_on_first_attempt_retries():
    jobs = [job(1, "test (ubuntu)", "success"), job(2, "test-other (macos)", "cancelled"), job(3, "docs", "skipped")]
    ok, why = R.should_retry(jobs, {2: [NO_RUNNER]}, 1)
    assert ok and "test-other (macos)" in why


def test_second_attempt_never_retries():
    jobs = [job(2, "test-other (macos)", "cancelled")]
    assert not R.should_retry(jobs, {2: [NO_RUNNER]}, 2)[0]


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
