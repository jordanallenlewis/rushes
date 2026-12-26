"""The title of the video and of its chapters are made only from sentences that play (#1019)."""

import json

import pytest

from rushes.artifacts import read_artifact
from rushes.phrases import only_in_what_is_out
from rushes.stages.cut import build_edl, plan_sentence
from rushes.stages.package import package
from rushes.stages.plan import plan

from .test_edges import _cut_ctx

LINES = [
    ("The weather station measures rain every hour.", 1.0),
    ("Secret merger numbers arrived before lunch.", 8.0),
    ("Secret merger numbers doubled again yesterday.", 15.0),
    ("The weather station sends rain data home.", 22.0),
]
OUT = ("secret", "merger", "numbers")


def _made(tmp_path, monkeypatch, edits, **settings):
    """``(edl, title, chapters)`` of the four lines, planned by rules before the cut and named after it."""
    spec = [(w, t + 0.5 * k, t + 0.5 * k + 0.4) for line, t in LINES for k, w in enumerate(line.split())]
    voice = [(t, t + 0.5 * len(line.split())) for line, t in LINES]
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: voice)
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda _path: voice)
    ctx = _cut_ctx(tmp_path, spec, voice, 28.0, edits=edits)
    ctx.profile.values.update({"plan.llm": False, "package.llm": False, "plan.chapters": True, "plan.min_chapters": 1,
                               "plan.chapter_min_gap": 1.0, "plan.chapter_every": 3.0, "package.title": "", **settings})  # fmt: skip
    plan(ctx)
    edl = build_edl(ctx)
    package(ctx)
    return ctx, edl, json.loads(ctx.o("meta.json").read_text(encoding="utf-8"))["snippet"]["title"]


@pytest.mark.parametrize("settings", [{}, {"package.title": "About {topic}"}], ids=["by rules", "with the topic in it"])
def test_the_title_never_comes_from_a_line_that_is_out(tmp_path, monkeypatch, settings):
    (tmp_path / "all").mkdir()
    ctx, _, before = _made(tmp_path / "all", monkeypatch, {}, **settings)
    assert "merger" in before.lower() and "merger" in read_artifact(ctx.w("plan.json"), "plan")["topic"].lower()
    (tmp_path / "no").mkdir()
    _, edl, title = _made(tmp_path / "no", monkeypatch, {"schema": "rushes.edits/2", "cut": [1, 2]}, **settings)
    assert edl["kept_sentences"] == [0, 3]
    assert "station" in title.lower() and not any(w in title.lower() for w in OUT)


def test_a_chapter_is_named_after_what_plays_of_it(tmp_path, monkeypatch):
    ctx, edl, _ = _made(tmp_path, monkeypatch, {"schema": "rushes.edits/2", "cut": [1, 2]})
    planned = read_artifact(ctx.w("plan.json"), "plan")["chapters"]
    assert any("merger" in c["title"].lower() for c in planned)
    assert edl["chapters"] and not any(w in c["title"].lower() for c in edl["chapters"] for w in OUT)
    ids = [plan_sentence(c, planned, set(edl["kept_sentences"])) for c in edl["chapters"]]
    assert set(ids) <= {c["id"] for c in planned}  # it is still that chapter of the plan


def test_a_title_a_person_wrote_stays(tmp_path, monkeypatch):
    own = [{"id": 0, "title": "Intro"}, {"id": 1, "title": "Merger numbers, twice"}]
    edits = {"schema": "rushes.edits/2", "cut": [1, 2], "chapters": own}
    _, edl, title = _made(tmp_path, monkeypatch, edits, **{"package.title": "Secret merger numbers"})
    assert [c["title"] for c in edl["chapters"]] == ["Intro", "Merger numbers, twice"] and title == "Secret merger numbers"


