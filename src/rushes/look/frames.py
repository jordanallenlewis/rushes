"""Pictures and sound of a reference video, held in memory only: nothing of it is written anywhere."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..contract import RushesError
from ..engines.face import display_size
from ..media import MEDIA_INPUT, audio_streams, fps_of, probe, video_stream

STEP_FPS = 5.0  # looks per second
WINDOW_S, WINDOWS = 15.0, 8  # a longer video is read in this many pieces, spread evenly
SIDE = 540  # the shorter side of a look
CLOSE = 1080  # and of a still that strokes and colours are measured on


@dataclass
class Video:
    path: Path
    size: tuple[int, int]  # as shown
    fps: float
    seconds: float
    sound: bool
    matrix: str  # how its colours are coded, where the file does not say

    @classmethod
    def open(cls, path: Path) -> Video:
        if not path.is_file():
            raise RushesError("usage", f"video not found: {path.name}", fix="give a video file on this computer")
        try:
            doc = probe(path)
            stream = video_stream(doc)
            size = display_size(path) if stream else (0, 0)
        except Exception as e:  # noqa: BLE001 - whatever the prober says, the answer for the person is the same
            raise RushesError(
                "usage", f"{path.name} cannot be read as a video", fix="use a finished video file, such as an MP4"
            ) from e
        seconds = float((doc.get("format") or {}).get("duration") or 0)
        if stream is None or min(size) < 16 or seconds < 1:
            raise RushesError("usage", f"{path.name} has no picture to read", fix="use a finished video of at least a second")
        said = str(stream.get("color_space") or "unknown")
        matrix = "" if said not in ("unknown", "reserved") else "bt709" if min(size) >= 720 else "smpte170m"
        return cls(path, size, float(fps_of(stream)) or 25.0, seconds, bool(audio_streams(doc)), matrix)

    def scaled(self, side: int) -> tuple[int, int]:
        k = min(1.0, side / min(self.size))
        return max(2, round(self.size[0] * k / 2) * 2), max(2, round(self.size[1] * k / 2) * 2)

    def windows(self) -> list[tuple[float, float]]:
        """The stretches that are read: all of a short video, else pieces from the start to the end."""
        if self.seconds <= WINDOW_S * WINDOWS:
            return [(0.0, self.seconds)]
        step = (self.seconds - WINDOW_S) / (WINDOWS - 1)
        return [(k * step, k * step + WINDOW_S) for k in range(WINDOWS)]

    def frames(self, t0: float, t1: float, fps: float | None, size: tuple[int, int]) -> np.ndarray:
        """RGB pictures from ``t0`` to ``t1`` (N, H, W, 3), at ``fps`` or at the video's own rate."""
        w, h = size
        vf = ([f"fps={fps:g}"] if fps else []) + [
            f"scale={w}:{h}:flags=area" + (f":in_color_matrix={self.matrix}" if self.matrix else ""),
            "format=rgb24",
        ]
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t0):.3f}", *MEDIA_INPUT, "-i", str(self.path)]
        cmd += ["-t", f"{max(0.02, t1 - t0):.3f}", "-map", "0:v:0", "-an", "-vf", ",".join(vf), "-f", "rawvideo", "-"]
        got = subprocess.run(cmd, capture_output=True, check=False).stdout
        n = len(got) // (w * h * 3)
        return np.frombuffer(got[: n * w * h * 3], np.uint8).reshape(n, h, w, 3)

    def still(self, t: float, size: tuple[int, int]) -> np.ndarray | None:
        got = self.frames(t, t + 1.6 / self.fps, None, size)
        return got[0] if len(got) else None

    def voice(self, t0: float, t1: float, rate: int = 16000) -> np.ndarray:
        """The sound from ``t0`` to ``t1``, one channel."""
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{t0:.3f}",
            *MEDIA_INPUT,
            "-i",
            str(self.path),
            "-t",
            f"{t1 - t0:.3f}",
        ]
        cmd += ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
        got = subprocess.run(cmd, capture_output=True, check=False).stdout
        return np.frombuffer(got[: len(got) // 4 * 4], np.float32)
