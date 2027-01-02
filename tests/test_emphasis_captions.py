"""#58: deterministic emphasis captions, exact echoes, sparse timing and review vetoes."""

from __future__ import annotations

import copy

import pytest


def words(text: str, *, start: float = 0.0, step: float = 0.4) -> list[list]:
    return [[start + i * step, start + i * step + 0.3, w] for i, w in enumerate(text.split())]


def test_candidate_rules_cover_quantities_superlatives_opinions_and_key_terms():
    from rushes.stages.captions import emphasis_candidates

    ws = words(
        "We saved 42 percent today. It was the biggest change. I think the problem is latency. "
        "Latency makes every latency test slower."
    )
    got = emphasis_candidates(ws, topic_terms=["latency"])
    by_rule = {c["rule"]: c for c in got}

    assert by_rule["quantity"]["text"] == "42 PERCENT"
    assert by_rule["superlative"]["text"] == "THE BIGGEST"
    assert by_rule["opinion"]["text"] == "I THINK"
    assert by_rule["problem"]["text"] == "THE PROBLEM IS"
    assert by_rule["key-term"]["accent"].strip(".,").casefold() == "latency"
    assert all(2 <= len(c["words"]) <= 3 for c in got)
    assert all(c["text"] == " ".join(w[2] for w in c["words"]).upper() for c in got)


def test_quantity_candidates_include_bare_numbers_and_percent_or_times_suffixes():
    from rushes.stages.captions import emphasis_candidates

    ws = words("We served 42 customers and grew 42% at 3x speed.")
    quantities = [c for c in emphasis_candidates(ws) if c["rule"] == "quantity"]
    texts = {c["text"] for c in quantities}

    assert "42 CUSTOMERS" in texts
    assert any("42%" in text for text in texts)
    assert any("3X" in text for text in texts)
    assert all(len(c["words"]) >= 2 for c in quantities)


@pytest.mark.parametrize(
    ("spoken", "expected", "accent"),
    [
        ("ROI −10%", "ROI −10%", "−10%"),
        ("ROI .5%", "ROI .5%", ".5%"),
        ("“-.50%,” growth", "-.50% GROWTH", "-.50%"),
        ("(+3.25x!) speed", "+3.25X SPEED", "+3.25x"),
        ("−$1,200.50 dollars.", "−$1,200.50 DOLLARS", "−$1,200.50"),
        ("≥10 days", "≥10 DAYS", "≥10"),
        ("<3 hours", "<3 HOURS", "<3"),
        ("Temperature −4.5°C.", "TEMPERATURE −4.5°C", "−4.5°C"),
        ("ROI − 10%", "ROI − 10%", "10%"),
        ("10+ hours", "10+ HOURS", "10+"),
        ("-.05 mW", "-.05 mW", "-.05"),
        ("Power +2.5mW.", "POWER +2.5mW", "+2.5mW"),
        ("10 degrees Fahrenheit.", "10 DEGREES FAHRENHEIT", "10"),
        ("−5 ° C", "−5 ° C", "−5"),
        ("−5° F", "−5° F", "−5°"),
        ("− 2.50 €", "− 2.50 €", "2.50"),
        ("− $ 2.50", "− $ 2.50", "2.50"),
        ("(− 10 %).", "− 10 %", "10"),
        ("“− .5 percent.”", "− .5 PERCENT", ".5"),
        ("− 10 percent", "− 10 PERCENT", "10"),
        ("minus .5 minutes", "MINUS .5 MINUTES", ".5"),
        ("not 10 percent", "NOT 10 PERCENT", "10"),
        ("+2.50 %", "+2.50 %", "+2.50"),
        ("twenty five hours", "TWENTY FIVE HOURS", "twenty"),
    ],
)
def test_emphasis_preserves_the_quantity(spoken, expected, accent):
    from rushes.stages.captions import build_emphasis_subs, emphasis_candidates, select_emphasis

    source = words(spoken)
    [card] = select_emphasis(emphasis_candidates(source), runtime=10)
    assert card["text"] == expected
    assert card["rule"] == "quantity" and card["accent"] == accent
    assert card["words"][card["accent_i"]][2] == accent
    assert (card["i0"], card["i1"], card["t0"]) == (0, len(source) - 1, source[0][0])
    assert expected in card["reason"]
    [event] = build_emphasis_subs([card], _cfg(), 1920, 1080)
    assert event.plaintext == expected


