"""The ``scenes`` stage on a small take: off, on, by hand, and when something goes wrong."""

import json
import sys
from pathlib import Path

import pytest

from rushes import overlays
from rushes.artifacts import read_artifact, write_artifact
from rushes.media import count_frames
from rushes.stages import scenes as stage
from rushes.stages.cut import timeline
from tests.scene_words import TEXTS, timed


@pytest.fixture
def take(ctx_factory):
    def make(name="coffee", **values):
        ctx = ctx_factory(
            **{
                "scenes.enabled": True, "render.width": 320, "render.height": 180, "platforms": ["youtube"],
                "captions.position": 0.9, "captions.size": 0.05, "llm.provider": "none", **values,
            }
        )  # fmt: skip
        words = timed(TEXTS[name])
        runtime = round(words[-1].t1 + 2)
        pieces = [{"rush": "main", "src0": 0.0, "src1": float(runtime), "sids": [0]}]
        timeline(pieces, 30.0)
        edl = {
            "engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "take.mp4", "pieces": pieces, "runtime": float(runtime),
            "source_duration": float(runtime), "cut_sentences": [], "kept_sentences": [0], "chapters": [], "reject": [], "warnings": [],
        }  # fmt: skip
        write_artifact(ctx.w("edl.json"), "edl", edl)
        rows = [{"i": i, "w": w.text, "t0": w.t0, "t1": w.t1} for i, w in enumerate(words)]
        write_artifact(ctx.w("words.json"), "words", rows)
        ctx.stage = "scenes"
        return ctx

    return make


def result(ctx):
    return read_artifact(ctx.w("scenes.json"), "scenes")


def test_a_scene_is_drawn_and_registered(take):
    ctx = take()
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    (over,) = overlays.load(ctx)
    clip = ctx.outdir / scene["clip"]
    assert count_frames(clip) == scene["f1"] - scene["f0"]
    assert over["owner"] == "scenes" and over["layer"] == "base" and over["text_px"] >= 5  # 30 at 1080 lines
    said = [(w.text, round(w.t0 * 30)) for w in timed(TEXTS["coffee"])]
    assert scene["changes"]
    for c in scene["changes"]:
        assert any(text == c["word"] and 0 <= c["f"] - f <= 3 for text, f in said)


def test_off_changes_nothing(take):
    ctx = take(**{"scenes.enabled": False})
    stage.scenes(ctx)
    assert result(ctx)["scenes"] == [] and overlays.load(ctx) == []
    assert not ctx.w("scenes").exists()
    assert stage._inputs(ctx) == [
        ctx.take / "edits.json"
    ]  # an edit can still ask for a scene  # nothing before it can make it run again


def test_a_broken_scene_never_stops_the_edit(take, monkeypatch):
    ctx = take()

    def broken(*a, **k):
        raise ValueError("the pen broke")

    monkeypatch.setattr(stage, "_draw", broken)
    stage.scenes(ctx)
    got = result(ctx)
    assert got["scenes"] == [] and got["skipped"][0]["why"] == "the pen broke" and overlays.load(ctx) == []


def test_a_slow_scene_is_left_out(take, monkeypatch):
    ctx = take()
    monkeypatch.setattr(stage, "START_S", -1000.0)
    stage.scenes(ctx)
    assert "longer than" in result(ctx)["skipped"][0]["why"]
    left = list(ctx.w("scenes").glob("*"))
    if sys.platform == "win32":  # the killed ffmpeg can still hold its half-written clip (cache.discard): the next run clears it
        left = [p for p in left if not p.name.endswith(".part.mkv")]
    assert not left


def test_a_run_clears_what_a_killed_drawing_left(take):
    ctx = take()
    left = ctx.w("scenes") / "scene-77.part.mkv"
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_bytes(b"half")
    stage.scenes(ctx)
    assert not left.exists()


