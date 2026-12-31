"""The first 30 seconds of the sample take, through the actual producers and the storyboard checks."""

import json
import shutil
import subprocess

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import broll, graphics
from rushes.storyboard import bind, check, pins

from .conftest import SAMPLE, answer, has_ffmpeg
from .test_graphics import _ctx, fake_graphics  # noqa: F401
from .test_storyboard_bind import approved, part


@pytest.fixture
def clip30(tmp_path):
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    clip = tmp_path / "sample.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", SAMPLE / "take.mp4", "-t", "30", "-c", "copy", clip], check=True)
    return clip


@pytest.fixture
def sample(ctx_factory, clip30):
    words = [w for w in json.loads((SAMPLE / "transcript.json").read_text())["words"] if w["t1"] <= 30]
    ctx = _ctx(
        ctx_factory,
        words=words,
        runtime=30,
        **{"render.width": 640, "render.height": 360, "graphics.min_gap": 0, "thumbnails.width": 640, "thumbnails.height": 360},
    )
    shutil.copy(clip30, ctx.take / "take.mp4")
    docs = {k: read_artifact(ctx.w(f"{k}.json"), k) for k in ("words", "ingest", "edl")}
    docs["run"] = ctx.outdir
    board = approved([part(1, 0, 30)], [(w["w"], w["t0"], w["t1"]) for w in words])
    return ctx, board, docs


def assign(ctx, board, docs):
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    ing = docs["ingest"]
    asks = bind.pins_of(board, bind.fit(board, docs["words"], ing), ing)
    pins.write(ctx.work, asks, board)
    return asks


def results(ctx, board, docs, owner, film=None):
    name = "type" if owner == "spokentype" else owner
    docs[name] = read_artifact(ctx.w(f"{name}.json"), name)
    docs["edits"] = dict(ctx.edits())
    said = {"cut": [answer(a) for a in pins.asks(ctx, "cut")]}
    said[owner] = read_artifact(ctx.w(f"followed/{owner}.json"), "followed")["rows"]
    return check.missing(ctx, owner, board), check.match(board, docs, said, film, {"boat.mp4": ctx.take / "boat.mp4"})


def test_reapproval_keeps_the_other_showing(sample):
    ctx, board, docs = sample
    ctx.stage = "broll"
    shutil.copy(ctx.take / "take.mp4", ctx.take / "boat.mp4")
    first = dict(kind="clip", file="boat.mp4", hold=2, start={"t": 1.64})
    second = first | {"start": {"t": 4.22}, "from": 8}
    p = board["parts"][0]
    p["seen"] = first | {"more": [second]}
    _, gone, stay = assign(ctx, board, docs)["broll"]
    write_artifact(
        ctx.take / "edits.json", "edits", {"broll": [{"t": 1.64, "insert": "boat.mp4", "ask": gone["key"], "hide": True}]}
    )
    p["seen"] = second | {"otherwise": {"kind": "speaker"}}
    assign(ctx, board, docs)
    broll.broll(ctx)
    (span,) = broll.load_spans(ctx)
    assert span["ask"] == stay["key"] and span["f1"] - span["f0"] == 60
    missing, result = results(ctx, board, docs, "broll")
    assert not missing and not result["faults"]
    assert result["states"][stay["key"]] == "done"


@pytest.mark.parametrize("change", ["delete", "prepend", "rewrite", "replace anchor"])
def test_card_review_stays_with_its_original_words(sample, change):
    ctx, board, docs = sample
    a = {"kind": "callout", "t": 4.22, "text": "Cloud"}
    b = {"kind": "callout", "t": 14.34, "text": "Lake"}
    scene = board["parts"][0]
    scene["cards"] = [a, b]
    _, first, second = assign(ctx, board, docs)["graphics"]
    edit = {"kind": "stat-card", "t": 4.22, "ask": first["key"], "hide": True}
    scene["cards"] = {
        "delete": [b],
        "prepend": [{"kind": "title-card", "text": "Hello"}, a, b],
        "rewrite": [a | {"text": "Other"}, b],
        "replace anchor": [a, b],
    }[change]
    if change == "replace anchor":
        edit["t"] = 0
    asks = assign(ctx, board, docs)["graphics"]
    write_artifact(ctx.take / "edits.json", "edits", {"graphics": [edit]})
    cues, skipped = graphics._cues(ctx)
    assert [c["ask"] for c in cues] == [r["key"] for r in asks[1:] if change != "prepend" or r["key"] != first["key"]]
    assert cues[-1]["ask"] == second["key"]
    assert len(skipped) == int(change == "prepend")
