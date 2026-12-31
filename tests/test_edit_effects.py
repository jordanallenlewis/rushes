"""What an edit makes again: the printed table against the real cache keys, times, and the kept results (#850)."""

import functools
import json
import re
from pathlib import Path

import pytest

from rushes import edit_effects as fx
from rushes.artifacts import _check
from rushes.pipeline import CONTENT_KEYED, STAGE_NAMES, Ctx, _file_id, cache_key, load_stages, load_state, stage_graph
from rushes.profiles import load

from .conftest import SAMPLE_SET

BOX = {"rush": "main", "t0": 1.0, "t1": 2.0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}
# one edit of every kind: (before, after)
EXAMPLES = {
    "cut": ({}, {"cut": [1]}),
    "keep": ({}, {"keep": [1]}),
    "keep_trims": ({}, {"keep_trims": ["trim:main:1000-1200"]}),
    "cut_words": ({}, {"cut_words": ["word:main:1000-1200"]}),
    "cut_spans": ({}, {"cut_spans": ["main:5000-8000"]}),
    "keep_spans": ({}, {"keep_spans": ["main:5000-8000"]}),
    "cold_open": ({}, {"cold_open": 2}),
    "takes": ({}, {"takes": [{"line": 1, "t": 2.0}]}),
    "chapters": ({}, {"chapters": [{"id": 0, "title": "Start"}]}),
    "redact": ({}, {"redact": [BOX]}),
    "redact again": ({"redact": [BOX]}, {"redact": [BOX, BOX | {"t0": 3.0, "t1": 4.0}]}),
    "overlays": ({}, {"overlays": [{"sid": 1, "kind": "lower-third"}]}),
    "graphics": ({}, {"graphics": [{"kind": "lower-third", "sid": 1, "hide": True}]}),
    "captions": ({}, {"captions": [{"t": 1.0, "text": "Hi"}]}),
    "moves": ({}, {"moves": [{"kind": "push-in", "t": 1.0, "hide": True}]}),
    "broll": ({}, {"broll": [{"insert": "map", "t": 1.0, "hide": True}]}),
    "cards": ({}, {"cards": [{"url": "https://example.com/a", "t": 1.0, "hide": True}]}),
    "layout": ({}, {"layout": [{"t": 1.0, "hide": True}]}),
    "thumbnail": ({}, {"thumbnail": {"text": "New"}}),
    "shorts": ({}, {"shorts": [{"from": 0, "to": 2}]}),
    "scenes": ({}, {"scenes": [{"t": 1.0, "hide": True}]}),
    "type": ({}, {"type": [{"t": 1.0, "off": True}]}),
}


@pytest.fixture
def project(sample_run) -> Ctx:
    return Ctx(take=sample_run.take, outdir=sample_run.out, profile=load("talking-head", hardware="cpu", overrides=SAMPLE_SET))


def edits(ctx: Ctx, doc: dict) -> dict:
    doc = {"schema": "rushes.edits/2", **doc}
    _check("edits", doc, "edits.json")
    (ctx.take / "edits.json").write_text(json.dumps(doc))
    return doc


def rekeyed(ctx: Ctx, before: dict, after: dict) -> tuple[set[str], set[str]]:
    """(stages whose key the edit itself changes, stages whose key changes once those before them were made again),
    computed with the pipeline's own keys on a finished project, every new result standing in for the one it replaces."""
    stages = load_stages()

    def key(n: str) -> str:
        return cache_key(ctx, stages[n], "engine")

    def pretend(made: dict[str, str]) -> None:
        state = load_state(ctx)
        for rel, f in state["files"].items():
            f["key"] = made.get(f["stage"], f["key"])
            if f["stage"] in made and rel in CONTENT_KEYED:  # keyed by what it says: the new result says something else
                with open(ctx.outdir / rel, "a") as out:
                    out.write("\n")
                f["id"] = _file_id(ctx.outdir / rel)
        for n, k in made.items():
            state["stages"][n]["key"] = k
        (ctx.outdir / "state.json").write_text(json.dumps(state))

    edits(ctx, before)
    was = {}
    for n in STAGE_NAMES:
        was[n] = key(n)
        pretend({n: was[n]})
    was = {n: key(n) for n in STAGE_NAMES}
    edits(ctx, after)
    direct = {n for n in STAGE_NAMES if key(n) != was[n]}
    every = set()
    for n in STAGE_NAMES:
        if (new := key(n)) != was[n]:
            every.add(n)
            pretend({n: new})
    return direct, every


@pytest.mark.e2e
def test_the_table_is_what_the_keys_do(project, monkeypatch):
    """Each row against the keys of the finished sample. A step after the edit may keep its key when this video has
    nothing of the kind (no camera move placed, no overlay); it is never one the row does not name."""
    from rushes import cache

    monkeypatch.setattr(cache, "code_fingerprint", functools.cache(cache.code_fingerprint))  # the code stays as it is
    rows = fx.table(project.profile)
    named = [r for r in rows if r["edit"] in fx.KINDS]
    assert [r["edit"] for r in named] == [k.split()[0] for k in EXAMPLES]
    # read only when they are in use
    needs = {"cards": "cards.enabled=true", "takes": "retakes.script=script.md", "type": "graphics.type.where=all"}
    (project.take / "script.md").write_text("One line.\n")
    for row, (name, (before, after)) in zip(named, EXAMPLES.items()):
        ctx = project
        if name in needs:
            values = [*SAMPLE_SET, needs[name]]
            ctx = Ctx(project.take, project.outdir, load("talking-head", hardware="cpu", overrides=values))
        direct, every = rekeyed(ctx, before, after)
        assert direct == set(row["direct"]), name
        assert every <= {*row["direct"], *row["after"]}, name
        if {"plan", "cut", "retakes"} & direct or name in ("captions", "thumbnail", "shorts"):
            assert every == {*row["direct"], *row["after"]} - {"cards", "scenes"}, name  # both are off in the sample


