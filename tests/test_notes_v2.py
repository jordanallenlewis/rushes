"""Batch notes to a v2 proxy (#Q6b): every note of the batch applied in one pass, then one draft run renders v2."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from rushes import feedback as fb
from rushes.artifacts import read_artifact
from rushes.cli import main
from rushes.contract import RushesError
from rushes.media import count_frames
from rushes.review_pack import build

from .conftest import SAMPLE_ARGS, has_ffmpeg

e2e = pytest.mark.e2e if has_ffmpeg() else pytest.mark.skip(reason="needs ffmpeg")
STATUSES = {"applied", "needs_pick", "no_target", "blocked", "not_understood", "already"}
STYLE = ["captions are too big", "music is too loud", "pauses are too long", "too many zooms", "captions higher"]
LOCAL = ["cut this", "hide this caption", "no zoom here", "put it back", "remove the lower third"]
UNPARSED = ["hmm", "is this the right take?", "love this bit", "check the colour", "funny"]


def thirty_notes(pack: dict, duration: float) -> list[dict]:
    """30 mixed notes spread over the video: local notes on what the pack shows, style notes, unparsed notes."""
    texts = (LOCAL * 4 + STYLE + UNPARSED)[:30]
    step = duration / 31
    return [{"t": round(step * (i + 1), 2), "text": t} for i, t in enumerate(texts)]


def _frames(edl: dict) -> int:
    return sum(p["f1"] - p["f0"] for p in edl["pieces"]) + round(float(edl.get("lead_pad_s") or 0) * float(edl["out_fps"]))


@e2e
def test_thirty_mixed_notes_give_a_v2_proxy_and_a_report_for_every_note(sample_run, capsys):
    take, out = sample_run.take, sample_run.out
    pack = build(out, take=take)
    edl = read_artifact(out / "work" / "edl.json", "edl")
    duration = _frames(edl) / float(edl["out_fps"])
    notes = thirty_notes(pack, duration)
    (take / "feedback.json").write_text(json.dumps({"schema": "rushes.feedback/1", "decisions": [], "notes": notes}))
    args = [*SAMPLE_ARGS, "--out", str(out)]
    assert main(["feedback", "apply", str(take), *args, "--draft", "--json"]) == 0
    env = json.loads(capsys.readouterr().out)
    d = env["data"]
    assert env["ok"] and len(d["notes"]) == 30 and {n["status"] for n in d["notes"]} <= STATUSES
    assert sum(n["status"] == "not_understood" for n in d["notes"]) == len(UNPARSED)
    assert sum(n["status"] == "applied" for n in d["notes"]) >= len(STYLE)  # every style note applies
    v2 = Path(d["v2"]["file"])
    assert v2 == out / "work" / "draft" / "draft.mp4" and not (out / "out" / "master.mp4").samefile(v2)
    new = read_artifact(out / "work" / "edl.json", "edl")
    assert count_frames(v2) == _frames(new) and d["v2"]["frames"] == _frames(new)  # v2 is the patched edit
    assert d["seconds"]["total"] <= fb.V2_BUDGET_S and d["seconds"]["total"] >= d["seconds"]["draft"]
    rv = d["review"]  # the risk-ranked review list: at most 5 moments, each with its proxy clip
    assert 1 <= len(rv) <= 5 and [r["score"] for r in rv] == sorted((r["score"] for r in rv), reverse=True)
    for r in rv:
        assert 0 < r["t1"] - r["t0"] <= 10.0 + 1e-6 and Path(r["clip"]).parent == v2.parent / "risks" and r["why"]
        assert abs(count_frames(r["clip"]) / float(new["out_fps"]) - (r["t1"] - r["t0"])) < 0.5
    assert json.loads((v2.parent / "risks.json").read_text())["spots"] == rv
    ed = read_artifact(take / "edits.json", "edits")
    assert ed["profile"]["captions.size"] < 0.2 and "cut.max_pause" in ed["profile"]
    # the batch again: every note is already applied, nothing changes, the proxy is served from the caches
    assert main(["feedback", "apply", str(take), *args, "--draft", "--json"]) == 0
    d2 = json.loads(capsys.readouterr().out)["data"]
    assert {n["status"] for n in d2["notes"]} <= {"already", "needs_pick", "no_target", "not_understood"}
    assert not d2["edits_changed"] and d2["v2"]["frames"] == d["v2"]["frames"]


def test_draft_with_dry_run_or_propose_is_a_usage_error(tmp_path, capsys):
    (tmp_path / "take").mkdir()
    for extra in ("--dry-run", "--propose"):
        assert main(["feedback", "apply", str(tmp_path / "take"), "-p", "talking-head", "--draft", extra, "--json"]) == 2
        assert json.loads(capsys.readouterr().out)["error"]["kind"] == "usage"


def test_a_draft_failure_names_its_stage_and_keeps_the_applied_edits(tmp_path, capsys, monkeypatch):
    from rushes import draft

    from .test_feedback import _doc, _synthetic_run

    take, run, p = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(json.dumps(_doc(notes=[{"t": 1.0, "text": "captions are too big"}])))

    def boom(ctx, height, force):
        ctx.failed = "draft:render"
        raise RushesError("internal", "encoder gone")

    monkeypatch.setattr(draft, "run_draft", boom)
    rc = main(["feedback", "apply", str(take), "--out", str(run), "-p", "talking-head", "--draft", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc != 0 and not env["ok"] and env["error"]["stage"] == "draft:render"
    assert read_artifact(take / "edits.json", "edits")["profile"]["captions.size"]  # the apply stays: re-run --draft


def test_v2_pack_uses_draft_decisions(tmp_path, monkeypatch):
    from rushes import draft, risks

    from .test_feedback import _doc, _synthetic_run

    take, run, old = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(json.dumps(_doc()))
    dest = run / "work" / "draft"

    def render(ctx, height, force):
        work = dest / "work"
        work.mkdir()
        (work / "captions.json").write_text(json.dumps({"schema": "rushes.captions/1", "chunks": 0, "lint": [], "cues": []}))
        return {"video": {"file": str(dest / "draft.mp4"), "width": 640, "height": 480, "frames": 100}}

    monkeypatch.setattr(draft, "run_draft", render)
    monkeypatch.setattr(risks, "clips", lambda *args: [])
    assert main(["feedback", "apply", str(take), "--out", str(run), "--draft", "--json"]) == 0
    new = read_artifact(dest / "review.json", "review_pack")
    assert old["captions"] and not new["captions"]
    assert old["cuts"] == new["cuts"]
    assert "work/draft/work/captions.json" in new["inputs"]
    # A completed draft remains the source on the next review, until superseded by a master.
    (dest / "draft.json").write_text("{}")
    assert not build(run)["captions"]
    (run / "out").mkdir(exist_ok=True)
    master = run / "out" / "master.json"
    master.write_text("{}")
    later = (dest / "draft.json").stat().st_mtime + 1
    os.utime(master, (later, later))
    assert build(run)["captions"] == old["captions"]
