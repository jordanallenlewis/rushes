"""Nightly, Fresh install and Desktop release re-run only runner-less hosted cancels, a few times (.github/scripts/no_runner_retry.py)."""

import importlib.util
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from .clock import sleep_here

_p = Path(__file__).resolve().parents[1] / ".github/scripts/no_runner_retry.py"
_spec = importlib.util.spec_from_file_location("no_runner_retry", _p)
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)

NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"


def a_run(attempt=1, name="Nightly", event="schedule", branch="main", status="completed", days=0):
    created = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    keys = ("run_attempt", "name", "event", "head_branch", "status", "created_at")
    return dict(zip(keys, (attempt, name, event, branch, status, created), strict=True))


def job(i, name, conclusion):
    return {"id": i, "name": name, "conclusion": conclusion}


def test_only_no_runner_cancels_retry():
    jobs = [job(1, "test (ubuntu)", "success"), job(2, "test-other (macos)", "cancelled"), job(3, "docs", "skipped")]
    ok, why = R.should_retry(jobs, {2: [NO_RUNNER]}, 1)
    assert ok and "test-other (macos)" in why


def test_a_shortage_is_retried_a_bounded_number_of_times():
    jobs = [job(2, "test-other (macos)", "cancelled")]
    assert [R.should_retry(jobs, {2: [NO_RUNNER]}, n)[0] for n in range(1, 7)] == [True] * 4 + [False] * 2


def test_the_first_rerun_is_at_once_and_later_ones_wait(monkeypatch, tmp_path):
    slept, posted = [], []

    def gh(*args):
        if "-X" in args:
            posted.append(args[-1])
            return ""
        if args[0].endswith("/runs/7"):
            return json.dumps(a_run())
        return (
            '[{"message": "%s"}]' % NO_RUNNER
            if "annotations" in args[0]
            else '{"jobs": [{"id": 2, "name": "m", "conclusion": "cancelled"}]}'
        )

    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(R, "gh", gh)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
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
                return json.dumps(a_run(next(seen)))
            return (
                '[{"message": "%s"}]' % NO_RUNNER
                if "annotations" in args[0]
                else '{"jobs": [{"id": 2, "name": "m", "conclusion": "cancelled"}]}'
            )

        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        monkeypatch.setattr(R, "gh", gh)
        return R.main(["7", "1"]), len(posted)

    assert run([1, 2], refuse=False) == (0, 0)  # restarted before we got to it
    assert run([1, 1, 2], refuse=True) == (0, 1)  # restarted at the same moment
    with pytest.raises(subprocess.CalledProcessError):  # refused for another reason
        run([1, 1, 1], refuse=True)


def _asked(monkeypatch, tmp_path, runs, attempt, jobs, note=NO_RUNNER):
    """What the script does when it is asked for run 7: (re-runs, seconds waited, the summary)."""
    seen, posted, slept, summary = iter(runs), [], [], tmp_path / "summary"
    summary.write_text("")
    last = [None]

    def gh(*args):
        if "-X" in args:
            posted.append(args[-1])
            return ""
        if args[0].endswith("/runs/7"):
            last[0] = next(seen, last[0])
            return json.dumps(last[0])
        return json.dumps([{"message": note}] if "annotations" in args[0] else {"jobs": jobs})

    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(R, "gh", gh)
    sleep_here(monkeypatch, slept.append)
    assert R.main(["7", str(attempt)]) == 0
    return len(posted), sum(slept), summary.read_text()


MAC = [job(1, "App (linux)", "success"), job(2, "App (mac)", "cancelled"), job(3, "Add the Mac app", "skipped")]


def desktop(attempt=1, branch="v0.4.0", event="workflow_dispatch", **more):
    return a_run(attempt, "Desktop release", event, branch, **more)


@pytest.mark.parametrize("ref", ["main", "v0.4.0", "v1.12.3", "v0.4.0-beta.2", "v0.4.0rc1", "v0.4.7.1"])
def test_a_desktop_release_without_a_mac_is_tried_again(monkeypatch, tmp_path, ref):
    assert _asked(monkeypatch, tmp_path, [desktop(branch=ref)], 1, MAC) == (1, 0, "")


@pytest.mark.parametrize(
    "run",
    [desktop(branch="release/0.4.0"), desktop(branch="video"), desktop(branch="v0.4.0/x"), desktop(event="pull_request")]
    + [a_run(name="CI", event="push"), a_run(name="Release", event="push", branch="v0.4.0"), a_run(event="workflow_dispatch")]
    + [a_run(branch="v0.4.0"), a_run(name="Fresh install", event="pull_request"), desktop(days=13.1)],
)
def test_other_runs_and_refs_and_old_ones_are_left_alone(monkeypatch, tmp_path, run):
    assert _asked(monkeypatch, tmp_path, [run], 1, MAC) == (0, 0, "")


def test_a_real_failure_of_the_desktop_release_is_never_tried_again(monkeypatch, tmp_path):
    for bad in (job(4, "Put it on the release", "failure"), job(4, "App (windows)", "timed_out")):
        assert _asked(monkeypatch, tmp_path, [desktop()], 1, [*MAC, bad]) == (0, 0, "")
        assert _asked(monkeypatch, tmp_path, [desktop(5)], 5, [*MAC, bad]) == (0, 0, "")
    assert _asked(monkeypatch, tmp_path, [desktop()], 1, MAC, note="The operation was canceled.") == (0, 0, "")


def test_the_fifth_try_is_the_last_and_says_how_to_go_on(monkeypatch, tmp_path):
    assert _asked(monkeypatch, tmp_path, [desktop(4)], 4, MAC) == (1, R.WAIT_S, "")
    again, waited, summary = _asked(monkeypatch, tmp_path, [desktop(5)], 5, MAC)
    assert (again, waited) == (0, 0) and summary.count("\n") == 1
    assert "Desktop release on v0.4.0 gave up after 4 re-runs" in summary and "App (mac)" in summary
    assert "`gh run rerun 7 --failed`" in summary


def test_the_run_that_asks_may_end_first(monkeypatch, tmp_path):
    ending = [desktop(status="in_progress")] * 2 + [desktop()]
    assert _asked(monkeypatch, tmp_path, ending, 1, MAC) == (1, 30, "")
    with pytest.raises(SystemExit, match="has not ended"):
        _asked(monkeypatch, tmp_path, [desktop(status="in_progress")], 1, MAC)


def test_the_workflow_covers_both_and_never_a_pull_request():
    import yaml

    w = yaml.safe_load((_p.parents[1] / "workflows/no-runner-retry.yml").read_text())
    assert set(w[True]) == {"workflow_run", "workflow_dispatch"}
    assert set(w[True]["workflow_dispatch"]["inputs"]) == {"run_id", "attempt"}
    assert w[True]["workflow_run"]["workflows"] == ["Nightly", "Fresh install"]
    rule, job_ = w["jobs"]["retry"]["if"], w["jobs"]["retry"]
    assert '["failure", "cancelled"]' in rule
    assert f"run_attempt <= {R.MAX_RERUNS + 1}" in rule and "head_branch == 'main'" in rule and '["schedule", "push"]' in rule
    assert job_["timeout-minutes"] * 60 > R.WAIT_S + 40 * 15 + 120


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
