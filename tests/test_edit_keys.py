"""Edits re-run exactly the steps that read them, and an identical decision re-runs nothing after it (#849, #850)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from rushes.artifacts import _schema, read_artifact
from rushes.contract import RushesError
from rushes.pipeline import CONTENT_KEYED, Stage, cache_key, load_stages, run_file_fp, run_stage

# what a person changes -> the steps that read it themselves (what they make then re-runs the rest, by its content)
READERS = {
    "cut": {"cut", "scan"},
    "keep": {"cut", "scan", "captions"},
    "keep_trims": {"cut", "scan"},
    "cut_words": {"cut", "scan"},
    "cut_spans": {"cut", "scan"},
    "keep_spans": {"cut", "scan"},
    "cold_open": {"cut", "scan"},
    "chapters": {"plan"},
    "takes": {"retakes"},
    "captions": {"captions"},
    "graphics": {"graphics", "qa"},
    "overlays": {"graphics", "qa"},
    "moves": {"moves"},
    "type": {"spokentype"},
    "broll": {"broll"},
    "cards": {"cards"},
    "scenes": {"scenes"},
    "layout": {"layout"},
    # each takes only its own joins out of it (edits_moves.json, edits_broll.json, edits_layout.json)
    "transitions": {"moves", "broll", "layout"},
    "thumbnail": {"thumbnails"},
    "shorts": {"shorts"},
    # with an area hidden no words or pictures go to an outside service (``rushes.privacy``): so the steps that ask one
    "redact": {"cut", "scan", "render", "plan", "graphics", "thumbnails", "shorts"},
}
VALUES = {
    "cut": [1],
    "keep": [1],
    "keep_trims": ["trim:0123456789"],
    "cut_words": ["word:main:1000-1200"],
    "cut_spans": ["main:1000-2000"],
    "keep_spans": ["main:1000-2000"],
    "cold_open": 1,
    "chapters": [{"id": 0, "title": "The start"}],
    "takes": [{"line": 1, "t": 2.0}],
    "captions": [{"t": 1.0, "text": "Changed"}],
    "graphics": [{"kind": "callout", "t": 1.0, "hide": True}],
    "overlays": [{"sid": 1, "kind": "lower-third"}],
    "moves": [{"kind": "push-in", "t": 1.0, "hide": True}],
    "type": [{"t": 1.0, "off": True}],
    "broll": [{"insert": "field", "t": 1.0, "hide": True}],
    "cards": [{"phrase": "the site", "url": "https://example.com"}],
    "scenes": [{"t": 1.0, "hide": True}],
    "layout": [{"t": 1.0, "hide": True}],
    "transitions": [{"join": j, "t": 1.0, "style": "none"} for j in ("cut", "broll_in", "layout_in")],
    "thumbnail": {"text": "Changed"},
    "shorts": [{"from": 0, "to": 1}],
    "redact": [{"t0": 0.0, "t1": 1.0, "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1}],
}


@pytest.fixture(autouse=True)
def one_day(monkeypatch):
    """A source card carries the day's date, so its step runs again the next day: keep these tests on one side of midnight."""

    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 1, 2)

    monkeypatch.setattr("rushes.stages.cards.date", Today)


def _ctx(ctx_factory):
    ctx = ctx_factory(
        **{"retakes.script": "script.txt", "cards.enabled": True, "scenes.enabled": True, "graphics.type": {"where": "all"}}
    )
    (ctx.take / "script.txt").write_text("One line.\n")
    return ctx


def _keys(ctx) -> dict[str, str]:
    skip = {"ingest", "analyze"}  # they need a recording, and read no edits
    return {n: cache_key(ctx, st, "engine") for n, st in load_stages().items() if n not in skip}


def _edit(ctx, **sections) -> None:
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **sections}))


@pytest.mark.parametrize("section", READERS)
def test_an_edit_runs_only_the_steps_that_read_it(ctx_factory, section):
    ctx = _ctx(ctx_factory)
    before = _keys(ctx)
    _edit(ctx, **{section: VALUES[section]})
    read_artifact(ctx.take / "edits.json", "edits")  # the example is one a person could write
    after = _keys(ctx)
    assert {n for n in before if before[n] != after[n]} == READERS[section]
    (ctx.take / "edits.json").unlink()
    assert _keys(ctx) == before  # undone: every earlier result stands again


