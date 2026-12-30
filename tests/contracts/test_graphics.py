"""Layer-1 contracts of the graphics family (DESIGN 8.3): HyperFrames, its Node, LUMEN's page and Cinetic Studio's type
tools are called as components/registry.yaml states. Recorders stand in for every process, browser and module."""

from __future__ import annotations

import base64
import contextlib
import inspect
import json
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from rushes import closed, contracts, tools
from rushes.engines import graphics
from rushes.engines import graphics_cinetic as gc
from rushes.engines.ports import EngineError
from rushes.generate import lumen

HF = contracts.invocation("hyperframes")
NODE = contracts.invocation("node")
LUMEN = contracts.invocation("lumen")
CINETIC = contracts.invocation("cinetic")


def _done(stdout: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 0, stdout, "")


# ------------------------------------------------------------------------------------------------- HyperFrames: render
@pytest.fixture
def render(monkeypatch, tmp_path):
    """Runs the engine with a recorder in place of the HyperFrames process; returns what it was given."""
    d, seen = tmp_path / "hyperframes", {}

    def run(cmd, **kw):
        seen.update(cmd=cmd[cmd.index("/opt/n/bin/node") :], launcher=cmd[: cmd.index("/opt/n/bin/node")], **kw)
        Path(cmd[cmd.index("--output") + 1]).write_bytes(b"clip")
        return _done()

    monkeypatch.setattr(tools, "hyperframes_status", lambda: {"ok": True, "dir": str(d), "node": "/opt/n/bin/node"})
    monkeypatch.setattr(tools, "find_node", lambda _d=None: ("/opt/n/bin/node", ""))
    monkeypatch.setattr(graphics, "prepare_project", lambda _req, project: project.mkdir(parents=True))
    monkeypatch.setattr(graphics, "conform", lambda _out, n, _fps: n)
    monkeypatch.setattr(graphics, "check_clip", lambda _out, _n: None)
    monkeypatch.setattr(graphics.subprocess, "run", run)
    req = types.SimpleNamespace(duration=2.0, fps=30000 / 1001)
    graphics._render_hyperframes(req, types.SimpleNamespace(scratch=tmp_path, log=lambda _m: None))
    return seen | {"d": d, "out": tmp_path / "clip.mov"}


def _render_want(render) -> dict:
    return contracts.filled(HF["argv"], fps="30000/1001", out=render["out"])


def test_the_hyperframes_render_honours_the_contract(render):
    node, script, subcommand, project = render["cmd"][:4]
    assert (node, subcommand) == ("/opt/n/bin/node", HF["subcommand"])
    assert Path(script) == tools.hyperframes_bin(render["d"]) and project == render["cwd"]
    assert contracts.argv_mismatches(render["cmd"], _render_want(render)) == []
    assert contracts.kwarg_mismatches(render["env"], HF["env"]) == []
    assert contracts.kwarg_mismatches(render["env"], {k: str(render["d"] / v) for k, v in HF["folders"].items()}) == []


@pytest.mark.parametrize("flag", sorted(HF["argv"]))
def test_a_mutated_hyperframes_flag_fails_the_contract(render, flag):
    cmd, want = list(render["cmd"]), _render_want(render)
    i = cmd.index(flag)
    without = cmd[:i] + cmd[i + (1 if want[flag] is True else 2) :]
    assert contracts.argv_mismatches(without, want)
    if want[flag] is not True:
        cmd[i + 1] = "other"
        assert contracts.argv_mismatches(cmd, want)


@pytest.mark.parametrize("name", sorted(HF["env"]))
def test_a_mutated_hyperframes_variable_fails_the_contract(render, name):
    env = dict(render["env"])
    env.pop(name)
    assert contracts.kwarg_mismatches(env, HF["env"])
    assert contracts.kwarg_mismatches(env | {name: "0"}, HF["env"])


# ------------------------------------------------------------------------------------------------- Node: which one
def _probe_nodes(monkeypatch, versions: dict[str, str], env_node: str) -> tuple[str | None, list]:
    """`tools.find_node` over fake binaries: ``env_node`` as RUSHES_NODE, ``path-node`` on PATH."""
    calls: list = []

    def run(cmd, **_kw):
        calls.append(cmd)
        return _done(versions[cmd[0]])

    monkeypatch.setenv("RUSHES_NODE", env_node)
    monkeypatch.setattr(tools, "_manifest", lambda _d: {})
    monkeypatch.setattr(tools, "_private_candidate", lambda: None)
    monkeypatch.setattr(tools.shutil, "which", lambda _name: "path-node")
    monkeypatch.setattr(tools.subprocess, "run", run)
    monkeypatch.setattr(tools.procs, "run_group", run)
    return tools.find_node(Path("unused"))[0], calls


