"""Pictures and sound of a reference video, held in memory only: nothing of it is written anywhere.

Invariants:
- Pictures come one at a time, so the memory a reading takes does not grow with the video. Test: tests/test_look_shots.py::test_a_long_and_tall_video_takes_no_more_memory
- A reading can be stopped at any picture. Test: tests/test_look_shots.py::test_a_reading_stops_when_it_is_told_to
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..contract import RushesError
from ..engines.face import display_size
from ..ffpipe import Pipe
from ..media import MEDIA_INPUT, audio_streams, fps_of, probe, video_stream

STEP_FPS = 5.0  # looks per second
WINDOW_S, WINDOWS = 15.0, 8  # a longer video is read in this many pieces, spread evenly
SHOTS_S = 60.0  # and its shots and camera in as many longer ones
SIDE = 540  # the shorter side of a look
CLOSE = 1080  # and of a still that strokes and colours are measured on
LONG = 2.4  # the longer side of a look, at most this many shorter ones: a very tall picture is made smaller


class Stopped(Exception):
    """The person who asked for the reading went away."""


@dataclass
class Video:
    path: Path
    size: tuple[int, int]  # as shown
    fps: float
    seconds: float
    sound: bool
    matrix: str  # how its colours are coded, where the file does not say
    stop: Callable[[], bool] = lambda: False
    hdr: bool = False

    @classmethod
    def open(cls, path: Path, stop: Callable[[], bool] | None = None) -> Video:
        path = path.expanduser().absolute()  # "10:30 talk.mp4" would be an address of a server called 10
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
        fps = float(fps_of(stream)) or 25.0
        hdr = stream.get("color_transfer") in ("arib-std-b67", "smpte2084")
        return cls(path, size, fps, seconds, bool(audio_streams(doc)), matrix, stop or (lambda: False), hdr)

    def scaled(self, side: int) -> tuple[int, int]:
        k = min(1.0, side / min(self.size), LONG * side / max(self.size))
        return max(2, round(self.size[0] * k / 2) * 2), max(2, round(self.size[1] * k / 2) * 2)

    def windows(self, each: float = WINDOW_S) -> list[tuple[float, float]]:
        """The stretches that are read: all of a short video, else pieces from the start to the end."""
        if self.seconds <= each * WINDOWS:
            n = max(1, round(self.seconds / each))  # one after the other, so that no piece is long
            return (
                [(k * self.seconds / n, (k + 1) * self.seconds / n) for k in range(n)]
                if each > WINDOW_S
                else [(0.0, self.seconds)]
            )
        step = (self.seconds - each) / (WINDOWS - 1)
        return [(k * step, k * step + each) for k in range(WINDOWS)]

    def go_on(self) -> None:
        if self.stop():
            raise Stopped

    def each(  # noqa: PLR0913
        self,
        t0: float,
        t1: float,
        fps: float | None,
        size: tuple[int, int],
        gray: bool = False,
        band: tuple[int, int] | None = None,
    ) -> Iterator[np.ndarray]:
        """RGB (or grey) pictures from ``t0`` to ``t1``, at ``fps`` or at the video's own rate, one at a time; with ``band`` only
        the lines from the first to the second."""
        self.go_on()
        w, h = size
        vf = ([f"fps={fps:g}"] if fps else []) + [
            f"scale={w}:{h}:flags=area" + (f":in_color_matrix={self.matrix}" if self.matrix else ""),
            "format=gray" if gray else "format=rgb24",
        ]
        if band:
            vf.append(f"crop={w}:{band[1] - band[0]}:0:{band[0]}:exact=1")
            h = band[1] - band[0]
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t0):.3f}", *MEDIA_INPUT, "-i", str(self.path)]
        cmd += ["-t", f"{max(0.02, t1 - t0):.3f}", "-map", "0:v:0", "-an", "-vf", ",".join(vf), "-f", "rawvideo", "-"]
        shape = (h, w) if gray else (h, w, 3)
        n = w * h * (1 if gray else 3)
        pipe = Pipe(cmd, stdout=True)
        done = False
        try:
            assert pipe.stdout is not None
            while len(got := pipe.stdout.read(n)) == n:
                yield np.frombuffer(got, np.uint8).reshape(shape)
                self.go_on()
            done = True
        finally:
            pipe.finish() if done else pipe.stop()

    def frames(
        self, t0: float, t1: float, fps: float | None, size: tuple[int, int], band: tuple[int, int] | None = None
    ) -> np.ndarray:
        """The same pictures at once (N, H, W, 3): only for a moment of the video."""
        got = list(self.each(t0, t1, fps, size, band=band))
        return np.stack(got) if got else np.empty((0, band[1] - band[0] if band else size[1], size[0], 3), np.uint8)

    def still(self, t: float, size: tuple[int, int]) -> np.ndarray | None:
        got = self.frames(t, t + 1.6 / self.fps, None, size)
        return got[0] if len(got) else None

    def voice(self, t0: float, t1: float, rate: int = 16000) -> np.ndarray:
        """The sound from ``t0`` to ``t1``, one channel."""
        self.go_on()
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t0:.3f}", *MEDIA_INPUT, "-i", str(self.path)]
        cmd += ["-t", f"{t1 - t0:.3f}", "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
        got = subprocess.run(cmd, capture_output=True, check=False).stdout
        return np.frombuffer(got[: len(got) // 4 * 4], np.float32)
