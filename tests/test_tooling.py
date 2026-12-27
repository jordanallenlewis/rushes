import json
import os
import re
import subprocess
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
    """A label edit must not start ci.yml nor cancel its run in flight (the ci.yml header, "Labels").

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
        assert "'pull_request' && github.ref || github.run_id" in group, name
        assert "github.event.action == 'labeled' && '-full-ci'" in group, f"{name}: a called full run needs its own group"
        matrix = doc["jobs"][name].get("strategy", {}).get("matrix", {})
        assert all(f"matrix.{key}" in group for key in matrix if key != "include"), name
    for name, job in doc["jobs"].items():  # a skipped check counts as passed: a required one is skipped in a called run only
        if name in ("shard", "coverage", "test"):
            assert "rest_of" not in str(job.get("if", "")), f"{name}: the rest needs it"
        else:
            assert job["if"] == "${{ !inputs.rest_of }}", name
    assert doc[True]["workflow_call"]["inputs"]["rest_of"]["default"] == ""
    label = (wf / "ci-full-label.yml").read_text()
    assert re.search(r"^    types: \[labeled\]$", label, re.M)
    assert "if: github.event.label.name == 'full-ci'" in label
    assert "uses: ./.github/workflows/ci.yml" in label
    assert not re.search(r"^concurrency:", label, re.M), "a skipped label run must hold no concurrency group"


def _run(title="full tier: feat: x", status="in_progress", conclusion=None, branch="feat/x", number=1):
    row = {"display_title": title, "status": status, "conclusion": conclusion, "head_branch": branch, "html_url": "https://x/1"}
    return row | {"id": number}


FAST = "fast tier: feat: x"


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(
    ("runs", "kept", "fast", "needed", "rest_of"),
    [
        ([_run()], 3, "all", "false", ""),  # opened with the label: ci.yml runs the full tier of this commit already
        ([_run(status="queued")], 3, "all", "false", ""),
        ([_run(status="completed", conclusion="success")], 3, "all", "false", ""),
        ([_run("fast tier: full tier: feat: x", number=7)], 0, "all", "true", "7"),  # a title cannot claim a tier
        ([_run(status="completed", conclusion="failure")], 3, "all", "true", ""),  # the label again asks for another run
        ([_run(status="completed", conclusion="cancelled"), _run(FAST, number=8)], 0, "all", "true", "8"),
        ([_run(FAST, "queued", number=9)], 0, "all", "true", "9"),
        ([_run(FAST, "completed", "success", number=9)], 3, "all", "true", "9"),
        ([_run(FAST, "completed", "success", number=9)], 1, "all", "true", ""),  # its coverage data is gone
        ([_run(FAST, "completed", "success", number=9)], None, "all", "true", ""),  # nobody can say
        ([_run(FAST, "completed", "failure", number=9)], 3, "all", "true", ""),
        ([_run(FAST, "completed", "cancelled", number=9)], 3, "all", "true", ""),
        ([_run(FAST, number=9)], 3, "readers", "true", ""),  # it runs only some of the tests: here all of them do
        ([_run(FAST, branch="other")], 3, "all", "true", ""),  # another pull request of the same commit
        ([], 3, "all", "true", ""),
        (None, None, "all", "true", ""),  # GitHub gives no answer
    ],
)
def test_a_labelled_commit_gets_one_full_run(tmp_path, runs, kept, fast, needed, rest_of):
    wf = ROOT / ".github" / "workflows"
    label = yaml.safe_load((wf / "ci-full-label.yml").read_text())["jobs"]
    assert label["full-ci"]["if"] == "needs.once.outputs.needed == 'true'" and label["full-ci"]["needs"] == "once"
    assert label["full-ci"]["with"] == {"rest_of": "${{ needs.once.outputs.rest_of }}"}
    title = yaml.safe_load((wf / "ci.yml").read_text())["run-name"]
    assert "'{0} tier: {1}'" in title and "'full-ci') && 'full' || 'fast'" in title
    fake_program(
        tmp_path / "bin",
        "gh",
        f"""import sys
if "/artifacts" in sys.argv[2]:
    print({kept!r}); sys.exit({kept is None:d})
