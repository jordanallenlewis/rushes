"""Give a recording the times its pictures are shown at, when its file does not say them (#1008).

AVI stores pictures in the order they are decoded and no time to show them. With H.264, HEVC or MPEG-4, whose pictures are
often stored in another order than they are shown in, FFmpeg can then only guess: every picture comes some frames late, and
the frame rate may read as twice the real one. `repaired` makes a copy whose blocks say the right times. No picture and no
sound is encoded again; only a file that cannot be put right this way is (`_encoded`).

How: the streams are copied into Matroska with the decode time as the time to show (`_in_order`). A decoder hands each picture
back, in the order they are shown, with the time its packet carried. So the n-th picture shown belongs at the n-th of those
times, and the packet that brought it is known. That time is then written into the packet's block (`_write_times`): two
bytes each, in place.

Invariants:
- The copy shows the same pictures, in the same order, from the start of the sound. Test: tests/test_avi.py::test_every_picture_gets_its_own_time
- A cut outside a picture keeps every picture. Test: tests/test_avi.py::test_a_cut_outside_a_picture_keeps_every_picture
- A file that says its times is left alone. Test: tests/test_avi.py::test_a_file_that_says_its_times_is_left_alone
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO

from .cache import atomic_write
from .contract import RushesError
from .media import fps_rational, probe, video_stream
from .util import log, out, run

SOURCE = "recording.txt"  # beside a copy: the path of the file it was made of
# codecs that store pictures out of the order they are shown in
REORDERS = {"h264", "hevc", "mpeg4", "msmpeg4v3", "mpeg1video", "mpeg2video", "vc1"}
LOOK_PACKETS = 60  # the first packets tell whether a file says when its pictures are shown
SEGMENT, CLUSTER, CLUSTER_TIME, GROUP = 0x18538067, 0x1F43B675, 0xE7, 0xA0
SIMPLE, BLOCK, TRACKS, TRACK, TRACK_NUMBER, TRACK_TYPE = 0xA3, 0xA1, 0x1654AE6B, 0xAE, 0xD7, 0x83
EVERY, LACED = 0x23E383, 0x9C  # the time from one picture to the next (nanoseconds); may a block hold several?
OVER = 10  # bytes a program may count too many: the eight before a part, and a filling one
MOST_LOST = 0.98  # a file of which fewer pictures come back is read otherwise


def _stamps(path: Path, what: str, *part: str) -> list[list[str]]:
    kind, _, names = what.partition("=")
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", *part, "-show_entries", f"{kind}={names}", "-of", "csv=p=0"]
    return [line.split(",") for line in out([*cmd, path]).splitlines() if line]


def missing(path: str | Path, pr: dict) -> bool:
    """Whether the file holds pictures that may be stored out of their order and does not say when to show them. FFmpeg may
    give times all the same, made up from what the camera wrote into the pictures (picture timing): those come late too."""
    vs = video_stream(pr)
    if vs is None or str((pr.get("format") or {}).get("format_name")) != "avi" or vs.get("codec_name") not in REORDERS:
        return False
    if vs.get("codec_name") in ("h264", "hevc") or int(vs.get("has_b_frames") or 0) > 0:
        return True
    try:
        rows = _stamps(Path(path), "packet=pts_time", "-read_intervals", f"%+#{LOOK_PACKETS}")
    except (OSError, subprocess.CalledProcessError):
        return False
    return any(r[0] == "N/A" for r in rows)


def needs_copy(path: str | Path, pr: dict) -> bool:
    """Whether the steps have to read a copy (`repaired`): the file does not say its times, or it is an AVI file that ends in
    the middle of a picture, which stops a decoder that reports errors."""
    return missing(path, pr) or (str((pr.get("format") or {}).get("format_name")) == "avi" and cut_off(path))


def real_rate(path: str | Path) -> Fraction | None:
    """Pictures per second by the distance from packet to packet, which is right where the file's own number is not."""
    rows = _stamps(Path(path), "packet=dts_time", "-read_intervals", f"%+#{LOOK_PACKETS * 5}")
    at = sorted(float(r[0]) for r in rows if r[0] != "N/A")
    steps = sorted(b - a for a, b in zip(at, at[1:]) if b > a)
    if not steps:
        return None
    usual = steps[len(steps) // 2]
    near = [s for s in steps if abs(s - usual) < usual / 4]  # a mean of these: one alone is rounded to a microsecond
    return fps_rational(len(near) / sum(near))


def cut_off(path: str | Path) -> bool:
    """Whether an AVI file ends in the middle of one of its parts: the recording or the copy was broken off. A program that
    wrote into a pipe could not fill in how long the file is; then the parts inside tell."""
    end = os.path.getsize(path)
    with open(path, "rb") as f:

        def ends_inside(at: int, stop: int) -> bool:
            """Whether the last part in ``[at, stop)`` goes on past the end of the file."""
            while at + 8 <= stop:
                f.seek(at)
                head = f.read(12)
                size = int.from_bytes(head[4:8], "little")
                if head[:4] in (b"RIFF", b"LIST") and (size < 4 or size == 0xFFFFFFFF):  # not filled in: look inside
                    return ends_inside(at + 12, stop)
                if not all(32 <= c < 127 for c in head[:4]):
                    return False  # what follows is no part of the film
                over = at + 8 + size - end
                if head[:4] in (b"RIFF", b"LIST") and 0 < over <= OVER:  # it counted its own head: look inside
                    return ends_inside(at + 12, stop)
                if over > 0:
                    return head[:4] != b"RIFF" or at == 0 or head[8:12] == b"AVIX"
                at += 8 + size + size % 2
            return False

        return ends_inside(0, end)


def lateness(path: str | Path) -> float:
    """How many seconds too late FFmpeg shows the pictures of such a file: the pictures the decoder holds back to put them
    in order. Not the time of the first one that comes out: where the start is damaged, that one is right to come later."""
    held, rate = int((video_stream(probe(path)) or {}).get("has_b_frames") or 0), real_rate(path)
    return held / float(rate) if rate else 0.0


def folder_of(path: str | Path) -> str:
    """The name of the folder a copy of ``path`` lies in."""
    return hashlib.sha256(str(path).encode()).hexdigest()[:6]


def original(path: str | Path) -> str:
    """The person's own file: ``path``, or for a copy of `repaired` the recording it was made of. A note of the same name
    that the person wrote themselves does not fit the name of its folder."""
    home = Path(path).parent
    try:
        said = (home / SOURCE).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return str(path)
    return said if folder_of(said) == home.name else str(path)


def _elements(f: BinaryIO, at: int, end: int) -> Iterator[tuple[int, int, int]]:
    """``(id, where its content starts, where it ends)`` of the EBML elements in ``[at, end)``."""
    while at < end:
        f.seek(at)
        raw = f.read(12)
        if not raw or not raw[0]:
            return
        n = 9 - raw[0].bit_length()
        m = 9 - raw[n].bit_length()
        size = int.from_bytes(raw[n : n + m], "big") & ((1 << 7 * m) - 1)
        stop = end if size == (1 << 7 * m) - 1 else at + n + m + size  # all ones: as long as what holds it
        yield int.from_bytes(raw[:n], "big"), at + n + m, min(stop, end)
        at = stop


def _number(f: BinaryIO, a: int, b: int) -> int:
    f.seek(a)
    return int.from_bytes(f.read(b - a), "big")


def _write_times(path: Path, shown: dict[int, int], rate: Fraction) -> None:
    """Write ``shown[old time]`` (milliseconds) as the time of every picture's block, and ``rate`` as the frame rate."""
    left = set(shown)
    with open(path, "r+b") as f:
        body = next((a, b) for k, a, b in _elements(f, 0, os.path.getsize(path)) if k == SEGMENT)
        picture = 0
        for k, a, b in _elements(f, *body):
            if k == TRACKS:
                for _, x, y in [e for e in _elements(f, a, b) if e[0] == TRACK]:
                    facts = {i: _number(f, u, v) for i, u, v in _elements(f, x, y) if i in (TRACK_NUMBER, TRACK_TYPE)}
                    if not picture and facts.get(TRACK_TYPE) == 1:
                        picture = facts[TRACK_NUMBER]
                        _write_rate(f, x, y, rate)
            if k != CLUSTER:
                continue
            zero = 0
            for i, x, y in list(_elements(f, a, b)):
                if i == CLUSTER_TIME:
                    zero = _number(f, x, y)
                places = [p for j, p, _ in _elements(f, x, y) if j == BLOCK] if i == GROUP else [x] if i == SIMPLE else []
                for p in places:
                    f.seek(p)
                    head = f.read(3)
                    if head[0] != 0x80 | picture:  # one byte is enough for the number of a track: ours are few
                        continue
                    old = zero + int.from_bytes(head[1:3], "big", signed=True)
                    f.seek(p + 1)
                    f.write((shown[old] - zero).to_bytes(2, "big", signed=True))
                    left.discard(old)
    if left:
        raise ValueError(f"{len(left)} pictures were not found again")


def _write_rate(f: BinaryIO, a: int, b: int, rate: Fraction) -> None:
    """The time from picture to picture into the entry of a track in ``[a, b)``, which keeps its length. FFmpeg wrote the
    AVI file's own number there, which may be half of it. The new one can be a byte longer: the flag that says whether
    blocks are laced makes room (none is, and saying nothing means the same to a player)."""
    kept, at = b"", a
    for k, _, y in list(_elements(f, a, b)):
        f.seek(at)
        kept += b"" if k in (EVERY, LACED) else f.read(y - at)
        at = y
    room = b - a - len(kept)
    new = EVERY.to_bytes(3, "big") + b"\x84" + round(10**9 / rate).to_bytes(4, "big")
    if room == len(new):
        room = 0
    elif room >= len(new) + 2:
        room -= len(new)
    else:  # no room for it: a reader then counts the pictures
        new = b""
    f.seek(a)
    f.write(kept + new + (b"\xec" + bytes([0x80 | room - 2]) + bytes(room - 2) if room else b""))


def _in_order(src: Path, dst: Path, rate: Fraction, end: float | None = None) -> None:
    """``src`` as ``dst`` with nothing encoded again (see the top of this file), up to ``end`` seconds. ValueError when that
    does not come out."""
    read = ["-i", src, "-map", "0:v:0", "-map", "0:a?"]
    if end is not None or cut_off(src):
        # Only the video input skips broken packets. The sound may continue past the last whole picture.
        limit = ["-t", f"{end:.6f}"] if end is not None else []
        read = ["-fflags", "+discardcorrupt", *limit, "-i", src, "-i", src, "-map", "0:v:0", "-map", "1:a?"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", *read, "-c", "copy"]
    # no checksums: they would be wrong once the times are written
    run([*cmd, "-bsf:v", "setts=pts=DTS", "-write_crc32", "0", "-f", "matroska", dst], capture_output=True)
    told = lambda rows: [round(1000 * float(r[0])) for r in rows if r[0] not in ("", "N/A")]  # noqa: E731
    stored = told(_stamps(dst, "packet=pts_time"))
    seen = told(_stamps(dst, "frame=pts_time"))  # one decode of the whole file, as every later step makes
    if not seen or len(set(stored)) != len(stored) or len(set(seen)) != len(seen) or not set(seen) <= set(stored):
        raise ValueError("its pictures do not come back one by one")
    if len(seen) < MOST_LOST * len(stored):
        raise ValueError(f"only {len(seen)} of {len(stored)} pictures can be read")
    if end is None and max(stored) > max(seen):
        return _in_order(src, dst, rate, max(seen) / 1000 + 0.5 / float(rate))
    shown = dict(zip(seen, sorted(seen)))
    _write_times(dst, {t: shown.get(t, t) for t in stored}, rate)  # a packet that shows nothing keeps its time
    if (after := told(_stamps(dst, "frame=pts_time"))) != sorted(seen):
        raise ValueError(f"{len(after)} pictures come back in another order")


def _encoded(src: Path, dst: Path, rate: Fraction) -> None:
    """``src`` as ``dst`` with its pictures encoded again, near-lossless, in the order FFmpeg shows them, from the start
    of the sound on."""
    pix = str((video_stream(probe(src)) or {}).get("pix_fmt") or "")
    ten = "10" if "10" in pix or "12" in pix else ""
    vf = f"setpts=PTS-{lateness(src):.6f}/TB,fps={rate.numerator}/{rate.denominator}:start_time=0"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", vf, "-c:a", "copy"]
    cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", f"yuv420p{ten}{'le' if ten else ''}"]
    run([*cmd, "-f", "matroska", dst], capture_output=True)


def repaired(src: Path, dst: Path) -> Path:
    """A copy of ``src`` at ``dst`` (Matroska) that says when each picture is shown."""
    rate = real_rate(src)
    if rate is None:
        raise RushesError(
            "bad_input",
            f"{src.name} holds no pictures that can be read",
            file=str(src),
            fix="copy it from the camera again, or convert it to MP4 with a video program",
        )
    dst.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(dst) as tmp:
        try:
            _in_order(src, tmp, rate)
            log(f"ingest: {src.name} is read from a copy with the right times, {float(rate):.3f} pictures a second")
        except (ValueError, KeyError, IndexError, OverflowError, StopIteration, subprocess.CalledProcessError) as e:
            log(f"ingest: {src.name} is encoded again to put its pictures in time ({e})")
            _encoded(src, tmp, rate)
    return dst