def test_one_renamed_chapter_does_not_freeze_the_plans_other_titles(tmp_path, monkeypatch):
    """Review writes the whole list of chapters when one title changes. The others are still the plan's."""
    (tmp_path / "plan").mkdir()
    ctx, _, _ = _made(tmp_path / "plan", monkeypatch, {})
    planned = read_artifact(ctx.w("plan.json"), "plan")["chapters"]
    assert any("merger" in c["title"].lower() for c in planned[1:])
    written = [planned[0] | {"title": "How it all began"}, *planned[1:]]
    (tmp_path / "again").mkdir()
    edits = {"schema": "rushes.edits/2", "cut": [1, 2], "chapters": written}
    _, edl, _ = _made(tmp_path / "again", monkeypatch, edits)
    titles = [c["title"] for c in edl["chapters"]]
    assert titles[0] == "How it all began" and not any(w in t.lower() for t in titles for w in OUT)


def _chapters(tmp_path, monkeypatch, planned, edits):
    """The chapters of the four lines with these planned titles."""
    from rushes.artifacts import write_artifact

    ctx, _, _ = _made(tmp_path, monkeypatch, {"schema": "rushes.edits/2", **edits})
    rows = [{"id": i, "title": t} for i, t in planned]
    write_artifact(ctx.w("plan.json"), "plan", read_artifact(ctx.w("plan.json"), "plan") | {"source": "llm", "chapters": rows})
    return build_edl(ctx)["chapters"]


def test_a_chapter_that_is_out_leaves_the_next_ones_title_alone(tmp_path, monkeypatch):
    planned = [(0, "Rain every hour"), (1, "Secret merger numbers"), (3, "How data gets home")]
    got = _chapters(tmp_path, monkeypatch, planned, {"cut": [1, 2]})
    assert [(c["title"], plan_sentence(c, [{"id": i, "title": t} for i, t in planned], {0, 3})) for c in got] == [
        ("Rain every hour", 0), ("How data gets home", 3)
    ]  # fmt: skip


def test_a_renamed_chapter_is_still_the_one_of_the_plan(tmp_path, monkeypatch):
    """It moved on to the next line that plays; what a person says about it in Review has to reach the right one."""
    planned = [(0, "Rain every hour"), (1, "Before lunch arrived")]
    got = _chapters(tmp_path, monkeypatch, planned, {"cut": [1]})
    assert got[1]["id"] == 2 and "lunch" not in got[1]["title"].lower()
    assert plan_sentence(got[1], [{"id": i, "title": t} for i, t in planned], {0, 2, 3}) == 1


def test_words_cut_out_of_a_line_name_no_chapter(tmp_path, monkeypatch):
    refs = [f"word:main:{8000 + 500 * k}-{8400 + 500 * k}" for k in range(3)]  # "Secret merger numbers"
    refs += [f"word:main:{15000 + 500 * k}-{15400 + 500 * k}" for k in range(3)]
    got = _chapters(tmp_path, monkeypatch, [(0, "Rain"), (1, "Secret merger numbers")], {"cut_words": refs})
    assert got and not any("merger" in c["title"].lower() for c in got)


def test_no_two_chapters_in_a_row_have_one_title(tmp_path, monkeypatch):
    got = _chapters(tmp_path, monkeypatch, [(0, "Secret merger numbers"), (3, "Numbers doubled")], {"cut": [1, 2]})
    titles = [c["title"] for c in got]
    assert len(set(titles)) == len(titles) and not any("umbers" in t for t in titles)


def test_what_makes_a_title_one_of_a_line_that_is_out():
    plays, out = ["The weather station sends rain data home."], ["We use the, uh, data today.", "Call the merger master."]
    assert only_in_what_is_out("Use the data", plays, out)  # word for word but for the "uh", though "data" plays
    assert only_in_what_is_out("The merger master's rain", plays, out)  # most of it is said nowhere else
    assert not only_in_what_is_out("Master of rain and weather", plays, out)  # one word of an aside does not spoil it
    assert only_in_what_is_out("Rain and weather in Oslo", plays, [*out, "I was in Oslo then."])  # but a name does
    assert not only_in_what_is_out("Rain data", plays, [*out, "Rain data is late."])  # what plays says it too
    assert not only_in_what_is_out("Intro", plays, out) and not only_in_what_is_out("", plays, out)