r = {json.dumps({"workflow_runs": runs})!r}
sys.exit(1) if {runs is None} else print(r)
""",
    )
    out = tmp_path / "out"
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), "GITHUB_REPOSITORY": "o/r"}
    env |= {"SHA": "0" * 40, "BRANCH": "feat/x", "LOOK_AGAIN_S": "0", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    script = next(s for s in label["once"]["steps"] if s.get("id") == "look")["run"]
    subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], env=env | {"FAST": fast}, check=True, capture_output=True)
    assert out.read_text() == f"needed={needed}\n" + (f"rest_of={rest_of}\n" if rest_of else "")


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(
    ("answers", "code"),
    [
        (["running success", "success"], 0),  # waits for all slices
        (["", "success"], 0),  # none has begun
        (["failure success"], 1),
        (["running", "cancelled"], 1),
        (["running"] * 121, 1),  # never forever
    ],
)
def test_the_label_run_counts_coverage_only_with_the_whole_fast_tier(tmp_path, answers, code):
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["coverage"]["steps"]
    script = next(s["run"] for s in steps if s.get("name") == "The fast tier of this commit has ended")
    for n in (1, 2, 3):
        (tmp_path / f".coverage.shard{n}").write_text("own")
    (tmp_path / "answers").write_text("\n".join(answers) + "\n")
    (tmp_path / "bin").mkdir()
    gh = tmp_path / "bin" / "gh"
    gh.write_text("#!/bin/sh\nhead -n 1 answers\nsed -i.bak 1d answers\n")
    gh.chmod(0o755)
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r", "REST_OF": "5", "LOOK_AGAIN_S": "0"}
    r = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == code, r.stdout + r.stderr
    assert sorted(p.name for p in tmp_path.glob(".coverage.*")) == [f".coverage.rest{n}" for n in (1, 2, 3)]


def test_the_two_tiers_and_the_rest_leave_out_no_test():
    """The marker expressions of ci.yml: fast and rest and budget share no test and miss none."""
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["shard"]["steps"]
    script = next(s["run"] for s in ci if s.get("name", "").startswith("Which tests"))
    rest, full, fast = re.findall(r'm="([^"]+)"', script)
    assert (rest, full, fast) == ("(e2e or smoke) and not budget", "not budget", "not budget and not e2e and not smoke")
    alone = next(s for s in ci if s.get("name", "").startswith("Time and CPU budgets"))
    assert "pytest -q -m budget" in alone["run"] and "env.FULL_CI == 'true' && matrix.shard == 1" in alone["if"]
    for e2e in (False, True):
        for smoke in (False, True):
            for budget in (False, True):
                names = {"e2e": e2e, "smoke": smoke, "budget": budget}
                runs = lambda m: eval(m, {}, names)  # noqa: E731, S307, B023 - our own text, three names
                assert runs(rest) + runs(fast) + budget == 1 and runs(full) == (runs(rest) or runs(fast)), names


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


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(("main_did", "code"), [("nothing", 0), ("another file", 0), ("the same file", 1), ("a file is gone", 1)])
def test_coverage_of_two_runs_is_added_up_only_for_the_same_files(tmp_path, main_did, code):
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["coverage"]["steps"]
    script = next(s["run"] for s in steps if s.get("name") == "Combine the coverage data")

    def git(*args):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        return subprocess.run(["git", *who, *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    def commit(**files):
        for name, text in files.items():
            f = tmp_path / "src" / f"{name}.py"
            f.write_text(text) if text else f.unlink()
        git("add", "src")
        git("commit", "-qm", "x")

    git("init", "-q", "-b", "main")
    (tmp_path / "src").mkdir()
    commit(mine="1\n" * 9, other="1\n", gone="1\n")
    git("checkout", "-qb", "pr")
    commit(mine="1\n" * 9 + "2\n")
    git("checkout", "-q", "-B", "merged", "main")
    git("merge", "-q", "--no-ff", "-m", "m", "pr")
    fast = git("ls-tree", "-r", "HEAD", "src")
    git("checkout", "-q", "main")
    change = {"another file": {"other": "3\n"}, "the same file": {"mine": "0\n" + "1\n" * 9}, "a file is gone": {"gone": ""}}
    if main_did in change:
        commit(**change[main_did])
    git("checkout", "-q", "-B", "merged", "main")
    git("merge", "-q", "--no-ff", "-m", "m", "pr")
    rest = git("ls-tree", "-r", "HEAD", "src")
    for n in (1, 2, 3):
        for run, files in (("shard", fast), ("rest", rest)):
            (tmp_path / f".coverage.{run}{n}").write_text("x")
            (tmp_path / f".coverage.{run}{n}.files").write_text(files)
    uvx = tmp_path / "bin" / "uvx"
    uvx.parent.mkdir()
    uvx.write_text("#!/bin/sh\n")
    uvx.chmod(0o755)
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "REST_OF": "5"}
    r = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == code, r.stdout + r.stderr
    assert ("changed on main between the two runs" in r.stdout) == bool(code)
