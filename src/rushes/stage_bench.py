"""Measure skin, bokeh and render's delivery encode in frames per second on every device that can run them, and keep
the numbers for the run plan.

    python -m rushes.stage_bench RUSH [--stages skin,bokeh,render] [--devices cpu,gpu,remote]
                                      [--f0 0] [--frames 60] [--matte FILE] [--save] [--json]

``cpu`` is the NumPy path of this machine, ``gpu`` its GPU through PyTorch, ``remote`` the worker named by
``RUSHES_REMOTE_URL``. Each device runs the same piece once, start to finish: decode, the frame work, the lossless
encode, and for the worker the upload and the download too. The rush is uploaded before the clock starts: a run sends it
once, however many pieces it has. That upload is timed on its own (``upload_mb_s``): a run counts it when it shares the
pieces between the worker and this machine. ``render`` encodes a lossless copy of the frames as render's window path does;
on the worker the clock includes their upload and the master's download, because a run sends every frame of the edit. A
device that cannot run is listed with the reason.

Without ``--matte`` bokeh gets a still ellipse as its matte: the work per frame is the same. ``--save`` keeps the numbers
in the user cache; from then on a run shares the pieces of skin and bokeh between the worker and this machine by these
speeds (or sends them all to one when the other is far slower), sends the encode to the device that measured faster, and
the run plan says so.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import hdr

DEVICES = ("cpu", "gpu", "remote")
STAGES = ("skin", "bokeh", "render")


def requests(rush: Path, f0: int, frames: int, matte: Path | None, work: Path) -> dict[str, Any]:
    """The skin, bokeh and render request for frames ``[f0, f0 + frames)`` at the default strengths."""
    import numpy as np  # noqa: PLC0415

    from .engines import frames as fr  # noqa: PLC0415
    from .engines.face import display_size  # noqa: PLC0415
    from .engines.matte import _rate, write_alpha  # noqa: PLC0415
    from .hardware import mezzanine_encoder, mezzanine_pix_fmt  # noqa: PLC0415
    from .media import output_colour, probe, video_stream  # noqa: PLC0415
    from .stages import bokeh, skin  # noqa: PLC0415
    from .timeline import TAIL_CLONE  # noqa: PLC0415

    vs = video_stream(probe(rush))
    if vs is None:
        raise SystemExit(f"{rush.name} has no video stream")
    fps, size, pix = _rate(vs), display_size(rush), mezzanine_pix_fmt(vs.get("pix_fmt"))
    ypix = mezzanine_encoder("ffv1", pix).pix_fmt or pix
    alpha = matte
    if alpha is None:
        w, h = size
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        d = np.sqrt(((xx - w / 2) / (w * 0.2)) ** 2 + ((yy - h * 0.6) / (h * 0.45)) ** 2)
        a = np.clip((1.04 - d) / 0.04, 0.0, 1.0)
        alpha = work / "alpha.mkv"
        write_alpha(alpha, (a for _ in range(frames)), size, fps)
    base = {"size": size, "colour": output_colour(vs), "kind": "ffv1"}
    skin_fmt = {**base, "pix": "rgb24" if skin.yuv_layout(ypix)[1] <= 8 else "rgb48le", "ypix": ypix}
    skin_set = {"strength": skin.DEFAULT_STRENGTH, "redness": 0.7, "protect_beard": False, "feather": 0.015}
    bokeh_fmt = {**base, "lay": bokeh.layout(bokeh.planar_fmt(pix)), "out_pix": pix}
    bokeh_set = {"strength": 0.8, "keep_sharp": 0.1, "grain": True, "face_sharpen": 0.0}
    f1, still = f0 + frames, [True] * frames
    return {
        "skin": fr.SkinReq(rush, f0, f1, fps, matte, skin_set, skin_fmt, TAIL_CLONE),
        "bokeh": fr.BokehReq(rush, f0, f0, f1, fps, alpha, bokeh_set, bokeh_fmt, still, TAIL_CLONE),
        "render": _encode_request(rush, f0, frames, fps, pix, base["colour"], work),
    }


def _encode_request(rush: Path, f0: int, frames: int, fps: float, pix: str, colour: Any, work: Path) -> Any:
    """Render's delivery encode of frames ``[f0, f0 + frames)``: one lossless FFV1 part as the window path writes it,
    silence as the sound."""
    from .engines import encode  # noqa: PLC0415
    from .hardware import mezzanine_encoder  # noqa: PLC0415
    from .media import cfr_filter  # noqa: PLC0415
    from .util import run  # noqa: PLC0415

    part, audio, enc = work / "part.mkv", work / "silence.wav", mezzanine_encoder("ffv1", pix)
    vf = f"{cfr_filter(fps)},trim=start_frame={f0}:end_frame={f0 + frames},setpts=PTS-STARTPTS{hdr.then(rush)}"
    run(["ffmpeg", "-v", "error", "-y", "-i", str(rush), "-vf", vf, "-an", *enc.cargs, "-pix_fmt", enc.pix_fmt or pix, str(part)])
    silence = f"anullsrc=r=48000:cl=stereo:d={frames / fps:.6f}"
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", silence, str(audio)])
    return encode.request(
        [(part, frames)], audio, fps=fps, frames=frames, codec="h264", quality=20, audio_bitrate="384k", colour=colour, fades=[]
    )


def measure(stage: str, device: str, req: Any, work: Path) -> dict:
    """One row: ``{stage, device, name, frames, secs, fps}`` or ``{stage, device, reason}``."""
    from .compute import thread_count  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415
    from .engines import EngineCtx  # noqa: PLC0415
    from .engines import encode as en  # noqa: PLC0415
    from .engines import frames as fr  # noqa: PLC0415
    from .engines import remote as rm  # noqa: PLC0415

    row: dict[str, Any] = {"stage": stage, "device": device}
    engine: Any = {"skin": fr.skin_piece, "bokeh": fr.bokeh_piece, "render": en.delivery}[stage]
    name = device
    if device == "remote":
        found = rm.worker_for(engine)
        if found is None:
            return {**row, "reason": "no worker is configured, it did not answer, or it does not offer this stage"}
        engine, backends, machine = found
        backend, name = backends[0], f"remote:{machine}"
        sent_once = {"skin": "rush", "bokeh": "base"}.get(stage)  # render's upload is part of what it costs: measured
        for f in [getattr(req, sent_once)] if sent_once else []:
            sha = rm.sha256_file(f)
            if not engine.client.has_blob(sha):
                t0 = time.perf_counter()
                engine.client.put_blob(sha, f)
                row["upload_mb_s"] = round(f.stat().st_size / max(1e-6, time.perf_counter() - t0) / 1e6, 2)
    elif device == "gpu":
        gpus = en.GPU_ENCODERS if stage == "render" else fr.GPU_BACKENDS
        backend = next((b for b in gpus if engine.probe(b)), "")
        if not backend:
            return {**row, "reason": "no GPU here that PyTorch can use for this stage"}
    else:
        backend = "cpu"
    scratch = Path(tempfile.mkdtemp(prefix=f"{stage}-{device}-", dir=work))
    ctx = EngineCtx(backend=backend, scratch=scratch, params={}, log=lambda s: None, threads=thread_count())
    t0, cpu0 = time.perf_counter(), _cpu_seconds()
    try:
        res = engine.run(req, ctx)
    except RushesError as e:
        return {**row, "reason": e.message}
    secs = time.perf_counter() - t0
    busy = (_cpu_seconds() - cpu0) / (secs * ctx.threads)
    n = req.frames if stage == "render" else res.frames
    row |= {"name": name, "frames": n, "secs": round(secs, 2), "fps": round(n / secs, 2)}
    return {**row, "cpu_share": round(min(1.0, busy), 2)}


def _said(row: dict) -> str:
    if "fps" not in row:
        return f"       -  {row.get('reason')}"
    up = f"  upload {row['upload_mb_s']:g} MB/s" if "upload_mb_s" in row else ""
    return f"{row['fps']:8.2f} frames/s  {row['cpu_share']:4.0%} of this machine's CPU  {row['name']}{up}"


def _cpu_seconds() -> float:
    """CPU seconds of this process and the ffmpeg children it has waited for."""
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rushes.stage_bench", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("rush", type=Path)
    ap.add_argument("--stages", default=",".join(STAGES))
    ap.add_argument("--devices", default=",".join(DEVICES))
    ap.add_argument("--f0", type=int, default=0, help="first frame (at the rush's own rate)")
    ap.add_argument("--frames", type=int, default=60)
    ap.add_argument("--matte", type=Path, default=None, help="the subject's matte for exactly these frames")
    ap.add_argument("--save", action="store_true", help="keep the numbers: runs then pick the faster device")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    stages, devices = a.stages.split(","), a.devices.split(",")
    if set(stages) - set(STAGES) or set(devices) - set(DEVICES):
        ap.error(f"stages are {', '.join(STAGES)}; devices are {', '.join(DEVICES)}")

    from .engines import frames as fr  # noqa: PLC0415

    rows = []
    with tempfile.TemporaryDirectory(prefix="rushes-stage-bench-") as tmp:
        reqs = requests(a.rush.resolve(), a.f0, a.frames, a.matte, Path(tmp))
        for stage in stages:
            for device in devices:
                row = measure(stage, device, reqs[stage], Path(tmp))
                rows.append(row)
                if not a.json:
                    print(f"{stage:<6} {device:<7} {_said(row)}", flush=True)
            if a.save and (got := {r["name"]: r["fps"] for r in rows if r["stage"] == stage and "fps" in r}):
                fr.save_speeds("encode" if stage == "render" else stage, got)
        for r in rows if a.save else []:
            if "upload_mb_s" in r and "fps" in r:
                fr.save_transfer(r["name"], r["upload_mb_s"] * 1e6)
    if a.json:
        print(json.dumps(rows, indent=2))
    elif a.save:
        print("saved: runs now share each stage's pieces between the devices by these speeds", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
