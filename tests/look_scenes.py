"""Made videos with a known camera, known changes and a known frame, for `rushes.look.shots` and `rushes.look.picture` (#1049).

Two programs make them: numpy (each picture is drawn here) and ffmpeg's own filters (xfade, zoompan, hstack, pad). The pictures
are frames of the public-domain footage in `tests/fixtures/real`; two of those in ``JUDGE`` are in no scene of ``TUNE``.
"""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from rushes.cache import file_lock

from .look_set import REAL, folder

FPS = 25
VERSION = 2


@dataclass(frozen=True)
class Scene:
    name: str
    maker: str  # numpy or ffmpeg
    pics: tuple[str, ...]  # one per shot
    change: str = "cut"  # cut, dissolve, dip
    each: float = 3.0
    lasts: float = 0.5  # of a soft change
    steps: tuple[float, ...] = ()  # numpy: the scale from each time on, stepping within one shot, one per second and a half
    push: float = 1.0  # how much closer over each shot
    frame: str = ""  # bars, sides, border, split, stacked
    size: tuple[int, int] = (960, 540)
    seed: int = 1

    @property
    def seconds(self) -> float:
        soft = self.lasts if self.change != "cut" else 0.0
        return self.each * len(self.pics) - soft * (len(self.pics) - 1)

    @property
    def times(self) -> list[float]:
        if self.maker == "ffmpeg" and self.frame in ("split", "stacked"):
            return []  # two pictures side by side for the whole video
        gap = self.each - (self.lasts if self.change != "cut" else 0.0)
        return [gap * k + (self.lasts / 2 if self.change != "cut" else 0.0) for k in range(1, len(self.pics))]


@lru_cache(maxsize=16)
def still(name: str, w: int, h: int) -> np.ndarray:
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=rgb24"
    cmd = ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(REAL / name), "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-"]
    got = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(got, np.uint8).reshape(h, w, 3)


