"""Ideas, anonymous feed comparisons, and independent edits to the delivered pictures."""

import base64
import io
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.llm import TierAnswer, TierBudget
from rushes.pipeline import REGISTRY, run_stage
from rushes.stages import thumbnails as stage
from rushes.thumbs import compositor, ideas, judge, poster, rounds, score

from .test_thumbs import _picked, ffmpeg_only
from .test_thumbs_burned import SCENES, _take


def speech(text):
    return [{"w": w, "t0": 1 + j * 0.24, "t1": 1.2 + j * 0.24} for j, w in enumerate(text.split())]


def test_ideas():
    words = speech("Six boats. Blue ink. The lid leaked. Never paid. Private plans. Deleted secret.")
    pool = ideas.propose("Blue ink", words, [], [(0, 3.68)], lambda t: "private" not in t.lower())
    assert len({i["question"] for i in pool}) >= 8
    assert {"SIX BOATS", "LID LEAKED"} <= {i["words"] for i in pool}
    assert not any(t in i["evidence"].lower() for i in pool for t in ("deleted", "private", "never", "blue ink"))
    assert pool[0]["words"] == "LID LEAKED"
    assert pool[1]["layout"] == "number" and pool[0]["wins"] > pool[1]["wins"]
    assert len(ideas.LAYOUTS) == 7
    assert not ideas.adds("THE BIG LEAK", "Big leak")
    assert not ideas.adds("AND THEN", "")
    assert not ideas.adds("", "")
    assert len(ideas.propose("", [], [], [(0, 12)], bool)) >= 8


def test_partial_counts_and_qualifications_are_not_promises():
    words = speech("A hundred and forty metres long. About forty payments. Half a litre of water. Never paid twice.")
    pool = ideas.propose("", words, [], [(0, 6)], bool)
    assert not {"FORTY METRES LONG", "FORTY PAYMENTS", "LITRE OF WATER", "PAID TWICE"} & {i["words"] for i in pool}


def test_keep_the_words_with_the_picture():
    words = speech("Closed until May.") + [
        {**w, "t0": w["t0"] + 7, "t1": w["t1"] + 7} for w in speech("The fog lifts. Two tenths of a second.")
    ]
    pool = ideas.propose("A walk along the coast", words, [], [(0, 6), (6, 12)], bool)
    assert "FOG LIFTS" in {i["words"] for i in pool}
    assert [i["words"] for i in ideas.choices(pool, 3, [])] == ["CLOSED UNTIL MAY"]
    assert "TWO TENTHS" not in {i["words"] for i in pool}


@ffmpeg_only
def test_a_kept_piece_can_contain_several_shots(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [draw() for draw in SCENES], title="Sailing home", **{"thumbnails.score.ocr": "off"})
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src1=11.7)]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(ctx.w("words.json"), "words", speech("The sail broke."))
    stage.thumbnails(ctx)
    report = json.loads(ctx.o("thumbnails.json").read_text())
    (boat,) = [c for c in report["items"] if c["text"] == "SAIL BROKE"]
    assert 0.3 <= boat["take_t"] < 4
    assert [i["shot"] for i in report["ideas"] if i["words"] == "SAIL BROKE"] == [[0.3, 4]]


def test_blind():
    pool = [ideas.Idea("Which one?", "SIX BOATS", "number", "one source"), ideas.Idea("Find it?", "", "detail", "another")]
    assert ideas.rank("", pool) == ideas.rank("", pool[::-1])
    assert ideas.rank("", pool)[0]["words"] == "SIX BOATS"
    assert ideas.compare("", ("A", "", "frame"), ("A", "", "frame")) == 0


