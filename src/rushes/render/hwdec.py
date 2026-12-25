"""Decode the recording on the graphics card for the render's windows, where that gives the very same pictures (#1027).

H.264 and HEVC decoding is exact by the standard, but a driver, a profile the card lacks or a picture format on the way
back need not be. So the card is used only for a file whose first pictures and some from its middle came back byte for
byte as the processor decodes them, as the skin step does for its own reads. FFmpeg itself goes on in software when the
card refuses a stream, and a window that fails on the card is made again without it (`rushes.render.compose`).

Invariants:
- A file whose pictures differ by one byte is decoded in software. Test: tests/test_render_several.py::test_the_card_decodes_only_what_it_decodes_exactly
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from ..hardware import decoder_args
from ..media import probe, video_stream
from ..util import log

if TYPE_CHECKING:
    from ..pipeline import Ctx

CHECK_PICTURES = 3  # at each of the two places
CHECK_S = 60


def exact(ctx: Ctx, paths: list[str]) -> dict[str, tuple[list[str], str]]:
    """``path -> (input options, pixel format)`` for each recording the card decodes exactly; empty without one."""
    args = decoder_args(str(ctx.p("hardware.accel", "auto")), ctx.caps)
    if args[:2] != ["-hwaccel", "cuda"]:
        return {}
    out = {}
    for path in dict.fromkeys(paths):
        pr = probe(path)
        vs = video_stream(pr) or {}
        pix = str(vs.get("pix_fmt") or "")
        if vs.get("codec_name") not in ("h264", "hevc") or not pix:
            continue
        middle = float((pr.get("format") or {}).get("duration") or 0) / 2
        want = [_pictures(path, at, pix, []) for at in (0.0, middle)]
        if want[0] and want == [_pictures(path, at, pix, args) for at in (0.0, middle)]:
            out[str(path)] = (args, pix)
            log(f"render: decoding {Path(path).name} on the GPU (its pictures match the software decode byte for byte)")
        else:
            log(f"render: software decode of {Path(path).name} (the GPU decoder is unavailable or its pictures differ)")
    return out


def _pictures(path: str, at: float, pix: str, args: list[str]) -> list[str]:
    """Checksums of a few pictures from ``at`` seconds, in the file's own pixel format."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", *args, "-ss", f"{at:.3f}", "-i", str(path), "-map", "0:v:0", "-an"]
    cmd += ["-vf", f"format={pix}", "-frames:v", str(CHECK_PICTURES), "-f", "framemd5", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=CHECK_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    lines = [line.rpartition(",")[2].strip() for line in r.stdout.splitlines() if line and not line.startswith("#")]
    return lines if r.returncode == 0 else []
