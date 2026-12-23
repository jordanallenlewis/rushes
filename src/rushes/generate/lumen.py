"""LUMEN shader backdrops: the optional ``local:lumen`` provider (docs/generate.md, "Shader backdrops").

`LUMEN <https://github.com/Leonxlnx/lumenshaders>`_ (MIT, by Leonxlnx) is a WebGL2 shader studio whose animations are
perfect loops. Rushes vendors none of it: ``rushes tools install lumen`` downloads the upstream tree at the pinned commit
(``PIN``) into ``<user cache>/lumen/lumenshaders@<pin>`` and checks its digest (``TREE_DIGEST``) before keeping it;
``RUSHES_LUMEN_DIR`` or the provider table's ``path`` points at a checkout of the user's own instead.

Rushes drives the studio's own page headless (Playwright Chromium, the ``cards`` extra) in a child process with a
deadline, without the user's secrets or a network (`rushes.closed`): every network request is refused (the page asks
for web fonts and analytics; the shader needs neither),
``Math.random`` is seeded so LUMEN's per-style randomizer picks the same form, texture and motion for the same seed, the
style is locked, the palette is replaced by one built from the brand colours (`palette`), and frames are read back from
its WebGL2 canvas with ``Engine.renderAt(phase)``. Without a GPU Chromium renders through SwiftShader on the CPU.

- `still`: one frame, the ``image`` capability (thumbnail and topic plates when generation is enabled);
- `loop`: one whole loop period at the output rate, cached under ``work/generate/lumen`` with a ``.json`` sidecar,
  which the graphics stage plays (seamlessly, looped as often as needed) behind a full-frame card.

Provider table ``[generate.providers."local:lumen"]``: ``style`` (one of `STYLES`, default ``bloom``), ``seed``
(default: from the brand name), ``render_height`` (loop frames are drawn at this height and scaled to the frame,
default 540: the backdrops are soft, and SwiftShader time grows with the pixel count), ``timeout_s`` and ``path``.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .. import closed
from ..cache import replace_shared
from ..contract import RushesError
from ..util import log, put_in_place, user_cache_dir
from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request

UPSTREAM = "https://github.com/Leonxlnx/lumenshaders"
PIN = "3c544000253721f4da8be28c70e85ddb7911cb3f"  # 2026-06-12, "Fix WebGL freeze and crash loop ..."
TREE_DIGEST = "dc8c0ad64866891f5e1544e099773f13cd2acf9c82bee4fb8582d762835be2b6"  # tools.shell_digest of that tree
ARCHIVE_URL = f"https://codeload.github.com/Leonxlnx/lumenshaders/tar.gz/{PIN}"
INSTALL_CMD = "rushes tools install lumen"
NEEDS = ("index.html", "js/engine.js", "js/main.js", "js/shaders.js", "LICENSE")
STYLES = ("chrome", "silk", "bloom", "aura", "rays", "halftone", "glyphs", "reeded", "mosaic")
DEFAULT_STYLE = "bloom"
DEFAULT_RENDER_HEIGHT = 540
DEFAULT_TIMEOUT_S = 600.0
DEFAULT_COLOURS = ["#172033", "#e7c85b"]
PROVIDER_ID = "local:lumen"


class LumenError(RuntimeError):
    """LUMEN could not draw: the caller falls back to its plain or gradient backdrop with a notice."""


# ------------------------------------------------------------------------------------------------- where it lives
def install_dir() -> Path:
    """``RUSHES_LUMEN_DIR``, else ``<user cache>/lumen/lumenshaders@<pin>``."""
    env = os.environ.get("RUSHES_LUMEN_DIR")
    return Path(env).expanduser() if env else user_cache_dir() / "lumen" / f"lumenshaders@{PIN[:12]}"


def checkout(settings: dict[str, Any] | None = None) -> Path:
    """The LUMEN tree to use: the provider table's ``path``, else `install_dir`."""
    path = (settings or {}).get("path")
    return Path(str(path)).expanduser() if path else install_dir()


def _missing(d: Path) -> list[str]:
    return [n for n in NEEDS if not (d / n).is_file()]


