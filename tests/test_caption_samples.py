"""Caption placement and QA independently request pixels on the source and insert time grids."""

import numpy as np
import pytest

from rushes import caption_scrim as cs
from rushes import media, timeline
from rushes.artifacts import write_artifact
from rushes.engines import face
from rushes.pipeline import cache_key, load_stages
from rushes.stages import captions, qa


@pytest.fixture
def recording(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"render.width": 320, "render.height": 180, "captions.size": 0.05, "captions.highlight": "none"})
    source = ctx.take / "recording.mp4"
    source.write_bytes(b"A")
    asked = []

    def decode(path, fps, width, pix_fmt):
        asked.append((path, fps, width, pix_fmt))
        for i in range(12):
            if pix_fmt == "gray":
                yield np.full((4, width), i, np.uint8)
            else:
                yield np.full((4, width, 3), [i, 80, path.read_bytes()[0]], np.uint8)

    monkeypatch.setattr(face, "decode", decode)
    return ctx, source, asked


def test_only_matching_samples_are_reused(recording, monkeypatch):
    ctx, source, asked = recording
    reads = []
    original = cs._decode

    def read(path, fps, width, want, *args):
        reads.append(want)
        return original(path, fps, width, want, *args)

    monkeypatch.setattr(cs, "_decode", read)

    def sample(times, fps=2.0, width=8, colour=True):
        return cs.picture_sampler(times, [], source, lambda t: t, fps, width, colour, work=ctx.work)

    cold = sample([1.0, 2.0])
    warm = sample([1.1])
    assert reads == [{2, 4}]
    np.testing.assert_array_equal(cold(1.0), warm(1.1))
    np.testing.assert_array_equal(cold.colour(1.0), warm.colour(1.1))
    partial = sample([0.0, 1.0])
    assert reads[-1] == {0}
    assert partial.colour(0.5)[0, 0, 0] == 0  # a tie still favours the earlier frame
    assert partial.colour(2.0)[0, 0, 0] == 2  # only this request's frames participate in nearest
    assert sample([1.0], colour=False)(1.0)[0, 0] == 2
    assert sample([1.0], width=6)(1.0).shape == (4, 6)
    sample([0.5], fps=4.0)
    assert [(fps, w, fmt) for _, fps, w, fmt in asked] == [
        (2.0, 8, "rgb24"),
        (2.0, 8, "rgb24"),
        (2.0, 8, "gray"),
        (2.0, 6, "rgb24"),
        (4.0, 8, "rgb24"),
    ]


def test_insert_uses_its_own_file_and_local_time(recording):
    ctx, source, asked = recording
    clip = ctx.w("insert.mkv")
    clip.write_bytes(b"B")

    def sample(start, file):
        spans = [{"out0": start, "out1": start + 1, "clip": str(file)}]
        return cs.picture_sampler([1.0, start + 0.5], spans, source, lambda t: t, 2.0, 8, True, work=ctx.work)

    a = sample(3.0, clip)
    b = sample(4.0, clip)
    assert len(asked) == 2
    assert a.colour(1.0)[0, 0, 2] == ord("A")
    assert b.colour(4.5)[0, 0, 2] == ord("B")
    clip.write_bytes(b"changed")
    assert sample(4.0, clip).colour(4.5)[0, 0, 2] == ord("c")
    assert len(asked) == 3 and asked[-1][:2] == (clip, cs.CLIP_FPS)


def test_a_damaged_sample_and_a_missing_time_are_retried(recording):
    ctx, source, asked = recording

    def sample(times):
        return cs.picture_sampler(times, [], source, lambda t: t, 2.0, 8, work=ctx.work)

    sample([1.0])
    (entry,) = ctx.work.rglob("*.pixels")
    entry.write_bytes(b"broken")
    assert sample([1.0])(1.0)[0, 0] == 2
    assert len(asked) == 2
    for _ in range(2):
        assert sample([1.0, 6.0])(6.0)[0, 0] == 2
    assert len(asked) == 4
    assert sample([6.0])(6.0) is None  # the fallback was never stored as frame 12


def test_a_failed_stream_does_not_publish_partial_samples(recording, monkeypatch):
    ctx, source, asked = recording

    def broken(*args):
        yield np.zeros((4, 8), np.uint8)
        raise OSError("decode failed")

    with monkeypatch.context() as patch:
        patch.setattr(face, "decode", broken)
        with pytest.raises(OSError, match="decode failed"):
            cs.picture_sampler([0, 1], [], source, lambda t: t, 2.0, 8, work=ctx.work)
    cs.picture_sampler([0], [], source, lambda t: t, 2.0, 8, work=ctx.work)
    assert len(asked) == 1


def test_qa_remeasures_the_box_from_shared_pixels(recording, monkeypatch):
    ctx, source, _ = recording
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(source), "duration": 2, "fps": 30, "width": 320, "height": 180})
    monkeypatch.setattr(media, "probe", lambda path: {"streams": [{"codec_type": "video"}]})
    gray = np.zeros((8, 16), np.uint8)
    gray[:, 8::2] = 255
    monkeypatch.setattr(face, "decode", lambda *args: iter([gray] * 5))
    pieces = [{"src0": 0, "src1": 2, "out0": 0, "out1": 2}]
    cue = {"t0": 0, "t1": 2, "box": [0, 0, 0.5, 1], "busy": 0.0}
    stage = load_stages()["captions"]
    key = cache_key(ctx, stage)
    activity = captions._probe(ctx, [cue], timeline.from_dicts(pieces))
    assert activity(0, 2, cue["box"])["busy"] == 0
    monkeypatch.setattr(face, "decode", lambda *args: pytest.fail("read the recording twice"))
    r = qa.QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts["out/master.json"] = {"captions_burned": True}
    r._arts["work/edl.json"] = {"pieces": pieces}
    r._arts["work/captions.json"] = {"placement": {"cues": [cue]}}
    qa.caption_legibility_family(r)
    assert r.gates["caption_legibility"]
    cue["box"] = [0.5, 0, 0.5, 1]
    qa.caption_legibility_family(r)
    assert not r.gates["caption_legibility"]
    assert cache_key(ctx, stage) == key