def test_node_is_asked_its_version_and_must_be_new_enough(monkeypatch):
    low = NODE["minimum"]
    major, minor, _patch = (int(x) for x in low.split("."))
    older = f"v{major}.{minor - 1}.9\n"
    found, calls = _probe_nodes(monkeypatch, {"env-node": older, "path-node": f"v{low}\n"}, "env-node")
    assert found == "path-node"
    assert calls == [[n, *NODE["version"]] for n in ("env-node", "path-node")]
    found, _calls = _probe_nodes(monkeypatch, {"env-node": f"v{low}\n", "path-node": f"v{low}\n"}, "env-node")
    assert found == "env-node"  # RUSHES_NODE first
    found, _calls = _probe_nodes(monkeypatch, {"env-node": older, "path-node": older}, "env-node")
    assert found is None


# ------------------------------------------------------------------------------------------------- Node: the install
@pytest.fixture
def install(monkeypatch, tmp_path, request):
    """Runs the installer with a recorder for every command; returns [(argv, env), ...]."""
    system = getattr(request, "param", "linux-x64")
    monkeypatch.setattr(tools, "_platform", lambda: system)
    d, calls = tmp_path / ("hyperframes" if system == "linux-x64" else "Vidéos privées"), []
    node = str(tmp_path / "bin" / "node")
    status = iter([{"ok": False}, {"ok": True}])

    def run(cmd, cwd, env):
        calls.append((cmd, env))
        if "ci" in cmd:
            pkg = cwd / "node_modules" / "hyperframes"
            pkg.mkdir(parents=True)
            (pkg / "package.json").write_text(json.dumps({"version": tools.HYPERFRAMES_PIN}))
            return ""
        exe = d / "chrome" / ("chrome-headless-shell.exe" if system == "win-x64" else "chrome-headless-shell")
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        return f"chrome-headless-shell@{tools.CHROME_PIN} {exe}\n"

    monkeypatch.setattr(tools, "install_dir", lambda: d)
    monkeypatch.setattr(tools, "find_node", lambda _d=None: (node, ""))
    monkeypatch.setattr(tools, "hyperframes_status", lambda: next(status))
    monkeypatch.setattr(tools, "shell_digest", lambda _folder: next(iter(tools.CHROME_DIGESTS)))
    monkeypatch.setattr(tools, "_run", run)
    tools.install_hyperframes()
    return {"calls": calls, "node": node, "d": d}


@pytest.mark.parametrize("install", ["linux-x64", "win-x64", "darwin-arm64"], indirect=True)
def test_the_install_honours_the_contract(install):
    (npm, env), (browser, _env) = install["calls"]
    assert contracts.argv_mismatches(npm, NODE["npm"]) == []
    assert contracts.kwarg_mismatches(env, NODE["env"]) == []
    assert env["PATH"].startswith(str(Path(install["node"]).parent))
    want = contracts.filled(HF["browser"], chrome=tools.CHROME_PIN, dir=install["d"] / "chrome")
    assert browser[0] == install["node"] and browser[1].endswith("main-cli.js")
    assert contracts.argv_mismatches(browser, want) == []


@pytest.mark.parametrize("flag", sorted(NODE["npm"]))
def test_a_dropped_npm_argument_fails_the_contract(install, flag):
    npm = install["calls"][0][0]
    assert contracts.argv_mismatches([a for a in npm if a != flag], NODE["npm"])


@pytest.mark.parametrize("flag", sorted(HF["browser"]))
def test_a_mutated_browser_argument_fails_the_contract(install, flag):
    want = contracts.filled(HF["browser"], chrome=tools.CHROME_PIN, dir=install["d"] / "chrome")
    browser = list(install["calls"][1][0])
    browser[browser.index(flag) + 1] = "chrome-headless-shell@latest"
    assert contracts.argv_mismatches(browser, want)


# ------------------------------------------------------------------------------------------------- LUMEN
PNG = "data:image/png;base64," + base64.b64encode(b"frame").decode()


@pytest.fixture
def studio(monkeypatch, tmp_path):
    """Runs the child process's job with a recorder for Playwright and ffmpeg; returns what each was given."""
    seen: dict = {"scripts": [], "frames": [], "piped": 0}
    pw, page = MagicMock(), MagicMock()
    pw.chromium.launch.return_value.new_page.return_value = page

    def evaluate(script, arg=None):
        if script == lumen._SETUP:
            seen["scripts"].append(script)
            return {"loop_s": 0.2, "renderer": "fake"}
        seen["frames"].append(arg)
        return PNG

    def popen(cmd, **kw):
        seen["ffmpeg"] = cmd
        ff = MagicMock()
        ff.wait.return_value = 0
        return ff

    page.evaluate.side_effect = evaluate
    api = types.ModuleType("playwright.sync_api")
    api.sync_playwright = lambda: contextlib.nullcontext(pw)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    monkeypatch.setattr(lumen.subprocess, "Popen", popen)
    job = {"kind": "loop", "checkout": str(tmp_path), "out": str(tmp_path / "loop.mkv"), "seed": 7, "fps": 10.0}
    assert lumen._child(job)["frames"] == 2
    return seen | {"pw": pw, "page": page, "index": tmp_path / "index.html"}