@pytest.mark.parametrize(
    ("spoken", "changed"),
    [
        ("ROI −10%", "ROI 10%"),
        ("ROI .5%", "ROI 5%"),
        ("4.5 minutes", "45 minutes"),
        ("€10 each", "$10 each"),
        ("10% growth", "10 growth"),
        ("minus 10 percent", "10 percent"),
        ("saved 10 hours", "saved 10"),
    ],
)
def test_emphasis_echo_cannot_change_a_quantity(spoken, changed):
    from rushes.stages.captions import exact_emphasis_echo

    source = words(spoken + ".")
    assert exact_emphasis_echo(source, spoken.upper()) == source
    assert exact_emphasis_echo(source, changed) is None


@pytest.mark.parametrize(
    "spoken",
    [
        "two hundred thirty five percent",
        "one hundred and five hours",
        "almost twenty five hours",
        "up to 10 dollars",
        "5 - 7 days",
        "1 . 5 percent",
        "ROI − . 5%",
        "−10 dollars per hour",
    ],
)
def test_emphasis_skips_quantities_that_do_not_fit(spoken):
    from rushes.stages.captions import emphasis_candidates

    dropped = []
    assert not emphasis_candidates(words(spoken), topic_terms=["five", "10"], salience=["twenty", "dollars"], dropped=dropped)
    assert dropped


def test_emphasis_echo_keeps_the_case_of_unit_symbols():
    from rushes.stages.captions import exact_emphasis_echo

    source = words("10 mW")
    assert exact_emphasis_echo(source, "10 mW") == source
    assert exact_emphasis_echo(source, "10 MW") is None


def test_non_numeric_emphasis_still_trims_punctuation_and_matches_review_text():
    from rushes.stages.captions import emphasis_candidates, exact_emphasis_echo

    source = words("Best - trade-off!")
    assert emphasis_candidates(source)[0]["text"] == "BEST TRADE-OFF"
    assert exact_emphasis_echo(source, "BEST TRADEOFF") == source
    assert emphasis_candidates(words("Best min."))[0]["text"] == "BEST MIN"


def test_emphasis_keeps_the_priority_of_existing_quantity_cards():
    from rushes.stages.captions import emphasis_candidates, select_emphasis

    [card] = select_emphasis(emphasis_candidates(words("10 kg and 20 percent")), runtime=10)
    assert card["text"] == "20 PERCENT"


def test_always_on_phrase_variants_normalise_before_selection_and_junk_numbers_are_dropped():
    from rushes.stages.captions import emphasis_candidates

    for phrase in ("24 -7,", "24-7", "24 7", "twenty four seven"):
        dropped = []
        got = emphasis_candidates(words(phrase), dropped=dropped)
        assert any(c["text"] == "24/7" and c["rule"] == "quantity" for c in got), (phrase, got, dropped)
    dropped = []
    assert emphasis_candidates(words("24,"), dropped=dropped) == []
    assert dropped == [{"text": "24", "reason": "bare number is not a usable quantity"}]
    assert any(c["text"] == "20 AGENTS" for c in emphasis_candidates(words("20 agents")))


def test_salience_reasons_make_key_term_candidates():
    from rushes.stages.captions import emphasis_candidates

    ws = words("A careful rollout prevents regressions later.")
    got = emphasis_candidates(ws, salience=[{"term": "rollout", "reason": "central recommendation"}])
    [card] = [c for c in got if c["rule"] == "salience"]
    assert "central recommendation" in card["reason"] and "ROLLOUT" in card["text"]


