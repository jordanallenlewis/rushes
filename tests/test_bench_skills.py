"""scripts/bench_skills.py: storyboards with and without some skills, compared blind with the places swapped."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import skill_guides
from rushes.profiles import load

SPEC = importlib.util.spec_from_file_location("bench_skills", Path(__file__).parents[1] / "scripts" / "bench_skills.py")
bench = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bench)


def test_a_model_that_always_picks_one_place_makes_a_tie():
    for always in ("A", "B", "same"):
        assert bench.judge(lambda _p, pick=always: pick, "one", "two")["winner"] == "tie"


@pytest.mark.parametrize(("good", "winner"), [("one", "with"), ("two", "without")])
def test_the_better_one_wins_in_both_places(good, winner):
    def ask(prompt):
        return "A" if prompt.index(good) < prompt.index("STORYBOARD B") else "B"

    assert bench.judge(ask, "one", "two")["winner"] == winner


def test_the_judge_is_not_told_which_is_which():
    seen = []
    notes = "\n\nGOOD TO KNOW\n  - made with skills"
    bench.judge(lambda p: seen.append(p) or "A", "one" + notes, "two")
    assert len(seen) == 2 and not any("skill" in p or "GOOD TO KNOW" in p for p in seen)
    assert "skill" not in bench.SYSTEM


def test_only_the_tested_skills_are_left_out(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_guides.job_report, "BENCHMARK", tmp_path / "nothing-measured.json")
    before = skill_guides.JOBS
    with bench.without(skill_guides.UPSTREAM_VIDEO_EDITOR):
        block, rows = skill_guides.guidance("storyboard", "short")
        assert [r["name"] for r in rows] == ["hook-writing", "script-structure", "retention-editing"]
        assert skill_guides.house() in block
    assert skill_guides.JOBS is before


def test_no_other_service_is_asked(monkeypatch):
    prof = load("talking-head", hardware="cpu")
    monkeypatch.setattr(bench.llm, "detect_local", lambda *_a, **_k: (None, None, "no local endpoint answered"))
    with pytest.raises(SystemExit, match="no other service is asked"):
        bench.on_this_computer(prof)
    monkeypatch.setattr(bench.llm, "detect_local", lambda *_a, **_k: ("http://127.0.0.1:1/v1", "m", ""))
    only, local = bench.on_this_computer(prof)
    assert (only.section("llm")["provider"], only.section("llm")["base_url"]) == ("openai-compatible", local["base_url"])
    assert not only.section("llm")["routing"] and not local["routing"]


def _bench(monkeypatch, tmp_path, takes, seconds, calls=2):
    clock = {"t": 0.0}
    made = []

    class Maker:
        def __init__(self, take, _prof, out):
            self.take, self.side = take.name, out.name

        def make(self):
            clock["t"] += seconds
            made.append((self.take, self.side, "pacing-and-cuts" in skill_guides.JOBS["storyboard"]))
            return {"beats": [], "made": {"calls": calls, "refused": []}, "text": self.side}

    monkeypatch.setattr(bench.propose, "Maker", Maker)
    monkeypatch.setattr(bench.board, "show", lambda doc: doc["text"] + " board")
    monkeypatch.setattr(bench, "on_this_computer", lambda prof: (prof, {"model": "m"}))
    monkeypatch.setattr(bench.llm, "Provider", lambda cfg: cfg)
    monkeypatch.setattr(bench.llm, "ask_json", lambda _m, _s, p, _schema: {"better": "A" if "A\nwith board" in p else "B"})
    monkeypatch.setattr(bench.time, "monotonic", lambda: clock["t"])
    prof = SimpleNamespace(name="p")
    rows = [(tmp_path / f"t{k}", prof) for k in range(takes)]
    return bench.run(rows, skill_guides.UPSTREAM_VIDEO_EDITOR, tmp_path, 60.0), made


def test_a_run_counts_the_wins_and_says_whether_to_keep(monkeypatch, tmp_path):
    result, made = _bench(monkeypatch, tmp_path, 2, 10.0)
    assert (result["with"], result["without"], result["tie"], result["keep"]) == (2, 0, 0, True)
    assert made[:2] == [("t0", "with", True), ("t0", "without", False)]
    again, made = _bench(monkeypatch, tmp_path, 3, 10.0)  # a finished take is not asked again, a new one is added
    assert again["with"] == 3 and [m[0] for m in made] == ["t2", "t2"]


def test_a_long_run_stops_at_six_takes_and_says_so(monkeypatch, tmp_path):
    result, _ = _bench(monkeypatch, tmp_path, 7, 300.0)
    assert result["takes"] == 6 and "6 of 7 takes" in result["note"]


def test_one_recording_with_two_profiles_is_two_comparisons(monkeypatch, tmp_path):
    _, made = _bench(monkeypatch, tmp_path, 1, 10.0)
    other = [(tmp_path / "t0", SimpleNamespace(name="q"))]
    assert bench.run(other, skill_guides.UPSTREAM_VIDEO_EDITOR, tmp_path, 60.0)["takes"] == 2 and len(made) == 4


def test_a_short_run_takes_them_all(monkeypatch, tmp_path):
    assert _bench(monkeypatch, tmp_path, 7, 60.0)[0]["takes"] == 7


def test_a_sketch_without_the_model_never_counts(monkeypatch, tmp_path):
    result, _ = _bench(monkeypatch, tmp_path, 1, 10.0, calls=0)
    assert result["tie"] == 1 and result["keep"] is False


def test_changed_skills_remake_both_sides(monkeypatch, tmp_path):
    _, made = _bench(monkeypatch, tmp_path, 1, 10)

    def compare():
        bench.run([(tmp_path / "t0", SimpleNamespace(name="p"))], ("hook-and-retention",), tmp_path, 60)

    compare()
    assert len(made) == 4
    original = skill_guides.short_form
    monkeypatch.setattr(skill_guides, "short_form", lambda n: ("changed", original(n)[1]))
    compare()
    assert len(made) == 6


def test_final_result_preserves_the_resume_key(monkeypatch, tmp_path):
    result, made = _bench(monkeypatch, tmp_path, 1, 10)
    path = tmp_path / "result.json"
    assert result["guidance"] == bench.json.loads(path.read_text())["guidance"]
    path.write_text(bench.json.dumps(result))
    rows = [(tmp_path / "t0", SimpleNamespace(name="p"))]
    bench.run(rows, skill_guides.UPSTREAM_VIDEO_EDITOR, tmp_path, 60)
    assert len(made) == 2
    original = skill_guides.short_form

    def changed(name):
        text, version = original(name)
        if name == "graphics-and-text":
            version["short_sha256"] = "0" * 64
        return text, version

    monkeypatch.setattr(skill_guides, "short_form", changed)
    bench.run(rows, skill_guides.UPSTREAM_VIDEO_EDITOR, tmp_path, 60)
    assert len(made) == 4