@pytest.mark.parametrize("held", [2, 99])
def test_a_slow_scene_says_so_while_its_killed_ffmpeg_still_holds_the_file(take, monkeypatch, held):
    """Windows: the half-written clip could not be removed at once, and that was given as the reason."""
    from rushes import cache

    monkeypatch.setattr(cache, "_on_windows", lambda: True)
    monkeypatch.setattr(cache, "_sleep", lambda s: None)
    monkeypatch.setattr(stage, "START_S", -1000.0)
    real, tries = Path.unlink, []

    def unlink(self, missing_ok=False):
        if self.name.endswith(".part.mkv"):
            tries.append(self)
            if len(tries) <= held:
                raise PermissionError(13, "being used by another process", str(self))
        return real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    ctx = take()
    stage.scenes(ctx)
    assert "longer than" in result(ctx)["skipped"][0]["why"]
    if held == 2 and sys.platform == "win32":  # the real ffmpeg can hold it a little longer still
        assert 3 <= len(tries) <= cache.SHARING_ATTEMPTS
    else:
        assert len(tries) == (3 if held == 2 else cache.SHARING_ATTEMPTS)


def test_scenes_keep_clear_of_other_pictures(take):
    ctx = take()
    ctx.stage = "broll"
    overlays.register(ctx, "b", "broll", 0.0, 60.0, (0.0, 0.0, 1.0, 1.0), None, 5, layer="base")
    ctx.stage = "scenes"
    stage.scenes(ctx)
    assert result(ctx)["scenes"] == []


def test_one_by_hand_with_the_rules_off(take, monkeypatch):
    monkeypatch.setattr(stage, "_draw", lambda ctx, score, clip, *a: clip.write_bytes(b""))  # what is drawn is tested above
    ctx = take()
    stage.scenes(ctx)
    mine = result(ctx)["scenes"][0]
    ctx = take(**{"scenes.enabled": False})
    (ctx.take / "edits.json").write_text(json.dumps({"scenes": [{k: mine[k] for k in ("t", "words", "scene")}]}))
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert scene["writer"]["by"] == "hand" and overlays.live(ctx, "scenes")


def test_numbers_are_drawn_from_their_table(ctx_factory, take, monkeypatch):
    from tests import number_scenes as N

    monkeypatch.setitem(TEXTS, "bars", N.CASES["bars"]["text"])
    ctx = take("bars", **{"scenes.enabled": False})
    N.folder(ctx.take)
    words, data = N.case("bars")
    clock = {"audio_file": "mic.wav", "main": "talk.mp4", "cam": None, "offsets": {"main": 0.0}, "duration": 60.0}
    monkeypatch.setattr(stage, "read_artifact", lambda p, n: clock if n == "ingest" else read_artifact(p, n))
    rows = [N.row(words, data, file="talk.mp4"), N.row(words, data, file="other.mp4")]
    (ctx.take / "edits.json").write_text(json.dumps({"scenes": rows}))
    assert ctx.take / "data" / "temperature.csv" in stage._inputs(ctx)
    monkeypatch.setattr(stage, "output_fps", lambda *a: 30.0)
    stage.scenes(ctx)
    got = result(ctx)
    (scene,) = got["scenes"]
    assert scene["style"] == "numbers" and scene["table"]["file"] == "data/temperature.csv" and scene["scene"] == {"data": data}
    assert [c["word"] for c in scene["changes"]] == ["Every", "2024,"]
    assert "other.mp4" in got["skipped"][0]["why"]
    assert count_frames(ctx.outdir / scene["clip"]) == scene["f1"] - scene["f0"] and overlays.live(ctx, "scenes")


DATA = {"kind": "bars", "file": "a.csv", "title": "A", "source": "nobody"}


def test_a_step_that_draws_by_hand_is_not_called_off(take):
    """The plan of a run, its memory and what the studio says of the step ask `stage_enabled`."""
    from rushes.pipeline import load_stages, placement, stage_enabled

    ctx, step = take(**{"scenes.enabled": False}), load_stages()["scenes"]
    assert not stage_enabled(ctx, step)
    (ctx.take / "edits.json").write_text(json.dumps({"scenes": [{"t": 1.0, "hide": True}]}))
    assert not stage_enabled(take(**{"scenes.enabled": False}), step)
    (ctx.take / "edits.json").write_text(json.dumps({"scenes": [{"t": 1.0, "words": 3, "scene": {"data": DATA}}]}))
    ctx = take(**{"scenes.enabled": False})
    assert stage_enabled(ctx, step) and not placement(ctx, step).free
