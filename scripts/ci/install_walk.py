#!/usr/bin/env python3
"""Install Rushes the way a stranger does, by every documented way, and look at what each step says.

    python3 scripts/ci/install_walk.py --wheel dist/rushes-*.whl                 # the ways that take a wheel
    python3 scripts/ci/install_walk.py --package rushes --only pipx,uv           # the published package
    python3 scripts/ci/install_walk.py --git git+https://github.com/O/rushes@REF --only git,git-pipx,git-uv,git-uvx

Try pip, pipx, uv tool and uvx from a wheel or the package index. The Git checks use the same four installers
without Node.js, then use the recovery command from ``rushes doctor`` to build the studio with Node.js.
``trouble`` meets the usual faults in an installation of its own: no ffmpeg, no network, a download that
breaks, a missing folder, an old Python. ``edit`` makes the first video, makes it again, and tries it on a full disk. No
failure may show a traceback, and each must name a next step.

Runs on Linux, macOS and Windows with the standard library alone. Needs ffmpeg, uv and network. Everything it makes is
under ``--work``, with folders of its own for the settings, models and programs, so the computer it runs on stays as it is.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "examples" / "sample-take"
WAYS = ("pip", "pipx", "uv", "uvx", "git", "git-pipx", "git-uv", "git-uvx", "trouble", "edit")
STUDIO = '<div id="'
WITHOUT_STUDIO = "The studio is not in this copy of Rushes"
results: list[tuple[bool, str, float]] = []


class Walk:
    def __init__(self, work: Path, python: str):
        self.work, self.python = work, python
        home = work / "home"
        home.mkdir(parents=True, exist_ok=True)
        keep = {k: v for k, v in os.environ.items() if not k.upper().startswith(("RUSHES_", "XDG_", "PIPX_", "VIRTUAL_ENV", "PYTHONPATH"))}
        self.env = keep | {
            "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "PIPX_HOME": str(work / "pipx"), "PIPX_BIN_DIR": str(work / "bin"), "PIPX_DEFAULT_PYTHON": python,
            "UV_TOOL_DIR": str(work / "uv-tools"), "UV_TOOL_BIN_DIR": str(work / "bin"), "UV_PYTHON": python,
            "UV_CACHE_DIR": str(work / "uv-cache"), "PIP_CACHE_DIR": str(work / "pip-cache"),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_REQUIRE_VIRTUALENV": "0", "DO_NOT_TRACK": "1", "NO_COLOR": "1",
        }  # fmt: skip
        self.env["PATH"] = os.pathsep.join([str(work / "bin"), self.env["PATH"]])

    def run(self, *cmd: str, timeout: float = 600, cwd: Path | None = None, **env: str) -> tuple[int, str]:
        shown = " ".join(str(c) for c in cmd)
        full = self.env | env
        program = shutil.which(str(cmd[0]), path=full["PATH"]) or str(cmd[0])
        r = subprocess.run(
            [program, *map(str, cmd[1:])], cwd=cwd or self.work, env=full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=timeout, encoding="utf-8", errors="replace",
        )  # fmt: skip
        print(f"$ {shown}   -> {r.returncode}", flush=True)
        return r.returncode, r.stdout

    def path_without(self, *names: str) -> str:
        """PATH as on a computer without these programs: a folder that has one is replaced by links to the rest of it."""
        out = []
        for n, folder in enumerate(self.env["PATH"].split(os.pathsep)):
            here = Path(folder)
            if not any(shutil.which(name, path=folder) for name in names):
                out.append(folder)
            elif not WINDOWS:  # /usr/bin has everything else that is needed
                links = self.work / "less" / f"{'-'.join(names)}-{n}"
                if not links.exists():
                    links.mkdir(parents=True)
                    for f in here.iterdir():
                        if f.name not in names:
                            (links / f.name).symlink_to(f)
                out.append(str(links))
        return os.pathsep.join(out)


def check(name: str, ok: bool, said: str = "") -> bool:
    now = time.monotonic()
    results.append((ok, name, now - check.last))  # type: ignore[attr-defined]
    check.last = now  # type: ignore[attr-defined]
    print(f"{'ok  ' if ok else 'FAIL'} {name}", flush=True)
    if not ok and said:
        print("     " + "\n     ".join(said.strip().splitlines()[-25:]), flush=True)
    return ok


check.last = time.monotonic()  # type: ignore[attr-defined]


def step_of(said: str) -> str:
    """The next step a failed command printed."""
    found = re.findall(r"^fix: (.+)$", said, re.M)
    return found[-1] if found else ""


def plain(name: str, code: int, said: str, *words: str) -> bool:
    """A failure as a person can use it: no traceback, the right words, a next step."""
    ok = code != 0 and "Traceback" not in said and "Errno" not in said and "WinError" not in said and bool(step_of(said))
    return check(name, ok and all(w.lower() in said.lower() for w in words), f"exit {code}; wanted {words}\n{said}")


def program(env: Path, name: str) -> str:
    """A program of a virtual environment, by its full name."""
    return str(env / "Scripts" / f"{name}.exe" if WINDOWS else env / "bin" / name)


# --------------------------------------------------------------------------------------------------------- the ways
def studio(w: Walk, name: str, serve: list[str], want: str) -> None:
    """The command ``serve`` answers and shows the studio (or the page that says how to get it)."""
    root = w.work / "takes"
    root.mkdir(exist_ok=True)
    ready: dict = {}
    p = subprocess.Popen(
        [shutil.which(serve[0], path=w.env["PATH"]) or serve[0], *serve[1:], "--root", str(root), "--json"], env=w.env, cwd=w.work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, encoding="utf-8",
    )  # fmt: skip
    try:
        ready = json.loads(p.stdout.readline())  # type: ignore[union-attr]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        page = opener.open(ready["url"], timeout=30).read().decode()
        check(f"{name}: rushes serve shows {want!r}", want in page, page[:600])
    except Exception as e:  # noqa: BLE001 - a server that does not come up is the finding
        check(f"{name}: rushes serve starts", False, repr(e))
    finally:
        p.terminate()
        p.wait(20)
        if WINDOWS and ready:  # the console starter's child
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(ready["pid"])], capture_output=True, check=False)


def words(command: str) -> list[str]:
    """A printed command as a terminal reads it."""
    return [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', command.removeprefix("& "))]


def studio_step(w: Walk, way: str, rushes: list[str]) -> str:
    """What doctor says to the person who has installed Node.js since; nothing where this computer has none."""
    if not shutil.which("node", path=w.env["PATH"]):
        print(f"--   {way}: the studio with Node.js: not looked at (there is none here)")
        return ""
    code, said = w.run(*rushes, "doctor")
    step = re.search(r"^studio: .*, then: (.+)$", said, re.M)
    check(f"{way}: doctor names the command for the studio", step is not None, said)
    return step[1] if step else ""


def installed(w: Walk, way: str, install: list[str], remove: list[str], rushes: str, version: str, **env: str) -> None:
    """One way from the first command to nothing left."""
    for again in ("", ", a second time"):
        code, said = w.run(*install, timeout=900, **env)
        if not check(f"{way}: installs{again}", code == 0, said):
            return
    code, said = w.run(rushes, "--version")
    check(f"{way}: rushes --version", code == 0 and said.startswith("rushes ") and version in said, said)
    code, said = w.run(rushes, "doctor")
    check(f"{way}: rushes doctor ends with Ready", code == 0 and said.strip().splitlines()[-1].startswith("Ready"), said)
    if way == "git-pipx":  # the guide installs the serve extra up front
        studio(w, way, [rushes, "serve"], WITHOUT_STUDIO)
    else:
        code, said = w.run(rushes, "serve")
        if plain(f"{way}: the studio's part is missing, and the command to add it is printed", code, said, "serve extra"):
            command = step_of(said)
            code, said = w.run(*words(command), timeout=900, **env)
            check(f"{way}: that command works as printed: {command}", code == 0, said)
            studio(w, way, [rushes, "serve"], WITHOUT_STUDIO if way.startswith("git") else STUDIO)
    if way.startswith("git") and (step := studio_step(w, way, [rushes])):
        code, said = w.run(*words(step), timeout=900)
        check(f"{way}: with Node.js that command works as printed: {step}", code == 0, said)
        studio(w, way, [rushes, "serve"], STUDIO)  # the server is a part that was added before: it has to be there still
    code, said = w.run(*remove)
    left = shutil.which(rushes, path=w.env["PATH"])
    check(f"{way}: removed, and nothing is left on PATH", code == 0 and left is None, f"{said}\n{left}")


def by_pip(w: Walk, what: str, version: str) -> None:
    env = w.work / "venv"
    w.run(w.python, "-m", "venv", str(env))
    py, rushes = program(env, "python"), program(env, "rushes")
    installed(w, "pip", [py, "-m", "pip", "install", what], [py, "-m", "pip", "uninstall", "-y", "rushes"], rushes, version)


def by_pipx(w: Walk, what: str, version: str, way: str = "pipx") -> None:
    tool = w.work / "pipx-itself"
    w.run(w.python, "-m", "venv", str(tool))
    code, said = w.run(program(tool, "python"), "-m", "pip", "install", "pipx")
    check("pipx: is there", code == 0, said)
    w.env["PATH"] = os.pathsep.join([str(Path(program(tool, "pipx")).parent), w.env["PATH"]])
    path = without_node(w, way) if way == "git-pipx" else w.env["PATH"]
    installed(w, way, ["pipx", "install", what], ["pipx", "uninstall", "rushes"], "rushes", version, PATH=path)


def by_git_pipx(w: Walk, what: str) -> None:
    by_pipx(w, f"rushes[serve] @ {what}", "", "git-pipx")


def by_uv(w: Walk, what: str, version: str) -> None:
    installed(w, "uv", ["uv", "tool", "install", what], ["uv", "tool", "uninstall", "rushes"], "rushes", version)


def by_uvx(w: Walk, what: str, version: str) -> None:
    for again in ("", ", a second time"):
        code, said = w.run("uvx", "--from", what, "rushes", "--version", timeout=900)
        check(f"uvx: runs without an installation{again}", code == 0 and version in said, said)
    code, said = w.run("uvx", "--from", what, "rushes", "serve")
    if plain("uvx: names its own command for the studio", code, said, "uvx --from", "rushes[serve]"):
        studio(w, "uvx", [*words(step_of(said)), "serve"], STUDIO)


def without_node(w: Walk, way: str) -> str:
    path = w.path_without("node", "npm", "npx", "corepack")
    check(f"{way}: Node.js is not on this PATH", shutil.which("node", path=path) is None and shutil.which("npm", path=path) is None)
    return path


def by_git_uv(w: Walk, what: str) -> None:
    path = without_node(w, "git-uv")
    installed(w, "git-uv", ["uv", "tool", "install", what], ["uv", "tool", "uninstall", "rushes"], "rushes", "", PATH=path)


def by_git_uvx(w: Walk, what: str) -> None:
    """uv keeps the build that was made without Node.js, and starts it again and again."""
    path, way = without_node(w, "git-uvx"), "git-uvx"
    code, said = w.run("uvx", "--from", what, "rushes", "serve", timeout=900, PATH=path)
    if not plain(f"{way}: names its own command for the studio", code, said, "uvx --from", "git+"):
        return
    rushes = words(step_of(said))
    code, said = w.run(*rushes, "--version", timeout=900, PATH=path)
    check(f"{way}: that command works as printed: {' '.join(rushes)}", code == 0 and said.splitlines()[-1].startswith("rushes "), said)
    studio(w, way, [*rushes, "serve"], WITHOUT_STUDIO)
    if step := studio_step(w, way, rushes):
        serve = [x for x in words(step) if x != "--open"]  # it opens a browser
        check(f"{way}: with Node.js: {step}", serve[-1] == "serve", step)
        for again in ("", ", a second time"):
            studio(w, way + again, serve, STUDIO)


def by_git(w: Walk, what: str) -> None:
    """On a computer without Node.js. pip's own output hides what the build says, so the page has to say it."""
    path = without_node(w, "git")
    env = w.work / "venv-git"
    w.run(w.python, "-m", "venv", str(env))
    py, rushes = program(env, "python"), program(env, "rushes")
    remove = [py, "-m", "pip", "uninstall", "-y", "rushes"]
    installed(w, "git", [py, "-m", "pip", "install", what], remove, rushes, "", PATH=path)


