"""One precompiled Bloodshot film. Only the trusted installer fetches files.

Invariants:
- The film, MIT licence and notices are a single reviewed set. Test: tests/test_bloodshot.py::test_install
- Only bounded numbers reach the film. Test: tests/contracts/test_bloodshot.py::test_command
- No usable mask means no overlay, even on a graphics card. Test: tests/test_bloodshot.py::test_invalid_plate
"""

from __future__ import annotations

import json
import os
import zipfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import IO

import numpy as np

from .. import newest, templates, util
from ..contract import RushesError
from ..ffpipe import Pipe
from .graphics import GraphicsReq, GraphicsRes, expected_frames, fps_arg
from .ports import EngineCtx, EngineError

PROGRAM = "film.exe" if os.name == "nt" else "film"
FILES = {PROGRAM, "LICENSE", "THIRD-PARTY-NOTICES.md"}


def install(spec: dict, dest: Path) -> None:
    """Reuse verified bytes offline. Only the fixed names below can ever be extracted."""
    from .. import models  # noqa: PLC0415
    from ..plugin_catalogue import digest  # noqa: PLC0415

    name = "bloodshot-linux-x64.zip"
    package = {
        "name": name,
        "size": spec["download_bytes"],
        "sha256": spec["files"]["archive_sha256"],
        "url": f"{newest.RELEASES}/download/bloodshot-{spec['version']}/{name}",
    }
    cache = util.user_data_dir() / "downloads" / "bloodshot" / name
    if any(
        p.is_symlink() for p in (cache, cache.parent, cache.parent.parent, cache.with_suffix(".zip.part"), models._stamp(cache))
    ):
        raise RushesError("usage", "The Bloodshot download folder must not contain links.")
    if not cache.exists() or digest(cache) != package["sha256"]:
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
    colors = templates.load_spec(req.template)["colors"] | req.params.get("colors", {})
    palette = [int(colors[k][1:7], 16) for k in ("accent", "text", "surface")]
    rgb = [palette[int(i) - 1] for i in req.params["order"]]
    params = [req.width, req.height, expected_frames(req.duration, req.fps), req.params["spacing"], *rgb]
    return [
        str(root / PROGRAM),
        "--backend",
        backend,
        "--params-json",
        json.dumps(params, separators=(",", ":"), allow_nan=False),
    ]


def straight(data: bytes, pixels: int) -> np.ndarray:
    """Read one linear float RGB plate with the red matte pass in the fourth channel."""
    if len(data) != pixels * 16:
        raise EngineError("protocol", "Bloodshot did not return a complete frame and mask.")
    plate = np.frombuffer(data, dtype="<f4").reshape(pixels, 4)
    alpha = plate[:, 3:]
    if not np.isfinite(plate).all() or alpha.min() != 0 or alpha.max() != 1 or not np.any((alpha > 0) & (alpha < 1)):
        raise EngineError("protocol", "Bloodshot did not return a usable coverage mask.")
    # Undo black premultiplication *before* applying the sRGB transfer function. Clear hidden pixels.
    linear = np.divide(plate[:, :3], alpha, out=np.zeros_like(plate[:, :3]), where=alpha > 0)
    linear.clip(0, 1, out=linear)
    rgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    return np.rint(np.column_stack((rgb, alpha)) * 255).astype(np.uint8)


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
            for _ in range(n):
                encoder.stdin.write(straight(frames.read(pixels * 16), pixels).tobytes())
        except BaseException:
            encoder.abort()
            raise
        if encoder.finish()[0]:
            raise EngineError("failed", "The Bloodshot scene could not be saved.")
    return GraphicsRes(clip, n)
