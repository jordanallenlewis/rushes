"""Thumbnail sources (#303): stat-card hooks in the default style, full-resolution source frames, B-roll plates."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from rushes.artifacts import write_artifact
from rushes.llm import TierAnswer
from rushes.thumbs.creative import CreativeRequest, select_creative

from .test_thumbs import _portraits, _stage_ctx, ffmpeg_only

STAT_CARD = {"kind": "stat-card", "params": {"title": "12 samples", "subtitle": "returned"}}
TITLE_CARD = {"kind": "title-card", "params": {"title": "Moon rocks up close"}}


def _lines(*parts):
    return [{"text": part, "emphasis": index == 0, "color": "white"} for index, part in enumerate(parts)]


def _option(*parts, claim):
    return {"lines": _lines(*parts), "claim": claim, "subject_side": "right", "mood": "cool"}


# "12 ROCKS RETURNED" also has a number with its noun, a result and a title name, and comes first: without the
# stat-card order it wins.
OTHER = _option("12 ROCKS", "RETURNED", claim="12 rocks returned")
FROM_CARD = _option("12 SAMPLES", "RETURNED", claim="12 samples returned")


def _reply():
    return {"schema": "rushes.thumb-creative/2", "plate_topic": "lunar landscape", "options": [OTHER] * 4 + [FROM_CARD] * 4}


def _headline(brief):
    return " ".join(line["text"] for line in brief["lines"])


def test_a_grounded_option_from_a_stat_card_ranks_first():
    request = CreativeRequest(
        title="Moon Rocks Explained",
        transcript_excerpt="The crew brought rocks home.",
        onscreen_text=["12 samples | returned"],
        frame_notes="",
        canvas={},
    )
    assert _headline(select_creative(_reply(), request)) == "12 ROCKS RETURNED"
    request.stat_cards = ["12 samples returned"]
    assert _headline(select_creative(_reply(), request)) == "12 SAMPLES RETURNED"


@pytest.mark.parametrize("title", ["Moon Rocks Up Close", "Why 2 Degrees Matters", "12 samples returned"])
def test_the_plain_layout_keeps_the_reading_order(title):
    from rushes.thumbs.creative import plain_creative

    request = CreativeRequest(title=title, transcript_excerpt="", onscreen_text=[], frame_notes="", canvas={})
    assert _headline(plain_creative(request)) == title.upper()


@pytest.fixture(autouse=True)
def portraits(monkeypatch):
    _portraits(monkeypatch)


def _take(ctx_factory, tmp_path, cues=(), **values):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "face", **values})
    ctx.o("meta.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": "Moon Rocks Explained"}}))
    if cues:
        ctx.w("graphics.json").write_text(json.dumps({"cues": list(cues)}))
    return ctx


def _cards(ctx):
    from rushes.pipeline import load_stages, run_stage

    assert run_stage(ctx, load_stages()["thumbnails"])
    return json.loads(ctx.o("thumbnails.json").read_text())["items"]


@ffmpeg_only
def test_stat_card_headline_without_the_creative_tier(ctx_factory, tmp_path):
    ctx = _take(ctx_factory, tmp_path, [TITLE_CARD, STAT_CARD], **{"thumbnails.count": 1})
    cards = _cards(ctx)
    assert cards[0]["text"] == "12 SAMPLES RETURNED"
    pool = json.loads(ctx.o("thumbnails.json").read_text())["ideas"]
    assert "MOON ROCKS UP CLOSE" not in {i["words"] for i in pool}  # too long


@ffmpeg_only
def test_stat_card_headline_with_the_creative_tier(ctx_factory, tmp_path, monkeypatch):
    from rushes.thumbs import creative

    def ask(cfg, system, user, schema, check, **kwargs):
        reply = _reply()
        assert check(reply) == []
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(creative, "ask_tiers", ask)
    cards = _cards(_take(ctx_factory, tmp_path, [STAT_CARD], **{"thumbnails.creative.provider": "auto", "thumbnails.count": 1}))
    assert cards[0]["creative"]["tier"] == "local"
    assert cards[0]["text"] == "12 SAMPLES RETURNED"


@ffmpeg_only
def test_a_take_without_a_stat_card_does_not_repeat_the_title(ctx_factory, tmp_path):
    cards = _cards(_take(ctx_factory, tmp_path, **{"thumbnails.count": 1}))
    assert cards[0]["text"] == "LAYOUTS SAVE TIME"


@ffmpeg_only
def test_a_4k_rush_gives_full_resolution_frames_and_never_the_draft(ctx_factory, tmp_path):
    ctx = _take(ctx_factory, tmp_path, **{"thumbnails.count": 1})
    ingest = json.loads(ctx.w("ingest.json").read_text())
    rush = Path(ingest["main"])
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=10:duration=12"]
        + ["-preset", "ultrafast", "-pix_fmt", "yuv420p", str(rush)],
        check=True,
    )
    ingest.update(width=3840, height=2160)
    ingest.pop("schema", None)
    write_artifact(ctx.w("ingest.json"), "ingest", ingest)
    for draft in (ctx.o("draft.mp4"), ctx.w("draft/main.mp4")):  # a low-resolution proxy beside the rush
        draft.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=10:duration=12"]
            + ["-pix_fmt", "yuv420p", str(draft)],
            check=True,
        )
    cards = _cards(ctx)
    brief = json.loads(Path(cards[0]["brief"]).read_text())
    subject = Path(cards[0]["brief"]).parent / "candidate-1" / brief["subject"]["rgb"]
    with Image.open(subject) as image:
        assert image.size == (3840, 2160)
    assert "draft" not in json.dumps(brief)


def _broll(ctx, tmp_path, **more):
    clip = tmp_path / "insert.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=10:duration=3"]
        + ["-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    span = {"insert": "rocks", "clip_f0": 0, "clip_f1": 30, **more}
    ctx.w("broll.json").write_text(json.dumps({"fps": 10, "inserts": {"rocks": {"file": str(clip)}}, "spans": [span]}))


@ffmpeg_only
@pytest.mark.parametrize(("style", "made", "said"), [("face", "clip", True), ("face", "unknown", None), ("band", "clip", True)])
def test_a_thumbnail_says_whether_its_broll_was_generated(ctx_factory, tmp_path, style, made, said):
    ctx = _take(ctx_factory, tmp_path, **{"thumbnails.count": 2, "thumbnails.broll_plates": True, "thumbnails.style": style})
    _broll(ctx, tmp_path, made=made)
    cards = _cards(ctx)
    shows = [any(p["kind"] == "broll" and (style == "face" or p["id"] == "broll") for p in c["plates"]) for c in cards]
    assert any(shows)
    assert [c["generated"] for c, yes in zip(cards, shows, strict=True) if yes] == [said] * sum(shows)


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "band"])
def test_the_frames_of_a_generated_recording_are_noted(ctx_factory, tmp_path, style):
    ctx = _take(ctx_factory, tmp_path, **{"thumbnails.count": 1, "thumbnails.style": style})
    main = json.loads(ctx.w("ingest.json").read_text())["main"]
    Path(f"{main}.json").write_text('{"generated": true, "capability": "video_clip"}')
    [card] = _cards(ctx)
    assert card["generated"] is True and len(card["sha256"]) == 64


@ffmpeg_only
@pytest.mark.parametrize("enabled", [True, False])
def test_broll_plates_are_offered_and_chosen_only_when_on(ctx_factory, tmp_path, enabled):
    ctx = _take(ctx_factory, tmp_path, **{"thumbnails.count": 1, "thumbnails.broll_plates": enabled})
    _broll(ctx, tmp_path)
    cards = _cards(ctx)
    kinds = {plate["kind"] for plate in cards[0]["plates"]}
    brief = json.loads(Path(cards[0]["brief"]).read_text())
    if enabled:
        assert "broll" in kinds
        assert "broll" in brief["plate"]["file"]
    else:
        assert "broll" not in kinds
        assert "broll" not in brief["plate"]["file"]