# ------------------------------------------------------------------------------------------------------- the trouble
class Breaking(http.server.ThreadingHTTPServer):
    """Serves one file, and drops the connection after a part of it, as often as it is told."""

    def __init__(self, data: bytes, breaks: int, part: int):
        self.data, self.breaks, self.part, self.asked = data, breaks, part, []
        super().__init__(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Handler(http.server.BaseHTTPRequestHandler):
    server: Breaking

    def do_GET(self) -> None:  # noqa: N802
        s, rng = self.server, self.headers.get("range") or ""
        s.asked.append(rng)
        start = int(re.sub(r"\D", "", rng) or 0)
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(s.data) - start))
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(s.data) - 1}/{len(s.data)}")
        self.end_headers()
        s.breaks -= 1
        self.wfile.write(s.data[start : start + s.part] if s.breaks >= 0 else s.data[start:])

    def log_message(self, *a: object) -> None:
        pass


BROKEN = """
import hashlib, sys
from rushes import cli, models
data = open(sys.argv[2], "rb").read()
f = {"name": "w.bin", "url": sys.argv[1], "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
models.load = lambda path=None: [{"id": "toy", "licence": "MIT", "tier": "core", "core_set": True, "files": [f]}]
sys.exit(cli.main(["models", "fetch", "--core"]))
"""


