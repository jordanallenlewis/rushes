"""scripts/ci/check_pr_title.py: the Conventional Commit title rule (CI, the PR bot and the commit-msg hook)."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


title = _load("check_pr_title")


@pytest.mark.parametrize(
    "t",
    [
        "fix(cli): fail clearly when status take folder is missing",
        "feat(remote)!: pipelined, batched remote matte over worker protocol 3",
        "build(deps): bump actions/checkout from 4.4.0 to 7.0.1",
        "docs: bug form, security policy and a tool comparison",
        "fix(ffmpeg): support FFmpeg 8 and newer",
        "deps: component updates",
    ],
)
def test_good_titles(t):
    assert title.problems(t) == []


@pytest.mark.parametrize(
    "t,needle",
    [
        ("v0.3 finish: remote matte", "type"),
        ("Fix: something", "type(scope)"),
        ("feat(profiles): Add LinkedIn preset", "lower case"),
        ("fix: keep cards clear.", "full stop"),
        ("feature: new thing", "unknown type"),
        ("fix: " + "x" * 120, "characters"),
    ],
)
def test_bad_titles(t, needle):
    found = title.problems(t)
    assert found and any(needle in p for p in found)


def test_title_from_commit_message_file(tmp_path):
    msg = tmp_path / "COMMIT_EDITMSG"
    msg.write_text("# comment\nfix(cut): keep the last word\n\nbody\n")
    assert title.main(["x", "--file", str(msg)]) == 0
    msg.write_text("Merge branch 'main' into feature\n")
    assert title.main(["x", "--file", str(msg)]) == 0
    msg.write_text("updated stuff\n")
    assert title.main(["x", "--file", str(msg)]) == 1
