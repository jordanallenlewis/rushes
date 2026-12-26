"""A read that starts inside a recording gives the pictures a decode from its very start gives, whatever the container:
B-frames, long gaps between pictures, edit lists, open groups and pictures renewed strip by strip (#370, #1027)."""

import functools
import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import media
from rushes.engines.matte import decode_range
from rushes.hardware import mezzanine_encoder
from rushes.render import compose
from rushes.render.compose import Source, WindowSources, compose_window
from rushes.render.windows import Window
from rushes.util import filter_script_flag

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
W, H, FPS, N = 160, 96, 30.0, 10
# ten pictures a second for a second, then one every 1.5 s: with B-frames a keyframe is decoded seconds before it is shown
GAPS = [i / 10 for i in range(10)] + [1 + 1.5 * i for i in range(60)]  # many: near its end an H.264 file is read from earlier on
X264 = ("libx264", "-pix_fmt", "yuv420p")
B = (*X264, "-g", 8, "-bf", 3)


def _ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def record(path: Path, codec=B, times=GAPS, post=()) -> Path:
    """Pictures at ``times``, each with its number in two grey fields."""

    @functools.cache
    def at(a: int, b: int) -> str:  # a tree: the parser allows a hundred nested terms only
        m = (a + b) // 2
        return f"{times[a]:.6f}" if b - a == 1 else f"if(lt(N,{m}),{at(a, m)},{at(m, b)})"

    chain = path.with_name(path.name + ".chain")
    chain.write_text(f"geq=lum='if(lt(X,80),16+mod(N,14)*16,16+floor(N/14)*16)':cb=128:cr=128,setpts='({at(0, len(times))})/TB'")
    _ff("-f", "lavfi", "-i", f"color=s={W}x{H}:r=1000,trim=end_frame={len(times)}", "-/filter:v" if filter_script_flag().startswith("-/") else "-filter_script:v", chain,
        "-fps_mode", "passthrough", "-enc_time_base", "1/1000", "-c:v", *codec, *post, path)  # fmt: skip
    return path


def numbers(raw: bytes) -> list[int]:
    a = np.frombuffer(raw, np.uint8).reshape(-1, H, W).astype(float)
    return [round((x[:, 90:].mean() - 16) / 16) * 14 + round((x[:, :70].mean() - 16) / 16) for x in a]


def read(*args) -> list[int]:
    cmd = ["ffmpeg", "-v", "error", *map(str, args), "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    return numbers(subprocess.run(cmd, capture_output=True, check=True).stdout)


def from_the_start(path: Path) -> list[int]:
    return read("-copyts", "-start_at_zero", "-i", path, "-vf", f"{media.cfr_filter(FPS)}:start_time=0")


def window(path: Path, f0: int, dst: Path, n: int = N) -> list[int]:
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source(str(path), f0, n))])
    compose_window(Window(0, n / FPS, 0, n, ()), S, None, mezzanine_encoder("ffv1", "yuv420p"), dst)
    return read("-i", dst)


def check(rec: Path, tmp_path: Path, monkeypatch, step: int = 149) -> None:
    """Every ``step`` frames and at the very end, and without a second attempt: the first read is right."""
    monkeypatch.setattr(compose, "_held_to_the_end", lambda w, s: pytest.fail(f"window {s.base} came out short"))
    want = from_the_start(rec)
    starts = [*range(31, len(want) - N, step), len(want) - N]
    wrong = [f0 for f0 in starts if window(rec, f0, tmp_path / "w.mkv") != want[f0 : f0 + N]]
    assert not wrong, f"{len(wrong)} of {len(starts)}"


@pytest.mark.parametrize("name", ["a.mp4", "a.mov", "a.mkv", "a.mts"])
def test_b_frames_and_long_gaps(tmp_path, monkeypatch, name):
    check(record(tmp_path / name, post=("-f", "mpegts") if name == "a.mts" else ()), tmp_path, monkeypatch)


@pytest.mark.parametrize(
    "options",
    [
        ("-ss", 0.45, "-i", "SRC", "-c", "copy"),  # starts inside a group: an edit list skips what is before
        ("-itsoffset", 1.7, "-i", "SRC", "-f", "lavfi", "-i", "sine=d=92", "-map", 0, "-map", 1, "-c:v", "copy"),  # begins late
        ("-i", "SRC", "-c", "copy", "-use_editlist", 0),
        ("-i", "SRC", "-c", "copy", "-movflags", "negative_cts_offsets"),
        ("-i", "SRC", "-c", "copy", "-movflags", "frag_keyframe+empty_moov"),
    ],
    ids=["cut", "late", "no-edit-list", "negative-offsets", "fragments"],
)
@pytest.mark.parametrize("suffix", [".mp4", ".mov"])
def test_edit_lists_and_offsets(tmp_path, monkeypatch, options, suffix):
    src = record(tmp_path / "src.mp4")
    rec = tmp_path / f"rec{suffix}"
    _ff(*(src if o == "SRC" else o for o in options), rec)
    check(rec, tmp_path, monkeypatch, 211)