def small_disk(w: Walk) -> tuple[Path, list[str]] | None:
    """A disk of 24 MB and the command that takes it away; None where this account cannot make one."""
    at = w.work / "small"
    at.mkdir(exist_ok=True)
    sudo = [] if WINDOWS or os.geteuid() == 0 else ["sudo", "-n"]
    if sys.platform == "linux":
        if subprocess.run([*sudo, "mount", "-t", "tmpfs", "-o", "size=24m,mode=1777", "tmpfs", str(at)], capture_output=True).returncode:
            return None
        return at, [*sudo, "umount", str(at)]
    if sys.platform == "darwin":
        image = w.work / "small.dmg"
        made = subprocess.run(["hdiutil", "create", "-size", "24m", "-fs", "HFS+", "-volname", "small", str(image)], capture_output=True)
        if made.returncode or subprocess.run(["hdiutil", "attach", "-mountpoint", str(at), str(image)], capture_output=True).returncode:
            return None
        return at, ["hdiutil", "detach", "-force", str(at)]
    return None


def fresh(w: Walk, what: str) -> tuple[str, str, Path]:
    """An installation and a take: (python, rushes, folder with a space in its name, as people have them)."""
    env = w.work / "venv"
    w.run(w.python, "-m", "venv", str(env))
    py, rushes = program(env, "python"), program(env, "rushes")
    code, said = w.run(py, "-m", "pip", "install", what, timeout=900)
    if not check("installed", code == 0, said):
        raise SystemExit(1)
    take = w.work / "my take"
    shutil.copytree(SAMPLE, take, dirs_exist_ok=True)
    return py, rushes, take


