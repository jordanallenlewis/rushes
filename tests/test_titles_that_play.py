"""The title of the video and of its chapters are made only from sentences that play (#1019)."""

import json

import pytest

from rushes.artifacts import read_artifact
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
    own = [{"id": 0, "title": "Intro"}, {"id": 1, "title": "Secret merger numbers"}]
    edits = {"schema": "rushes.edits/2", "cut": [1, 2], "chapters": own}
    _, edl, title = _made(tmp_path, monkeypatch, edits, **{"package.title": "Secret merger numbers"})
    assert [c["title"] for c in edl["chapters"]] == ["Intro", "Secret merger numbers"] and title == "Secret merger numbers"
