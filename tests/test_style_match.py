"""Style match: measurable house-style targets (style.targets) scored against a run's review pack."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes import profiles as P
from rushes import style_match as sm
from rushes.schema import SPEC


def _pack(**extra) -> dict:
    """A 60 s edit: 4 kept pieces of 15 s, 2 punch-ins and a cut cover, one 6 s B-roll span, 2 cards, 3 SFX, music
    over the first 30 s and 4 caption cues of 3, 3, 4 and 2 words."""
    p = {
        "runtime": 60.0,
        "cuts": [{"out0": 15.0 * i, "out1": 15.0 * (i + 1)} for i in range(4)],
        "moves": [{"kind": "punch-in"}, {"kind": "push-in"}, {"kind": "cut-cover"}],
        "broll": [{"out0": 10.0, "out1": 16.0}],
        "graphics": [{"kind": "title_card"}, {"kind": "lower_third"}],
        "sound": [{"kind": "sfx"}] * 3 + [{"kind": "music", "choice": "bed.mp3", "out0": 0.0, "out1": 30.0}],
        "captions": [{"text": "one two three"}, {"text": "four five six"}, {"text": "a b c d"}, {"text": "x y"}],
        "missing": [],
    }
    return p | extra


def test_measure_reads_every_metric_from_the_pack():
    m = sm.measure(_pack())
    assert m == {
        "runtime_s": 60.0,
        "cuts_per_min": 3.0,
        "mean_piece_s": 15.0,
        "zooms_per_min": 2.0,  # the cut cover is not a zoom
        "broll_per_min": 1.0,
        "broll_share": 0.1,
        "graphics_per_min": 2.0,
        "sfx_per_min": 3.0,
        "music_share": 0.5,
        "caption_words_per_cue": 3.0,
        "median_piece_s": 15.0,
        "lower_thirds_per_min": 1.0,
        "chapters_per_10min": 0.0,  # the EDL holds the chapters: none is a count, not a gap
        "face_share": None,  # no layout face beats in this pack
        "trim_share": None,  # no trims.json among the inputs
        "caption_chars_per_line": 9.0,  # 13, 13, 7 and 3 characters
    }
    assert set(m) == set(sm.METRICS)


def test_measure_the_finer_metrics_on_a_hand_built_pack():
    p = {
        "runtime": 120.0,
        "cuts": [{"out0": 0.0, "out1": 10.0}, {"out0": 10.0, "out1": 30.0}, {"out0": 30.0, "out1": 60.0}]
        + [{"out0": 60.0, "out1": 120.0}],  # 10, 20, 30, 60 s: median 25
        "graphics": [{"kind": "lower_third"}, {"kind": "lower_third"}, {"kind": "title_card"}],
        "chapters": [{"t": 0.0}, {"t": 40.0}, {"t": 80.0}],
        "layout": [{"kind": "face", "out0": 0.0, "out1": 12.0}, {"kind": "face", "out0": 30.0, "out1": 42.0}],
        "trims": [{"action": "cut"}] * 3 + [{"action": "keep"}],
        "captions": [{"text": "ab cd\nefg"}, {"text": "hello"}],
        "inputs": ["work/edl.json", "work/trims.json"],
        "missing": [],
    }
    m = sm.measure(p)
    assert m["median_piece_s"] == 25.0 and m["lower_thirds_per_min"] == 1.0 and m["chapters_per_10min"] == 15.0
    assert m["face_share"] == 0.2 and m["trim_share"] == 1.5 and m["caption_chars_per_line"] == pytest.approx(4.333, abs=1e-3)
    gone = sm.measure({**p, "missing": ["work/graphics.json (no graphics)"], "inputs": ["work/edl.json"], "trims": []})
    assert gone["lower_thirds_per_min"] is None and gone["trim_share"] is None
    assert sm.measure({**p, "layout": [{**b, "stale": True} for b in p["layout"]]})["face_share"] is None


def test_measure_leaves_out_what_the_pack_cannot_tell():
    p = _pack(captions=[], missing=["work/graphics.json (no graphics)", "work/captions.json (no caption cues)"])
    m = sm.measure(p)
    assert m["graphics_per_min"] is None and m["caption_words_per_cue"] is None
    assert m["cuts_per_min"] == 3.0
    assert set(sm.measure({"runtime": 0}).values()) == {None}


def test_music_set_to_none_is_no_music():
    p = _pack(sound=[{"kind": "music", "choice": "none", "out0": 0.0, "out1": 60.0}])
    assert sm.measure(p)["music_share"] == 0.0


def test_absent_moves_broll_and_sfx_count_as_none():
    m = sm.measure({"runtime": 30.0, "cuts": [{"out0": 0.0, "out1": 30.0}]})
    assert m["zooms_per_min"] == 0.0 and m["broll_per_min"] == 0.0 and m["sfx_per_min"] == 0.0
    assert m["cuts_per_min"] == 0.0 and m["mean_piece_s"] == 30.0


@pytest.mark.parametrize(
    ("measured", "want"),
    [(10.0, 1.0), (11.0, 1.0), (9.0, 1.0), (12.0, 0.5), (8.0, 0.5), (13.0, 0.0), (20.0, 0.0), (0.0, 0.0)],
)
def test_target_score_is_flat_inside_the_tolerance_then_falls_to_zero_at_three(measured, want):
    assert sm.target_score(measured, 10.0, 1.0) == pytest.approx(want)


def test_zero_tolerance_scores_only_an_exact_hit():
    assert sm.target_score(3.0, 3.0, 0.0) == 1.0
    assert sm.target_score(3.01, 3.0, 0.0) == 0.0


def test_score_is_the_weighted_mean_and_says_which_way_to_go():
    targets = {
        "cuts_per_min": {"value": 3.0, "tolerance": 0.5},  # hit: 1.0
        "zooms_per_min": {"value": 4.0, "tolerance": 1.0, "weight": 3.0},  # 2 measured, 2 off: 0.5, too low
        "caption_words_per_cue": {"value": 3.0},  # default tolerance 0.45, hit
    }
    r = sm.score(_pack(), targets)
    assert r["score"] == pytest.approx(100 * (1.0 + 3 * 0.5 + 1.0) / 5)
    rows = {x["metric"]: x for x in r["targets"]}
    assert rows["zooms_per_min"]["direction"] == "higher" and rows["zooms_per_min"]["error"] == -2.0
    assert "moves.max_per_min" in rows["zooms_per_min"]["keys"]
    assert rows["cuts_per_min"]["direction"] is None and rows["cuts_per_min"]["score"] == 1.0
    assert rows["caption_words_per_cue"]["tolerance"] == pytest.approx(0.45)
    assert r["unmeasured"] == []


def test_too_many_is_direction_lower():
    r = sm.score(_pack(), {"sfx_per_min": {"value": 1.0, "tolerance": 0.5}})
    assert r["targets"][0]["direction"] == "lower" and r["score"] == 0.0


def test_unmeasured_targets_are_listed_and_left_out_of_the_score():
    p = _pack(missing=["work/graphics.json (no graphics)"])
    r = sm.score(p, {"graphics_per_min": {"value": 1.0}, "cuts_per_min": {"value": 3.0}})
    assert r["unmeasured"] == ["graphics_per_min"] and r["score"] == 100.0
    only = sm.score(p, {"graphics_per_min": {"value": 1.0}})
    assert only["score"] is None and "not measured" in sm.text_report(only)


def test_no_targets_scores_nothing_and_says_how_to_add_them():
    r = sm.score(_pack(), {})
    assert r["score"] is None and r["targets"] == []
    assert "no style.targets" in sm.text_report(r)


def test_unknown_metric_is_an_error():
    with pytest.raises(ValueError, match="unknown metric"):
        sm.score(_pack(), {"cut_per_min": {"value": 3.0}})


def test_score_is_deterministic():
    t = {"cuts_per_min": {"value": 5.0}, "broll_share": {"value": 0.2, "tolerance": 0.05}}
    assert json.dumps(sm.score(_pack(), t), sort_keys=True) == json.dumps(sm.score(_pack(), t), sort_keys=True)


def test_text_report_names_the_keys_to_adjust():
    r = sm.score(_pack(), {"zooms_per_min": {"value": 6.0, "tolerance": 1.0}})
    txt = sm.text_report(r)
    assert "zooms_per_min: 2 (target 6 +/- 1) too low" in txt and "moves.max_per_min" in txt


# ------------------------------------------------------------------------------------------------ profile
def test_schema_lists_exactly_the_measured_metrics():
    from rushes.schema import STYLE_METRICS

    assert STYLE_METRICS == list(sm.METRICS)


def test_every_metric_moves_with_real_profile_keys():
    for name, (_what, keys) in sm.METRICS.items():
        for k in keys:
            sec, key = k.split(".", 1)
            assert key in SPEC[sec], f"{name}: {k} is not a profile key"


def _profile(tmp_path, body: str) -> P.Profile:
    (tmp_path / "house.toml").write_text('extends = "talking-head"\n' + body)
    return P.load(str(tmp_path / "house.toml"), validate_it=False)


def test_profile_targets_load_as_one_table_and_validate(tmp_path):
    prof = _profile(tmp_path, "[style.targets]\ncuts_per_min = { value = 9, tolerance = 1.5 }\nmusic_share = { value = 0.8 }\n")
    assert P.validate(prof) == []
    assert prof.get("style.targets") == {"cuts_per_min": {"value": 9, "tolerance": 1.5}, "music_share": {"value": 0.8}}


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ("cut_per_min = { value = 9 }\n", "style.targets"),
        ("cuts_per_min = { tolerance = 1 }\n", "value"),
        ("cuts_per_min = { value = -1 }\n", "minimum"),
        ("cuts_per_min = { value = 9, tol = 1 }\n", "tol"),
    ],
)
def test_bad_targets_are_profile_errors(tmp_path, body, needle):
    errs = P.validate(_profile(tmp_path, "[style.targets]\n" + body))
    assert errs and any(needle in e for e in errs), errs


def test_builtin_profiles_set_no_targets():
    assert P.load("talking-head").get("style.targets") == {}


# ------------------------------------------------------------------------------------------------ CLI
def _run_with_edl(run):
    from rushes.artifacts import write_artifact
    from rushes.stages.cut import place

    pieces = place([{"src0": 1.0, "src1": 21.0, "sids": []}, {"src0": 30.0, "src1": 50.0, "sids": []}], 30.0)
    w = run / "work"
    w.mkdir(parents=True)
    edl = {"fps": 30.0, "out_fps": 30.0, "engine": "silence", "source": "t.mp4", "pieces": pieces, "runtime": 40.0}
    edl |= {"source_duration": 60.0, "cut_sentences": [], "kept_sentences": [], "chapters": [], "reject": [], "warnings": []}
    write_artifact(w / "edl.json", "edl", edl)


def test_style_match_cli_json(tmp_path, capsys):
    from rushes.cli import main

    take, run = tmp_path / "take", tmp_path / "run"
    take.mkdir()
    _run_with_edl(run)
    rc = main(
        [
            "style-match",
            str(take),
            "--out",
            str(run),
            "--json",
            "--set",
            "style.targets={cuts_per_min = {value = 1.5, tolerance = 0.1}, graphics_per_min = {value = 1}}",
        ]
    )
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and env["ok"] and env["command"] == "style-match"
    d = env["data"]
    rows = {r["metric"]: r for r in d["targets"]}
    assert rows["cuts_per_min"]["measured"] == pytest.approx(1.5) and rows["cuts_per_min"]["score"] == 1.0
    assert d["unmeasured"] == ["graphics_per_min"] and d["score"] == 100.0
    assert Path(d["pack"]).as_posix().endswith("work/draft/review.json") and d["profile"] == "talking-head"


def test_style_match_cli_text_without_targets(tmp_path, capsys):
    from rushes.cli import main

    take, run = tmp_path / "take", tmp_path / "run"
    take.mkdir()
    _run_with_edl(run)
    assert main(["style-match", str(take), "--out", str(run)]) == 0
    assert "no style.targets" in capsys.readouterr().out


def test_contract_lists_style_match():
    from rushes.cli import build_parser
    from rushes.contract import contract

    c = contract(build_parser())["commands"]["style-match"]
    assert {"--json", "--out", "--profile", "--set"} <= set(c["flags"]) and c["positionals"] == ["take"]


@pytest.mark.parametrize(
    "audio,share",
    [
        ({"stages": {"music": {"file": "song.wav"}}}, 1),
        ({"generated_music": {"generated": True}}, 1),
        ({"generated_music": {"generated": False}}, 0),
        ({"steps": ["music bed song.wav, ducked, fading out 39-40 s under the held tail"]}, 1),
    ],
)
def test_full_length_music_in_review_pack(tmp_path, audio, share):
    from rushes import review_pack
    from rushes.artifacts import write_artifact

    _run_with_edl(tmp_path)
    write_artifact(tmp_path / "work/audio.json", "audio", {"steps": [], "gates": {}, "pass": True} | audio)
    assert sm.measure(review_pack.build(tmp_path))["music_share"] == share


@pytest.mark.parametrize(
    "section,index,metrics",
    [
        ("moves", 0, ["zooms_per_min"]),
        ("graphics", 0, ["graphics_per_min", "lower_thirds_per_min"]),
        ("broll", 0, ["broll_per_min", "broll_share"]),
        ("captions", 0, ["caption_chars_per_line", "caption_words_per_cue"]),
        ("sound", 0, ["sfx_per_min"]),
        ("sound", -1, ["music_share"]),
    ],
)
def test_stale_section_is_unmeasured(section, index, metrics):
    pack = _pack()
    pack[section][index]["stale"] = True
    result = sm.score(pack, {k: {"value": v} for k, v in sm.measure(_pack()).items() if v is not None})
    assert result["unmeasured"] == metrics
    assert result["score"] == 100
