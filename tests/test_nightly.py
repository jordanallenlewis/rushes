"""scripts/nightly.py: the nightly build's version, version patch, CI gate, release notes and image pruning."""

import importlib.util
import io
import os
import re
import subprocess
import sys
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
    macos, others = nt.legs(macos=True), nt.legs(macos=False)
    assert {x["os"] for x in macos} == {"macos-latest"}
    legs = macos + others
    assert {(x["os"], x["python"]) for x in legs} == {
        (system, python) for system in ("ubuntu-latest", "macos-latest", "windows-latest") for python in ("3.11", "3.13")
    }
    for system, python in {(x["os"], x["python"]) for x in legs}:  # every part of the suite, once
        parts = [x["part"] for x in legs if (x["os"], x["python"]) == (system, python)]
        assert parts == [f"{n}/{len(parts)}" for n in range(1, len(parts) + 1)]
    for job, out in (("test", "legs"), ("test-macos", "legs_macos")):
        assert WF["jobs"][job]["strategy"]["matrix"] == {"include": f"${{{{ fromJSON(needs.check.outputs.{out}) }}}}"}
        assert WF["jobs"][job]["env"]["RUSHES_TEST_SHARD"] == "${{ matrix.part }}"
        for name in ("release", "image", "report-failure"):
            assert job in WF["jobs"][name]["needs"], name
    assert WF["jobs"]["test"]["steps"] == WF["jobs"]["test-macos"]["steps"]
    for name in ("release", "image"):  # a condition such as always() would publish after a red leg
        assert "if" not in WF["jobs"][name], name
    for name, j in WF["jobs"].items():  # a leg that fails is never passed over
        assert "continue-on-error" not in j and not any("continue-on-error" in s for s in j["steps"]), name


def test_a_nightly_leaves_machines_for_pull_requests():
    """GitHub gives the project about 20 machines at once, and few of them with macOS."""
    most = {name: WF["jobs"][name]["strategy"]["max-parallel"] for name in ("test", "test-macos")}
    assert most["test-macos"] == 2 and sum(most.values()) <= 8


def test_a_run_of_the_tests_alone_publishes_nothing():
    told = WF["jobs"]["report-failure"]["if"]  # also about a job past its limit, which GitHub calls cancelled
    assert "!inputs.tests_only" in told and "'failure'" in told and "'cancelled'" in told
    assert "!cancelled() &&" in told and "always()" not in told  # a person who cancels the run gets no issue about it
    for name in ("build", "release", "image"):  # they need the build, which this run does not have
        assert WF["jobs"][name].get("if") == "needs.check.outputs.build == 'true'" or "build" in WF["jobs"][name]["needs"]
    gate = WF["jobs"]["check"]["steps"][-1]["run"]
    alone = gate[gate.index('if [ "$TESTS_ONLY" = true ]') : gate.index('if [ "$REF"')]
    assert "build=false" in alone and "exit 0" in alone


# --------------------------------------------------------------------------------- Fresh install (#51), and what it costs
FRESH = yaml.safe_load((ROOT / ".github" / "workflows" / "fresh-install.yml").read_text(encoding="utf-8"))


def _walk_wanted(tmp_path, changed, event="pull_request", ref="refs/pull/1/merge"):
    """What the step of the build job says, for a change of these files."""
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    for n, files in enumerate((["README.md"], changed)):
        for f in files:
            (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / f).write_text(str(n))
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", str(n)], check=True)
    (script,) = [s["run"] for s in FRESH["jobs"]["build"]["steps"] if s.get("id") == "scope"]
    out = tmp_path / "out.txt"
    env = os.environ | {"GITHUB_EVENT_NAME": event, "GITHUB_REF": ref, "GITHUB_OUTPUT": str(out)}
    subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env, check=True)
    return out.read_text().strip()


