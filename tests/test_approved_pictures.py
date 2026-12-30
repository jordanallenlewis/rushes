"""Approved pictures on the preview, production and final clocks."""

import pytest

from rushes import edit_log, feedback, overlays, review_pack
from rushes.artifacts import read_artifact, write_artifact
from rushes.storyboard import bind, check, follow, pins

from .conftest import SAMPLE, answer, has_ffmpeg
from .test_graphics import _ctx
from .test_storyboard_bind import approved, part


def _pictures(ctx_factory, edits=(), *, repeat=False):
    """Two pictures in the same part. The first file runs out before the second anchor."""
    runtime = 50 if repeat else 9
    ctx = _ctx(ctx_factory, runtime=runtime)
    first = {"kind": "clip", "file": "boat.mp4", "from": 0, "hold": 2}
    second = first | {"file": "map.mp4", "start": {"word": "here", "t": 2.7}}
    frames = {"boat.mp4": 60, "map.mp4": 150}
    if repeat:
        first["hold"] = 30
        second |= {"file": "boat.mp4", "start": {"word": "again", "t": 47}, "from": 47}
        frames = {"boat.mp4": 1531}
    scene = part(1, 0, runtime, seen=first | {"more": [second]})
    board = approved([scene], [])
    docs = {k: read_artifact(ctx.w(f"{k}.json"), k) for k in ("words", "ingest", "edl")}
    docs["ingest"]["main"] = str(SAMPLE / "take.mp4")
    docs["edits"] = {"broll": list(edits)}
    write_artifact(ctx.take / "edits.json", "edits", docs["edits"])
    wanted = bind.pins_of(board, bind.fit(board, [], docs["ingest"]))
    pins.write(ctx.work, wanted)
    docs["pins"] = wanted
    clock = follow.Clock(docs["edl"]["pieces"], [], 30)
    spans, wrong, _ = follow.pictures(wanted["broll"][1:], clock, frames, list(edits), [], layout="screen", floor_s=0)
    ctx.stage = "broll"
    for n, span in enumerate(spans):
        span |= {"clip": str(SAMPLE / "take.mp4"), "overlay": f"broll-{n:04d}"}
        overlays.register(ctx, span["overlay"], "broll", span["out0"], span["out1"], (0, 0, 1, 1), SAMPLE / "take.mp4", 0)
    docs |= {"run": ctx.outdir, "master": {"overlay_ids": [s["overlay"] for s in spans]}}
    docs["broll"] = {"spans": spans, "inserts": {k: {"frames": n} for k, n in frames.items()}}
    said = {k: [answer(a) for a in asks] for k, asks in wanted.items()}
    pins.record(ctx, "broll", wanted["broll"], wrong, {s["ask"] for s in spans})
    said["broll"] = read_artifact(ctx.w("followed/broll.json"), "followed")["rows"]

    def verify(film=None):
        write_artifact(ctx.w("broll.json"), "broll", docs["broll"])
        pins.write(ctx.work, wanted)
        return check.missing(ctx, "broll", board), check.match(board, docs, said, film, {"boat.mp4": SAMPLE / "take.mp4"})

    verify.docs = docs
    return spans, wanted["broll"], verify