def test_the_lumen_browser_honours_the_contract(studio):
    kw = dict(studio["pw"].chromium.launch.call_args.kwargs)
    (proxy,) = [a for a in kw["args"] if a.startswith("--proxy-server=")]
    shut = closed.browser_args(int(proxy.rpartition(":")[2]))
    assert set(shut) < set(kw["args"])
    kw["args"] = [a for a in kw["args"] if a not in shut]
    assert contracts.kwarg_mismatches(kw, LUMEN["launch"]) == []
    studio["page"].goto.assert_called_once_with(studio["index"].as_uri())
    assert studio["frames"] == [0.0, 0.5]  # one whole period: the phase that would repeat frame 0 is left out


@pytest.mark.parametrize(
    "url,allowed",
    [
        ("js/engine.js", True),
        ("file:///x/index.html", False),
        ("file://server/share/x", False),
        ("https://fonts.example/x.css", False),
    ],
)
def test_the_lumen_page_reaches_its_own_files_only(studio, url, allowed):
    pattern, handler = studio["page"].route.call_args.args
    route = MagicMock()
    route.request.url = url if "://" in url else f"{studio['index'].parent.as_uri()}/{url}"
    handler(route)
    assert pattern == LUMEN["network"]["pattern"]
    assert (route.continue_.called, route.abort.called) == (allowed, not allowed)


def test_the_lumen_page_opens_no_websocket(studio):
    """``page.route`` does not see WebSockets: they have their own route, which closes them."""
    pattern, handler = studio["page"].route_web_socket.call_args.args
    socket = MagicMock()
    handler(socket)
    assert pattern == LUMEN["network"]["pattern"]
    socket.close.assert_called_once_with()
    socket.connect_to_server.assert_not_called()


def test_the_lumen_routes_are_set_before_the_page_loads(studio):
    names = [c[0] for c in studio["page"].method_calls]
    assert max(names.index("route"), names.index("route_web_socket")) < names.index("goto")


def test_the_lumen_page_is_driven_as_the_contract_states(studio):
    (setup,) = studio["scripts"]
    script = setup + lumen._FRAME
    assert [c for c in LUMEN["page"] if c not in script] == []


def test_the_lumen_frames_are_piped_as_the_contract_states(studio):
    cmd = studio["ffmpeg"]
    i = cmd.index("-i")
    assert contracts.argv_mismatches(cmd[:i], contracts.filled(LUMEN["frames_in"], fps="10.0")) == []
    assert contracts.argv_mismatches(cmd[i:], contracts.filled(LUMEN["frames_out"], frames=2)) == []


@pytest.mark.parametrize("side,flag", [(s, f) for s in ("frames_in", "frames_out") for f in sorted(LUMEN[s])])
def test_a_mutated_lumen_pipe_flag_fails_the_contract(studio, side, flag):
    cmd = studio["ffmpeg"]
    i = cmd.index("-i")
    part = cmd[:i] if side == "frames_in" else cmd[i:]
    want = contracts.filled(LUMEN[side], fps="10.0", frames=2)
    j = part.index(flag)
    assert contracts.argv_mismatches(part[:j] + part[j + 2 :], want)
    assert contracts.argv_mismatches(part[: j + 1] + ["other"] + part[j + 2 :], want)


# ------------------------------------------------------------------------------------------------- Cinetic Studio
class _Recorder:
    """Stands in for ``kinetic`` and its ``lettering``: every call lands in ``calls`` as (name, args, kwargs)."""

    def __init__(self):
        self.calls: list = []
        self.lt = types.SimpleNamespace(shape=self._shape)

    def _note(self, name, args, kw):
        self.calls.append((name, args, kw))

    def _shape(self, *args, **kw):
        self._note("shape", args, kw)

        def place(*a, **k):
            self._note("place", a, k)
            return types.SimpleNamespace(fits=lambda box: self._note("fits", (box,), {}) or True, text=args[1])

        return types.SimpleNamespace(width=lambda size: self._note("width", (size,), {}) or size, place=place)

    def Phrase(self, *args, **kw):  # noqa: N802 - kinetic's class name
        self._note("Phrase", args, kw)
        parts = tuple(args[0].text.split())
        reading = types.SimpleNamespace(box=(1, 1, 2, 2), draw=lambda *a, **k: self._note("draw", a, k))

        def read(*a, **k):
            self._note("read", a, k)
            return (reading,)

        return types.SimpleNamespace(parts=parts, read=read)

    def of(self, name):
        return [(a, k) for n, a, k in self.calls if n == name]