def test_plan_salience_cues_make_key_term_candidates():
    from rushes.stages.captions import emphasis_candidates

    ws = words("But it turns out the rollout works")
    got = emphasis_candidates(
        ws,
        salience=[{"id": 4, "score": 0.7, "reason": "turn", "cues": ["turns out"], "source": "rules"}],
    )
    assert any(c["rule"] == "salience" and c["accent"] == "turns" and c["reason"] == "salience: turn" for c in got)


def test_density_spacing_and_card_blockers_are_deterministic():
    from rushes.stages.captions import select_emphasis

    candidates = [
        {
            "t0": float(t),
            "t1": float(t) + 1.2,
            "score": 100 - i,
            "text": f"CARD {i}",
            "words": words(f"card {i}", start=float(t)),
        }
        for i, t in enumerate((2, 15, 25, 48, 72, 96, 119))
    ]
    blockers = [{"out0": 45.0, "out1": 55.0, "owner": "graphics", "kind": "chapter-card"}]
    picked = select_emphasis(candidates, runtime=120.0, blockers=blockers)

    assert len(picked) <= 4  # about two per minute
    assert all(b["t0"] - a["t0"] >= 20 for a, b in zip(picked, picked[1:]))
    assert not any(c["t0"] < 55 and c["t1"] > 45 for c in picked)
    assert select_emphasis(candidates, runtime=120.0, blockers=blockers) == picked
    assert any(c["t0"] == 48 for c in select_emphasis(candidates, runtime=120.0, blockers=blockers, allow_cards=True))


def test_layout_face_beat_blocks_emphasis_when_emphasis_overlays_is_true():
    from rushes.stages.captions import select_emphasis

    candidate = {
        "t0": 5.0,
        "t1": 6.2,
        "score": 100,
        "text": "42 PERCENT",
        "words": words("42 percent", start=5.0),
    }
    face_beat = {
        "out0": 4.0,
        "out1": 8.0,
        "owner": "layout",
        "kind": "face",
        "layer": "base",
    }

    assert select_emphasis([candidate], runtime=10.0, blockers=[face_beat], allow_cards=True) == []


def test_layout_face_mapping_replaces_main_track_with_camera_track():
    import pytest

    from rushes.stages.captions import layout_faces
    from rushes.timeline import from_dicts

    pieces = from_dicts(
        [{"rush": "main", "src0": 0.0, "src1": 3.0, "out0": 0.0, "out1": 3.0, "f0": 0, "f1": 90}],
        30.0,
    )
    main_box = [0.1, 0.7, 0.2, 0.2]
    cam_box = [0.6, 0.1, 0.2, 0.2]
    analysis = {
        "rushes": {
            "main": {"faces": [{"t": 1.0, "box": main_box}, {"t": 2.0, "box": main_box}]},
            "cam": {"faces": [{"t": 1.0, "box": cam_box}, {"t": 2.0, "box": cam_box}]},
        }
    }
    layout = {
        "appearances": [{"out0": 0.5, "out1": 1.5}],
        "crop": [0, 0, 100, 100],
        "cam_size": [100, 100],
    }

    samples = layout_faces(analysis, pieces, layout)["samples"]
    assert [sample["t"] for sample in samples] == [1.0, 2.0]
    assert samples[0]["box"] == pytest.approx(cam_box)
    assert samples[1]["box"] == pytest.approx(main_box)


def test_exact_echo_validation_accepts_only_a_two_or_three_word_spoken_substring():
    from rushes.stages.captions import exact_emphasis_echo

    ws = words("This is the biggest change today.")
    assert exact_emphasis_echo(ws, "THE BIGGEST") == ws[2:4]
    assert exact_emphasis_echo(ws, "biggest change today") == ws[3:6]
    assert exact_emphasis_echo(ws, "a bigger change") is None
    assert exact_emphasis_echo(ws, "is the biggest change") is None


