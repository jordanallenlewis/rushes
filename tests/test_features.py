"""out/features.json: the deterministic "features used" summary, and the profile's qa.expect_features check."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from rushes import features as F
from rushes.artifacts import SCHEMA_DIR, read_artifact, write_artifact


@pytest.fixture(autouse=True)
def _partial_artifacts(monkeypatch):
    """The synthetic artifacts hold only the fields the summary reads: not validated on write or read here; the
    summary itself is checked against its schema with ``_valid``."""
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "0")


def _valid(doc: dict) -> None:
    jsonschema.validate(doc, json.loads((SCHEMA_DIR / "features.json").read_text()))


def _write(out: Path, rel: str, name: str, doc: dict | list) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    write_artifact(p, name, doc)


def _rich_run(out: Path) -> None:
    """A run folder with synthetic artifacts: every feature fires at least once."""
    mv = lambda i, kind: {"id": f"m{i}", "kind": kind, "piece": 0, "out0": i, "out1": i + 1, "f0": i, "f1": i + 1}  # noqa: E731
    kinds = ["push-in", "punch-in", "push-in", "ken-burns", "cut-cover", "push-in"]
    _write(out, "work/moves.json", "moves", {"moves": [mv(i, k) for i, k in enumerate(kinds)], "dissolves": [{"f": 10}]})
    _write(out, "work/camoverlay.json", "camoverlay", {"overlays": [{"id": "c0"}, {"id": "c1"}], "dissolves": [{"f": 3}]})
    _write(
        out, "work/broll.json", "broll", {"spans": [{"id": "b0", "kind": "footage"}, {"id": "b1", "kind": "data"}, {"id": "b2"}]}
    )
    _write(out, "work/cards.json", "cards", {"cards": [{"id": "k0"}], "dropped": []})
    cue = lambda kind: {"id": kind, "kind": kind, "template": f"{kind}/clean"}  # noqa: E731
    _write(
        out,
        "work/graphics.json",
        "graphics",
        {"engine": "x", "reason": None, "cues": [cue("lower-third"), cue("stat"), cue("stat")]},
    )
    _write(out, "work/overlays/chapterstrip.json", "overlays", {"owner": "chapterstrip", "overlays": [{"id": "s0"}]})
    tl = [{"layout": "face"}, {"layout": "screen"}, {"layout": "face"}, {"layout": "screen"}]
    _write(out, "work/layout.json", "layout", {"reason": None, "mode": "auto", "timeline": tl, "appearances": [{"id": "a"}]})
    sound = {
        "decisions": [
            {"kind": "music", "section": "body", "chosen": "focus-drone"},
            {"kind": "music", "section": "outro", "chosen": "focus-drone"},
            {"kind": "music", "section": "intro", "chosen": None},
            {"kind": "ambience", "chosen": "roomtone"},
        ]
    }
    _write(out, "work/audio.json", "audio", {"sound": sound, "stages": {}})
    _write(out, "work/sfx.json", "sfx", {"events": [{"id": "s"}, {"id": "t"}], "skipped": [], "assets": []})
    cues = [{"t0": 0, "t1": 1, "text": "a"}, {"t0": 1, "t1": 2, "text": "b", "accent_i": 0}]
    _write(out, "work/captions.json", "captions", {"mode": "emphasis", "cues": cues})
    _write(
        out,
        "work/picture.json",
        "picture",
        {"layout": "single", "fit": "crop", "pre": ["hqdn3d=1.5:1.5:6:6", "eq=contrast=1.05"]},
    )
    _write(out, "work/matte.json", "matte", {"rush": "a.mp4", "reason": None, "pieces": {"0": {}}})
    _write(out, "work/skin.json", "skin", {"rush": None, "reason": "skin.enabled = false", "pieces": {}})
    _write(out, "work/bokeh.json", "bokeh", {"rush": "a.mp4", "reason": None, "pieces": {"0": {}}})
    _write(out, "work/edl.json", "edl", {"out_fps": 30.0, "lead_pad_s": 0.0, "chapters": [{"id": 0}, {"id": 1}]})
    master = {"captions_burned": True, "intro_frames": 15, "timeline_intro_frames": 0, "bumper_frames": 45, "tail_pad_frames": 10}
    _write(out, "out/master.json", "master", master)
    _write(out, "out/thumbnails.json", "thumbnails", [{"file": "t1.jpg"}, {"file": "t2.jpg"}])  # list artifacts: wrapped
    _write(out, "out/shorts.json", "shorts", [{"file": "s.mp4"}])
    _write(out, "work/titles.json", "titles", [{"title": "x"}])


def test_collect_counts_every_feature_from_the_artifacts(tmp_path):
    _rich_run(tmp_path)
    doc = F.collect(tmp_path)
    assert doc["schema"] == "rushes.features/1"
    assert doc["moves"] == {"cut-cover": 1, "ken-burns": 1, "punch-in": 1, "push-in": 3}
    assert doc["dissolves"] == 2
    assert doc["broll"] == {"inserts": 3, "footage": 2, "data": 1}
    assert doc["cards"] == 1
    assert doc["graphics"] == {"lower-third": 1, "stat": 2}
    assert doc["chapter_strip"] == 1 and doc["camoverlay"] == 2
    assert doc["layout"] == {"screen": 2, "appearances": 1}
    assert doc["music"] == {"bed": "focus-drone", "where": ["body", "outro"]}
    assert doc["ambience"] == "roomtone" and doc["sfx"] == 2
    assert doc["captions"] == {"mode": "emphasis", "cues": 2, "emphasis": 1, "burned": True}
    assert doc["picture"] == {"matte": True, "skin": False, "bokeh": True, "grade": True, "denoise": True, "pip": False}
    assert doc["intro"] is True and doc["outro"] is True  # 45 = 15 intro + 10 tail pad + 20 outro
    assert (doc["chapters"], doc["thumbnails"], doc["shorts"], doc["titles"]) == (2, 2, 1, 1)
    assert F.collect(tmp_path) == doc  # deterministic
    _valid(doc)


def test_collect_in_qa_never_reads_what_runs_after_qa(tmp_path):
    _rich_run(tmp_path)
    doc = F.collect(tmp_path, after_qa=False)
    assert (doc["thumbnails"], doc["shorts"], doc["titles"]) == (0, 0, 0)


def test_empty_run_folder_uses_nothing_and_validates(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")  # nothing to read: the write itself is validated
    doc = F.write(tmp_path, [])
    assert doc["moves"] == {} and doc["broll"]["inserts"] == 0 and doc["music"] == {"bed": None, "where": []}
    assert not doc["intro"] and not doc["outro"] and "expect" not in doc
    assert read_artifact(tmp_path / "out" / "features.json", "features") == doc


def test_lead_pad_and_tail_pad_are_not_an_intro_or_outro(tmp_path):
    _write(tmp_path, "work/edl.json", "edl", {"out_fps": 30.0, "lead_pad_s": 0.5, "chapters": []})
    _write(tmp_path, "out/master.json", "master", {"intro_frames": 15, "bumper_frames": 25, "tail_pad_frames": 10})
    doc = F.collect(tmp_path)
    assert doc["intro"] is False and doc["outro"] is False


def test_own_music_file_counts_as_a_bed(tmp_path):
    _write(tmp_path, "work/audio.json", "audio", {"stages": {"music": {"file": "/somewhere/bed.flac"}}})
    assert F.collect(tmp_path)["music"] == {"bed": "bed.flac", "where": ["all"]}


def test_unreadable_artifact_counts_as_unused(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "moves.json").write_text("{not json")
    assert F.collect(tmp_path)["moves"] == {}


def test_missing_checks_sections_paths_and_unknown_names(tmp_path):
    _rich_run(tmp_path)
    doc = F.collect(tmp_path)
    names = ["broll", "music", "graphics.stat", "moves.push-in", "picture.bokeh", "captions.emphasis", "intro"]
    assert F.missing(doc, names) == []
    gone = ["moves.screen-reframe", "picture.skin", "graphics.end-card", "nonsense", "music.where.x"]
    assert F.missing(doc, gone) == gone
    assert F.missing(doc, ["thumbnails", "picture.skin"], sections=F.AFTER_QA) == []
    assert "not a known feature" in F.message("nonsense") and F.KEY in F.message("nonsense")
    assert "'moves.screen-reframe'" in F.message("moves.screen-reframe") and F.KEY in F.message("moves.screen-reframe")
    assert F.expected(["broll", " broll ", "", "music"]) == ["broll", "music"]
    assert F.expected(None) == []


def test_write_records_the_expectation(tmp_path):
    _rich_run(tmp_path)
    doc = F.write(tmp_path, ["broll", "picture.skin", "shorts"])
    _valid(doc)
    assert doc["expect"] == {
        "key": "qa.expect_features",
        "expected": ["broll", "picture.skin", "shorts"],
        "missing": ["picture.skin"],
    }
    assert json.loads((tmp_path / "out" / "features.json").read_text())["expect"]["missing"] == ["picture.skin"]


# ------------------------------------------------------------------------------------------------ qa


def _qa_run(ctx_factory, **values):
    from rushes.stages.qa import QARun

    ctx = ctx_factory(**values)
    seen: list[tuple] = []
    ctx.events.notice = lambda kind, msg, **kw: seen.append((kind, msg, kw.get("fix")))  # type: ignore[method-assign]
    _rich_run(ctx.outdir)
    return QARun(ctx=ctx, Q=ctx.profile.section("qa"), master=ctx.o("master.mp4"), probe={}), seen


def test_qa_warns_on_a_missing_expected_feature(ctx_factory):
    from rushes.stages.qa import features_family

    r, seen = _qa_run(ctx_factory, **{"qa.expect_features": ["broll", "moves.screen-reframe", "shorts", "nonsense"]})
    features_family(r)
    assert r.gates["expect_features"] is False
    info = r.info["features"]
    assert info["missing"] == ["moves.screen-reframe", "nonsense"] and info["after_qa"] == ["shorts"]
    assert any("'moves.screen-reframe'" in n and "qa.expect_features" in n for n in r.notices), r.notices
    assert [s[0] for s in seen] == ["warning", "warning"] and "qa.expect_features" in seen[0][2]


def test_qa_passes_and_stays_quiet_when_every_expected_feature_is_used(ctx_factory):
    from rushes.stages.qa import features_family

    r, seen = _qa_run(ctx_factory, **{"qa.expect_features": ["broll", "music", "graphics.stat", "moves.push-in"]})
    features_family(r)
    assert r.gates["expect_features"] is True and not r.notices and not seen


def test_qa_without_expectations_adds_no_gate(ctx_factory):
    from rushes.stages.qa import features_family

    r, _ = _qa_run(ctx_factory)
    features_family(r)
    assert "expect_features" not in r.gates and "features" not in r.info


def test_expect_features_gate_has_a_plain_language_entry():
    from rushes.gatehelp import lookup

    assert lookup("expect_features") is not None


def test_profile_key_is_declared_with_an_empty_default():
    from rushes.profiles import load
    from rushes.schema import SPEC

    assert SPEC["qa"]["expect_features"][0] == "array"
    assert load("base").get("qa.expect_features") == []


# ------------------------------------------------------------------------------------------------ the run's end


def test_run_end_writes_features_only_when_qa_is_done(ctx_factory):
    from rushes.pipeline import mark, write_features

    ctx = ctx_factory(**{"qa.expect_features": ["broll", "picture.skin"]})
    _rich_run(ctx.outdir)
    mark(ctx, "qa", "failed")
    write_features(ctx)
    assert not ctx.o("features.json").exists()
    mark(ctx, "qa", "done")
    write_features(ctx)
    doc = read_artifact(ctx.o("features.json"), "features")
    assert doc["expect"]["missing"] == ["picture.skin"] and doc["broll"]["inserts"] == 3


@pytest.mark.e2e
def test_sample_run_writes_features_also_on_a_cached_re_run(sample_run):
    from rushes.pipeline import Ctx, load_state, run
    from rushes.profiles import load

    from .conftest import SAMPLE_SET

    out = sample_run.out
    first = read_artifact(out / "out" / "features.json", "features")
    _valid(first)
    assert first["captions"]["cues"] > 0 and first["thumbnails"] > 0 and first["shorts"] > 0
    (out / "out" / "features.json").unlink()
    prof = load("talking-head", hardware="cpu", overrides=SAMPLE_SET)
    ctx = Ctx(take=sample_run.take, outdir=out, profile=prof)
    before = load_state(ctx)["stages"]
    assert run(ctx)
    assert all(load_state(ctx)["stages"][k]["at"] == before[k]["at"] for k in before)  # every stage cached
    assert read_artifact(out / "out" / "features.json", "features") == first


@pytest.mark.e2e
def test_sample_run_qa_warns_never_fails_on_a_missing_expected_feature(sample_run):
    from rushes.pipeline import Ctx, run
    from rushes.profiles import load

    from .conftest import SAMPLE_SET

    out = sample_run.out
    prof = load("talking-head", hardware="cpu", overrides=[*SAMPLE_SET, 'qa.expect_features=["broll", "music", "shorts"]'])
    ctx = Ctx(take=sample_run.take, outdir=out, profile=prof)
    assert run(ctx)  # the changed qa key re-runs qa: a warning, the run still passes
    qa = json.loads((out / "out" / "qa.json").read_text())
    assert qa["pass"] and "expect_features" in qa["warned"] and "expect_features" not in qa["failed"]
    assert qa["info"]["features"]["missing"] == ["broll"] and qa["info"]["features"]["after_qa"] == ["shorts"]
    assert any("'broll'" in n and "qa.expect_features" in n for n in qa["notices"])
    events = [json.loads(line) for line in (out / "work" / "events.ndjson").read_text().splitlines()]
    notes = [e for e in events if e["type"] == "notice" and e["stage"] == "qa"]
    assert any("'broll'" in e["message"] and e["kind"] == "warning" for e in notes), notes
    doc = read_artifact(out / "out" / "features.json", "features")
    assert doc["expect"]["missing"] == ["broll"]


def test_running_captions_with_accented_words_count_as_emphasis(tmp_path):
    cues = [{"t0": 0, "t1": 1, "text": "about 10 degrees", "accents": [1]}, {"t0": 1, "t1": 2, "text": "b"}]
    _write(tmp_path, "work/captions.json", "captions", {"mode": "running", "cues": cues})
    assert F.collect(tmp_path)["captions"]["emphasis"] == 1
