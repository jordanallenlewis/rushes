"""scripts/nightly.py: the nightly build's version, version patch, CI gate, release notes and image pruning."""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("nightly", ROOT / "scripts" / "nightly.py")
nt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nt)


@pytest.mark.parametrize(
    "current,expected",
    [
        ("0.3.0rc1", "0.3.0rc2.dev20261211"),
        ("0.3.0b4", "0.3.0b5.dev20261211"),
        ("0.3.0", "0.4.0.dev20261211"),
        ("1.9.2", "1.10.0.dev20261211"),
    ],
)
def test_next_dev_version(current, expected):
    assert nt.next_dev_version(current, "20261211") == expected


@pytest.mark.parametrize("current", ["0.3", "0.3.0.dev1", "v0.3.0", "0.3.0.post1"])
def test_next_dev_version_rejects(current):
    with pytest.raises(ValueError):
        nt.next_dev_version(current, "20261211")


def test_next_dev_version_sorts_after_its_rc_and_before_the_final():
    from packaging.version import Version  # a test-only dependency check of the PEP 440 ordering

    assert Version("0.3.0rc1") < Version("0.3.0rc2.dev20261211") < Version("0.3.0rc2") < Version("0.3.0")


def test_patch_version_rewrites_both_files(tmp_path):
    (tmp_path / "src" / "rushes").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "rushes"\nversion = "0.3.0rc1"\nrequires = "x"\n')
    (tmp_path / "src" / "rushes" / "__init__.py").write_text('"""doc"""\n\n__version__ = "0.3.0rc1"\n')
    assert nt.current_version(tmp_path) == "0.3.0rc1"
    nt.patch_version("0.3.0rc2.dev20261211", tmp_path)
    assert nt.current_version(tmp_path) == "0.3.0rc2.dev20261211"
    assert '__version__ = "0.3.0rc2.dev20261211"' in (tmp_path / "src" / "rushes" / "__init__.py").read_text()


def test_patch_version_fails_when_a_file_has_no_version(tmp_path):
    (tmp_path / "src" / "rushes").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    (tmp_path / "src" / "rushes" / "__init__.py").write_text("")
    with pytest.raises(ValueError):
        nt.patch_version("1.1.0.dev20261211", tmp_path)


def test_ci_green():
    ok_runs = [{"id": i, "name": n, "status": "completed", "conclusion": "success"} for i, n in enumerate(nt.REQUIRED_CI)]
    assert nt.ci_green(ok_runs) == (True, [])
    ok, problems = nt.ci_green(ok_runs[1:])
    assert not ok and problems == ["lint: no run"]
    bad = ok_runs + [{"id": 99, "name": "ui", "status": "completed", "conclusion": "failure"}]
    assert nt.ci_green(bad) == (False, ["ui: completed/failure"])  # the latest run of a job decides
    running = ok_runs + [{"id": 100, "name": "ui", "status": "in_progress", "conclusion": None}]
    assert not nt.ci_green(running)[0]


def test_notes_have_the_promised_parts():
    text = nt.notes("0.3.0rc2.dev20261211", "a" * 40, "20261211", "o/rushes", "v0.3.0-rc.1", [("b" * 40, "fix: a thing")])
    assert "Unstable: built from `main` every night; use a release for real work" in text
    assert "rushes-0.3.0rc2.dev20261211-py3-none-any.whl" in text
    assert "ghcr.io/o/rushes:nightly" in text and "nightly-20261211" in text
    assert "gh attestation verify" in text and "since v0.3.0-rc.1" in text
    assert "fix: a thing" in text and "2026-12-11" in text


def test_prune_ids_keeps_everything_but_old_dated_nightlies():
    def v(i, *tags):
        return {"id": i, "metadata": {"container": {"tags": list(tags)}}}

    versions = [
        v(1, "nightly-20261001"),  # old: delete
        v(2, "nightly-20261201"),  # recent: keep
        v(3, "nightly", "nightly-20261001"),  # also carries `nightly`: keep
        v(4),  # untagged platform manifest: keep
        v(5, "0.3.0", "latest"),  # a release: keep
        v(6, "nightly-20261111"),  # exactly 30 days: keep
        v(7, "nightly-20261110"),  # 31 days: delete
    ]
    assert nt.prune_ids(versions, "20261211") == [1, 7]


def test_current_version_as_of_a_commit(tmp_path):
    import subprocess

    def git(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.3.0"\n')
    git("add", "-A")
    tree = git("write-tree")  # any tree-ish works for `git show <tree-ish>:path`, a commit included
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.4.0"\n')
    assert nt.current_version(tmp_path) == "0.4.0"
    assert nt.current_version(tmp_path, tree) == "0.3.0"


# ------------------------------------------------------------------------------ every system gates the nightly (#101)
WF = yaml.safe_load((ROOT / ".github" / "workflows" / "nightly.yml").read_text(encoding="utf-8"))


def test_every_system_and_python_gates_the_nightly():
    legs = nt.legs()
    assert {(x["os"], x["python"]) for x in legs} == {
        (system, python) for system in ("ubuntu-latest", "macos-latest", "windows-latest") for python in ("3.11", "3.13")
    }
    for system, python in {(x["os"], x["python"]) for x in legs}:  # every part of the suite, once
        parts = [x["part"] for x in legs if (x["os"], x["python"]) == (system, python)]
        assert parts == [f"{n}/{len(parts)}" for n in range(1, len(parts) + 1)]
    job = WF["jobs"]["test"]
    assert job["strategy"]["matrix"] == {"include": "${{ fromJSON(needs.check.outputs.legs) }}"}
    assert job["env"]["RUSHES_TEST_SHARD"] == "${{ matrix.part }}"
    for name in ("release", "image"):
        assert "test" in WF["jobs"][name]["needs"], name
    for name, j in WF["jobs"].items():  # a leg that fails is never passed over
        assert "continue-on-error" not in j and not any("continue-on-error" in s for s in j["steps"]), name


def test_a_run_of_the_tests_alone_publishes_nothing():
    told = WF["jobs"]["report-failure"]["if"]  # also about a job past its limit, which GitHub calls cancelled
    assert "!inputs.tests_only" in told and "'failure'" in told and "'cancelled'" in told
    for name in ("build", "release", "image"):  # they need the build, which this run does not have
        assert WF["jobs"][name].get("if") == "needs.check.outputs.build == 'true'" or "build" in WF["jobs"][name]["needs"]
    gate = WF["jobs"]["check"]["steps"][-1]["run"]
    alone = gate[gate.index('if [ "$TESTS_ONLY" = true ]') : gate.index('if [ "$REF"')]
    assert "build=false" in alone and "exit 0" in alone