def with_edits(src: Path, dst: Path, edits: list[tuple[float, float]]) -> Path:
    """``src`` with an edit list of its own: ``(seconds shown, seconds into the recording)`` each, as an editor writes it
    that takes something out without encoding again."""
    data = src.read_bytes()
    at = data.rindex(b"elst") - 4
    size, count = struct.unpack_from(">I8xI", data, at)
    assert size == 28 and count == 1
    begins = struct.unpack_from(">i", data, at + 20)[0]
    ticks = struct.unpack_from(">I", data, data.rindex(b"mdhd") + 16)[0]
    rows = b"".join(struct.pack(">IiI", round(n * 1000), begins + round(a * ticks), 65536) for n, a in edits)
    grown = bytearray(data[:at] + struct.pack(">I4sII", 16 + len(rows), b"elst", 0, len(edits)) + rows + data[at + size :])
    for kind in (b"moov", b"trak", b"edts"):  # (the pictures come before them: no offset changes)
        k = grown.rindex(kind) - 4
        struct.pack_into(">I", grown, k, struct.unpack_from(">I", grown, k)[0] + 12 * (len(edits) - 1))
    dst.write_bytes(grown)
    return dst


@pytest.mark.parametrize("name", ["a.mov", "a.mp4"])
def test_an_edit_list_of_several_stretches(tmp_path, monkeypatch, name):
    x265 = ("libx265", "-pix_fmt", "yuv420p", "-x265-params", "log-level=error:keyint=12:bframes=3:open-gop=1")
    src = record(tmp_path / f"src-{name}", x265, GAPS[:40])
    assert media._stretches(str(src)) == 1
    rec = with_edits(src, tmp_path / name, [(5.2, 1.3), (9.0, 14.1), (6.0, 30.4)])
    assert media._stretches(str(rec)) == 3 and media.keyframe_gap_s(rec) == float("inf")
    assert media.read_from_the_start(rec) and not media.read_from_the_start(src)
    check(rec, tmp_path, monkeypatch, 23)
    none = with_edits(src, tmp_path / "none.mov", [(0, 0.5), (9.0, 1.3)])  # one is empty: a single stretch
    assert not media.read_from_the_start(none)
    data = bytearray(src.read_bytes())
    at = data.rindex(b"elst") - 4
    struct.pack_into(">I", data, at, 8)  # a box without content: FFmpeg reads the file all the same
    (tmp_path / "empty.mov").write_bytes(data)
    assert not media.read_from_the_start(tmp_path / "empty.mov") and media.keyframe_gap_s(tmp_path / "empty.mov") > 0


@pytest.mark.parametrize("name", ["a.mp4", "a.mkv", "a.ts"])
@pytest.mark.parametrize(
    "params", ["keyint=12:bframes=3:open-gop=1", "keyint=3:min-keyint=1:bframes=3:open-gop=1", "keyint=10:intra-refresh=1"]
)
def test_keyframes_that_are_no_clean_start(tmp_path, monkeypatch, name, params):
    """An open group (the decoder loses the file's last picture when it starts too near to the end), and pictures renewed
    strip by strip: FFmpeg calls the first of a round a keyframe, and drops all pictures until the round is over."""
    check(record(tmp_path / name, (*X264, "-x264-params", params)), tmp_path, monkeypatch, 211)


@pytest.mark.parametrize("name, codec", [("a.avi", B), ("a.mxf", ("mpeg2video", "-g", 12, "-bf", 2, "-q:v", 2))])
def test_containers_that_count_in_frames(tmp_path, monkeypatch, name, codec):
    src = record(tmp_path / "src.mkv", times=[i / 25 for i in range(150)])
    _ff("-i", src, "-c:v", *codec, "-pix_fmt", "yuv420p", tmp_path / name)
    check(tmp_path / name, tmp_path, monkeypatch, 23)


@pytest.mark.parametrize(
    "name, codec",
    [
        ("a.mp4", ("libx265", "-pix_fmt", "yuv420p", "-x265-params", "log-level=error:keyint=12:bframes=3:open-gop=1")),
        ("a.mkv", ("libx265", "-pix_fmt", "yuv420p", "-x265-params", "log-level=error:keyint=12:bframes=3:open-gop=1")),
        ("b.mp4", ("mpeg4", "-pix_fmt", "yuv420p", "-g", 12, "-bf", 2, "-q:v", 2)),
        ("a.webm", ("libvpx-vp9", "-pix_fmt", "yuv420p", "-g", 10, "-deadline", "realtime", "-cpu-used", 8)),
    ],
    ids=["hevc-mp4", "hevc-mkv", "mpeg4-mp4", "webm"],
)
def test_other_codecs(tmp_path, monkeypatch, name, codec):
    check(record(tmp_path / name, codec), tmp_path, monkeypatch)


def test_the_steps_beside_the_render_read_them_too(tmp_path):
    """Matte, skin, bokeh and the close-ups all read through `media.conformed_read`."""
    rec = record(tmp_path / "a.mp4")
    want = from_the_start(rec)
    for f0 in range(31, len(want) - N, 211):
        got = numbers(b"".join(f[:, :, 1].tobytes() for f in decode_range(rec, f0, f0 + N, FPS)))
        change = [a != b for a, b in zip(got, got[1:])]  # (full range: other levels, the same changes)
        assert change == [a != b for a, b in zip(want[f0:], want[f0 + 1 : f0 + N])], f0


def test_a_long_recording_is_not_read_from_its_start(tmp_path):
    """Right, but not by giving up: a read starts at most a few keyframes early."""
    rec = record(tmp_path / "a.mp4", times=[i / 30 for i in range(900)])
    for at in (10.0, 20.0, 29.5):
        assert at - 1.5 < float(media.seek_args(rec, at)[-1]) <= at
