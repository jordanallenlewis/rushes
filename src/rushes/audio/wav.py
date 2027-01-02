"""Float WAV work files. Counts are frames (one sample per channel)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import soundfile as sf

from ..cache import atomic_write
from ..contract import RushesError

# FFmpeg reserves space for a 64-bit size and uses it only if the output needs it.
FLOAT_WAV = ("-c:a", "pcm_f32le", "-rf64", "auto")


def _error(path: Path, why: str) -> RushesError:
    return RushesError("stage_failed", f"{path.name}: {why}", fix="Check free disk space and run the edit again.")


def _count(path: Path, got: int, expected: int) -> None:
    if got != expected:
        raise _error(path, f"read {got} samples per channel, expected {expected}")


def _check_size(path: Path, label: Path) -> None:
    # libsndfile clamps even its reported frame count to the bytes left on disk.
    # RIFF counts from byte 8. RF64 keeps the same size in its leading ds64 chunk.
    with path.open("rb") as f:
        header = f.read(28)
    size = path.stat().st_size - 8
    if header[:4] == b"RIFF":
        if size >= 1 << 32:
            raise _error(label, "the sound is too long for an ordinary WAV")
        declared = int.from_bytes(header[4:8], "little")
    elif header[:4] == b"RF64" and header[12:16] == b"ds64":
        declared = int.from_bytes(header[20:28], "little")
    else:
        return
    if size < declared:
        raise _error(label, "the sound file ends early")


@contextmanager
def _reader(path: Path, label: Path, frames: int | None) -> Iterator[sf.SoundFile]:
    try:
        with sf.SoundFile(path) as f:
            if frames is None:
                _check_size(path, label)
            else:
                _count(label, f.frames, frames)
            yield f
    except sf.LibsndfileError as e:
        raise _error(label, "could not read the sound file") from e


def check(path: Path, frames: int | None = None, *, name: Path | None = None) -> int:
    """Reopen after close and check the last frame without loading the track again."""
    label = name or path
    with _reader(path, label, frames) as f:
        if f.frames:
            start = f.seek(f.frames - 1)
            _count(label, start + len(f.read(1)), f.frames)
        return f.frames


def read(
    path: str | Path, *, always_2d: bool = False, expected: int | None = None, start: int = 0, stop: int | None = None
) -> tuple[np.ndarray, int]:
    """Check the whole track or the part of a requested range that falls inside it."""
    path = Path(path)
    with _reader(path, path, expected) as f:
        end = f.frames if stop is None else min(stop, f.frames)
        count = max(0, end - start)
        if start and count:
            f.seek(start)
        data = f.read(count, dtype="float32", always_2d=always_2d)
        _count(path, len(data), count)
        return data, f.samplerate


@contextmanager
def writer(path: Path, rate: int, channels: int, frames: int) -> Iterator[sf.SoundFile]:
    """Choose the container before writing. Publish only a complete track."""
    path = Path(path)
    # libsndfile's float RIFF size includes fmt, fact, PEAK (8 bytes per channel) and the data header.
    riff_size = 64 + 8 * channels + 4 * channels * frames
    fmt = "RF64" if riff_size >= 1 << 32 else "WAV"
    with atomic_write(path) as tmp:
        with sf.SoundFile(tmp, "w", rate, channels, subtype="FLOAT", format=fmt) as out:
            yield out
        check(tmp, frames, name=path)


def write(path: Path, data: np.ndarray, rate: int) -> None:
    with writer(path, rate, 1 if data.ndim == 1 else data.shape[1], len(data)) as out:
        out.write(data)