def _closer(pic: np.ndarray, k: float, dx: float = 0.0, dy: float = 0.0) -> np.ndarray:
    h, w = pic.shape[:2]
    m = np.float32([[k, 0, w / 2 * (1 - k) + dx], [0, k, h * 0.45 * (1 - k) + dy]])
    return cv2.warpAffine(pic, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def _shot(s: Scene, k: int, t: float, size: tuple[int, int]) -> np.ndarray:
    """Shot ``k`` after ``t`` seconds: held in the hand, so it sways a little."""
    pic = still(s.pics[k], *size)
    scale = 1.02 * s.push ** (t / s.each)
    if s.steps:
        scale *= s.steps[min(len(s.steps) - 1, int(t / 1.5))]
    return _closer(pic, scale, 2.5 * np.sin(1.7 * t + k), 1.8 * np.cos(1.1 * t))


def _numpy(s: Scene):
    w, h = s.size
    inner, at = (w, h), (0, 0)
    if s.frame == "bars":
        inner, at = (w, round(h * 0.76 / 2) * 2), (0, round(h * 0.12))
    elif s.frame == "sides":
        inner, at = (round(w * 0.32 / 2) * 2, h), (round(w * 0.34), 0)
    elif s.frame == "border":
        inner, at = (round(w * 0.86), round(h * 0.8)), (round(w * 0.07), round(h * 0.1))
    ground = np.full((h, w, 3), (236, 226, 208) if s.frame == "border" else (0, 0, 0), np.uint8)
    soft = s.lasts if s.change != "cut" else 0.0
    gap = s.each - soft
    for f in range(round(s.seconds * FPS)):
        t = f / FPS
        k = min(len(s.pics) - 1, int(t / gap))
        u = t - k * gap
        if s.frame in ("split", "stacked"):
            half = (w // 2, h) if s.frame == "split" else (w, h // 2)
            other = _closer(still(s.pics[(k + 1) % len(s.pics)], *half), 1.05, 6 * np.sin(2.3 * t), 4 * np.cos(1.3 * t))
            yield np.concatenate([_shot(s, k, u, half), other], axis=1 if s.frame == "split" else 0)
            continue
        pic = _shot(s, k, u, inner)
        if soft and k and u < soft:
            before, a = _shot(s, k - 1, gap + u, inner), (u + 1 / FPS) / soft
            if s.change == "dissolve":
                pic = cv2.addWeighted(pic, min(1.0, a), before, 1 - min(1.0, a), 0)
            else:
                pic = (before * (1 - 2 * a)).astype(np.uint8) if a < 0.5 else (pic * min(1.0, 2 * a - 1)).astype(np.uint8)
        out = ground.copy()
        out[at[1] : at[1] + inner[1], at[0] : at[0] + inner[0]] = pic
        yield out


def _ffmpeg(s: Scene, out: Path) -> None:
    w, h = s.size
    iw, ih = {"bars": (w, h * 3 // 4 // 2 * 2), "sides": (h * 9 // 16 // 2 * 2, h), "split": (w // 2, h), "stacked": (w, h // 2),
              "border": (w * 4 // 5 // 2 * 2, h * 4 // 5 // 2 * 2)}.get(s.frame, (w, h))  # fmt: skip
    cmd, parts = ["ffmpeg", "-v", "error", "-y"], []
    n = round(s.each * FPS)
    for k, name in enumerate(s.pics):
        cmd += ["-ss", "0.5", "-i", str(REAL / name)]
        grow = f"1.02+{(s.push - 1) * 1.02 / n:.6f}*on" if s.push != 1 else "1.02"
        if s.steps:
            grow = "1.02*" + "".join(f"if(lt(on\\,{round(1.5 * FPS * (q + 1))})\\,{v}\\," for q, v in enumerate(s.steps[:-1])) + str(s.steps[-1]) + ")" * (len(s.steps) - 1)  # fmt: skip
        parts.append(
            f"[{k}:v]scale={2 * iw}:{2 * ih}:force_original_aspect_ratio=increase,crop={2 * iw}:{2 * ih},trim=end_frame=1,"
            f"zoompan=z='{grow}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={n}:s={iw}x{ih}:fps={FPS},"
            f"noise=alls=3:allf=t,format=yuv420p,setsar=1,settb=1/{FPS}[s{k}]"
        )
    last = "s0"
    if s.frame in ("split", "stacked"):
        parts.append(f"[s0][s1]{'hstack' if s.frame == 'split' else 'vstack'}[x]")
        last = "x"
    elif s.change == "cut" and len(s.pics) > 1:
        parts.append("".join(f"[s{k}]" for k in range(len(s.pics))) + f"concat=n={len(s.pics)}[x]")
        last = "x"
    else:
        how = {"dissolve": "fade", "dip": "fadeblack"}.get(s.change, "fade")
        for k in range(1, len(s.pics)):
            parts.append(f"[{last}][s{k}]xfade=transition={how}:duration={s.lasts}:offset={k * (s.each - s.lasts):.3f}[x{k}]")
            last = f"x{k}"
    colour = "0x2a4d69" if s.frame == "border" else "black"
    parts.append(f"[{last}]pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:{colour},format=yuv420p[v]")
    cmd += ["-filter_complex", ";".join(parts), "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", str(out)]
    subprocess.run(cmd, check=True)


def make(s: Scene) -> Path:
    out = folder() / f"{s.name}-{hashlib.sha256((repr(s) + str(VERSION)).encode()).hexdigest()[:10]}.mp4"
    with file_lock(out.with_suffix(".lock")):
        if not out.is_file():
            _encode(s, out)
    return out


def _encode(s: Scene, out: Path) -> None:
    part = out.with_suffix(".part.mp4")
    if s.maker == "ffmpeg":
        _ffmpeg(s, part)
    else:
        w, h = s.size
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", str(part)]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert p.stdin
        for pic in _numpy(s):
            p.stdin.write(pic.tobytes())
        p.stdin.close()
        assert p.wait() == 0
    part.replace(out)


def judge(s: Scene, v: dict) -> dict[str, tuple[bool, float, object, object]]:
    """For each reading: (right, how sure, what was read, what it is)."""
    out: dict[str, tuple[bool, float, object, object]] = {}

    def is_(name: str, ok, truth) -> None:
        out[name] = (bool(ok(v[name]["value"])), v[name]["sure"], v[name]["value"], truth)

    steps = [b / a for a, b in zip(s.steps, s.steps[1:])] * len(s.pics)
    n = len(s.times) + len(steps)
    is_("rhythm.cuts_per_min", lambda x: abs(x * s.seconds / 60 - n) < 0.6, round(n * 60 / s.seconds, 1))
    is_("rhythm.zooms_per_min", lambda x: abs(x * s.seconds / 60 - len(steps)) <= 0.2 * len(steps) + 0.1, len(steps))
    pushes = len(s.pics) if s.push > 1 else 0
    is_("rhythm.pushes_per_min", lambda x: abs(x * s.seconds / 60 - pushes) <= 0.34 * pushes + 0.1, pushes)
    if n:
        is_("change.kind", lambda x: x == s.change, s.change)
    if s.change != "cut" and "change.seconds" in v:
        is_("change.seconds", lambda x: abs(x / s.lasts - 1) <= 0.35, s.lasts)
    bars = {"bars": 0.12, "sides": 0.34 if s.maker == "numpy" else round((1 - s.size[1] * 9 / 16 / s.size[0]) / 2, 3)}.get(
        s.frame, 0.0
    )
    is_("frame.bars", lambda x: abs(x - bars) <= 0.02, bars)
    is_("frame.split", lambda x: x == {"split": "side by side", "stacked": "one over the other"}.get(s.frame, ""), s.frame)
    border = v.get("frame.border") or {"value": "", "sure": v["frame.bars"]["sure"]}
    out["frame.border"] = (bool(border["value"]) == (s.frame == "border"), border["sure"], border["value"], s.frame)
    if "studio.mp4" not in s.pics:  # that one shows a page with words on it
        out["text.kind"] = (v["text.kind"]["value"] == "none", v["text.kind"]["sure"], v["text.kind"]["value"], "none")  # fmt: skip
    return out


FOUR = ("rocket-stand.webm", "spacewalk-1800.webm", "rocket-frost.webm", "spacewalk-600.webm")
HELD = ("spacewalk-120.webm", "spacewalk-1200.webm", "weld-90.webm", "studio.mp4")
OTHER = ("weld-90.webm", "spacewalk-1200.webm", "engine.mp4", "rocket-frost.webm")
UP = (540, 960)


def _held() -> list[Scene]:
    """Other pictures, lengths, steps and shapes than the reader was made with."""
    out = []
    for m in ("numpy", "ffmpeg"):
        for x, pics, size in (("c", HELD, (720, 720)), ("d", HELD[::-1], (1280, 536))):
            out += [
                Scene(f"cuts-{m}-{x}", m, pics, each=2.2, size=size),
                Scene(f"dissolve-{m}-{x}", m, pics, "dissolve", each=3.4, lasts=0.68, size=size),
                Scene(f"dip-{m}-{x}", m, pics, "dip", each=3.4, lasts=1.0, size=size),
                Scene(f"step-small-{m}-{x}", m, pics[1:3], each=6.0, steps=(1.0, 1.12, 1.0, 1.12), size=size),
                Scene(f"step-mid-{m}-{x}", m, pics[1:3], each=6.0, steps=(1.0, 1.35, 1.0, 1.35), size=size),
                Scene(f"push-{m}-{x}", m, pics[1:4], each=5.0, push=1.16, size=size),
                *(Scene(f"{f}-{m}-{x}", m, pics[:3] if f not in ("split", "stacked") else pics[1:3], each=4.4, frame=f, size=size)
                  for f in ("bars", "sides", "border", "split")),
            ]  # fmt: skip
    return out


def _all() -> list[Scene]:
    out = []
    for m in ("numpy", "ffmpeg"):
        for x, pics in (("a", FOUR), ("b", OTHER)):
            size = (960, 540) if x == "a" else UP
            out += [
                Scene(f"cuts-{m}-{x}", m, pics, size=size),
                Scene(f"dissolve-{m}-{x}", m, pics, "dissolve", size=size),
                Scene(f"long-dissolve-{m}-{x}", m, pics, "dissolve", lasts=1.0, size=size),
                Scene(f"dip-{m}-{x}", m, pics, "dip", lasts=0.8, size=size),
                Scene(f"step-small-{m}-{x}", m, pics[:2], each=6.0, steps=(1.0, 1.15, 1.0, 1.15), size=size),
                Scene(f"step-mid-{m}-{x}", m, pics[:2], each=6.0, steps=(1.0, 1.28, 1.0, 1.28), size=size),
                Scene(f"step-big-{m}-{x}", m, pics[:2], each=6.0, steps=(1.0, 1.6, 1.0, 1.6), size=size),
                Scene(f"push-{m}-{x}", m, pics[:3], each=4.0, push=1.12, size=size),
                Scene(f"slow-push-{m}-{x}", m, pics[:2], each=7.0, push=1.07, size=size),
                *(Scene(f"{f}-{m}-{x}", m, pics[:3] if f not in ("split", "stacked") else pics[:2], each=4.0, frame=f, size=size)
                  for f in ("bars", "sides", "border", "split", "stacked")),
            ]  # fmt: skip
    return out


TUNE, JUDGE = _all(), _held()
