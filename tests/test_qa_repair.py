"""A QA repair that leaves the edit as it was runs nothing again (``pipeline._repair_changes_the_edit``)."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from rushes import pipeline
from rushes.util import jsave


def _run_with(ctx, monkeypatch, heal, trial):
    ctx.work.mkdir(parents=True, exist_ok=True)
    jsave(ctx.w("edl.json"), {"pieces": [1]})
    ctx.w("voice_bus.wav").write_bytes(b"voice")
    jsave(pipeline.state_path(ctx), {"files": {"work/edl.json": {"stage": "cut"}}, "mark": "first"})
    calls = []

    def fake_run(c, start, stop, force, only, *, force_audio=False):  # noqa: ANN001
        calls.append((start, stop))
        if len(calls) == 1:
            c._shared["qa_heal"] = heal
            return False
        if stop != "qa":
            trial(c, start)
        return True

    monkeypatch.setattr(pipeline, "_run", fake_run)
    return pipeline.run(ctx, stop="qa"), calls


@pytest.mark.parametrize(
    "heal", [{"edges": {"min_lead_s": 0.14}}, {"audio": True}, {"edges": {"min_lead_s": 0.14}, "audio": True}]
)
def test_a_repair_that_changes_nothing_ends_the_run(ctx_factory, monkeypatch, heal):
    ctx = ctx_factory(**{"review.signoff": False})

    def same(c, start):
        if start == "cut":
            jsave(c.w("edl.json"), {"pieces": [1]})
            jsave(pipeline.state_path(c), {"mark": "trial"})

    ok, calls = _run_with(ctx, monkeypatch, heal, same)
    assert not ok and ctx.failed == "qa"
    assert (heal.get("edges") is None or ("cut", "scan") in calls) and all(stop != "qa" for _, stop in calls[1:])
    assert json.loads(pipeline.state_path(ctx).read_text())["mark"] == "first"  # the finished stages stay finished
    assert not ctx.w("qa-heal.json").exists() and not list(ctx.outdir.glob(".repair-*"))


@pytest.mark.parametrize(("heal", "start"), [({"edges": {"min_lead_s": 0.14}}, "cut"), ({"audio": True}, "audio")])
def test_a_repair_that_changes_the_edit_runs_on(ctx_factory, monkeypatch, heal, start):
    ctx = ctx_factory(**{"review.signoff": False})

    def other(c, _start):
        jsave(c.w("edl.json"), {"pieces": [2]})
        c.w("voice_bus.wav").write_bytes(b"another voice")

    ok, calls = _run_with(ctx, monkeypatch, heal, other)
    assert ok and calls[-1] == (start, "qa")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_same_sound_in_another_file_is_the_same(tmp_path):
    def wav(name: str, freq: int, made: str):
        out = tmp_path / name
        src = ["-f", "lavfi", "-i", f"sine={freq}:d=1", "-metadata", f"date={made}"]
        subprocess.run(["ffmpeg", "-v", "error", *src, "-c:a", "pcm_s24le", out], check=True)
        return out

    a, b, c = wav("a.wav", 440, "2026-01-01"), wav("b.wav", 440, "2026-01-02"), wav("c.wav", 450, "2026-01-01")
    assert a.read_bytes() != b.read_bytes()
    assert pipeline._sound(a) == pipeline._sound(b) != pipeline._sound(c)


def test_refused_large_words_are_set_anew_and_earlier_repairs_stay(ctx_factory, monkeypatch):
    """The final check found words over somebody: only the steps from the large words on run again (#1047)."""
    ctx = ctx_factory(**{"review.signoff": False})
    ctx.work.mkdir(parents=True, exist_ok=True)
    old, new = {"w0": 40, "fault": "face"}, {"w0": 7, "fault": "hand"}
    jsave(ctx.w("qa-heal.json"), {"overlays": {"card": {"drop": True}}, "type": [old]})
    ok, calls = _run_with(ctx, monkeypatch, {"type": [new]}, lambda *_: None)
    assert ok and calls == [(None, "qa"), ("spokentype", "qa")]
    assert json.loads(ctx.w("qa-heal.json").read_text()) == {"overlays": {"card": {"drop": True}}, "type": [old, new]}
    ok, calls = _run_with(ctx, monkeypatch, {"type": [old, new]}, lambda *_: None)
    assert not ok and len(calls) == 1  # already done and still at fault: no second render of the same
    ok, calls = _run_with(ctx, monkeypatch, {"overlays": {"other": {"drop": True}}}, lambda *_: None)
    assert ok and json.loads(ctx.w("qa-heal.json").read_text())["type"] == [old, new]
