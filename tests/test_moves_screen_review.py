"""Review decisions on screen reframes (#469): an edits.json ``moves`` veto or framing applies to a ``screen-reframe``
move like to any other move."""

import json
import subprocess

import pytest
from PIL import ImageDraw

from rushes import feedback as fb
from rushes.artifacts import read_artifact, write_artifact
from rushes.review_pack import build

from .conftest import has_ffmpeg
from .test_moves_stage import _events, _run_folder
from .test_screen_reframe import fake_desktop

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def screen_take(tmp_path, monkeypatch):  # noqa: ANN201
    """Five cuts of a lossless desktop recording: the profile asks for close-ups, so each screen piece holds one."""
    ctx = _run_folder(tmp_path, ["screen.reframe=follow"], src=(1920, 1080))
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for sample in analysis["rushes"]["main"]["faces"]:
        sample["box"] = None
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    desktop = fake_desktop((1920, 1080), (1100, 530))
    ImageDraw.Draw(desktop).text((340, 420), "Edit    View    Window    Help", fill="black", font_size=32)
    desktop.save(tmp_path / "desktop.png")
    cmd = ["ffmpeg", "-v", "error", "-loop", "1", "-framerate", "2", "-i", str(tmp_path / "desktop.png")]
    subprocess.run([*cmd, "-t", "40", "-c:v", "libx264rgb", "-crf", "0", "-threads", "2", str(ctx.take / "main.mp4")], check=True)
    monkeypatch.setattr("rushes.stages.moves.ocr_boxes", lambda _: ([], "heuristic"))
    return ctx


def _moves(ctx) -> list[dict]:  # noqa: ANN001
    return read_artifact(ctx.w("moves.json"), "moves")["moves"]


def _edit(ctx, *entries: dict) -> None:  # noqa: ANN001
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "moves": list(entries)}))


def test_a_veto_removes_a_screen_reframe_and_keeps_the_others(screen_take):
    ctx = screen_take
    _events(ctx)
    before = [m for m in _moves(ctx) if m["kind"] == "screen-reframe"]
    victim, *rest = before
    assert rest
    # the reviewer rejects it in the review pack; feedback apply writes the edits.json veto
    pack = build(ctx.outdir, ctx.outdir / "pack")
    entry = next(e for e in pack["moves"] if e["ref"] == victim["id"])
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": entry["id"], "action": "reject", "rev": entry["rev"]}]}
    edits = fb.apply(pack, doc, {}, graphics_anchors={})["edits"]
    assert edits["moves"] == [{"kind": "screen-reframe", "t": round(victim["src0"], 3), "hide": True}]
    _edit(ctx, *edits["moves"])
    evs = _events(ctx)
    after = _moves(ctx)
    assert victim["id"] not in {m["id"] for m in after}
    assert not [m for m in after if m["piece"] == victim["piece"] and m["kind"] == "screen-reframe"]
    assert {(m["id"], m["rev"]) for m in rest} <= {(m["id"], m["rev"]) for m in after}
    assert any(e["type"] == "decided" and "vetoed in review" in e["reason"] for e in evs)
    screen = read_artifact(ctx.w("screen.json"), "screen")
    assert any("vetoed in review" in r["reason"] for r in screen["rejected"])


def test_a_framing_reframes_a_screen_reframe_within_the_zoom_cap(screen_take):
    ctx = screen_take
    _events(ctx)
    victim = next(m for m in _moves(ctx) if m["kind"] == "screen-reframe")
    _edit(ctx, {"kind": "screen-reframe", "t": round(victim["src0"], 3), "scale": 1.2, "centre": [0.3, 0.45]})
    _events(ctx)
    m = next(m for m in _moves(ctx) if m["id"] == victim["id"])  # the same id: a framing changes the move, not which
    assert m["scale0"] == m["scale1"] == 1.2
    assert m["centre"] == [[0.416667, 0.45]] * 2  # x pulled in so the crop stays inside the picture
    assert m["rev"] != victim["rev"] and "framed in review" in m["reason"]
    _edit(ctx, {"kind": "screen-reframe", "t": round(victim["src0"], 3), "scale": 3.0})
    _events(ctx)
    m = next(m for m in _moves(ctx) if m["id"] == victim["id"])
    assert m["scale1"] == victim["scale1"]  # 3x asked: capped by the screen zoom cap this 1080p source allows
