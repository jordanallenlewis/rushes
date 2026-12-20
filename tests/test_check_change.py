"""Selection is static, local to the checkout and bounded even for busy modules."""

import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_change", ROOT / "scripts" / "check-change.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


@pytest.fixture
def tree(tmp_path):
    def write(path, source=""):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source, encoding="utf-8")
        return path

    return write


def test_import_distance_and_deleted_module(tmp_path, tree):
    deleted = "src/rushes/leaf.py"
    tree("src/rushes/pkg/__init__.py", "from . import helper")
    tree("src/rushes/pkg/helper.py", "def lazy():\n    from .. import leaf\n    from . import loop")
    tree("src/rushes/pkg/loop.py", "import rushes.pkg.helper")
    far = tree("tests/test_far.py", "from rushes.pkg import loop")
    near = tree("tests/test_near.py", "import rushes.pkg.helper as h")
    direct = tree("tests/test_z.py", "raise AssertionError\ndef f():\n    from rushes.leaf import x")
    tree("tests/test_skip.py", "pytestmark = [\n pytest.mark.e2e,\n]\nfrom rushes import leaf")
    tree("tests/test_other.py")
    picked = check.select(tmp_path, {deleted})["tests"]
    assert list(picked) == [direct, near, far]
    assert "rushes.leaf" in picked[direct]
    assert "2 hops" in picked[near] and "3 hops" in picked[far]


def test_caps_and_pinned_guards(tmp_path, tree, monkeypatch):
    monkeypatch.setattr(check, "DIRECT_LIMIT", 1)
    monkeypatch.setattr(check, "INDIRECT_LIMIT", 1)
    leaf = tree("src/rushes/stages/picture.py")
    tree("src/rushes/cli.py", "from .stages import picture")
    for i in range(4):
        tree(f"tests/test_reader{i}.py", "from rushes.stages import picture")
        tree(f"tests/test_hub{i}.py", "import rushes.cli")
    signoff = tree("tests/test_signoff.py")
    keys = tree("tests/test_ui_mock_keys.py")
    picked = check.select(tmp_path, {leaf})
    assert picked["omitted"] == {"direct": 3, "indirect": 3}
    assert picked["full_ci"] and len(picked["tests"]) == 3
    assert signoff in picked["tests"] and keys not in picked["tests"]
    assert keys in check.select(tmp_path, {"src/rushes/schema.py"})["tests"]
    assert keys in check.select(tmp_path, {"src/rushes/data/profiles/new.toml"})["tests"]
    assert check.select(tmp_path, {"src/rushes/render/paint.py"})["full_ci"]
    assert not check.select(tmp_path, {"docs/unrelated.md"})["tests"]


def test_references_and_changed_tests(tmp_path, tree):
    doc = tree("tests/test_doc.py", 'path = root / "docs" / "commands.md"')
    mock = tree("tests/test_mock.py", 'path = "ui/mock/choices.json"')
    workflow = tree("tests/test_actions.py", '(root / ".github" / "workflows").glob("*.yml")')
    script = tree("tests/test_script.py", "def f():\n    import refresh")
    own = tree("tests/nested/test_new.py")
    paths = {"docs/commands.md", "ui/mock/choices.json", ".github/workflows/new.yml", "scripts/refresh.py", own}
    result = check.select(tmp_path, paths)
    assert set(result["tests"]) == {doc, mock, workflow, script, own}
    assert not result["full_ci"]


def test_contract_table_exists():
    for paths, guards in check.CONTRACTS.items():
        for path in paths:
            assert (ROOT / path).exists(), path
        for test in guards:
            assert (ROOT / test).is_file(), test
    for path, module in check.DATA_MODULES.items():
        assert (ROOT / path).is_file()
        assert (ROOT / "src" / (module.replace(".", "/") + ".py")).is_file()


def test_root_document_is_not_a_fixture(tmp_path, tree):
    reader = tree("tests/test_reader.py", 'doc = ROOT / "GUIDE.md"')
    tree("tests/test_example.py", '(tmp_path / "GUIDE.md").write_text("example")')
    assert set(check.select(tmp_path, {"GUIDE.md"})["tests"]) == {reader}


def test_worktree_includes_untracked_and_spaces(tmp_path, monkeypatch):
    git = Mock(side_effect=[b"first file\0second\0", b"third\0"])
    monkeypatch.setattr(check.subprocess, "check_output", git)
    assert check.changed_files(tmp_path, "HEAD~2") == {"first file", "second", "third"}
    diff, untracked = git.call_args_list
    assert "--merge-base" in diff.args[0]
    assert "HEAD~2" in diff.args[0] and diff.kwargs["cwd"] == tmp_path
    assert "--others" in untracked.args[0] and "--exclude-standard" in untracked.args[0]


def test_cli_from_subdirectory(tmp_path, tree, monkeypatch, capsys):
    leaf = tree("src/rushes/leaf.py")
    chosen = tree("tests/test_leaf.py", "from rushes import leaf")
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path / "tests")
    run = Mock()
    run.return_value.returncode = 3
    monkeypatch.setattr(check.subprocess, "run", run)
    assert check.main(["--list", "--json", leaf]) == 0
    assert chosen in json.loads(capsys.readouterr().out)["tests"]
    assert check.main(["empty.txt"]) == 0
    run.assert_not_called()
    assert check.main(["../" + leaf, "--", "-q", "-k", "small"]) == 3
    assert run.call_args.args[0] == [sys.executable, "-m", "pytest", chosen, "-m", check.FAST, "-q", "-k", "small"]
    assert run.call_args.kwargs["cwd"] == tmp_path
    assert check.FAST in check.pytest_args(["-m", "slow or node"])[1]
