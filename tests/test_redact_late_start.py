"""A piece that starts before its recording does shows the recording from its first frame. What is hidden follows what is
shown there: the boxes set by hand, and the text read from the picture."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from rushes import redact as R
from rushes.artifacts import read_artifact, write_artifact
from rushes.holds import donors
from rushes.media import frame_from, last_seek, picture_end, probe, source_frame
from rushes.stages import scan as scan_mod
from rushes.stages.thumbnails import redaction_windows
from rushes.timeline import Piece, frame_pieces
from tests.test_redact import FAKE_KEY, ff, has_ffmpeg, make_scan_inputs

BOX = {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}


@given(
    src0=st.floats(0, 5).map(lambda x: round(x, 3)),
    frames=st.integers(1, 200),
    late=st.floats(-1, 6).map(lambda x: round(x, 3)),
    box=st.tuples(st.floats(0, 8), st.floats(0.02, 3)).map(lambda x: (round(x[0], 3), round(x[0] + x[1], 3))),
    fps=st.sampled_from([24.0, 25.0, 30000 / 1001, 30.0, 50.0, 60.0]),
    hold=st.tuples(st.integers(0, 100), st.integers(1, 60)),
    role=st.sampled_from(["main", "cam"]),
)
@example(src0=0.15, frames=120, late=2.0, box=(2.0, 3.667), fps=30.0, hold=(500, 1), role="cam")
def test_every_shown_frame_of_a_box_is_hidden(src0, frames, late, box, fps, hold, role):
    """Frame by frame, counted as the render reads them: the recording begins ``late`` seconds after the take."""
    stills = ((hold[0], min(frames, hold[0] + hold[1])),) if hold[0] < frames and hold[1] < frames else ()
    p = Piece(
        "main",
        src0,
        src0 + frames / fps,
        0.0,
        frames / fps,
        0,
        frames,
        stills if role == "main" else (),
        cam_hold=stills if role == "cam" else (),
    )
    windows = R.to_output_windows(R.with_shown([p], -late, fps), *box, fps, role)
    first = source_frame(p.src0, -late, fps)
    for k, donor in enumerate(donors(frames, p.held(role))):
        shown = (first + donor) / fps + late  # the take moment whose picture is on screen
        if box[0] <= shown < box[1]:
            assert any(a <= (k + 0.5) / fps < b for a, b in windows), (k, shown, windows)


def test_a_recording_that_is_there_from_the_start_changes_nothing():
    ps = frame_pieces([(0.0, 3.0), (5.0, 7.0)], 30.0)
    assert R.with_shown(ps, 0.0, 30.0) == ps
    assert R.with_shown(ps, 2.0, 30.0) == ps
    assert R.with_shown(ps, -0.01, 30.0) == ps  # less than half a frame: the same first frame
    assert len(R.with_shown(ps, -1.0, 30.0)) == 3  # only the piece that starts before the recording


def _late(ctx, src, name, pieces):
    make_scan_inputs(ctx, src=str(src), pieces=pieces)
    ing = {
        "main": str(src),
        "cam": str(src),
        "duration": 12.0,
        "width": 320,
        "height": 180,
        "fps": 30.0,
        "offsets": {"main": 0.0, "cam": 0.0} | {name: -2.0},
    }
    write_artifact(ctx.w("ingest.json"), "ingest", ing)


def _covers(boxes, name, a, b):
    mine = [x for x in boxes if x["rush"] == name]
    return all(any(x["t0"] <= t < x["t1"] for x in mine) for t in np.arange(a + 1 / 60, b, 1 / 30))


@pytest.mark.parametrize("name", ["cam", "main"])
def test_a_box_set_by_hand_covers_the_early_picture(ctx_factory, tmp_path, name):
    ctx = ctx_factory(**{"scan.ocr": False})
    _late(ctx, tmp_path / "x.mkv", name, ((0.0, 1.9), (2.0, 5.0)))
    ctx.edits = lambda: {"redact": [{"rush": name, "t0": 2.5, "t1": 3.5, **BOX}]}
    boxes = scan_mod.build_redactions(ctx, read_artifact(ctx.w("edl.json"), "edl"), [], False)
    assert _covers(boxes, name, 0.5, 1.5)  # the recording's frames 15 to 44, shown from its first frame on
    assert _covers(boxes, name, 2.4, 3.4)  # and in their own place


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("name", ["cam", "main"])
def test_text_whose_own_moment_was_cut_out_is_read_where_it_shows(ctx_factory, monkeypatch, tmp_path, name):
    """The key is in the recording at 0.5 to 1.5 s, which is 2.5 to 3.5 s of the take: not kept, but shown early."""
    ctx = ctx_factory(
        **{"scan.ocr": True, "scan.secrets": True, "scan.redact": True, "scan.redact_pad": 0.0, "scan.ocr_step": 0.5}
    )
    src = tmp_path / "x.mkv"
    lit = "drawbox=color=white:t=fill:enable='between(t,0.49,1.49)'"
    ff("-f", "lavfi", "-i", f"color=c=black:s=320x180:r=30:d=8,{lit}", "-c:v", "ffv1", src)
    _late(ctx, src, name, ((0.0, 1.9), (5.0, 8.0)))

    def read(path):
        from PIL import Image

        quad = [[320, 180], [960, 180], [960, 540], [320, 540]]
        return SimpleNamespace(
            txts=[f"key {FAKE_KEY}"] if np.asarray(Image.open(path).convert("L")).mean() > 128 else ["-"], boxes=[quad]
        )

    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: read)
    scan_mod.scan(ctx)
    assert _covers(read_artifact(ctx.w("redact.json"), "redact")["boxes"], name, 0.5, 1.5)


@pytest.mark.parametrize(("t0", "private"), [(2.0, True), (4.0, False)])
@pytest.mark.parametrize("name", ["cam", "main"])
def test_no_cover_from_before_a_recording_whose_first_picture_is_private(ctx_factory, tmp_path, name, t0, private):
    """Every moment before the recording begins gives its first frame, so 0.8 s is as private as 2.0 s."""
    ctx = ctx_factory(**{"scan.ocr": False})
    _late(ctx, tmp_path / "x.mkv", name, ((0.0, 5.0),))
    ctx.edits = lambda: {"redact": [{"rush": name, "t0": t0, "t1": t0 + 0.3, **BOX}]}
    scan_mod.scan(ctx)
    edl, ing = read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("ingest.json"), "ingest")
    barred = redaction_windows(ctx, edl["pieces"], ing)
    assert all(any(a <= t <= b for a, b in barred) is private for t in (0.9, 1.0, 1.1))


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("ocr", [False, True])
@pytest.mark.parametrize("name", ["cam", "main"])
def test_a_held_picture_stays_hidden(ctx_factory, monkeypatch, tmp_path, name, ocr):
    """The picture runs from 1 s to 5 s and its sound from 0 s to 8 s: the first and the last picture are held, and both
    show the key for half a second of their own."""
    ctx = ctx_factory(
        **{"scan.ocr": ocr, "scan.secrets": True, "scan.redact": True, "scan.redact_pad": 0.0, "scan.ocr_step": 0.5}
    )
    src = tmp_path / "x.mkv"
    lit = "drawbox=color=white:t=fill:enable='lt(t,0.49)+gt(t,3.49)'"
    video = ("-itsoffset", "1", "-f", "lavfi", "-i", f"color=c=black:s=320x180:r=30:d=4,{lit}")
    ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=8", *video, "-map", "1:v", "-map", "0:a", "-c:v", "ffv1", src)
    _late(ctx, src, name, ((0.0, 3.0), (4.0, 8.0)))
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", ing | {"offsets": {"main": 0.0, "cam": 0.0}, "picture_end": {name: 5.0}})
    if not ocr:
        ctx.edits = lambda: {"redact": [{"rush": name, "t0": a, "t1": b, **BOX} for a, b in ((1.0, 1.5), (4.5, 5.0))]}

    def read(path):
        from PIL import Image

        quad = [[320, 180], [960, 180], [960, 540], [320, 540]]
        return SimpleNamespace(
            txts=[f"key {FAKE_KEY}"] if np.asarray(Image.open(path).convert("L")).mean() > 128 else ["-"], boxes=[quad]
        )

    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: read)
    scan_mod.scan(ctx)
    if ocr:  # past the end it is the last picture that is read, not a missing one
        assert read_artifact(ctx.w("scan.json"), "scan")["coverage"]["ocr"][name] == "sampled"
    boxes = [b for b in read_artifact(ctx.w("redact.json"), "redact")["boxes"] if b["rush"] == name]
    assert _covers(boxes, name, 0.0, 1.5)  # held from the start of the film until its own moment ends
    assert _covers(boxes, name, 3.5, 7.0)  # its own moment, and held to the film's end
    assert not any(b["t0"] <= 2.5 < b["t1"] for b in boxes)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("style", ["band", "face"])
@pytest.mark.parametrize("offset", [0.0, 0.5, -1.5])
def test_a_face_pick_that_moved_onto_a_private_moment_is_no_cover(ctx_factory, tmp_path, monkeypatch, offset, style):
    """The search shifts a pick to a pause or a better expression. 2.4 s of the take is private, 4.1 s is not, whatever
    the recording's own clock says (at -1.5 s its 2.6 s is the take's 4.1 s)."""
    from rushes.stages import thumbnails

    from .test_thumbs import _small_ctx

    ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": style, "thumbnails.count": 1})
    for name, change in (
        ("ingest", lambda d: d.update(offsets={"main": offset})),
        ("analysis", lambda d: d["rushes"]["main"].update(offset=offset, damaged=[])),
    ):
        data = read_artifact(ctx.w(f"{name}.json"), name)
        change(data)
        write_artifact(ctx.w(f"{name}.json"), name, data)
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[2.0, 2.8, "redact"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    monkeypatch.setattr(thumbnails, "pick_frame_scores", lambda *_a, **_k: [{"t": 2.4 + offset}, {"t": 4.1 + offset}])
    monkeypatch.setattr(thumbnails, "_screen_pieces", lambda *_a: [])
    thumbnails.thumbnails(ctx)
    [card] = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert card["source_t"] == pytest.approx(4.1 + offset) and card["gates"].get("redaction_privacy", True)


def _numbered(path, rate, still=None):
    """Eight seconds whose grey level is the frame's number; ``still``: a stretch the file holds no pictures for."""
    cut = f",select='not(gt(t,{still[0]})*lt(t,{still[1]}))'" if still else ""
    grey = f"color=c=black:s=480x270:r={rate}:d=8,format=yuv420p,geq=lum='20+2*mod(N,100)':cb=128:cr=128{cut}"
    ff("-f", "lavfi", "-i", grey, "-fps_mode", "passthrough", "-c:v", "libx264", "-qp", "0", "-g", "15", path)


