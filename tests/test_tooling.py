import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from .programs import fake_program

ROOT = Path(__file__).resolve().parent.parent


def test_dev_group_has_hypothesis():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    dev = data["dependency-groups"]["dev"]
    assert any(str(d).startswith("hypothesis") for d in dev)
    assert "dev" not in data["project"].get("optional-dependencies", {})


def test_workflow_actions_pinned_to_sha():
    files = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert files
    for f in files:
        text = f.read_text()
        refs = re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.M)  # none is fine (pr-review-trigger.yml)
        for ref in refs:
            if ref.startswith("./"):  # a workflow of this repository (ci-full-label.yml calls ci.yml)
                continue
            assert re.fullmatch(r"[^@\s]+@[0-9a-f]{40}", ref), f"{f.name}: {ref}"
        assert re.search(r"^permissions:", text, re.M), f"{f.name}: no top-level permissions"


def test_ci_ignores_label_events():
    """A label edit must not start ci.yml nor cancel its run in flight (see the ci.yml header).

    A job skipped by `if:` still writes a check run under the required name, and a skipped check counts as passing, so
    a label event must not reach ci.yml at all; `full-ci` goes through ci-full-label.yml under other check names.
    """
    wf = ROOT / ".github" / "workflows"
    ci = (wf / "ci.yml").read_text()
    types = re.search(r"^  pull_request:\n    types: \[([^\]]*)\]", ci, re.M)
    assert types, "ci.yml: pull_request must list its activity types"
    listed = {t.strip() for t in types.group(1).split(",")}
    assert listed == {"opened", "synchronize", "reopened"}, f"ci.yml pull_request types: {sorted(listed)}"
    assert re.search(r"^  workflow_call:", ci, re.M), "ci.yml: ci-full-label.yml calls it"
    doc = yaml.safe_load(ci)
    groups = {name: job.get("concurrency", {}).get("group", "") for name, job in doc["jobs"].items()}
    # `test` always reports, so it may not hold up the run of the next push: it is in no group, and neither is the run
    assert groups.pop("test") == "" and "'pull_request' && github.run_id" in doc["concurrency"]["group"]
    assert len(set(groups.values())) == len(groups)
    for name, group in groups.items():
        assert doc["jobs"][name]["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
        assert "'pull_request' && github.ref || github.run_id" in group, name
        assert "github.event.action == 'labeled' && '-full-ci'" in group, f"{name}: a called full run needs its own group"
        matrix = doc["jobs"][name].get("strategy", {}).get("matrix", {})
        assert all(f"matrix.{key}" in group for key in matrix if key != "include"), name
    assert doc["concurrency"]["cancel-in-progress"] is False
    assert "github.event_name }}" in doc["concurrency"]["group"]  # dispatch and push never contend
    assert "rest_of" not in ci
    label = (wf / "ci-full-label.yml").read_text()
    assert re.search(r"^    types: \[labeled\]$", label, re.M)
    assert "if: github.event.label.name == 'full-ci'" in label
    assert "uses: ./.github/workflows/ci.yml" in label
    assert not re.search(r"^concurrency:", label, re.M), "a skipped label run must hold no concurrency group"


def _run(title="full tier: feat: x", status="in_progress", conclusion=None, branch="feat/x", number=1):
    row = {"display_title": title, "status": status, "conclusion": conclusion, "head_branch": branch, "html_url": "https://x/1"}
    return row | {"id": number}


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(
    ("runs", "needed"),
    [
        ([_run()], "false"),
        ([_run(status="queued")], "false"),
        ([_run(status="completed", conclusion="success")], "false"),
        ([_run("fast tier: full tier: feat: x")], "true"),  # a title cannot claim a tier
        ([_run(status="completed", conclusion="failure")], "true"),
        ([_run(status="completed", conclusion="cancelled")], "true"),
        ([_run("fast tier: x", "completed", "success")], "true"),  # no partial coverage reuse
        ([_run(branch="other")], "true"),
        ([], "true"),
        (None, "true"),
    ],
)
def test_a_labelled_commit_gets_one_full_run(tmp_path, runs, needed):
    wf = ROOT / ".github" / "workflows"
    label = yaml.safe_load((wf / "ci-full-label.yml").read_text())["jobs"]
    assert label["full-ci"]["if"] == "needs.once.outputs.needed == 'true'" and label["full-ci"]["needs"] == "once"
    assert "with" not in label["full-ci"]
    title = yaml.safe_load((wf / "ci.yml").read_text())["run-name"]
    assert "'{0} tier: {1}'" in title and "'full-ci') && 'full' || 'fast'" in title
    fake_program(
        tmp_path / "bin",
        "gh",
        f"""import sys
r = {json.dumps({"workflow_runs": runs})!r}
sys.exit(1) if {runs is None} else print(r)
""",
    )
    out = tmp_path / "out"
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), "GITHUB_REPOSITORY": "o/r"}
    env |= {"SHA": "0" * 40, "BRANCH": "feat/x", "LOOK_AGAIN_S": "0", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    script = next(s for s in label["once"]["steps"] if s.get("id") == "look")["run"]
    subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], env=env, check=True, capture_output=True)
    assert out.read_text() == f"needed={needed}\n"