def trouble(w: Walk, what: str) -> None:
    py, rushes, take = fresh(w, what)
    code, said = w.run(rushes, "run", str(w.work / "nothing here"))
    plain("a folder that is not there", code, said, "not found")
    empty = w.work / "empty"
    empty.mkdir(exist_ok=True)
    code, said = w.run(rushes, "run", str(empty))
    plain("a folder without a video", code, said, "no video files")

    less = w.path_without("ffmpeg", "ffprobe")
    code, said = w.run(rushes, "run", str(take), PATH=less)
    plain("no ffmpeg: run", code, said, "ffmpeg not found")
    code, said = w.run(rushes, "doctor", PATH=less)
    plain("no ffmpeg: doctor", code, said, "Not ready: ffmpeg not found")

    dead = {"HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9", "NO_PROXY": "", "no_proxy": ""}
    code, said = w.run(rushes, "models", "fetch", "yunet", **dead)
    plain("no network", code, said, "could not be reached", "internet connection")

    blob = w.work / "blob.bin"
    blob.write_bytes(os.urandom(6_000_000))
    server = Breaking(blob.read_bytes(), breaks=2, part=2_000_000)
    script = w.work / "broken.py"
    script.write_text(BROKEN, encoding="utf-8")
    url = f"http://127.0.0.1:{server.server_address[1]}/w.bin"
    code, said = w.run(py, str(script), url, str(blob), RUSHES_CACHE=str(w.work / "broken-cache"))
    check("a connection that breaks: goes on where it stopped", code == 0 and server.asked == ["", "bytes=2000000-", "bytes=4000000-"], said)
    code, said = w.run(py, str(script), url, str(blob), RUSHES_CACHE=str(w.work / "broken-cache"))
    check("models fetched twice: nothing is loaded again", code == 0 and "all fetched" in said and len(server.asked) == 3, said)
    server.shutdown()

    old = w.work / "venv-old"
    code, said = w.run("uv", "venv", "--seed", "--python", "3.10", str(old), UV_PYTHON="3.10")
    if code == 0:
        code, said = w.run(program(old, "python"), "-m", "pip", "install", what)
        check("an old Python: pip says which one it needs", code != 0 and "3.11" in said, said)
    else:
        print("--   an old Python: not looked at (none could be installed)")