def _number(png, near):
    from PIL import Image

    n = round((float(np.asarray(Image.open(png).convert("L"), np.float32).mean()) * 219 / 255 - 4) / 2)
    return min((n + 100 * k for k in range(5)), key=lambda v: abs(v - near))


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("by_hand", [False, True])
@pytest.mark.parametrize(
    ("kind", "rate", "still", "start", "before"),
    [
        ("mp4", 10, None, 2.03, 0.055),
        ("mp4", 25, None, 2.02, 0.055),
        ("mp4", 30, None, 2.03, 0.055),
        ("mp4", 25, (0.97, 2.03), 2.04, 1.0),
        ("mts", 30, None, 2.0, 0.3),
    ],
)
def test_the_cover_is_checked_as_the_picture_it_is_made_from(
    ctx_factory, tmp_path, monkeypatch, kind, rate, still, start, before, by_hand
):
    """ffmpeg gives the first picture at or after the moment. Shortly before a private span, or anywhere in a stretch where
    the screen stood still, that is the private one. In a transport stream it is the next key frame."""
    from rushes.stages import thumbnails

    from .test_thumbs import _small_ctx

    ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "band", "thumbnails.count": 1})
    _numbered(ctx.take / f"take.{kind}", rate, still)
    for name in ("ingest", "edl") if kind != "mp4" else ():
        doc = json.dumps(read_artifact(ctx.w(f"{name}.json"), name)).replace("take.mp4", f"take.{kind}")
        write_artifact(ctx.w(f"{name}.json"), name, json.loads(doc))
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[start, 2.8, "redact"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    at = round(start - before, 3)
    if by_hand:
        edits = {"schema": "rushes.edits/2", "thumbnail": {"frame": at}}
        (ctx.take / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
    picks = [{"t": 0.5}] if by_hand else [{"t": at}, {"t": 0.5}]
    monkeypatch.setattr(thumbnails, "pick_frame_scores", lambda *_a, **_k: [dict(p) for p in picks])
    monkeypatch.setattr(thumbnails, "_screen_pieces", lambda *_a: [])
    thumbnails.thumbnails(ctx)
    [card] = [c for c in read_artifact(ctx.o("thumbnails.json"), "thumbnails") if c.get("source_t") is not None]
    assert card["source_t"] == 0.5
    with open(card["brief"], encoding="utf-8") as brief:
        assert _number(json.load(brief)["frame"], rate / 2) < int(start * rate)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_cover_that_turns_private_after_the_choice_does_not_pass(ctx_factory, tmp_path, monkeypatch):
    from rushes.stages import thumbnails

    from .test_thumbs import _small_ctx

    ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "face", "thumbnails.count": 1})
    ctx.w("scan.json").write_text(json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[2.0, 2.8, "redact"]]}))
    monkeypatch.setattr(thumbnails, "pick_frame_scores", lambda *_a, **_k: [{"t": 4.1}])
    monkeypatch.setattr(thumbnails, "_screen_pieces", lambda *_a: [])
    answers = iter([False])
    monkeypatch.setattr(thumbnails, "private_at", lambda *_a: next(answers, True))
    thumbnails.thumbnails(ctx)
    [card] = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert card["gates"]["redaction_privacy"] is False and not card["pass"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_picture_a_moment_gives(tmp_path):
    """Named by its own time, in a stretch without pictures and at the file's end."""
    _numbered(tmp_path / "x.mp4", 25, (0.97, 2.03))
    for at, want in ((0.5, (0.52, 0.56)), (0.96, (0.96, 2.04)), (1.0, (2.04, 2.08)), (7.96, (7.96, float("inf")))):
        assert frame_from(tmp_path / "x.mp4", at) == pytest.approx(want, abs=0.002), at


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("still", [None, (0.35, 7.85)])
def test_the_last_picture_is_the_one_read(tmp_path, still):
    """Also where the screen stood still and the last pictures come close together: the average rate says little there."""
    _numbered(tmp_path / "x.mp4", 30, still)
    pr = probe(tmp_path / "x.mp4")
    seek = last_seek(tmp_path / "x.mp4", picture_end(pr, tmp_path / "x.mp4"))
    ff("-ss", f"{seek:.3f}", "-i", tmp_path / "x.mp4", "-frames:v", "1", tmp_path / "x.png")
    assert _number(tmp_path / "x.png", 239) == 239


def test_a_seek_that_lands_too_late_is_read_again(monkeypatch):
    """ffprobe can start at a key frame after the moment: the pictures between are then missing from its answer."""
    from rushes import media

    monkeypatch.setattr(media, "probe", lambda _path: {"format": {"start_time": "0.0"}})
    said = "[a @ 0x1] config in time_base: 1/1000, x\n[a @ 0x1] n:   0 pts:   1000 pts_time:1"
    monkeypatch.setattr(media, "stderr_of", lambda _cmd: said)
    asked = []

    def answer(cmd):
        part = cmd[cmd.index("-read_intervals") + 1]
        asked.append(part)
        return "0.0,\n0.5,\n1.0,\n3.0,\n3.5,\n" if part.startswith("%") else "3.0,\n3.5,\n4.0,\n"

    monkeypatch.setattr(media, "out", answer)
    assert frame_from("x.mp4", 0.7) == (1.0, 3.0)
    assert asked[-1].startswith("%")