def test_required_checks_are_real_jobs_in_both_tiers():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    jobs = ci["jobs"]
    for name in ("lint", "oldest", "ui", "secrets", "workflow-lint"):
        assert jobs[name].get("name", name) == name or name == "oldest"
        assert "if" not in jobs[name] and "needs" not in jobs[name]
    for name in ("test", "coverage"):
        job = jobs[name]
        assert job.get("name", name) == ("test (${{ matrix.python }})" if name == "test" else "coverage")
        assert "shard" in job["needs"] and job["if"] == "${{ always() }}"
        gate = job["steps"][0]
        assert "if" not in gate and gate["env"]["RESULT"] == "${{ needs.shard.result }}"
        assert '"$RESULT"' in gate["run"] and "success" in gate["run"]
    fast = "github.event_name == 'pull_request' && github.event.action != 'labeled' && !contains(github.event.pull_request.labels.*.name, 'full-ci')"
    assert fast + " && 'test (3.11)' || 'lowest (asr)'" in jobs["oldest"]["name"]
    for name in ("test", "shard"):
        assert jobs[name]["strategy"]["fail-fast"] is False
        matrix = jobs[name]["strategy"]["matrix"]
        assert fast + """ && '["3.13"]' || '["3.11","3.13"]'""" in matrix["python"]
    assert set(jobs["test"]["strategy"]["matrix"]) == {"python"}
    full = "github.event_name != 'pull_request' || contains(github.event.pull_request.labels.*.name, 'full-ci') || github.event.action == 'labeled'"
    assert f"({full}) && 'true' || 'false'" in ci["env"]["FULL_CI"]
    assert all(job.get("permissions", {}) in ({}, {"contents": "read"}) for job in jobs.values())


@pytest.mark.skipif(os.name == "nt", reason="these gates run on Linux")
@pytest.mark.parametrize("name", ["test", "coverage"])
def test_only_passing_slices_can_satisfy_a_required_check(name):
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    gate = jobs[name]["steps"][0]
    for result in ("success", "failure", "cancelled", "skipped", ""):
        run = subprocess.run(["bash", "-e", "-c", gate["run"]], env=os.environ | {"RESULT": result})
        assert (run.returncode == 0) == (result == "success")