def test_duel(tmp_path, monkeypatch):
    seen = []

    def ask(cfg, system, user, schema, **kwargs):
        assert "incumbent" not in user and "challenger" not in user and "title here" in user
        sheet = Image.open(io.BytesIO(base64.b64decode(cfg["images"][0])))
        assert sheet.size == (344, 94) and max(sheet.getpixel((155, 90))) < 25
        seen.append(sheet.getpixel((8, 10))[0])
        reply = {"schema": judge.SCHEMA_ID, "winner": "A", "criteria": dict.fromkeys(judge.CRITERIA, "A"), "reason": "More light"}
        return TierAnswer(reply, "local", "ok", [], model="fake")

    monkeypatch.setattr(judge, "ask_tiers", ask)
    pair = []
    for name, light in [("incumbent", 10), ("challenger", 180)]:
        path = tmp_path / f"{name}.jpg"
        Image.new("RGB", (512, 288), (light,) * 3).save(path)
        pair.append({"file": str(path), "text": "hello", "pass": True, "score": {"total": light / 200}})
    budget = TierBudget(8, time.monotonic() + 60)
    assert rounds.duel(*pair, "title here", {}, budget)[0] and not seen
    local_only = {"llm": {"routing": True, "frames": False}, "thumbnails.judge.send_frames": True}
    assert rounds.duel(*pair, "title here", local_only, budget)[0] and not seen
    assert not rounds.duel(*pair, "title here", {"thumbnails.judge.send_frames": True}, budget)[0]
    assert len(seen) == 2 and seen[0] < seen[1]
    pair[1]["pass"] = False
    assert not rounds.duel(*pair, "title here", {}, budget)[0]


def test_the_count_gets_its_own_line_and_the_qualifier_stays():
    frame = np.full((360, 640, 3), 80, np.uint8)
    result = poster.render_poster(frame, (640, 360), ["ALMOST", "15", "DAYS"], {1}, position="left", design="number", ocr=False)
    assert result.brief["text"]["lines"] == [["ALMOST"], ["15"], ["DAYS"]]
    assert result.metrics["glyph_height_px_at_168"] >= 9
    assert result.metrics["text_box"][2] < 320
    assert ideas.layout("SLOW OR FAST") == "contrast"
    split = poster.render_poster(frame, (640, 360), ["SLOW", "FAST"], {1}, position="left", design="contrast", ocr=False)
    assert split.brief["text"]["lines"] == [["SLOW"], ["FAST"]]
    assert split.brief["text"]["accent_words"] == [1]


def test_flat_backdrop_with_lettering_has_finite_saliency():
    tile = np.full((64, 64), 50, np.uint8)
    tile[:, 20:35] = 210
    with np.errstate(over="raise", invalid="raise"):
        result = score.spectral_residual(tile)
    assert np.isfinite(result).all() and result.max() == 1.0


def test_texture_and_contact():
    subject = np.full((96, 128, 3), 0.45, np.float32)
    plate = subject + np.random.default_rng(10).normal(0, 0.02, subject.shape).astype(np.float32)
    mask = np.zeros(subject.shape[:2], np.float32)
    mask[15:75, 15:60] = 1.0
    face = np.zeros_like(mask)
    face[20:40, 20:55] = 1.0
    matched, stats = compositor.match_texture(subject, plate, mask, face)
    assert np.array_equal(subject[face > 0], matched[face > 0]) and stats["grain_added"] > 0
    assert matched[50:60, 20:40].std() > 0
    compositor.ground_shadow(plate, mask)
    assert plate[74, 35].mean() < 0.4
    mask[65:, 15:60] = 1.0
    compositor.ground_shadow(subject, mask)
    assert np.all(subject == np.float32(0.45))


def test_bar_rejects_blank_picture(tmp_path):
    path = tmp_path / "empty.jpg"
    Image.new("RGB", (640, 360), "gray").save(path)
    card = {"file": str(path), "compositor": {}, "text": "", "gates": {}}
    assert not rounds.look(card, (640, 360), {})["pass"]


def test_frame_choices():
    rows = [
        _picked(5.5),
        _picked(3.0, eye_open=0.1),
        {"t": 2.0},  # no landmarks beside measured portraits
        _picked(1.05),  # too near the cut
        _picked(4.0),  # redacted
        _picked(6.0),  # damaged
        _picked(8.0),  # outside the edit
        {"t": 2.5, "shot": 0, "strength": 0.6},
        {"t": 3.5, "shot": 1, "strength": 0.01},
    ]
    presenter = {"damaged": [{"t0": 5, "t1": 5.1}]}
    assert stage._frame_choices(rows, 1, [{"src0": 0, "src1": 6}], [(2.9, 3.1)], presenter) == [4.5, 1.5]
    assert stage._frame_choices([{"t": 2.0}], 1, [{"src0": 0, "src1": 6}], [], {}) == []
    assert stage._frame_choices([{"t": 2.0, "shot": 0}], 1, [{"src0": 0, "src1": 6}], [], {}) == [1.0]


