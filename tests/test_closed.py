"""Page renderers run without the user's secrets and without a network (`rushes.closed`). Nothing here asks the internet:
a listener on this computer stands in for it, inside a namespace of its own when a page is really rendered."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from rushes import closed, tools

SECRETS = {
    "MADE_UP_API_KEY": "s", "OPENAI_API_KEY": "s", "AWS_SECRET_ACCESS_KEY": "s", "NVIDIA_API_KEY": "s", "VK_TOKEN": "s",
    "RUSHES_REMOTE_TOKEN": "s", "HTTPS_PROXY": "http://user:pw" + "@proxy.example:3128", "NODE_OPTIONS": "--inspect",
    "NPM_TOKEN": "s", "HF_TOKEN": "s", "UV_INDEX_PASSWORD": "s", "SSH_AUTH_SOCK": "/x", "GITHUB_TOKEN": "s",
}  # fmt: skip
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="network namespaces are Linux's")
SHOW_ENV = "import json,os;print(json.dumps(dict(os.environ)))"


def _namespace() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    with closed.closed_command([sys.executable, "-c", ""]) as shut:
        subprocess.run(shut.command, check=True, timeout=30)
        return shut.network == closed.NAMESPACE


needs_namespace = pytest.mark.skipif(not _namespace(), reason="this system allows no network namespace")


@pytest.fixture
def secrets(monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)


# ------------------------------------------------------------------------------------------------- the environment
def test_an_unlisted_variable_never_reaches_a_child(secrets, tmp_path):
    """The real child of a render sees none of them, and only the proxies that lead nowhere."""
    port = 9
    env = tools.hyperframes_env(tmp_path) | closed.node_env(port)
    with closed.closed_command([sys.executable, "-c", SHOW_ENV]) as shut:
        got = json.loads(subprocess.run(shut.command, env=env, capture_output=True, text=True, check=True).stdout)
    assert not set(got) & (set(SECRETS) - {"NODE_OPTIONS", "HTTPS_PROXY"})
    assert "pw@" not in json.dumps(got) and "--inspect" not in got["NODE_OPTIONS"]
    assert {v for k, v in got.items() if k.lower().endswith("_proxy") and k.lower() != "no_proxy"} == {"http://127.0.0.1:9"}


def test_the_page_environment_is_what_each_system_needs(monkeypatch):
    base = {"PATH": "p", "HOME": "h", "LC_ALL": "C", "Path": "w", "SystemRoot": "r", "UserProfile": "u", "TEMP": "t", "KEY": "s"}
    monkeypatch.setattr(closed.os, "name", "posix")
    assert closed.page_env(base) == {"PATH": "p", "HOME": "h", "LC_ALL": "C", "TEMP": "t"}
    monkeypatch.setattr(closed.os, "name", "nt")  # names have no case on Windows
    win = closed.page_env({k: v for k, v in base.items() if k != "PATH"})
    monkeypatch.undo()
    assert win == {"PATH": "w", "HOME": "h", "LC_ALL": "C", "SYSTEMROOT": "r", "USERPROFILE": "u", "TEMP": "t"}


@pytest.mark.parametrize("name", ["PATH", "HOME", "TMPDIR", "LANG", "LD_LIBRARY_PATH", "FONTCONFIG_FILE", "XDG_CACHE_HOME",
    "VK_ICD_FILENAMES", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATHEXT", "COMSPEC",
    "PROGRAMFILES", "PROCESSOR_ARCHITECTURE", "HYPERFRAMES_FFMPEG_PATH", "PLAYWRIGHT_BROWSERS_PATH"])  # fmt: skip
def test_what_a_renderer_needs_is_kept(name):
    assert closed.page_env({name: "x"}) == {name: "x"}


def test_installers_keep_proxies_and_only_their_own_sign_in(secrets, monkeypatch, tmp_path):
    monkeypatch.setenv("https_proxy", "http://proxy.example:3128")
    monkeypatch.setenv("npm_config_registry", "https://npm.example")
    npmrc = tmp_path / "npmrc"
    npmrc.write_text("//npm.example/:_authToken=${NPM_TOKEN}\n")
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", str(npmrc))
    never = {
        "MADE_UP_API_KEY",
        "OPENAI_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "NVIDIA_API_KEY",
        "RUSHES_REMOTE_TOKEN",
        "GITHUB_TOKEN",
    }
    own = {"": set(), "npm": {"NPM_TOKEN"}, "python": {"UV_INDEX_PASSWORD"}, "git": set(), "huggingface": {"HF_TOKEN"}}
    for installer, mine in own.items():
        env = closed.install_env(installer)
        assert not never & set(env)
        assert {"NPM_TOKEN", "UV_INDEX_PASSWORD", "HF_TOKEN"} & set(env) == mine
        assert "HTTPS_PROXY" in env and (os.name == "nt" or "https_proxy" in env)
    assert closed.install_env("npm")["NPM_CONFIG_REGISTRY" if os.name == "nt" else "npm_config_registry"] == "https://npm.example"


def test_the_source_card_browser_gets_no_secret(secrets, monkeypatch):
    from rushes import cards

    class Started(Exception):
        pass

    def popen(_cmd, **kw):
        assert not set(kw["env"]) & set(SECRETS) and "PATH" in kw["env"]
        raise Started

    monkeypatch.setattr(cards.subprocess, "Popen", popen)
    with pytest.raises(Started):
        cards._run_browser({"operation": "info"}, 1000)  # noqa: SLF001


# ------------------------------------------------------------------------------------------------- the network
def test_the_closed_proxy_refuses_and_cannot_be_taken():
    with closed.closed_proxy() as port:
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=5)
        with socket.socket() as other, pytest.raises(OSError):
            other.bind(("127.0.0.1", port))


CONNECT = "import socket,sys;socket.create_connection(('127.0.0.1',int(sys.argv[1])),timeout=5);print('in')"
SELF = (
    "import os,socket;s=socket.create_server(('127.0.0.1',0));socket.create_connection(s.getsockname(),timeout=5);"
    "print(os.getuid(),os.getgid(),open('/proc/self/status').read().split('CapEff:')[1].split()[0])"
)


@needs_namespace
def test_the_namespace_holds_only_its_own_loopback():
    with socket.create_server(("127.0.0.1", 0)) as here:
        port = str(here.getsockname()[1])
        with closed.closed_command([sys.executable, "-c", CONNECT, port]) as shut:
            r = subprocess.run(shut.command, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and "in" not in r.stdout.split() and "refused" in r.stderr.lower()
    with closed.closed_command([sys.executable, "-c", SELF]) as shut:
        out = subprocess.run(shut.command, capture_output=True, text=True, timeout=30, check=True).stdout.split()
        assert (shut.network, shut.why) == (closed.NAMESPACE, "")
    assert out[:2] == [str(os.getuid()), str(os.getgid())]  # the browser's own sandbox needs a real user in there
    assert os.getuid() == 0 or int(out[2], 16) == 0  # and the program holds no rights over the namespace


@linux_only
def test_without_a_namespace_the_program_still_runs_and_says_so(tmp_path, monkeypatch):
    launcher = tmp_path / "closed.py"
    source = Path(closed.__file__).read_text()
    launcher.write_text(source.replace("    unshare_network()\n", "    raise PermissionError(1, 'Operation not permitted')\n", 1))
    monkeypatch.setattr(closed, "__file__", str(launcher))
    with closed.closed_command([sys.executable, "-c", "print('drawn')"]) as shut:
        r = subprocess.run(shut.command, capture_output=True, text=True, timeout=30)
        network, why = shut.network, shut.why
    assert (r.returncode, r.stdout.strip(), network) == (0, "drawn", closed.SETTINGS)
    assert "Operation not permitted" in why and why in closed.warning("graphics", why)
    assert closed.record(network, why) == {"network": "settings", "network_why": why}


def test_other_systems_run_the_program_directly_and_record_it(monkeypatch):
    monkeypatch.setattr(closed.sys, "platform", "win32")
    with closed.closed_command(["node", "x"]) as shut:
        assert (shut.command, shut.network) == (["node", "x"], closed.SETTINGS)
        assert "no network namespaces" in shut.why
    assert closed.warning("graphics", "x") == ""


@linux_only
def test_a_missing_program_is_an_error_not_a_hang():
    with closed.closed_command(["/no/such/program"]) as shut:
        r = subprocess.run(shut.command, capture_output=True, text=True, timeout=30)
    assert r.returncode == 127 and "/no/such/program" in r.stderr


GUARDED = """
import http from "node:http"; import net from "node:net"; import dns from "node:dns/promises"; import dgram from "node:dgram";
import { Worker } from "node:worker_threads"; import { execFile, execFileSync } from "node:child_process";
const code = (e) => e.cause?.code ?? e.code;
const said = {};
const local = http.createServer((q, r) => r.end("ok")).listen(0, "127.0.0.1", async () => {
  const at = local.address().port;
  for (const h of ["127.0.0.1", "localhost"]) said[h] = await (await fetch(`http://${h}:${at}/`)).text().catch(code);
  said.fetch = await fetch("http://203.0.113.7/").then(() => "out", code);
  said.name = await fetch("https://name.example/").then(() => "out", code);
  said.lookup = await dns.lookup("name.example").then(() => "out", code);
  said.resolve = await dns.resolve4("name.example").then(() => "out", code);
  said.socket = await new Promise((ok) => net.connect(80, "203.0.113.7").on("connect", () => ok("out")).on("error", (e) => ok(code(e))));
  said.udp = await new Promise((ok) => dgram.createSocket("udp4").send("x", 53, "203.0.113.7", (e) => ok(e ? code(e) : "out")));
  const ask = `require("net").connect(80,"203.0.113.7").on("error",(e)=>`;
  said.worker = await new Promise((ok) => new Worker(ask + `require("worker_threads").parentPort.postMessage(e.code))`, { eval: true }).on("message", ok));
  said.child = execFileSync(process.execPath, ["-e", ask + "console.log(e.code))"]).toString().trim();
  // a child, a program or a thread that is given an environment of its own is closed too
  const bare = { SystemRoot: process.env.SystemRoot, NODE_OPTIONS: "" };
  said.bareChild = execFileSync(process.execPath, ["-e", ask + "console.log(e.code))"], { env: bare }).toString().trim();
  said.bareAsync = await new Promise((ok) => execFile(process.execPath, ["-e", ask + "console.log(e.code))"], { env: bare }, (_e, out) => ok(out.trim())));
  said.bareWorker = await new Promise((ok) => new Worker(ask + `require("worker_threads").parentPort.postMessage(e.code))`, { eval: true, env: {} }).on("message", ok));
  // a lookup of its own cannot send "localhost" elsewhere
  const elsewhere = (_n, o, cb) => (o.all ? cb(null, [{ address: "203.0.113.7", family: 4 }]) : cb(null, "203.0.113.7", 4));
  local.on("connection", (s) => s.on("error", () => 0));
  said.lookupOwn = await new Promise((ok) => net.connect({ host: "localhost", port: at, lookup: elsewhere }).on("connect", () => ok("here")).on("error", (e) => ok(code(e))));
  console.log(JSON.stringify(said)); process.exit(0);
});
"""


@pytest.mark.node
def test_node_connects_to_this_computer_only(tmp_path, monkeypatch):
    node, why = tools.find_node()
    if node is None:
        pytest.skip(why)
    script = tmp_path / "ask.mjs"
    script.write_text(GUARDED)
    guard = (
        tmp_path / 'a "folder" with spaces' / closed.NODE_GUARD.name
        if os.name != "nt"
        else tmp_path / "a b" / closed.NODE_GUARD.name
    )
    guard.parent.mkdir()
    monkeypatch.setattr(closed, "NODE_GUARD", shutil.copyfile(closed.NODE_GUARD, guard))
    env = closed.page_env() | {"NODE_OPTIONS": closed.node_env(9)["NODE_OPTIONS"]}
    r = subprocess.run([node, str(script)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    said = json.loads(r.stdout)
    assert (said.pop("127.0.0.1"), said.pop("localhost")) == ("ok", "ok")
    assert (said.pop("lookup"), said.pop("resolve")) == ("ENOTFOUND", "ENOTFOUND")
    assert said.pop("lookupOwn") == "here"
    assert set(said.values()) == {"ENETUNREACH"}, said


SHARES = r"""
import fs from "node:fs"; import fsp from "node:fs/promises"; import net from "node:net"; import { execFile, spawnSync } from "node:child_process";
import { promisify } from "node:util"; import { createServer } from "node:net";
const said = {}, refused = (e) => (String(e.message).includes("refused") ? "refused" : `asked Windows: ${e.code}`);
const on = (s) => new Promise((ok) => s.on("connect", () => ok("connected")).on("error", (e) => ok(refused(e))));
const share = "\\\\192.0.2.1\\share\\x.png"; // an address for documentation: nobody answers there
for (const [name, path] of Object.entries({ share, slashes: "//192.0.2.1/share/x.png", mixed: "\\/192.0.2.1/share", long: "\\\\?\\UNC\\192.0.2.1\\share\\x",
  device: "\\\\.\\UNC\\192.0.2.1\\share", global: "\\\\?\\GLOBALROOT\\Device\\Mup\\192.0.2.1\\share", up: "\\\\.\\C:\\..\\UNC\\192.0.2.1\\share",
  url: new URL("file://192.0.2.1/share/x.png"), bytes: Buffer.from(share) })) said[name] = await fsp.readFile(path).then(() => "read", refused);