def test_two_tiers_install_and_run_the_intended_tests():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    steps = jobs["oldest"]["steps"]
    assert steps[1]["with"]["python-version"] == "3.11"
    fixed = steps[2]
    assert fixed["if"] == "env.FULL_CI != 'true'"
    for command in ("uv sync", "torch==", "import_all.py", "pytest -q tests/test_broll.py tests/test_publish.py"):
        assert command in fixed["run"]
    assert all(step["if"] == "env.FULL_CI == 'true'" for step in steps[3:])
    assert "lowest-direct" in steps[-2]["run"] and "test_asr_model_pin.py" in steps[-1]["run"]
    shard = jobs["shard"]
    assert shard["needs"] == "lint" and "affected.py tests" in jobs["lint"]["steps"][-1]["run"]
    assert shard["env"]["TEST_FILES"] == "${{ needs.lint.outputs.files }}"
    assert "needs.lint.outputs.slices" in shard["env"]["RUSHES_TEST_SHARD"]
    assert "'[1]' || '[1,2,3]'" in shard["strategy"]["matrix"]["shard"]
    steps = shard["steps"]
    script = next(s["run"] for s in steps if s.get("name", "").startswith("Which tests"))
    assert re.findall(r'm="([^"]+)"', script) == ["not budget", "not budget and not e2e and not smoke"]
    measured = next(s for s in steps if s.get("name") == "Tests with coverage")
    assert 'read -ra files <<< "$TEST_FILES"' in measured["run"] and '--cov=rushes "${files[@]}"' in measured["run"]
    alone = next(s for s in steps if s.get("name", "").startswith("Time and CPU budgets"))
    assert "pytest -q -m budget" in alone["run"] and "env.FULL_CI == 'true' && matrix.shard == 1" in alone["if"]
    assert alone["env"]["RUSHES_TEST_SHARD"] == ""
    gate = jobs["coverage"]["steps"][-1]
    assert gate["env"]["ENFORCE"] == "${{ env.FULL_CI }}" and "--fail-under 80" in gate["run"]


def test_import_check_reaches_nested_modules_and_runs_main_last(tmp_path):
    package = tmp_path / "rushes"
    child = package / "nested"
    child.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (child / "__init__.py").write_text("")
    (child / "leaf.py").write_text('print("leaf")')
    (package / "__main__.py").write_text("import sys\nprint(sys.argv[1])\nraise SystemExit(0)")
    cmd = [sys.executable, str(ROOT / "scripts/ci/import_all.py")]
    env = os.environ | {"PYTHONPATH": str(tmp_path)}
    run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, check=True)
    assert run.stdout.splitlines() == ["leaf", "--version"]
    (child / "broken.py").write_text('raise ImportError("broken module")')
    run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True)
    assert run.returncode != 0 and "broken module" in run.stderr


def test_ci_reports_test_times_per_python_across_shards():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    shard, test = jobs["shard"], jobs["test"]
    assert shard["env"]["TIMES"] == "times-${{ matrix.python }}-${{ matrix.shard }}"
    steps = {s.get("name"): s for s in shard["steps"]}
    for name in ("Tests", "Tests with coverage"):
        assert '-p scripts.ci.test_times --times-file "$TIMES.json"' in steps[name]["run"]
    budget = next(s for s in shard["steps"] if "-m budget" in s.get("run", ""))
    assert '-p scripts.ci.test_times --times-file "$TIMES-budget.json"' in budget["run"]
    upload = steps["Keep this slice's test times"]["with"]
    assert upload["path"] == "${{ env.TIMES }}*.json" and upload["name"] == "${{ env.TIMES }}"
    download = next(s["with"] for s in test["steps"] if "download-artifact" in s.get("uses", ""))
    assert download["pattern"] == "times-${{ matrix.python }}-*" and download["merge-multiple"]
    report = next(s for s in test["steps"] if "test_times.py" in s.get("run", ""))
    assert report["env"]["VERSION"] == "${{ matrix.python }}"
    assert f'--summary "$VERSION" {download["path"]} >> "$GITHUB_STEP_SUMMARY"' in report["run"]


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(
    ("storyboard", "code", "summary"),
    [
        ("def test_picture(): pass", 0, "2 passed"),
        ("def test_picture(): pytest.skip('no browser')", 1, "1 skipped"),
        ("pytest.skip('no server', allow_module_level=True)", 1, "1 skipped"),
        ("def test_picture(): assert False", 1, "1 failed"),
    ],
)
def test_page_pictures_ci_requires_both_files_without_skips(tmp_path, storyboard, code, summary):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["page-pictures"]
    assert job["runs-on"].startswith("ubuntu-")
    assert job["env"]["PLAYWRIGHT_BROWSERS_PATH"]  # the install and the tests share it even after the cache changes
    commands = [s["run"] for s in job["steps"] if "run" in s]
    install = next(c for c in commands if "uv sync" in c)
    assert "--extra cards" in install and "--extra serve" in install
    assert any("playwright install --with-deps chromium" in c for c in commands)

    # Run the actual step on two tiny files. Only replace uv, so pytest reports real skips, including at collection.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_pages.py").write_text("def test_page(): pass\n")
    (tmp_path / "tests/test_storyboard_pages.py").write_text(f"import pytest\n{storyboard}\n")
    fake_program(tmp_path / "bin", "uv", "import pytest, sys\nsys.exit(pytest.main(sys.argv[sys.argv.index('pytest') + 1:]))")
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "RUNNER_TEMP": str(tmp_path),
        "PYTEST_XDIST_AUTO_NUM_WORKERS": "1",
        "FULL_CI": "false",
    }
    script = next(c for c in commands if "pytest" in c)
    r = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == code and summary in r.stdout, r.stdout + r.stderr