@pytest.mark.parametrize("change", [{}, {"hide": True}, {"time": 1}, {"hold": 1}, {"time": 1, "hold": 1}])
def test_review_only_changes_the_named_picture(ctx_factory, change):
    edits = [{"insert": "boat.mp4", "t": 0, **change}] if change else []
    spans, asks, verify = _pictures(ctx_factory, edits)
    missing, healthy = verify()
    assert not missing and not healthy["faults"], (missing, healthy["text"])
    if not change:
        assert spans[1]["f0"] == 60  # it starts early, right after the first one
    original = spans[-1]["f0"]
    spans[-1]["f0"] += 18
    drift, shifted = verify()
    spans[-1]["f0"] = original
    lost = spans.pop()
    missing, qa = verify()
    assert missing and "Part 1" in missing[0] and "map.mp4" in missing[0] and "boat.mp4" not in missing[0]
    assert drift and shifted["faults"] == qa["faults"] == 1 and len(asks) == 3
    assert healthy["states"][asks[1]["key"]] == ("off" if change.get("hide") else "done")
    spans.append(lost)
    asks.pop()
    missing, qa = verify()
    assert missing and "map.mp4" in missing[0] and "assignment" in qa["text"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_same_file_plays_from_each_approved_offset(ctx_factory):
    spans, _, verify = _pictures(ctx_factory, repeat=True)
    missing, qa = verify(check.Film(SAMPLE / "take.mp4", 30, 0, (640, 360)))
    assert not missing and not qa["faults"] and qa["looked_at"]["pictures"] == 2, qa
    spans[-1]["clip_f1"] -= 30
    missing, qa = verify()
    assert missing and qa["faults"] == 1


def test_review_does_not_excuse_a_source_that_now_ends_early(ctx_factory):
    spans, _, verify = _pictures(ctx_factory, [{"insert": "boat.mp4", "t": 0, "hold": 2.6}])
    assert spans[0]["f1"] == 60
    missing, qa = verify()
    assert missing and qa["faults"] == 1


def test_reject_only_the_repeated_opening():
    scene = {"words": [0], "spans": [[0, 2]], "at": {}}
    word = {"t0": 0.1, "t1": 0.3, "w": "Hello"}
    one = part(1, 0, 2, again=True, seen={"kind": "clip", "file": "a", "otherwise": {"kind": "speaker"}})
    board = approved([one, part(2, 0, 2, seen=one["seen"])], [("Hello", 0.1, 0.3)])
    asks = bind.pins_of(board, [scene | {"id": p["id"], "sure": [0]} for p in board["parts"]])["broll"][1:]
    pieces = [
        {"src0": 0, "src1": 2, "out0": i, "out1": i + 2, "f0": i * 30, "f1": (i + 2) * 30, "cold_open": not i} for i in (0, 2)
    ]
    clock = follow.Clock(pieces, [word], 30)
    lay = lambda edits: follow.pictures(asks, clock, {"a": 100}, edits, [], layout="screen", floor_s=0)[0]  # noqa: E731
    first, second = lay([])
    pack = review_pack.pack({"pieces": pieces, "fps": 30, "runtime": 4}, broll=[first, second])
    decisions = [{"id": s["id"], "rev": s["rev"], "action": "reject"} for s in pack["broll"]]

    def rejected(n):
        doc = {"schema": "rushes.feedback/1", "decisions": decisions[:n]}
        return feedback.apply(pack, doc, {}, graphics_anchors={})["edits"]["broll"]

    assert first["id"] != second["id"]
    assert [s["ask"] for s in lay(rejected(1))] == [second["ask"]]
    assert len({edit_log.key_of("broll", e) for e in rejected(2)}) == 2 and not lay(rejected(2))
    earlier = [{k: v for k, v in e.items() if k != "hide"} | {"t": e["t"] + 0.08, "hold": 1.0} for e in rejected(1)]
    doc = {"schema": "rushes.feedback/1", "decisions": decisions[:1]}
    (newest,) = feedback.apply(pack, doc, {"broll": earlier}, graphics_anchors={})["edits"]["broll"]
    assert newest.get("hide"), "one decision about a picture, the newest"


def test_twenty_minutes_word_index_budget():
    count = 0

    class Start(float):
        def __add__(self, end):
            nonlocal count
            count += 1
            assert count <= 2 * len(words), "the transcript must not be rescanned for every part and piece"
            return super().__add__(end)

    words = [{"t0": Start(i / 2), "t1": i / 2 + 0.4} for i in range(2400)]
    pieces = [{"src0": i * 7.5, "src1": (i + 1) * 7.5, "f0": i * 225, "f1": (i + 1) * 225} for i in range(160)]
    clock = follow.Clock(pieces, words, 30)
    for i in range(160):
        assert clock.stretches({"words": range(i * 15, i * 15 + 15)}) == [(i * 7.5, (i + 1) * 7.5, i * 225, (i + 1) * 225)]


@pytest.mark.parametrize("loss", ["registration", "clip", "master"])
def test_a_picture_must_reach_the_finished_video(ctx_factory, loss):
    spans, _, verify = _pictures(ctx_factory)
    run = verify.docs["run"]
    if loss == "registration":
        (run / "work/overlays/broll.json").unlink()
    elif loss == "clip":
        spans[1]["clip"] = str(run / "gone.mkv")
    else:
        verify.docs["master"]["overlay_ids"].pop()
    missing, qa = verify()
    assert bool(missing) == (loss != "master") and qa["faults"], (missing, qa["text"])


def test_a_fault_does_not_hide_a_doubt_about_another_picture(ctx_factory, monkeypatch):
    _, _, verify = _pictures(ctx_factory)
    monkeypatch.setattr(check._Look, "_shown", lambda look, a, *_, **__: look.doubt(a, "The picture", "too little detail") or "")
    verify.docs["master"]["overlay_ids"].pop()  # the second picture never reached the video
    _, qa = verify()
    assert qa["faults"] == 1 and len(qa["unsure"]) == 1 and qa["unsure"][0]["key"] != qa["differences"][0]["key"]