said.callback = await new Promise((ok) => fs.stat(share, (e) => ok(refused(e))));
said.native = await new Promise((ok) => fs.realpath.native(share, (e) => ok(refused(e))));
said.stream = await new Promise((ok) => fs.createReadStream(share).on("error", (e) => ok(refused(e))));
said.copyTo = await fsp.copyFile(process.argv[1], share).then(() => "copied", refused);
said.module = await import("file://192.0.2.1/share/x.mjs").then(() => "ran", refused);
said.pipe = await on(net.connect({ path: "\\\\192.0.2.1\\pipe\\x" }));
said.argument = await new Promise((ok) => { try { execFile("ffmpeg", ["-i", "file:" + share], () => ok("started")); } catch (e) { ok(refused(e)); } });
try { spawnSync("cmd", ["/c", "exit"], { cwd: share }); said.folder = "started"; } catch (e) { said.folder = refused(e); }
said.other = await fsp.stat("\\\\localhost\\not-given\\x").then(() => "read", refused);
said.exists = [fs.existsSync(share), await promisify(fs.exists)(share), fs.statSync(share, { throwIfNoEntry: false }) ?? null];
const pipe = `\\\\.\\pipe\\rushes-test-${process.pid}`;
said.works = [fs.existsSync("\\\\?\\" + process.argv[1]), await new Promise((ok) => createServer((c) => c.end()).listen(pipe, () => on(net.connect(pipe)).then(ok))),
  await fsp.stat("\\\\localhost\\given\\x").then(() => "read", refused)];