def test_pull_request_code_never_runs_on_our_own_machines():
    """A fork's pull request is unreviewed code: every workflow an outside pull request can start is GitHub-hosted."""
    seen = []
    for f in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = f.read_text()
        triggers = text.split("\njobs:")[0]
        if not re.search(r"^  (pull_request|pull_request_target|workflow_run|workflow_call|merge_group):", triggers, re.M):
            continue
        seen.append(f.name)
        for where in re.findall(r"^\s+runs-on:\s*(.+)$", text, re.M):
            hosted = where == "windows-latest" or where.startswith(("ubuntu-", "${{ matrix.os }}"))
            assert hosted, f"{f.name}: runs-on {where}"
    assert "ci.yml" in seen and "fresh-install.yml" in seen


@pytest.mark.skipif(os.name == "nt", reason="the release step runs on Linux")
@pytest.mark.parametrize("fault", ["", "missing", "failure", "skipped", "cancelled", "running", "branch", "sha", "event", "api"])
def test_release_needs_latest_successful_main_push_for_this_commit(tmp_path, fault):
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    assert jobs["build"]["needs"] == "verify" and jobs["pypi"]["needs"] == "build"
    gate = next(s for s in jobs["verify"]["steps"] if "passed the full CI" in s.get("name", ""))
    assert gate["if"] == "github.event_name == 'push'"
    sha = "a" * 40
    good = dict(id=1, head_branch="main", head_sha=sha, event="push", status="completed", conclusion="success")
    bad = {"branch": {"head_branch": "other"}, "sha": {"head_sha": "b" * 40}, "event": {"event": "pull_request"}}
    runs = [good]
    if fault == "missing":
        runs = []
    elif fault in bad:
        runs = [good | bad[fault]]
    elif fault == "running":
        runs.append(good | {"id": 2, "status": "in_progress", "conclusion": None})
    elif fault and fault != "api":
        runs.append(good | {"id": 2, "conclusion": fault})
    fake_program(tmp_path / "bin", "git", f'print("{sha}")')
    fake_program(
        tmp_path / "bin",
        "curl",
        f"""import sys
assert sys.argv[-1].endswith("/actions/workflows/ci.yml/runs?event=push&branch=main&head_sha={sha}&per_page=100")
print({json.dumps({"workflow_runs": runs})!r})
sys.exit({int(fault == "api")})
""",
    )
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r", "GITHUB_API_URL": "api"}
    result = subprocess.run(["bash", "-e", "-c", gate["run"]], cwd=tmp_path, env=env, capture_output=True)
    assert (result.returncode == 0) == (not fault), result.stderr