@pytest.mark.parametrize(("join", "step"), [("cut", "moves"), ("broll_out", "broll"), ("layout_out", "layout")])
def test_a_changed_join_runs_only_the_step_that_draws_it(ctx_factory, join, step):
    ctx = _ctx(ctx_factory)
    before = _keys(ctx)
    _edit(ctx, transitions=[{"join": join, "t": 1.0, "style": "none"}])
    after = _keys(ctx)
    assert {n for n in before if before[n] != after[n]} == {step}


def test_every_section_has_its_readers():
    """A new section of edits.json needs a row here, and a reader declared at its stage."""
    assert set(READERS) == set(_schema("edits")["properties"]) - {"schema", "profile"}
    declared = {s.rstrip("?") for st in load_stages().values() for s in st.edits}
    assert declared == set(READERS)


def test_an_edits_file_with_nothing_in_force_is_no_edits_file(ctx_factory):
    ctx = _ctx(ctx_factory)
    before = _keys(ctx)
    _edit(ctx, cut=[], captions=[], graphics=[])
    assert _keys(ctx) == before


def test_a_step_cannot_read_an_edit_it_does_not_declare(ctx_factory, monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    ctx = ctx_factory()
    _edit(ctx, cut=[1], captions=VALUES["captions"])
    assert ctx.edits()["cut"] == [1]  # outside a step everything can be read
    step = ctx.for_stage("captions")
    assert step.edits().get("captions") == VALUES["captions"]
    for read in (lambda e: e.get("cut"), lambda e: e["cut"], lambda e: "cut" in e):
        with pytest.raises(RushesError, match="captions reads the edits section 'cut'"):
            read(step.edits())


@pytest.mark.parametrize("name", sorted(CONTENT_KEYED))
def test_an_identical_decision_runs_nothing_after_it(ctx_factory, name):
    """A step that ran again and decided the same leaves everything after it finished."""
    ran: list[str] = []

    def decide(ctx):
        ran.append("decide")
        (ctx.outdir / name).write_text(json.dumps({"same": ctx.p("x.same")}))

    def follow(ctx):
        ran.append("follow")
        ctx.w("out.json").write_text("{}")

    first = Stage("first", decide, ["x"], [], [name], "", module="rushes.pipeline")
    second = Stage("second", follow, [], [name], ["work/out.json"], "", module="rushes.pipeline")
    ctx = ctx_factory(**{"x.same": 1, "x.other": 1})
    assert run_stage(ctx, first) and run_stage(ctx, second)
    ctx.profile.values["x.other"] = 2
    assert run_stage(ctx, first) and run_stage(ctx, second)
    assert ran == ["decide", "follow", "decide"]
    ctx.profile.values["x.same"] = 2
    assert run_stage(ctx, first) and run_stage(ctx, second)
    assert ran[-2:] == ["decide", "follow"]


def test_an_index_of_media_keeps_its_makers_key(ctx_factory):
    """matte.json lists files it does not hash: the same index over other pictures must run what reads it."""
    ctx = ctx_factory()
    f = ctx.w("matte.json")
    f.write_text("{}")
    st = f.stat()
    rec = {"work/matte.json": {"stage": "matte", "key": "k1", "id": [st.st_size, st.st_mtime_ns]}}
    assert run_file_fp(ctx.outdir, rec, f) == "matte.json:matte:k1"


def test_the_same_recording_in_another_folder_has_the_same_cut(tmp_path):
    prints = []
    for folder in ("a", "b"):
        f = tmp_path / folder / "work" / "edl.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"source": str(tmp_path / folder / 'talk "one".mp4'), "pieces": [1]}))
        prints.append(run_file_fp(tmp_path / folder, {}, f))
    assert prints[0] == prints[1]
    f.write_text(f.read_text().replace("[1]", "[2]"))
    assert run_file_fp(tmp_path / "b", {}, f) != prints[0]
