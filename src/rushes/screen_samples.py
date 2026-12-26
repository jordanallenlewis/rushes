"""Sample a rush by presentation time, preserving ffmpeg accurate-seek rounding."""

from __future__ import annotations

import bisect
import re
import subprocess
from pathlib import Path

from . import hdr
from .media import probe, video_stream
from .util import filter_script_flag, log

SCREEN_SAMPLE_W = 960
STREAMS, STREAM_BACK_S = (".ts", ".mts", ".m2ts"), 12.0
# Scale from source pixels. Resizing the RGB PNG used for OCR changes the edges used for framing.
PROXY_FILTER = f"scale='min({SCREEN_SAMPLE_W},iw)':-2:flags=area,format=rgb24"


def _first_at_or_after(times: list[float]) -> str:
    """A ``select`` expression true on the first frame at or after each of the sorted frame ``times``: a balanced
    ``if`` tree, so each frame costs a few comparisons however many samples there are. Other frames are dropped."""
    if len(times) == 1:
        a = f"{times[0]:.9f}"
        return f"gte(t,{a})*if(isnan(prev_t),1,lt(prev_t,{a}))"
    mid = len(times) // 2
    return f"if(lt(t,{times[mid]:.9f}),{_first_at_or_after(times[:mid])},{_first_at_or_after(times[mid:])})"


def seek_time(seek: float, start_us: int, tb: tuple[int, int]) -> float:
    """The earliest frame time ``ffmpeg -ss <seek> -i`` keeps: the seek in microseconds plus the file's start time,
    rounded to the nearest tick of the stream's time base (as its accurate seek trims), less a hair for float error."""
    num, den = tb
    us = round(float(f"{max(0.0, seek):.6f}") * 1_000_000) + start_us
    ticks = (2 * us * den + num * 1_000_000) // (2 * num * 1_000_000)  # round half up, like av_rescale_q
    return ticks * num / den - 1e-7


def clock(src: str) -> tuple[int, tuple[int, int]]:
    info = probe(src)
    num, den = (int(x) for x in str((video_stream(info) or {}).get("time_base") or "1/1000000").split("/"))
    return round(float((info.get("format") or {}).get("start_time") or 0.0) * 1_000_000), (num, den)


def decode_frames(
    src: str, groups: dict[str, tuple[set[float], str]], d: Path, timing: tuple[int, tuple[int, int]], near: bool = False
) -> dict[str, dict[float, tuple[float, Path]]]:
    """Decode all (seeks, filter) groups in one pass. Map each seek to the actual PTS and PNG in the caller's
    temporary directory. A seek past EOF has no entry. The same frame can satisfy several seeks.
    ``near``: the seeks lie close together, so the decode stops a second after the last one."""
    result: dict[str, dict[float, tuple[float, Path]]] = {name: {} for name in groups}
    targets = {name: {s: seek_time(s, *timing) for s in seeks} for name, (seeks, _) in groups.items() if seeks}
    if not targets:
        return result
    graph = []
    if len(targets) > 1:
        graph.append(f"[0:v:0]split={len(targets)}" + "".join(f"[in{name}]" for name in targets))
    first = min(min(group) for group in targets.values())
    if Path(src).suffix.lower() in STREAMS:
        # a transport stream has no index: a seek can land on the next key frame, behind the frame it should start at
        first = max(0.0, first - STREAM_BACK_S)
    gf, err = d / "select.txt", d / "select.log"
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info", "-copyts", "-ss", f"{first:.6f}"]
    if near:
        cmd += ["-t", f"{max(max(group) for group in targets.values()) - max(0.0, first) + 1:.6f}"]
    cmd += ["-i", src]
    cmd += [filter_script_flag(), str(gf)]
    for name, at in targets.items():
        source = f"in{name}" if len(targets) > 1 else "0:v:0"
        select = _first_at_or_after(sorted(set(at.values())))
        graph.append(f"[{source}]select='{select}'{hdr.then(src)},{groups[name][1]},showinfo@{name}[{name}]")
        cmd += ["-map", f"[{name}]", "-an", "-fps_mode", "passthrough", "-start_number", "0", str(d / f"{name}%06d.png")]
    gf.write_text(";".join(graph), encoding="utf-8")
    with err.open("wb") as log_f:
        code = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=log_f).returncode
    text = err.read_text("utf-8", "replace")
    for name, at in targets.items():
        # Use integer pts: pts_time is printed to only six significant digits.
        prefix = f"showinfo@{name} "
        link = re.search(prefix + r".*? config in time_base:\s*(\d+)/(\d+)", text)
        ln, ld = (int(link.group(1)), int(link.group(2))) if link else timing[1]
        times = [int(m.group(1)) * ln / ld for m in re.finditer(prefix + r".*? n:\s*\d+ pts:\s*(-?\d+)", text)]
        files = sorted(d.glob(f"{name}*.png"))
        if code or len(times) != len(files):
            log(f"one-pass decode of {Path(src).name} failed (ffmpeg exit {code})")
            continue
        for seek, a in at.items():
            k = bisect.bisect_left(times, a)
            if k < len(times):
                result[name][seek] = times[k], files[k]
    return result