def _playwright() -> bool:
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def status(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Cheap readiness (no browser launch): a complete tree and Playwright importable. ``ok``, ``reason``, ``fix``."""
    d = checkout(settings)
    st: dict[str, Any] = {"pin": PIN, "dir": str(d), "upstream": UPSTREAM, "ok": False, "reason": None, "fix": INSTALL_CMD}
    playwright = _playwright()
    if not d.is_dir():
        st["reason"] = f"LUMEN is not installed ({d} does not exist)"
    elif missing := _missing(d):
        st["reason"] = f"{d} is not a LUMEN tree (missing {', '.join(missing)})"
    elif not playwright:
        st["reason"] = "Playwright is not installed"
        st["fix"] = "pip install 'rushes[cards]' && playwright install chromium"
    else:
        st["ok"] = True
        st["fix"] = None
    return st


def settings_from(ctx: Any) -> dict[str, Any]:
    """The ``[generate.providers."local:lumen"]`` table of a pipeline context (empty without one)."""
    getter = getattr(ctx, "p", None)
    providers = getter("generate.providers", {}) if callable(getter) else {}
    table = (providers or {}).get(PROVIDER_ID) if isinstance(providers, dict) else None
    return dict(table) if isinstance(table, dict) else {}


# ------------------------------------------------------------------------------------------------- install
def install(force: bool = False) -> dict[str, Any]:
    """Download the pinned LUMEN tree, check its digest, and move it into `install_dir` (nothing is kept on a failure).
    A network use, like ``rushes tools install hyperframes``; rendering never is."""
    from ..tools import _extract, _remove, shell_digest  # noqa: PLC0415 - the HyperFrames installer's helpers

    dest = install_dir()
    if not force and dest.is_dir() and not _missing(dest) and shell_digest(dest) == TREE_DIGEST:
        log(f"lumen {PIN[:12]}: already installed in {dest}")
        return status({"path": str(dest)})
    dest.parent.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex
    part, tmp, old = (dest.parent / f".{dest.name}-{tag}.{x}" for x in ("part", "tmp", "old"))
    try:
        log(f"lumen {PIN[:12]}: downloading {ARCHIVE_URL}")
        req = urllib.request.Request(ARCHIVE_URL, headers={"User-Agent": "rushes-tools"})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as out:  # noqa: S310 - a fixed https URL
            shutil.copyfileobj(r, out, 1 << 20)
        tmp.mkdir()
        try:
            _extract(part, tmp, zip_=False)
        except (tarfile.TarError, EOFError, RushesError) as e:
            raise RushesError("stage_failed", f"lumen {PIN[:12]}: the archive cannot be unpacked ({e}); nothing stored") from e
        tops = list(tmp.iterdir())
        top = tops[0] if len(tops) == 1 and tops[0].is_dir() else tmp
        got = shell_digest(top)
        if got != TREE_DIGEST:
            raise RushesError(
                "stage_failed",
                f"lumen {PIN[:12]}: tree digest {got[:16]}... is not the pinned {TREE_DIGEST[:16]}...; nothing stored",
                fix="retry; if it persists, the download is not the pinned commit",
            )
        if dest.exists() or dest.is_symlink():
            replace_shared(dest, old)
        replace_shared(top, dest)
    except OSError as e:
        raise RushesError("stage_failed", f"lumen: download or unpack failed: {e}", fix=f"retry ({INSTALL_CMD})") from e
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
        _remove(old)
    log(f"lumen {PIN[:12]}: installed in {dest} (MIT, {UPSTREAM})")
    return status({"path": str(dest)})


# ------------------------------------------------------------------------------------------------- design
def _rgb(value: str) -> tuple[int, int, int] | None:
    v = str(value).strip().lstrip("#")
    if len(v) != 6:
        return None
    try:
        return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    except ValueError:
        return None


def _mix(a: tuple[int, ...], b: tuple[int, ...], t: float) -> tuple[int, int, int]:
    r, g, bl = (round(x * (1 - t) + y * t) for x, y in zip(a, b, strict=True))
    return r, g, bl


def _hex(c: tuple[int, ...]) -> str:
    return "#" + "".join(f"{max(0, min(255, int(x))):02x}" for x in c)


def palette(colours: list[str] | None) -> dict[str, str]:
    """LUMEN's four colours and background from the brand colours: the first two as they are, their blend, a shade of
    the second, and a deep shade of the blend as the background, so the shader keeps the brand hues at full strength
    while its darkest parts stay dark behind white card text."""
    rgbs = [c for c in (_rgb(x) for x in (colours or [])) if c is not None] or [_rgb(x) for x in DEFAULT_COLOURS]
    a = rgbs[0]
    b = rgbs[1] if len(rgbs) > 1 else _mix(a, (255, 255, 255), 0.45)
    black = (0, 0, 0)
    blend = _mix(a, b, 0.5)
    return {
        "c1": _hex(a),
        "c2": _hex(b),
        "c3": _hex(blend),
        "c4": _hex(_mix(b, black, 0.35)),
        "bg": _hex(_mix(blend, black, 0.78)),
    }


def style_of(settings: dict[str, Any]) -> str:
    style = str(settings.get("style") or DEFAULT_STYLE)
    if style not in STYLES:
        raise LumenError(f"unknown LUMEN style {style!r} (one of {', '.join(STYLES)})")
    return style


def seed_of(settings: dict[str, Any], fallback: str) -> int:
    """The provider table's ``seed``, else a stable number from ``fallback`` (the brand name): one channel, one look."""
    if settings.get("seed") is not None:
        return int(settings["seed"]) & 0xFFFFFFFF
    return int.from_bytes(hashlib.sha256(fallback.encode()).digest()[:4], "big")


def _job_key(job: dict[str, Any]) -> str:
    blob = {k: job[k] for k in ("kind", "style", "seed", "colours", "width", "height", "fps")} | {"pin": job["version"]}
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()


def _version(d: Path) -> str:
    """The pin for the installed tree; ``path:<digest>`` for a checkout of the user's own (its code is in the key)."""
    from ..tools import shell_digest  # noqa: PLC0415

    digest = shell_digest(d) if d.is_dir() else ""
    return PIN if digest == TREE_DIGEST else f"path:{digest[:16]}"


# ------------------------------------------------------------------------------------------------- render
def _run(job: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    """Run one render job in a child process with a deadline; its JSON result, or `LumenError`."""
    try:
        with closed.closed_command([sys.executable, "-m", "rushes.generate.lumen", json.dumps(job)]) as shut:
            said = {"capture_output": True, "encoding": "utf-8", "errors": "replace"}
            r = subprocess.run(shut.command, env=closed.page_env(), timeout=timeout_s, **said)
            network = closed.record(shut.network, shut.why)
    except subprocess.TimeoutExpired as e:
        raise LumenError(f"LUMEN render took longer than {timeout_s:.0f} s") from e
    if r.returncode != 0:
        raise LumenError(f"LUMEN render failed: {(r.stderr or r.stdout).strip()[-600:]}")
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]) | network
    except (ValueError, IndexError) as e:
        raise LumenError(f"LUMEN render gave no result: {r.stdout[-300:]}") from e


