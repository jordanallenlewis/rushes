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
    label = (wf / "ci-full-label.yml").read_text()
    assert re.search(r"^    types: \[labeled\]$", label, re.M)
    assert "if: github.event.label.name == 'full-ci'" in label
    assert "uses: ./.github/workflows/ci.yml" in label
    assert not re.search(r"^concurrency:", label, re.M), "a skipped label run must hold no concurrency group"


def _run(title="full tier: feat: x", status="in_progress", conclusion=None, branch="feat/x"):
    row = {"display_title": title, "status": status, "conclusion": conclusion, "head_branch": branch, "html_url": "https://x/1"}
    return row


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(
    ("runs", "needed"),
    [
        ([_run()], "false"),  # opened with the label: ci.yml runs the full tier of this commit already
        ([_run(status="queued")], "false"),
        ([_run(status="completed", conclusion="success")], "false"),
        ([_run("fast tier: full tier: feat: x")], "true"),  # a title cannot claim a tier
        ([_run(status="completed", conclusion="failure")], "true"),  # the label again asks for another run
        ([_run(status="completed", conclusion="cancelled"), _run("fast tier: feat: x")], "true"),
        ([_run(branch="other")], "true"),  # another pull request of the same commit
        ([], "true"),
        (None, "true"),  # GitHub gives no answer
    ],
)
def test_a_labelled_commit_gets_one_full_run(tmp_path, runs, needed):
    wf = ROOT / ".github" / "workflows"
    label = yaml.safe_load((wf / "ci-full-label.yml").read_text())["jobs"]
    assert label["full-ci"]["if"] == "needs.once.outputs.needed == 'true'" and label["full-ci"]["needs"] == "once"
    title = yaml.safe_load((wf / "ci.yml").read_text())["run-name"]
    assert "'{0} tier: {1}'" in title and "'full-ci') && 'full' || 'fast'" in title
    fake_program(
        tmp_path / "bin",
        "gh",
        f"import sys\nr = {json.dumps({'workflow_runs': runs})!r}\nsys.exit(1) if {runs is None} else print(r)\n",
    )
    out = tmp_path / "out"
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), "GITHUB_REPOSITORY": "o/r"}
    env |= {"SHA": "0" * 40, "BRANCH": "feat/x", "LOOK_AGAIN_S": "0", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    script = label["once"]["steps"][0]["run"]
    subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], env=env, check=True, capture_output=True)
    assert out.read_text() == f"needed={needed}\n"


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