def test_words_can_replace_an_automatic_number_or_contrast():
    for design in ("number", "contrast"):
        assert rounds.edit_design(design, "SAILING", {"text": "SAILING"}) == "object"
        assert rounds.edit_design(design, "SAILING", {"layout": design}) == design


@ffmpeg_only
def test_headline_reuses_measurements(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [SCENES[0]()], **{"thumbnails.count": 1, "thumbnails.score.ocr": "off"})
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    calls = []
    pick = stage.pick_frame_scores

    def count(*args, **kwargs):
        calls.append(1)
        return pick(*args, **kwargs)

    monkeypatch.setattr(stage, "pick_frame_scores", count)
    run_stage(ctx, REGISTRY["thumbnails"])
    for words in ("FIRST TRIP", "AT SEA"):
        (ctx.take / "edits.json").write_text(json.dumps({"thumbnail": {"text": words}}))
        run_stage(ctx, REGISTRY["thumbnails"])
        assert read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]["text"] == words
    assert len(calls) == 1
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"][0]["src0"] += 0.5
    write_artifact(ctx.w("edl.json"), "edl", edl)
    run_stage(ctx, REGISTRY["thumbnails"])
    assert len(calls) == 2
    key = stage._automatic_key(ctx)
    (ctx.take / "take.mp4").write_bytes(b"other recording")
    assert stage._automatic_key(ctx) != key


@ffmpeg_only
def test_no_subject_means_no_published_files(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [SCENES[0]()], **{"thumbnails.score.ocr": "off"})
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    monkeypatch.setattr(rounds, "subject_map", lambda *_: np.zeros((90, 160), np.float32))
    old = ctx.o("thumbnail_1.jpg")
    old.touch()
    stage.thumbnails(ctx)
    report = json.loads(ctx.o("thumbnails.json").read_text())
    assert not report["items"] and not list(old.parent.glob("thumbnail_*.jpg"))
    assert len(report["missing"]) == 3 and report["summary"].startswith("0 thumbnails")
    assert any("one subject" in row["faults"] for row in report["rounds"])


@ffmpeg_only
def test_rounds(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [draw() for draw in SCENES], title="Sailing home", **{"thumbnails.score.ocr": "off"})
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    write_artifact(ctx.w("words.json"), "words", speech("Six boats. Broken sail. Strong wind."))

    def run():
        stage.thumbnails(ctx)
        return json.loads(ctx.o("thumbnails.json").read_text())

    report = run()
    items = report["items"]
    assert len(report["frames"]) == 3
    assert len(items) == 3 and len({i["design"] for i in items}) == len({i["idea"] for i in items}) == 3
    assert all(i["pass"] and all(i["gates"].values()) for i in items)
    assert report["steps"].keys() >= {"round_1", "round_2", "ideas", "judge"}
    assert len(report["ideas"]) >= 8 and len(report["rounds"]) >= 9
    for row in report["rounds"]:
        if row.get("accepted"):
            assert len(row["votes"]) == 2 and all(v["won"] for v in row["votes"])
    siblings = [Path(i["file"]) for i in items[::2]]
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in siblings]
    monkeypatch.setattr(stage, "pick_frame_scores", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("picked again")))

    def edit(change):
        write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"items": {"2": change}}})
        updated = run()
        assert updated["frames"] == report["frames"] and updated["steps"]["measure"] == 0
        result = updated["items"]
        assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in siblings] == before
        return result[1]

    changed = edit({"text": "AT SEA"})
    assert changed["text"] == "AT SEA" and changed["take_t"] == items[1]["take_t"]
    assert changed["sha256"] != items[1]["sha256"]
    chosen = edit({"layout": "detail", "text": "AT SEA", "frame": 1.5})
    assert chosen["text"] == "AT SEA" and chosen["source_t"] == 1.5 and chosen["design"] == "detail"
    with monkeypatch.context() as check:
        check.setattr(stage, "chosen_photo", lambda *_: (_ for _ in ()).throw(AssertionError("measured chosen frame again")))
        assert edit({"layout": "detail", "text": "AT HOME", "frame": 1.5})["text"] == "AT HOME"
    choice = next(i for i in report["ideas"] if i["words"] == "SIX BOATS")
    assert edit({"idea": choice["question"]})["text"] == "SIX BOATS"
    assert edit({"frame": 4.0})["sha256"] == items[1]["sha256"]
    assert edit({})["sha256"] == items[1]["sha256"]