@pytest.fixture
def card(monkeypatch, tmp_path):
    """Draws a two-line card with a recorder for Cinetic, Skia and the encoder pipe."""
    seen: dict = {}

    def pipe(cmd, **_kw):
        seen["ffmpeg"] = cmd
        p = MagicMock()
        p.finish.return_value = (0, "")
        return p

    monkeypatch.setitem(sys.modules, "skia", MagicMock())
    monkeypatch.setattr(gc, "Pipe", pipe)
    kinetic = _Recorder()
    brief = gc.Brief("lower-third", "Ana Diaz", subtitle="Host", duration=1.0, font=str(gc.MEDIUM))
    assert gc.render_brief(brief, 640, 200, 30.0, tmp_path / "clip.mov", kinetic) == 30
    return seen | {"kinetic": kinetic, "out": tmp_path / "clip.mov"}


def test_cinetic_type_is_shaped_placed_and_read_as_the_contract_states(card):
    k = card["kinetic"]
    assert all(len(a) == len(CINETIC["shape"]) and not kw for a, kw in k.of("shape"))
    assert list(dict.fromkeys(a[1] for a, _kw in k.of("shape"))) == ["Ana Diaz", "Host"]
    for args, kw in k.of("place"):
        assert len(args) == 3 and contracts.kwarg_mismatches(kw, CINETIC["place"]) == []
    assert len(k.of("fits")) == len(k.of("Phrase")) == 2
    animated = [(a, kw) for a, kw in k.of("read") if "offset" in kw]
    assert animated and all(kw["half"] == CINETIC["read"]["half_frames"] / 30.0 for _a, kw in animated)
    assert all(set(kw) == {"half", "offset"} for _a, kw in animated)
    assert k.of("draw") and all(set(kw) == set(CINETIC["draw"]) and len(a) == 2 for a, kw in k.of("draw"))


def test_cinetic_frames_keep_their_alpha(card):
    cmd = card["ffmpeg"]
    i = cmd.index("-i")
    assert contracts.argv_mismatches(cmd[:i], contracts.filled(CINETIC["frames_in"], size="640x200", fps="30")) == []
    assert contracts.argv_mismatches(cmd[i:], CINETIC["frames_out"]) == []
    for flag in CINETIC["frames_out"]:
        j = cmd.index(flag, i)
        assert contracts.argv_mismatches(cmd[i:j] + cmd[j + 2 :], CINETIC["frames_out"])


@pytest.mark.parametrize("key", sorted(CINETIC["place"]))
def test_a_mutated_cinetic_placement_fails_the_contract(card, key):
    _args, kw = card["kinetic"].of("place")[0]
    assert contracts.kwarg_mismatches({k: v for k, v in kw.items() if k != key}, CINETIC["place"])
    assert contracts.kwarg_mismatches(kw | {key: "other"}, CINETIC["place"])


def test_the_installed_cinetic_studio_takes_those_calls(card, monkeypatch):
    """Skipped where Cinetic Studio or the cinetic extra is not installed."""
    monkeypatch.delitem(sys.modules, "skia")  # the recorder's stand-in
    pytest.importorskip("skia", exc_type=ImportError)
    pytest.importorskip("uharfbuzz")
    status = gc.cinetic_status()
    if not status["ok"]:
        pytest.skip(status["reason"])
    monkeypatch.setattr(gc, "_LOADED", {})
    try:
        kinetic = gc.load_cinetic(status["dir"])
    except EngineError as e:
        pytest.fail(str(e))
    try:
        line = kinetic.lt.shape(str(gc.MEDIUM), "Ana Diaz")
        run = line.place(20.0, 320.0, 100.0, align=0.5, center_ink=True)
        targets = {
            "shape": kinetic.lt.shape,
            "width": line.width,
            "place": line.place,
            "fits": run.fits,
            "Phrase": kinetic.Phrase,
            "read": kinetic.Phrase(run).read,
            "draw": kinetic.Phrase(run).read(10.0, [0.0, 0.0], half=1.0)[0].draw,
        }
        for name, args, kw in card["kinetic"].calls:
            args = (run,) if name == "Phrase" else args
            inspect.signature(targets[name]).bind(*args, **kw)
    finally:
        for module in ("kinetic", "lettering"):
            sys.modules.pop(module, None)