def test_timing_starts_on_first_spoken_word_and_holds_in_range():
    from rushes.stages.captions import emphasis_candidates, select_emphasis

    ws = words("This reached 42 percent today.", start=7.25)
    [card] = [c for c in emphasis_candidates(ws) if c["rule"] == "quantity"]
    [picked] = select_emphasis([card], runtime=20.0)
    assert picked["t0"] == ws[2][0]
    assert 1.0 <= picked["t1"] - picked["t0"] <= 2.8


def _cfg(**captions):
    return {
        "captions": {
            "size": 0.05,
            "position": 0.915,
            "emphasis_build": False,
            **captions,
        },
        "brand": {"accent_color": "#12AB34", "text_color": "#FFFFFF"},
    }


def test_emphasis_render_is_uppercase_opaque_backed_and_accents_exactly_one_keyword():
    from rushes.stages.captions import build_emphasis_subs, emphasis_candidates

    ws = words("We reached 42 percent today.")
    [card] = [c for c in emphasis_candidates(ws) if c["rule"] == "quantity"]
    subs = build_emphasis_subs([card], _cfg(), 1920, 1080)
    [event] = list(subs)
    style = subs.styles["Emphasis"]

    assert style.bold and style.borderstyle == 3 and style.outline >= 4 and style.outlinecolor.a == 0
    assert "42 PERCENT" not in event.text  # one word is wrapped in an ASS colour override
    assert event.text.count("\\1c&H0034AB12&") == 1
    assert "42" in event.text and "PERCENT" in event.text
    assert event.start == round(card["t0"] * 1000)
    assert "\\fad(100,100)" in event.text


def test_emphasis_render_uses_contrasting_fallback_accent_without_a_brand_colour():
    from rushes.stages.captions import build_emphasis_subs, emphasis_candidates

    ws = words("We reached 42 percent today.")
    [card] = [c for c in emphasis_candidates(ws) if c["rule"] == "quantity"]
    cfg = _cfg()
    cfg["brand"].pop("accent_color")
    [event] = list(build_emphasis_subs([card], cfg, 1920, 1080))

    assert event.text.count("\\1c&H004DD3FF&") == 1
    assert "\\1c&H00FFFFFF&" in event.text


def test_word_build_adds_one_exact_spoken_word_at_a_time():
    from rushes.stages.captions import build_emphasis_subs, emphasis_candidates

    ws = words("The biggest change arrived.")
    [card] = [c for c in emphasis_candidates(ws) if c["rule"] == "superlative"]
    events = list(build_emphasis_subs([card], _cfg(emphasis_build=True), 1920, 1080))
    assert len(events) == 2
    assert "THE" in events[0].text and "BIGGEST" not in events[0].text
    assert "THE" in events[1].text and "BIGGEST" in events[1].text
    assert events[1].start == round(ws[1][0] * 1000)


def test_emphasis_reject_is_a_veto_and_reason_reaches_review_pack():
    from rushes.review_pack import pack
    from rushes.stages.captions import apply_emphasis_vetoes, emphasis_candidates

    source = [
        {"i": i, "w": w[2], "t0": w[0] + 10.0, "t1": w[1] + 10.0} for i, w in enumerate(words("We reached 42 percent today."))
    ]
    ow = words("We reached 42 percent today.")
    [card] = [c for c in emphasis_candidates(ow) if c["rule"] == "quantity"]
    card["w0"], card["w1"] = 2, 3
    kept = apply_emphasis_vetoes([card], source, [])
    assert kept == [card]
    assert apply_emphasis_vetoes([card], source, [{"t": source[2]["t0"], "hide": True}]) == []

    edl = {
        "fps": 30.0,
        "runtime": 3.0,
        "pieces": [{"rush": "main", "src0": 10.0, "src1": 13.0, "out0": 0.0, "out1": 3.0, "f0": 0, "f1": 90}],
    }
    cue = {k: card[k] for k in ("t0", "t1", "text", "w0", "w1", "reason")}
    review = pack(edl, words=source, cues=[cue])
    assert review["captions"][0]["reason"] == card["reason"]