def test_a_possible_cost_or_a_comparison_is_not_a_result():
    for sentence in (
        "It could have cost 20 dollars. It was free.",
        "It probably cost 20 dollars.",
        "It can cost 20 dollars.",
        "It will cost 20 dollars.",
        "It cost 20 dollars, give or take.",
        "It was supposed to cost 20 dollars. It was free.",
        "I thought it cost 20 dollars. It was free.",
        "We expected it to cost 20 dollars. It was free.",
        "They estimated the trip cost 20 dollars.",
        "We hoped to save 30 litres.",
        "We assumed the pump saved 30 litres.",
        "The pump would have saved 30 litres.",
        "It's a small push, about as much as two bags of sugar weigh.",
        "It weighs the same as three boxes of books.",
    ):
        pool = ideas.propose("Our test", speech(sentence), [], [(0, 6)], bool)
        assert not [i["words"] for i in pool if ideas.NUMBER.search(i["words"])], sentence
    words = speech("I thought it cost 20 dollars. It cost 15 dollars to take the ferry.")
    pool = ideas.propose("Our test", words, [], [(0, 6)], bool)
    assert {i["words"] for i in pool if ideas.NUMBER.search(i["words"])} == {"COST 15 DOLLARS"}


def test_a_pause_or_a_new_shot_does_not_cancel_a_condition():
    for sentence in ("It could have cost 20 dollars.", "We expected to save 30 litres.", "I thought it cost 20 dollars."):
        words = speech(sentence)
        for word in words[3:]:
            word["t0"] += 1
            word["t1"] += 1
        for windows in ([(0, 6)], [(0, 2), (2, 6)]):
            pool = ideas.propose("Our test", words, [], windows, bool)
            assert not [i["words"] for i in pool if ideas.NUMBER.search(i["words"])]


def test_a_count_cannot_lose_its_unit_at_a_cut():
    words = speech("Two bags of sugar.")
    pool = ideas.propose("Our test", words, [], [(0, 1.46), (1.46, 6)], bool)
    assert "TWO BAGS" not in {i["words"] for i in pool}


def test_even_a_result_needs_evidence_in_this_shot():
    pool = ideas.propose("Sailing home", speech("It cost 20 dollars."), [], [(0, 4), (4, 8)], bool)
    card = {"text": "COST 20 DOLLARS", "gates": {"one_subject": True}, "take_t": 2}
    assert judge.promise(card, "Sailing home", pool)
    assert not judge.promise(dict(card, take_t=4.1), "Sailing home", pool)
    assert not judge.promise(dict(card, take_t=None, layout="poster"), "Sailing home", pool)
    assert not judge.promise(card, "Sailing home", [])


@ffmpeg_only
def test_failed_remake_keeps_the_last_good_picture(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [draw() for draw in SCENES], title="Sailing home", **{"thumbnails.score.ocr": "off"})
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])

    def remake(text):
        change = {"frame": 9.062, "text": text}
        write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"items": {"2": change}}})
        stage.thumbnails(ctx)
        return read_artifact(ctx.o("thumbnails.json"), "thumbnails")[1]

    saved = remake("MY BOAT")
    assert saved["text"] == "MY BOAT" and saved["take_t"] == 9.062
    before = Path(saved["file"]).read_bytes()
    refused = remake("MY BOAT IS BLUE")
    assert refused["text"] == "MY BOAT" and refused["take_t"] == 9.062
    assert Path(refused["file"]).read_bytes() == before
    assert any("3 words" in note for note in refused["notices"])


@ffmpeg_only
def test_new_words_keep_the_band(ctx_factory, tmp_path, monkeypatch):
    settings = {"thumbnails.style": "band", "thumbnails.band.series_text": "*WATER* TEST", "thumbnails.score.ocr": "off"}
    ctx = _take(ctx_factory, tmp_path, [draw() for draw in SCENES], **settings)
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    write_artifact(ctx.w("words.json"), "words", speech("Fast or slow. No more ice. Two boats."))
    stage.thumbnails(ctx)
    write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"items": {"2": {"text": "WARM WATER"}}}})
    stage.thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert [card["text"] for card in cards] == ["WATER TEST", "WARM WATER", "WATER TEST"]
    assert all(card["layout"] == "band" and "band_position" in card["compositor"] for card in cards)