console.log(JSON.stringify(said)); process.exit(0);
"""


@pytest.mark.node
@pytest.mark.skipif(os.name != "nt", reason="only Windows opens a connection for a path")
def test_a_path_to_another_computer_does_not_exist(tmp_path):
    """Windows would connect to it and offer the user's sign-in. A share that Rushes itself was given still works."""
    node, why = tools.find_node()
    if node is None:
        pytest.skip(why)
    script = tmp_path / "shares.mjs"
    script.write_text(SHARES)
    env = closed.page_env() | {"NODE_OPTIONS": closed.node_env(9)["NODE_OPTIONS"], "HOME": r"\\localhost\given\home"}
    r = subprocess.run([node, str(script)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    said = json.loads(r.stdout)
    assert said.pop("exists") == [False, False, None]
    works = said.pop("works")
    assert works[:2] == [True, "connected"] and works[2].startswith("asked Windows")
    assert set(said.values()) == {"refused"}, said


# ------------------------------------------------------------------------------------------------- a real page
PUBLIC = "8.8.4.4"  # an address of this test's own empty namespace, so nothing can leave the computer
TRIES = f"""<script>
fetch("http://{PUBLIC}:8080/fetch").catch(() => 0);
navigator.sendBeacon("http://{PUBLIC}:8080/beacon", "x");
new WebSocket("ws://{PUBLIC}:8080/socket");
const p = new RTCPeerConnection({{iceServers: [{{urls: "stun:{PUBLIC}:3478"}}]}});
p.createDataChannel("x"); p.createOffer().then((o) => p.setLocalDescription(o));
</script>"""


def _render_a_page_that_calls_out(folder: Path, namespace: bool, shut: bool) -> None:
    """Run in a namespace whose loopback also carries `PUBLIC`: prints what arrived there while the page was drawn."""
    import contextlib

    from rushes.engines import graphics
    from rushes.engines.ports import EngineCtx
    from rushes.templates import resolve

    hits: list[str] = []
    web, stun = socket.create_server((PUBLIC, 8080)), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    stun.bind((PUBLIC, 3478))

    def answer() -> None:
        while True:
            c, _ = web.accept()
            hits.append(c.recv(300).split(b" HTTP")[0].decode(errors="replace"))
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            c.close()

    threading.Thread(target=answer, daemon=True).start()
    threading.Thread(target=lambda: hits.append(f"udp {len(stun.recv(300))}"), daemon=True).start()
    if not namespace:
        monkey = contextlib.contextmanager(lambda cmd: iter([closed.Closed(list(cmd), None)]))
        closed.closed_command = monkey  # type: ignore[assignment]
    if not shut:
        closed.node_env = lambda _port: {}  # type: ignore[assignment]
    template = folder / "template"
    shutil.copytree(resolve("lower-third/clean"), template)
    page = template / "index.html"
    page.write_text(page.read_text().replace("</head>", TRIES + "</head>", 1))
    req = graphics.GraphicsReq(template, {"title": "T"}, 0.5, 30.0, 320, 96)
    res = graphics.hyperframes.run(req, EngineCtx(backend="cpu", scratch=folder / "s", params={}, log=lambda _s: None))
    print(json.dumps({"hits": hits, "network": res.network, "frames": res.frames}), flush=True)
    os._exit(0)


@pytest.mark.node
@needs_namespace
@pytest.mark.parametrize("namespace,shut", [(True, True), (False, True), (False, False)])
def test_a_page_reaches_nothing(tmp_path, namespace, shut):
    """In the namespace, and by the settings alone (what Windows and macOS have). The last case is the control: with
    neither, the same page does arrive, so the listener would have seen it."""
    st = tools.hyperframes_status()
    if not st["ok"] or not shutil.which("ip") or not shutil.which("unshare"):
        pytest.skip(st["reason"] or "needs ip and unshare")
    code = f"from tests.test_closed import _render_a_page_that_calls_out as r; from pathlib import Path; r(Path({str(tmp_path)!r}), {namespace}, {shut})"
    net = f'ip link set lo up && ip addr add {PUBLIC}/32 dev lo && exec unshare --map-user={os.getuid()} --map-group={os.getgid()} "$@"'
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    r = subprocess.run(
        ["unshare", "-rn", "sh", "-c", net, "sh", sys.executable, "-c", code],
        env=env,
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert got["frames"] == 15
    assert got["network"] == (closed.NAMESPACE if namespace else closed.SETTINGS)
    if shut:
        assert got["hits"] == []
    else:
        assert any("/fetch" in h for h in got["hits"]) and any("/socket" in h for h in got["hits"])


LOCAL_TRIES = """<script>
fetch("http://127.0.0.1:PORT/fetch", {mode: "no-cors"}).catch(() => 0);
fetch("http://localhost:PORT/name", {mode: "no-cors"}).catch(() => 0);
navigator.sendBeacon("http://127.0.0.1:PORT/beacon", "x");
new WebSocket("ws://127.0.0.1:PORT/socket");
</script>"""


@pytest.mark.node
@pytest.mark.parametrize("shut", [True, False])
def test_the_settings_alone_close_a_page_on_every_system(tmp_path, monkeypatch, shut):
    """Not even another port of this computer hears from a card, so nothing beyond it does. The second case is the
    control: without the settings the same page is heard."""
    from rushes.engines import graphics
    from rushes.engines.ports import EngineCtx
    from rushes.templates import resolve

    st = tools.hyperframes_status()
    if not st["ok"]:
        pytest.skip(st["reason"])
    monkeypatch.setattr(closed.sys, "platform", "win32" if os.name == "nt" else "darwin")  # no namespace
    if not shut:
        monkeypatch.setattr(closed, "node_env", lambda _port: {"PRODUCER_RESTRICT_PAGE_NETWORK": "false"})
    hits: list[str] = []
    with socket.create_server(("127.0.0.1", 0)) as web:

        def answer() -> None:
            while True:
                try:
                    c, _ = web.accept()
                    with c:
                        hits.append(c.recv(300).split(b" HTTP")[0].decode(errors="replace"))
                        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except OSError:
                    if web.fileno() == -1:
                        return

        threading.Thread(target=answer, daemon=True).start()
        template = tmp_path / "a template"
        shutil.copytree(resolve("lower-third/clean"), template)
        page = template / "index.html"
        tries = LOCAL_TRIES.replace("PORT", str(web.getsockname()[1]))
        page.write_text(page.read_text(encoding="utf-8").replace("</head>", tries + "</head>", 1), encoding="utf-8")
        req = graphics.GraphicsReq(template, {"title": "T"}, 0.5, 30.0, 320, 96)
        res = graphics.hyperframes.run(req, EngineCtx(backend="cpu", scratch=tmp_path / "s", params={}, log=lambda _s: None))
    assert (res.frames, res.network) == (15, closed.SETTINGS)
    if shut:
        assert hits == []
    else:
        assert any("/fetch" in h for h in hits) and any("/socket" in h for h in hits)


def test_a_plugin_gets_the_driver_settings_but_no_sign_in_that_shares_their_prefix(monkeypatch):
    from rushes.engines.subprocess_adapter import scrubbed_env

    for name in ("NVIDIA_VISIBLE_DEVICES", "NVIDIA_API_KEY", "GPU_CLOUD_TOKEN", "RUSHES_ENGINE_MADEUP_KEY"):
        monkeypatch.setenv(name, "x")
    got = scrubbed_env(prefixes=["RUSHES_ENGINE_MADEUP_"])
    assert "NVIDIA_VISIBLE_DEVICES" in got and "RUSHES_ENGINE_MADEUP_KEY" in got
    assert not {"NVIDIA_API_KEY", "GPU_CLOUD_TOKEN"} & got.keys()
    assert "NVIDIA_API_KEY" in scrubbed_env(["NVIDIA_API_KEY"])