def edit(w: Walk, what: str) -> None:
    _py, rushes, take = fresh(w, what)
    code, said = w.run(rushes, "run", str(take), "--profile", "talking-head", "--hardware", "cpu")
    out = take / "_rushes" / "talking-head" / "out"
    made = [f for f in ("master.mp4", "qa.json", "captions.srt") if (out / f).is_file() and (out / f).stat().st_size]
    check("the first run on the sample take, without a graphics card", code == 0 and len(made) == 3, said)
    t = time.monotonic()
    code, said = w.run(rushes, "run", str(take), "--profile", "talking-head", "--hardware", "cpu")
    again = time.monotonic() - t
    check("the same run again uses what is there", code == 0 and "render: cached" in said and again < 60, said)

    if disk := small_disk(w):
        at, take_away = disk
        try:
            code, said = w.run(rushes, "models", "fetch", "--core", RUSHES_MODELS=str(at / "models"))
            plain("no space: the models, said before the download", code, said, "not enough free space", "RUSHES_MODELS")
            shutil.copytree(SAMPLE, at / "take")
            code, said = w.run(rushes, "run", str(at / "take"), "--hardware", "cpu")
            plain("no space: a run", code, said, "disk is full", "free some space")
        finally:
            subprocess.run(take_away, capture_output=True, check=False)
    else:
        print("--   no space: not looked at (this account cannot make a small disk here)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wheel", type=Path, help="a built wheel")
    ap.add_argument("--package", help="a requirement for the package index, such as rushes or rushes==0.4.0")
    ap.add_argument("--git", help="a git requirement (ways: git, git-pipx, git-uv, git-uvx)")
    ap.add_argument("--only", default="", help=f"some of: {', '.join(WAYS)} (default: all that the arguments allow)")
    ap.add_argument("--python", default=sys.executable, help="the Python to install into (default: this one)")
    ap.add_argument("--work", type=Path, required=True, help="a new folder for everything")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    ways = [x for x in a.only.split(",") if x] or [
        x for x in WAYS if (a.git if x.startswith("git") else a.wheel or a.package)
    ]  # fmt: skip
    if unknown := set(ways) - set(WAYS):
        ap.error(f"unknown way: {', '.join(sorted(unknown))}")
    what = a.package or (str(a.wheel.resolve()) if a.wheel else "")
    version = a.wheel.name.split("-")[1] if a.wheel else ""
    a.work.mkdir(parents=True, exist_ok=True)
    w = Walk(a.work.resolve(), a.python)
    todo = {"pip": by_pip, "pipx": by_pipx, "uv": by_uv, "uvx": by_uvx}
    git = {"git": by_git, "git-pipx": by_git_pipx, "git-uv": by_git_uv, "git-uvx": by_git_uvx}
    for way in ways:
        print(f"\n== {way}", flush=True)
        if way.startswith("git"):
            git[way](w, a.git or ap.error(f"--only {way} needs --git"))
        elif way in ("trouble", "edit"):
            {"trouble": trouble, "edit": edit}[way](w, what)
        else:
            todo[way](w, what, version)
    bad = [n for ok, n, _ in results if not ok]
    print(f"\n{len(results) - len(bad)} of {len(results)} steps are fine" + "".join(f"\nFAIL {n}" for n in bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
