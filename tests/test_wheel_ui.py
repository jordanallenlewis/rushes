"""The wheel ships the built web UI as rushes/data/ui (hatch_build.py), where `rushes serve` looks first."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
uv_only = pytest.mark.skipif(shutil.which("uv") is None or shutil.which("git") is None, reason="needs uv and git")

FAKE_NPM = """#!/bin/sh
# stands in for npm: records its argv, `run build` writes dist/index.html
echo "$@" >> "$NPM_LOG"
if [ "$1" = run ] && [ "$2" = build ]; then mkdir -p dist/assets && echo '<!doctype html><title>rushes</title>' > dist/index.html && echo x > dist/assets/app.js; fi
"""


def _tree(tmp_path: Path) -> Path:
    """The tracked source tree (as in an sdist) with a stand-in ui/ instead of the real one."""
    dst = tmp_path / "src-tree"
    files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
    for f in files:
        if not f or f.startswith("ui/") or not (ROOT / f).is_file():
            continue
        (dst / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, dst / f)
    (dst / "ui").mkdir(exist_ok=True)
    (dst / "ui" / "package.json").write_text('{"name": "rushes-ui", "private": true}')
    return dst


def _build(tree: Path, tmp_path: Path, **env: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    for name, script in (("npm", FAKE_NPM), ("node", "#!/bin/sh\necho v22.24.0\n")):
        (bin_ / name).write_text(script)
        (bin_ / name).chmod(0o755)
    log = tmp_path / "npm.log"
    e = os.environ | {"PATH": f"{bin_}:{os.environ['PATH']}", "NPM_LOG": str(log)} | env
    out = tmp_path / "wheel"
    r = subprocess.run(["uv", "build", "--wheel", "-q", "-o", str(out), str(tree)], env=e, capture_output=True, text=True)
    names = []
    for w in out.glob("*.whl"):
        names = zipfile.ZipFile(w).namelist()
    return r, names


@uv_only
@pytest.mark.slow
@pytest.mark.skipif(os.name == "nt", reason="a shell-script npm")
def test_wheel_contains_the_built_ui(tmp_path):
    r, names = _build(_tree(tmp_path), tmp_path)
    assert r.returncode == 0, r.stderr
    assert "rushes/data/ui/index.html" in names and "rushes/data/ui/assets/app.js" in names
    calls = (tmp_path / "npm.log").read_text().splitlines()
    assert [c.split(" --cache ")[0] for c in calls] == ["ci --ignore-scripts", "run build"]
    assert all(c.endswith("/rushes-npm") for c in [c.split(" --cache ")[1] for c in calls]), calls


@uv_only
@pytest.mark.slow
def test_prebuilt_ui_is_shipped_without_running_npm(tmp_path):
    tree = _tree(tmp_path)
    (tree / "ui" / "dist").mkdir()
    (tree / "ui" / "dist" / "index.html").write_text("<!doctype html>")
    r, names = _build(tree, tmp_path, RUSHES_UI_PREBUILT="1")
    assert r.returncode == 0, r.stderr
    assert "rushes/data/ui/index.html" in names and not (tmp_path / "npm.log").exists()


# ---------------------------------------------------------------------------------------------- private npm cache
FAKE_NPM_EACCES = """#!/bin/sh
echo "$@" >> "$NPM_LOG"
echo "npm error code EACCES" >&2
echo "npm error syscall mkdir" >&2
echo "npm error path $HOME/.npm/_cacache/index-v5/aa" >&2
echo "npm error errno -13" >&2
exit 243
"""


def _hook(monkeypatch):  # noqa: ANN202
    """hatch_build.py as a module, with a stand-in for hatchling (not installed in the test environment)."""
    import importlib.util
    import types

    iface = types.ModuleType("hatchling.builders.hooks.plugin.interface")
    iface.BuildHookInterface = type("BuildHookInterface", (), {})
    for name in ("hatchling", "hatchling.builders", "hatchling.builders.hooks", "hatchling.builders.hooks.plugin"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, iface.__name__, iface)
    spec = importlib.util.spec_from_file_location("rushes_hatch_build", ROOT / "hatch_build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _npm(tmp_path: Path, script: str) -> Path:
    npm = tmp_path / "bin" / "npm"
    npm.parent.mkdir(exist_ok=True)
    npm.write_text(script)
    npm.chmod(0o755)
    return npm


def _ui(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    (root / "ui").mkdir(parents=True)
    (root / "ui" / "package.json").write_text('{"name": "rushes-ui", "private": true}')
    return root


@pytest.mark.skipif(os.name == "nt", reason="a shell-script npm")
def test_ui_build_uses_a_private_npm_cache(tmp_path, monkeypatch):
    hb = _hook(monkeypatch)
    monkeypatch.delenv("npm_config_cache", raising=False)
    monkeypatch.delenv("NPM_CONFIG_CACHE", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("NPM_LOG", str(tmp_path / "npm.log"))
    dist = hb.ui_dist(_ui(tmp_path), prebuilt=False, npm=str(_npm(tmp_path, FAKE_NPM)))
    assert (dist / "index.html").is_file()
    cache = tmp_path / "xdg" / "rushes-npm"
    assert (tmp_path / "npm.log").read_text().splitlines() == [
        f"ci --ignore-scripts --cache {cache}",
        f"run build --cache {cache}",
    ]


@pytest.mark.skipif(os.name == "nt", reason="a shell-script npm")
def test_ui_build_keeps_the_users_npm_cache_setting(tmp_path, monkeypatch):
    hb = _hook(monkeypatch)
    monkeypatch.setenv("npm_config_cache", str(tmp_path / "mine"))
    monkeypatch.setenv("NPM_LOG", str(tmp_path / "npm.log"))
    hb.ui_dist(_ui(tmp_path), prebuilt=False, npm=str(_npm(tmp_path, FAKE_NPM)))
    assert (tmp_path / "npm.log").read_text().splitlines() == ["ci --ignore-scripts", "run build"]


@pytest.mark.skipif(os.name == "nt", reason="a shell-script npm")
def test_ui_build_eacces_names_the_fix(tmp_path, monkeypatch):
    hb = _hook(monkeypatch)
    monkeypatch.delenv("npm_config_cache", raising=False)
    monkeypatch.delenv("NPM_CONFIG_CACHE", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("NPM_LOG", str(tmp_path / "npm.log"))
    with pytest.raises(RuntimeError) as e:
        hb.ui_dist(_ui(tmp_path), prebuilt=False, npm=str(_npm(tmp_path, FAKE_NPM_EACCES)))
    msg = str(e.value)
    assert "npm ci" in msg and "EACCES" in msg and "exit 243" in msg
    assert "npm_config_cache=" in msg and "uv build" in msg
    assert "sudo chown -R $USER ~/.npm" in msg


# ------------------------------------------------------------------------------- an install from git without Node (#368)
def test_without_node_the_wheel_is_built_without_the_studio_and_says_so(tmp_path, monkeypatch, capsys):
    hb = _hook(monkeypatch)
    monkeypatch.delenv("RUSHES_UI_BUILD", raising=False)
    assert hb.ui_dist(_ui(tmp_path), prebuilt=False, npm=None) is None
    said = capsys.readouterr().err
    assert "WARNING" in said and "without the studio" in said and "Node.js 22.12 or newer" in said
    assert "rushes doctor" in said and "cached" in said and "then this again" not in said  # the same again brings this build back
    assert "everything else works" not in said and "npm" in said


def test_without_node_pages_that_are_already_built_are_shipped(tmp_path, monkeypatch, capsys):
    hb = _hook(monkeypatch)
    monkeypatch.delenv("RUSHES_UI_BUILD", raising=False)
    root = _ui(tmp_path)
    (root / "ui" / "dist").mkdir()
    (root / "ui" / "dist" / "index.html").write_text("<!doctype html>")
    assert hb.ui_dist(root, prebuilt=False, npm=None) == root / "ui" / "dist"
    assert "already built" in capsys.readouterr().err


def test_a_release_never_goes_out_without_the_studio(tmp_path, monkeypatch):
    hb = _hook(monkeypatch)
    root = _ui(tmp_path)
    (root / "ui" / "dist").mkdir()
    (root / "ui" / "dist" / "index.html").write_text("<!doctype html>")  # an old build does not count
    monkeypatch.setenv("RUSHES_UI_BUILD", "require")
    with pytest.raises(RuntimeError, match="Node.js 22.12 or newer"):
        hb.ui_dist(root, prebuilt=False, npm=None)


def test_the_studio_can_be_left_out_and_a_wrong_word_is_refused(tmp_path, monkeypatch):
    hb = _hook(monkeypatch)
    monkeypatch.setenv("RUSHES_UI_BUILD", "skip")
    assert hb.ui_dist(_ui(tmp_path), prebuilt=False, npm="/no/such/npm") is None  # npm is not even started
    monkeypatch.setenv("RUSHES_UI_BUILD", "maybe")
    with pytest.raises(RuntimeError, match="auto, require or skip"):
        hb.ui_dist(tmp_path / "tree", prebuilt=False, npm=None)


@pytest.mark.parametrize(
    ("said", "good"),
    [
        *(("v22.12.0", True), ("v22.24.0\n", True), ("v24.1.0\n", True), ("v25.0.0-nightly2026", True)),
        *(("v22.0.0", False), ("v22.4.0", False), ("v22.11.0", False), ("v18.19.1", False), ("", False), ("what", False)),
    ],
)
def test_an_old_node_counts_as_none(said, good, monkeypatch):
    hb = _hook(monkeypatch)
    monkeypatch.setattr(hb.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(hb.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, said, ""))
    assert hb.find_npm() == ("/bin/npm" if good else None)


def test_the_node_that_is_asked_for_is_the_one_the_locked_tools_need(monkeypatch):
    """One number: the build hook, the words of Rushes, ui/package.json, and what the build tools in the lock file say."""
    from rushes import firstaid

    hb = _hook(monkeypatch)
    lock = json.loads((ROOT / "ui" / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    least = f">={hb.NODE_MIN[0]}.{hb.NODE_MIN[1]}"
    assert hb.NEED == firstaid.NODE
    assert json.loads((ROOT / "ui" / "package.json").read_text(encoding="utf-8"))["engines"]["node"] == least
    assert lock[""]["engines"]["node"] == least
    for tool in ("vite", "rolldown"):  # what `npm run build` starts
        wants = lock[f"node_modules/{tool}"]["engines"]["node"]
        assert f"{least}.0" in wants, f"{tool} wants {wants}"


@pytest.mark.parametrize(
    ("said", "cache"), [("npm error code EACCES\n", True), ("SyntaxError: no export named styleText\n", False)]
)
def test_a_failed_npm_step_speaks_of_the_cache_only_when_that_is_the_cause(said, cache, monkeypatch):
    hb = _hook(monkeypatch)
    monkeypatch.setattr(hb.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", said))
    with pytest.raises(RuntimeError) as e:
        hb._npm("npm", ["run", "build"], Path(), Path("/c"))
    text = str(e.value)
    assert ("npm_config_cache" in text) == ("chown" in text) == cache and "RUSHES_UI_BUILD=skip" in text and said.strip() in text


def test_every_workflow_that_builds_a_wheel_demands_the_studio():
    """`uv build` without Node makes a wheel without the studio; what is published, or tested as if it was, must not be one."""
    yaml = pytest.importorskip("yaml")
    seen = 0
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
        for name, job in doc["jobs"].items():
            for step in job.get("steps", []):
                if "uv build" in step.get("run", ""):
                    env = {**(doc.get("env") or {}), **(job.get("env") or {}), **(step.get("env") or {})}
                    assert env.get("RUSHES_UI_BUILD") == "require", f"{wf.name}: {name}"
                    seen += 1
    assert seen >= 6


@uv_only
@pytest.mark.slow
def test_an_install_from_git_works_without_node(tmp_path):
    """The whole way of #368: `pip install git+...` on a computer that has no Node."""
    tree = _tree(tmp_path)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(tree)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A", "-f"], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    few = tmp_path / "few"
    few.mkdir()
    for tool in ("git", "uv"):
        if os.name != "nt":
            (few / tool).symlink_to(Path(shutil.which(tool)).resolve())
    env = {k: v for k, v in os.environ.items() if not k.startswith("RUSHES_UI")}
    if os.name != "nt":
        env["PATH"] = f"{few}:/usr/bin:/bin"
        if shutil.which("node", path=env["PATH"]):
            pytest.skip("Node is part of the system here")
    else:
        node = shutil.which("node")
        gone = str(Path(node).parent).lower() if node else ""
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if p.rstrip("\\/").lower() != gone)
    venv = tmp_path / "venv"
    subprocess.run(["uv", "venv", "-q", "--python", sys.executable, str(venv)], env=env, check=True)
    r = subprocess.run(
        ["uv", "pip", "install", "--no-deps", "--python", str(venv), f"rushes @ git+{tree.as_uri()}"],
        env=env, capture_output=True, text=True, encoding="utf-8",
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    (cli,) = venv.rglob("rushes/cli.py")
    assert (cli.parent / "data" / "registry.yaml").is_file() and not (cli.parent / "data" / "ui").exists()


def test_required_ui_needs_its_source(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_UI_BUILD", "require")
    with pytest.raises(RuntimeError, match="ui/package.json"):
        _hook(monkeypatch).ui_dist(tmp_path, prebuilt=False, npm=None)
