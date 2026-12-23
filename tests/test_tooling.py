import re
import tomllib
from pathlib import Path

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
    assert "github.event.action == 'labeled' && '-full-ci'" in ci, "ci.yml: a called full run needs its own group"
    label = (wf / "ci-full-label.yml").read_text()
    assert re.search(r"^    types: \[labeled\]$", label, re.M)
    assert "if: github.event.label.name == 'full-ci'" in label
    assert "uses: ./.github/workflows/ci.yml" in label
    assert not re.search(r"^concurrency:", label, re.M), "a skipped label run must hold no concurrency group"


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