def test_every_storyboard_edit_is_in_the_table():
    """What each asks of the steps is compared with the storyboard itself in test_undo_storyboard.py."""
    from rushes.storyboard.edits import SECTIONS

    in_the_file = {"scenes"}  # numbers on a part are an entry of edits.json: they stand among its kinds, not here
    assert in_the_file == {*SECTIONS} & {*fx.KINDS}
    assert fx.STORYBOARD.keys() == {*SECTIONS, "camera", "seen", "large", "approval"} - in_the_file


def test_no_kind_of_edit_is_left_out(monkeypatch):
    monkeypatch.setattr(fx, "KINDS", {k: v for k, v in fx.KINDS.items() if k != "captions"})
    with pytest.raises(KeyError, match="captions"):
        fx.table(load("talking-head"))


def test_the_stage_order_follows_what_stages_use():
    """``after`` walks the stages once: every stage stands after everything it uses."""
    for name in ("talking-head", "base"):
        for n, uses in stage_graph(load(name)).items():
            assert all(STAGE_NAMES.index(u) < STAGE_NAMES.index(n) for u in uses), n


def test_a_stage_reads_only_the_sections_it_declares():
    """Every ``ctx.edits()`` in a stage's own module, by section: what is read and not declared would give an old
    result for a new edit."""
    seen = set()
    for name, st in load_stages().items():
        text = Path(st.module_file).read_text(encoding="utf-8")
        read = set(re.findall(r"edits\(\)(?: if [^\n]*? else \{\})?\)?\.get\(\"(\w+)\"", text))
        for var in re.findall(r"^\s+(\w+) = (?:r\.)?ctx\.edits\(\)(?: if [^\n]*)?$", text, re.M):
            read |= set(re.findall(rf"\b{var}\.get\(\"(\w+)\"", text)) | set(re.findall(rf"\b{var}\[\"(\w+)\"\]", text))
        assert read <= {s.rstrip("?") for s in st.edits or ()}, name
        seen |= read
        assert ("edits()" in text) <= bool(st.edits), name
    assert {"cut", "keep", "captions", "graphics", "overlays", "redact", "chapters", "thumbnail"} <= seen


def test_the_pieces_are_the_stages_with_a_range_cache():
    assert {n for n, st in load_stages().items() if fx.piecewise(st)} == {"layout", "matte", "skin", "bokeh", "camoverlay"}


def test_the_docs_show_the_table():
    doc = Path(__file__).resolve().parent.parent / "docs/reference/edits.md"
    assert doc.read_text(encoding="utf-8") == fx.markdown(), "run: rushes edits table --markdown > docs/reference/edits.md"


@pytest.mark.e2e
def test_time_is_measured_or_not_known(project):
    words = {"schema": "rushes.edits/2", "captions": [{"t": 0.0, "text": "Hi"}]}
    got = fx.effect(project, {}, words)
    assert got["stages"] == ["captions", "render", "qa", "shorts"] and not got["kept"]
    took = {n: r["secs"] for n, r in load_state(project)["stages"].items()}
    assert max(took[n] for n in got["stages"]) <= got["seconds"] <= sum(took[n] for n in got["stages"]) + 0.1
    assert re.fullmatch(r"Makes 4 steps again\. Time: (a few|about).*\.", got["say"])
    state = load_state(project)
    del state["stages"]["qa"]["secs"]
    (project.outdir / "state.json").write_text(json.dumps(state))
    got = fx.effect(project, {}, words)
    assert got["seconds"] is None and got["say"] == "Makes 4 steps again. Time: not known yet."
    assert fx.effect(project, words, words)["say"] == "Nothing has to be made again."


@pytest.mark.parametrize(
    ("secs", "said"),
    [(None, "not known yet"), (3, "a few seconds"), (42, "about 40 seconds"), (58, "about a minute"), (400, "about 7 minutes")],
)
def test_spoken_time(secs, said):
    assert fx.spoken(secs) == said


def test_hands_off_estimate_includes_work_after_a_held_cut(ctx_factory):
    from rushes import signoff
    from rushes.artifacts import write_artifact

    ctx = ctx_factory(**{"review.signoff": True, "bokeh.enabled": True, "matte.enabled": True})
    stages = {n: {"status": "done", "key": n, "secs": 1.0} for n in STAGE_NAMES}
    stages["render"]["secs"] = 70
    stages["matte"] = {"status": "held", "error": signoff.SAYS, "before": stages["matte"]}
    write_artifact(ctx.outdir / "state.json", "state", {"stages": stages, "history": []})
    first = fx.effect(ctx, {}, {"cut": [1]})
    assert first["seconds"] < 60 and "render" not in first["stages"]
    ctx.no_signoff = True
    through = fx.effect(ctx, {}, {"cut": [1]})
    assert "render" in through["stages"] and through["seconds"] >= 60


def test_a_twin_taken_out_is_one_change():
    """Two graphics of one kind on one sentence: the second one did not change because the first one went."""
    one, two = ({"sid": 3, "kind": "callout", "params": {"text": t}} for t in "AB")
    assert len(fx._changed({"overlays": [one, two]}, {"overlays": [two]})) == 1