def _job(settings: dict[str, Any], kind: str, size: tuple[int, int], seed: int, colours: list[str], **extra: Any) -> dict:
    st = status(settings)
    if not st["ok"]:
        raise LumenError(st["reason"])
    d = Path(st["dir"])
    return {
        "kind": kind,
        "checkout": str(d),
        "version": _version(d),
        "style": style_of(settings),
        "seed": int(seed),
        "colours": palette(colours),
        "width": int(size[0]),
        "height": int(size[1]),
        "fps": None,
        **extra,
    }


def still(settings: dict[str, Any], size: tuple[int, int], seed: int, colours: list[str], out: Path) -> dict[str, Any]:
    """One LUMEN frame (phase 0) as a PNG of exactly ``size``."""
    job = _job(settings, "still", size, seed, colours, out=str(out))
    out.parent.mkdir(parents=True, exist_ok=True)
    return _run(job, float(settings.get("timeout_s") or DEFAULT_TIMEOUT_S)) | {"version": job["version"]}


def loop(
    settings: dict[str, Any], size: tuple[int, int], fps: float, seed: int, colours: list[str], cache_dir: Path
) -> tuple[Path, dict[str, Any]]:
    """One whole LUMEN loop period at ``fps`` (lossless FFV1 ``.mkv``, drawn ``render_height`` lines tall, keeping the
    aspect of ``size``), cached by its design, size, rate and LUMEN version. Returns the clip and its provenance."""
    h = min(int(size[1]), int(settings.get("render_height") or DEFAULT_RENDER_HEIGHT))
    w = max(2, round(size[0] * h / size[1] / 2) * 2)
    h = max(2, h // 2 * 2)
    job = _job(settings, "loop", (w, h), seed, colours, fps=float(fps))
    key = _job_key(job)
    clip = cache_dir / f"{key}.mkv"
    meta_path = clip.with_suffix(".mkv.json")
    if clip.is_file() and meta_path.is_file():
        try:
            return clip, json.loads(meta_path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    cache_dir.mkdir(parents=True, exist_ok=True)
    part = cache_dir / f".{key}.{uuid.uuid4().hex}.mkv"
    try:
        got = _run(job | {"out": str(part)}, float(settings.get("timeout_s") or DEFAULT_TIMEOUT_S))
        put_in_place(part, clip)
    finally:
        part.unlink(missing_ok=True)
    meta = {
        "schema": "rushes.generated-asset/1",
        "generated": True,
        "capability": "backdrop",
        "provider": PROVIDER_ID,
        "model": f"lumenshaders@{job['version'][:12]} {job['style']}",
        "upstream": UPSTREAM,
        "licence": "MIT",
        "style": job["style"],
        "seed": job["seed"],
        "colours": job["colours"],
        "size": [w, h],
        "fps": float(fps),
        "frames": got["frames"],
        "loop_s": got["loop_s"],
        "renderer": got.get("renderer"),
        "cache_key": key,
        "asset": clip.name,
        **{k: got[k] for k in ("network", "network_why") if k in got},
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return clip, meta


class LumenProvider(Provider):
    """``local:lumen``: an abstract, text-free shader plate for the ``image`` capability. It ignores the prompt (LUMEN
    draws no subjects); the seed and the brand colours choose the picture."""

    name = "lumen"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.IMAGE})
    limits = Limits(max_size=(3840, 2160))
    quality_rank = 10  # above the plain gradient, below any model that can follow the prompt
    follows_prompt = False

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        return bool(status(settings)["ok"])

    def generate(self, request: Request) -> Generated:
        seed = request.seed if request.seed is not None else seed_of({}, request.prompt)
        got = still(request.settings, request.size, seed, list(request.settings.get("accent_colours") or []), request.output)
        return Generated(request.output, model=f"lumenshaders@{got['version'][:12]} {style_of(request.settings)}")


# ------------------------------------------------------------------------------------------------- the child process
_SEEDED_RANDOM = """(() => { let a = %d >>> 0; Math.random = function () { a = (a + 0x6D2B79F5) >>> 0; let t = a;
t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; })();"""

_SETUP = """(job) => {
  for (const name of ["P", "MODES", "Engine", "randomizeAll", "detachStageResize"]) {
    if (typeof window[name] === "undefined") throw new Error("not a LUMEN page this version drives: no " + name);
  }
  detachStageResize();
  Engine.setPlaying(false);
  Engine.suspend();
  const mode = MODES.findIndex((m) => m.key === job.style);
  if (mode < 0) throw new Error("no LUMEN style " + job.style);
  P.lockStyle = true; P.synthOn = false; P.genomeOn = false; P.mode = mode;
  randomizeAll();
  Object.assign(P, job.colours);
  P.hue = 0;
  Engine.setSize(job.width, job.height);
  const gl = Engine.canvas().getContext("webgl2");
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  return { loop_s: P.loop, renderer: info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER) };
}"""

_FRAME = """(phase) => { Engine.renderAt(phase); return Engine.canvas().toDataURL("image/png"); }"""


def _own_file(url: str, checkout: Path) -> bool:
    """Whether a page of ``checkout`` may load ``url``: files of that folder only. Any other ``file:`` address could be a
    private file or, on Windows, a share on another computer (``file://server/share``)."""
    path, folder = (urllib.parse.unquote(u).replace("\\", "/") for u in (url, checkout.as_uri() + "/"))
    return path.casefold().startswith(folder.casefold()) and ".." not in re.split(r"[/?#]", path)


def _child(job: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover - the child process; the real-LUMEN test runs it
    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - the cards extra

    index = Path(job["checkout"]) / "index.html"
    out = Path(job["out"])
    with closed.closed_proxy() as port, sync_playwright() as pw:
        args = ["--enable-unsafe-swiftshader", "--mute-audio", *closed.browser_args(port)]
        browser = pw.chromium.launch(headless=True, args=args)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.route("**/*", lambda route: route.continue_() if _own_file(route.request.url, index.parent) else route.abort())
            page.route_web_socket("**/*", lambda ws: ws.close())  # `route` does not see WebSockets
            page.add_init_script(_SEEDED_RANDOM % (int(job["seed"]) & 0xFFFFFFFF))
            page.goto(index.as_uri())
            page.wait_for_function("document.body.classList.contains('ready')", timeout=60_000)
            info = page.evaluate(_SETUP, job)
            if job["kind"] == "still":
                out.write_bytes(_png(page.evaluate(_FRAME, 0.0)))
                return {"frames": 1, **info}
            n = max(1, round(float(info["loop_s"]) * float(job["fps"])))
            ff = subprocess.Popen(
                ["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "png", "-framerate", str(job["fps"])]
                + ["-i", "-", "-frames:v", str(n), "-c:v", "ffv1", "-pix_fmt", "yuv444p", "-f", "matroska", str(out)],
                stdin=subprocess.PIPE,
            )
            assert ff.stdin is not None
            try:
                for f in range(n):  # phases 0 .. (n-1)/n: the next period starts where this one ends
                    ff.stdin.write(_png(page.evaluate(_FRAME, f / n)))
            finally:
                ff.stdin.close()
                if ff.wait() != 0:
                    raise LumenError("ffmpeg could not encode the LUMEN frames")
            return {"frames": n, **info}
        finally:
            browser.close()


def _png(data_url: str) -> bytes:
    head, _, body = str(data_url).partition(",")
    if head != "data:image/png;base64" or not body:
        raise LumenError("the LUMEN canvas gave no PNG frame")
    return base64.b64decode(body)


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(_child(json.loads(sys.argv[1]))))
