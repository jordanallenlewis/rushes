"""One precompiled Bloodshot film with two scenes. Only the trusted installer fetches files.

Invariants:
- The film, MIT licence and notices are a single reviewed set. Test: tests/test_bloodshot.py::test_install
- Before publication, only a verified local ZIP can be installed. Test: tests/test_bloodshot.py::test_pending_release
- Only bounded numbers reach the film. Test: tests/contracts/test_bloodshot.py::test_command
- No usable mask means no overlay, even on a graphics card. Test: tests/test_bloodshot.py::test_invalid_plate
- Orbit puts the stars behind the traced objects and samples one closed period. Test: tests/test_bloodshot.py::test_orbit
"""

from __future__ import annotations

import json
import os
import zipfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from math import cos, sin, tau
from pathlib import Path
from typing import IO

import numpy as np

from .. import newest, templates, tools, util
from ..contract import RushesError
from ..ffpipe import Pipe
from .graphics import GraphicsReq, GraphicsRes, expected_frames, fps_arg
from .ports import EngineCtx, EngineError

PROGRAM = "film.exe" if os.name == "nt" else "film"
FILES = {PROGRAM, "LICENSE", "THIRD-PARTY-NOTICES.md"}


def package_path(spec: dict) -> tuple[Path, bool]:
    """Check the local cache without downloading anything, including during release testing."""
    from .. import models  # noqa: PLC0415

    pins = spec["files"]
    if pins.get("system") != tools._platform():
        raise RushesError("missing_tool", "Bloodshot has no package for this system and processor.")
    root = util.user_data_dir()
    cache = root / "downloads" / "bloodshot" / pins["name"]
    if not all(models._safe(p, root) for p in (cache, cache.with_suffix(".zip.part"), models._stamp(cache))):
        raise RushesError("usage", "The Bloodshot download folder must not contain links.")
    cached = cache.is_file() and cache.stat().st_size == spec["download_bytes"] and models.digest(cache) == pins["archive_sha256"]
    if not cached and pins["reviewed"] is not True:
        raise RushesError("missing_tool", "The Bloodshot package for this system is not yet available for download.")
    return cache, cached


def install(spec: dict, dest: Path) -> None:
    """Reuse verified bytes offline. Only the fixed names below can ever be extracted."""
    from .. import models  # noqa: PLC0415
    from ..plugin_catalogue import digest  # noqa: PLC0415

    cache, cached = package_path(spec)
    name = cache.name
    package = {
        "name": name,
        "size": spec["download_bytes"],
        "sha256": spec["files"]["archive_sha256"],
        "url": f"{newest.RELEASES}/download/bloodshot-{spec['version']}/{name}",
    }
    if not cached:
        try:
            models._download(package, cache, "Bloodshot", resume=True)
        except RushesError as exc:
            raise RushesError(
                exc.kind, "Rushes could not download and verify the Bloodshot film.", fix="Try again later."
            ) from exc
    if cache.stat().st_size != package["size"] or digest(cache) != package["sha256"]:
        raise RushesError("stage_failed", "The Bloodshot download does not match the reviewed release.")
    dest.mkdir()
    with zipfile.ZipFile(cache) as archive:
        if set(archive.namelist()) != FILES or len(archive.namelist()) != len(FILES):
            raise RushesError("stage_failed", "The Bloodshot film, licence or notices are missing.")
        for name in sorted(FILES):
            target = dest / name
            target.write_bytes(archive.read(name))
            if digest(target) != spec["files"]["contents"][name]:
                raise RushesError("stage_failed", "A Bloodshot file did not match its reviewed copy.")
    (dest / PROGRAM).chmod(0o755)