def test_running_renderer_is_byte_identical_when_mode_is_explicit():
    from rushes.stages.captions import build_subs

    chunks = [words("Running captions stay unchanged.")]
    base = {
        "style": "clean",
        "max_chars": 32,
        "lines": 1,
        "size": 0.05,
        "position": 0.915,
        "outline": 0.05,
        "bold": True,
        "shadow": 0.06,
    }
    a = build_subs(copy.deepcopy(chunks), _cfg(**base), 1920, 1080).to_string("ass")
    b = build_subs(copy.deepcopy(chunks), _cfg(mode="running", **base), 1920, 1080).to_string("ass")
    assert a == b


@pytest.mark.parametrize("salience", [None, "null", "3"])
def test_stage_writes_sparse_cues_and_blocks_layout_face_beat(tmp_path, salience):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.captions import captions
    from rushes.stages.render import load_overlays

    take, out = tmp_path / "take", tmp_path / "out"
    take.mkdir()
    prof = load(
        "talking-head",
        hardware="cpu",
        overrides=[
            'captions.mode="emphasis"',
            'transcribe.language="en"',
            "captions.emphasis_overlays=true",
            "render.width=640",
            "render.height=360",
        ],
    )
    ctx = Ctx(take=take, outdir=out, profile=prof)
    ctx.stage = "captions"
    if salience is not None:
        ctx.w("salience.json").write_text(salience, encoding="utf-8")
    source = []
    for text, start in (("We saved 42 percent.", 1.0), ("I think this works.", 25.0), ("The biggest change.", 50.0)):
        source += [{"i": len(source) + i, "w": w[2], "t0": w[0], "t1": w[1]} for i, w in enumerate(words(text, start=start))]
    write_artifact(ctx.w("words.json"), "words", source)
    write_artifact(
        ctx.w("edl.json"),
        "edl",
        {
            "engine": "words",
            "fps": 30.0,
            "out_fps": 30.0,
            "source": "fixture.mp4",
            "pieces": [{"rush": "main", "src0": 0.0, "src1": 60.0, "out0": 0.0, "out1": 60.0, "f0": 0, "f1": 1800}],
            "runtime": 60.0,
            "source_duration": 60.0,
            "cut_sentences": [],
            "kept_sentences": [],
            "chapters": [],
            "reject": [],
            "warnings": [],
        },
    )
    write_artifact(
        ctx.w("layout.json"),
        "layout",
        {
            "timeline": [
                {"layout": "face", "f0": 0, "f1": 150, "out0": 0.0, "out1": 5.0},
                {"layout": "screen", "f0": 150, "f1": 1800, "out0": 5.0, "out1": 60.0},
            ],
            "appearances": [
                {
                    "id": "layout:fixture",
                    "key": ["face", 0],
                    "f0": 0,
                    "f1": 150,
                    "out0": 0.0,
                    "out1": 5.0,
                    "src": 1.0,
                    "reason": "fixture face beat",
                }
            ],
        },
    )

    captions(ctx)
    report = read_artifact(ctx.w("captions.json"), "captions")
    manifest = read_artifact(ctx.w("overlays") / "captions.json", "overlays")
    assert report["mode"] == "emphasis" and len(report["cues"]) == 2
    assert all(c["t0"] == c["word_t0"] and c["reason"] for c in report["cues"])
    assert len(manifest["overlays"]) == 2
    assert all(o["layer"] == "caption" and o["clip"] is None for o in manifest["overlays"])
    assert load_overlays(ctx) == []  # libass draws these; render must not ask for a clip
    ass = ctx.w("captions.ass").read_text()
    assert "42" not in ass and "BIGGEST" in ass and "THINK" in ass