@pytest.mark.skipif(os.name == "nt", reason="the step runs on Linux")
@pytest.mark.parametrize(
    ("changed", "event", "ref", "walk"),
    [
        (["src/rushes/audio/chain.py"], "pull_request", "refs/pull/1/merge", "false"),
        (["src/rushes/audio/chain.py", "uv.lock"], "pull_request", "refs/pull/1/merge", "true"),
        (["scripts/ci/install_walk.py"], "pull_request", "refs/pull/1/merge", "true"),
        (["src/rushes/stages/qa.py"], "push", "refs/heads/main", "false"),
        (["pyproject.toml"], "push", "refs/heads/main", "true"),
        (["src/rushes/stages/qa.py"], "push", "refs/tags/v1.0.0", "true"),
        (["src/rushes/stages/qa.py"], "schedule", "refs/heads/main", "true"),
        (["src/rushes/stages/qa.py"], "workflow_dispatch", "refs/heads/main", "true"),
    ],
)
def test_only_a_change_of_the_installation_takes_the_long_walk(changed, event, ref, walk, tmp_path):
    assert _walk_wanted(tmp_path, changed, event, ref) == f"walk={walk}"


def test_the_walk_belongs_to_the_paths_of_the_installation():
    on = FRESH[True]  # YAML 1.1 reads the key "on" so
    (script,) = [s["run"] for s in FRESH["jobs"]["build"]["steps"] if s.get("id") == "scope"]
    paths = set(on["pull_request"]["paths"])
    sound = {p for p in paths if p.startswith(("src/rushes/audio", "src/rushes/stages/", "examples/"))}
    assert paths == set(on["push"]["paths"])
    assert set(re.findall(r"[\w./-]+", script.split(" -- ")[1].split("; then")[0])) == paths - sound
    walks = [s for j in FRESH["jobs"].values() for s in j["steps"] if "install_walk.py" in s.get("run", "") and "id" not in s]
    assert len(walks) == 2 and all(s["if"].startswith("needs.build.outputs.walk == 'true' && ") for s in walks)


def test_the_walk_goes_every_way_from_git_too(tmp_path, monkeypatch):
    """With the arguments that CI gives it, and no ``--only``."""
    walks = [s["run"] for j in FRESH["jobs"].values() for s in j["steps"] if "install_walk.py --python" in s.get("run", "")]
    assert len(walks) == 2 and all('--git "$GIT_REF"' in run and "--only" not in run for run in walks)
    spec = importlib.util.spec_from_file_location("install_walk", ROOT / "scripts/ci/install_walk.py")
    walk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(walk)
    went = []
    for name in ("pip", "pipx", "uv", "uvx", "git", "git_uv", "git_uvx"):
        monkeypatch.setattr(walk, f"by_{name}", lambda *a, name=name: went.append(name))
    for name in ("trouble", "edit"):
        monkeypatch.setattr(walk, name, lambda *a, name=name: went.append(name))
    monkeypatch.setattr(
        sys, "argv", ["x", "--wheel", "rushes-1-py3-none-any.whl", "--git", "git+x", "--work", str(tmp_path / "w")]
    )
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))
    assert walk.main() == 0
    assert went == ["pip", "pipx", "uv", "uvx", "git", "git_uv", "git_uvx", "trouble", "edit"]


def test_a_fresh_install_run_has_two_jobs_on_macos_at_most():
    """Nightly the matrix goes two by two and `published` comes after it; else it has two cells for macOS and no `published`."""
    jobs = FRESH["jobs"]
    matrix = jobs["wheel-macos-windows"]["strategy"]
    often = "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' || startsWith(github.ref, 'refs/tags/')"
    assert matrix["max-parallel"] == f"${{{{ ({often}) && 2 || 4 }}}}"
    assert matrix["matrix"]["python"].startswith(f"${{{{ fromJSON(({often}) && ")
    assert matrix["matrix"]["python"].endswith(""" || '["3.11", "3.15"]') }}""")
    assert jobs["published"]["needs"] == "wheel-macos-windows"
    assert (
        jobs["published"]["if"]
        == "${{ !cancelled() && (github.event_name == 'schedule' || github.event_name == 'workflow_dispatch') }}"
    )
    on_macos = [n for n, j in jobs.items() if "macos-latest" in str(j)]
    assert on_macos == ["wheel-macos-windows", "published"]