def command(root: Path, backend: str, req: GraphicsReq) -> list[str]:
    """Only the approved template, its geometry and solid sRGB colours can reach the native process."""
    from .. import plugin_catalogue  # noqa: PLC0415

    plugin_catalogue.check_request(plugin_catalogue.manifest("graphics/bloodshot"), req)
    if backend not in ("cpu", "gpu"):
        raise EngineError("bad_input", "Unknown Bloodshot renderer.")
    spec = templates.load_spec(req.template)
    colors = spec["colors"] | req.params.get("colors", {})
    palette = [int(colors[k][1:7], 16) for k in ("accent", "text", "surface")]
    params = [req.width, req.height, expected_frames(req.duration, req.fps)]
    if spec["kind"] == "orbit":
        if backend != "cpu":
            raise EngineError("bad_input", "The orbit scene needs the processor.")
        # The orbit has no layer spacing. Its middle ring is porcelain.
        params.extend([palette[0], 0xCAE2FF, palette[1]])
    else:
        params.append(req.params["spacing"])
        params.extend(palette[int(i) - 1] for i in req.params["order"])
    return [
        str(root / PROGRAM),
        "--backend",
        backend,
        "--params-json",
        json.dumps(params, separators=(",", ":"), allow_nan=False),
    ]


def _plate(data: bytes, pixels: int) -> np.ndarray:
    """Read one linear float RGB plate with the red matte pass in the fourth channel."""
    if len(data) != pixels * 16:
        raise EngineError("protocol", "Bloodshot did not return a complete frame and mask.")
    plate = np.frombuffer(data, dtype="<f4").reshape(pixels, 4)
    alpha = plate[:, 3:]
    if not np.isfinite(plate).all() or alpha.min() != 0 or alpha.max() != 1 or not np.any((alpha > 0) & (alpha < 1)):
        raise EngineError("protocol", "Bloodshot did not return a usable coverage mask.")
    return plate


def straight(data: bytes, pixels: int) -> np.ndarray:
    plate = _plate(data, pixels)
    alpha = plate[:, 3:]
    # Undo black premultiplication *before* applying the sRGB transfer function. Clear hidden pixels.
    linear = np.divide(plate[:, :3], alpha, out=np.zeros_like(plate[:, :3]), where=alpha > 0)
    linear.clip(0, 1, out=linear)
    rgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    return np.rint(np.column_stack((rgb, alpha)) * 255).astype(np.uint8)


def _orbit(req: GraphicsReq, frames: int) -> Callable[[bytes, int], np.ndarray]:
    """Prepare the star field and tone curve once. Composite each traced frame as it arrives."""
    import cv2

    w, h = req.width, req.height
    scale = min(w, h) / 1080
    colors = templates.load_spec(req.template)["colors"] | req.params.get("colors", {})
    ground = np.array(list(bytes.fromhex(colors["surface"][1:7])), np.float32)
    tint = np.array([0.43, 0.72, 1], np.float32)
    rng = np.random.default_rng(71937)
    stars = rng.uniform([0, 0, 0.12, 0, 2], [w, h, 1, tau, 12], (600, 5))
    y, x = np.ogrid[:h, :w]
    sky = 13 * np.exp(-((x - w / 2) ** 2 + (y - h / 2) ** 2) / (420 * scale) ** 2)
    sky = (sky + rng.uniform(-0.48, 0.48, (h, w)).astype(np.float32)).astype(np.float32)
    dy, dx = np.mgrid[-4:5, -4:5].astype(np.float32)
    # Compress just the highlights so the brightest porcelain keeps its colour.
    ramp = np.linspace(0, 3, 65536, dtype=np.float32)
    ramp = np.where(ramp < 0.49, ramp, 0.49 + 0.51 * (1 - np.exp((0.49 - ramp) * 1.95)))
    lut = np.where(ramp < 0.0031308, ramp * 12.92, 1.055 * ramp ** (1 / 2.4) - 0.055) * 255

    def finish(data: bytes, index: int) -> np.ndarray:
        plate = _plate(data, w * h).reshape(h, w, 4)
        linear, alpha = plate[..., :3], plate[..., 3]
        haze = sky.copy()
        t = index * tau / frames
        for xx, yy, r, phi, drift in stars:
            px, py = xx + drift * scale * cos(t + phi), yy + drift * scale * sin(t + phi) * 0.45
            ix, iy = round(px), round(py)
            if ix < 5 or iy < 5 or ix >= w - 5 or iy >= h - 5:
                continue
            value = 16 + 85 * r * r * (0.68 + 0.32 * cos(phi + t))
            sigma = max(0.36, (0.52 + 0.58 * r * r) * scale)
            field = ((dx + ix - px) ** 2 + (dy + iy - py) ** 2) / (2 * sigma**2)
            haze[iy - 4 : iy + 5, ix - 4 : ix + 5] += value * np.exp(-field)
        # Scatter the light reflected from the rims at four different radii.
        bloom = np.zeros((h, w), np.float32)
        for reduction, weight in ((4, 16), (10, 22), (25, 29), (64, 36)):
            divisor = max(1, reduction * scale)
            size = (max(1, int(w / divisor)), max(1, int(h / divisor)))
            light = cv2.resize(linear[..., 1], size, interpolation=cv2.INTER_AREA)
            light = cv2.GaussianBlur(light, (13, 13), 2.1)
            bloom += cv2.resize(light, (w, h), interpolation=cv2.INTER_LINEAR) * weight
        rgb = lut[np.clip(linear * (65535 / 3), 0, 65535).astype(np.uint16)]
        rgb += ground * (1 - alpha[..., None]) + (haze * (1 - alpha) + bloom)[..., None] * tint
        rgba = np.empty((h, w, 4), np.uint8)
        rgba[..., :3] = np.rint(rgb).clip(0, 255)
        rgba[..., 3] = 255
        return rgba

    return finish