@pytest.mark.parametrize("place", ["auto", "band"])
def test_emphasis_stage_places_cards_clear_of_floating_overlays(tmp_path, place):
    """``auto``: the card steps clear of the overlay. ``band`` (the default): the card keeps its one baseline, the
    intruding overlay is reported (qa gate caption_band fails it) and the band is recorded."""
    from rushes import overlays
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.captions import captions

    take, out = tmp_path / "take", tmp_path / "out"
    take.mkdir()
    prof = load(
        "talking-head",
        hardware="cpu",
        overrides=[
            'captions.mode="emphasis"',
            'transcribe.language="en"',
            "captions.emphasis_min_gap=0",
            f'captions.place="{place}"',
            "render.width=640",
            "render.height=360",
        ],
    )
    prof.values["camoverlay.enabled"] = True
    ctx = Ctx(take=take, outdir=out, profile=prof)
    source = [{"i": i, "w": w[2], "t0": w[0], "t1": w[1]} for i, w in enumerate(words("We saved 42 percent.", start=1.0))]
    write_artifact(ctx.w("words.json"), "words", source)
    write_artifact(
        ctx.w("edl.json"),
        "edl",
        {
            "engine": "words",
            "fps": 30.0,
            "out_fps": 30.0,
            "source": "fixture.mp4",
            "pieces": [{"rush": "main", "src0": 0.0, "src1": 10.0, "out0": 0.0, "out1": 10.0, "f0": 0, "f1": 300}],
            "runtime": 10.0,
            "source_duration": 10.0,
            "cut_sentences": [],
            "kept_sentences": [],
            "chapters": [],
            "reject": [],
            "warnings": [],
        },
    )
    ctx.stage = "camoverlay"
    overlays.register(ctx, "cam-1", "camera", 0.0, 10.0, (0.0, 0.75, 1.0, 0.25), None, 10)
    ctx.stage = "captions"

    captions(ctx)

    placement = read_artifact(ctx.w("captions.json"), "captions")["placement"]
    [card] = placement["cues"]
    assert f"\\pos(320,{int(card['baseline'] * 360)})" in ctx.w("captions.ass").read_text()
    if place == "band":
        assert placement["lifted"] == 0 and card["baseline"] == placement["band"]["baseline"] == 0.86
        assert card.get("warning") and placement["warnings"]
        return
    assert "band" not in placement
    assert placement["lifted"] == 1 and card["baseline"] < 0.75
    assert card["box"][1] + card["box"][3] <= 0.75


def test_off_mode_removes_platform_caption_tracks(ctx_factory):
    import pysubs2

    from rushes.artifacts import read_artifact
    from rushes.stages.captions import _empty_captions

    ctx = ctx_factory()
    ctx.o("captions.srt").write_text("stale")
    ctx.o("captions.vtt").write_text("stale")
    _empty_captions(ctx, {"srt": True, "vtt": True})
    assert list(pysubs2.load(str(ctx.w("captions.ass")))) == []
    assert not ctx.o("captions.srt").exists() and not ctx.o("captions.vtt").exists()
    report = read_artifact(ctx.w("captions.json"), "captions")
    assert report["mode"] == "off" and report["cues"] == []


def test_a_card_never_ends_on_a_function_word():
    from rushes.stages.captions import emphasis_candidates

    words = [[0.0, 0.3, "runs"], [0.4, 0.9, "thousands"], [0.9, 1.0, "of"], [1.0, 1.5, "tasks"], [1.6, 1.9, "daily"]]
    found = emphasis_candidates(words, ["thousands"])
    assert [c["text"] for c in found] == ["THOUSANDS OF TASKS"]
    assert emphasis_candidates(words[1:3], ["thousands"]) == []


def test_the_complete_card_stands_for_a_second_and_its_letters_are_sharp():
    from rushes.stages.captions import build_emphasis_subs, emphasis_candidates, select_emphasis

    words = [[1.0, 1.4, "seven"], [2.0, 2.2, "agents"]]
    card = emphasis_candidates(words)[0]
    assert card["t1"] >= 2.0 + 1.0
    chosen = select_emphasis([card], 60.0)
    assert chosen[0]["t1"] == card["t1"]
    cfg = {"captions": {"emphasis_build": True}, "brand": {}}
    subs = build_emphasis_subs(chosen, cfg, 3840, 2160)
    assert subs and not any("\\blur" in e.text for e in subs)