@contextmanager
def _stream(root: Path, backend: str, req: GraphicsReq) -> Generator[IO[bytes], None, None]:
    film = Pipe(command(root, backend, req), stdout=True)
    try:
        assert film.stdout is not None
        if film.stdout.read(4) != (backend + "\n").encode():
            raise EngineError("unavailable", "Bloodshot could not use the selected renderer.")
        yield film.stdout
        if film.stdout.read(1):
            raise EngineError("protocol", "Bloodshot returned more frames than requested.")
    except BaseException:
        film.abort()
        raise
    if film.finish()[0]:
        raise EngineError("unavailable", "Bloodshot did not finish the expected frames.")


def available(root: Path, backend: str) -> bool:
    """The studio's parent process verifies hashes. Probe the actual film, never an encoder or the viewer."""
    from ..plugin_samples import request  # noqa: PLC0415

    if not all((root / k).is_file() and not (root / k).is_symlink() for k in FILES) or not os.access(root / PROGRAM, os.X_OK):
        return False

    req = replace(request("graphics/bloodshot"), width=64, height=64, duration=1, fps=1)
    try:
        with _stream(root, backend, req) as frames:
            return bool(straight(frames.read(64 * 64 * 16), 64 * 64)[:, :3].any())
    except (EngineError, OSError):
        return False


def render(req: GraphicsReq, ctx: EngineCtx, *, root: Path) -> GraphicsRes:
    """Stream a silent straight-alpha ProRes overlay. No textures, project files or project commands."""
    n = expected_frames(req.duration, req.fps)
    clip = ctx.scratch / "clip.mov"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{req.width}x{req.height}"]
    cmd += ["-r", fps_arg(req.fps), "-i", "-", "-an", "-c:v", "prores_ks", "-profile:v", "4444"]
    cmd += ["-threads", "2", "-pix_fmt", "yuva444p10le", str(clip)]
    with _stream(root, ctx.backend, req) as frames:
        encoder = Pipe(cmd, stdin=True)
        try:
            assert encoder.stdin is not None
            pixels = req.width * req.height
            orbit = _orbit(req, n) if templates.load_spec(req.template)["kind"] == "orbit" else None
            for index in range(n):
                data = frames.read(pixels * 16)
                frame = orbit(data, index) if orbit else straight(data, pixels)
                encoder.stdin.write(frame.tobytes())
        except BaseException:
            encoder.abort()
            raise
        if encoder.finish()[0]:
            raise EngineError("failed", "The Bloodshot scene could not be saved.")
    return GraphicsRes(clip, n)
