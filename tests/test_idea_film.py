"""From one sentence to the film (#904): where it stops, what waits, and what the vertical cut follows."""

import json

import numpy as np
import pytest
from PIL import Image

from rushes import cli, profiles
from rushes.contract import RushesError
from rushes.idea import film, script
from rushes.storyboard import approve, steer
from tests.idea_help import profile, said

IDEA = "Show how the rain on a roof keeps a garden alive"
LINES = "Rain falls on the roof.\nIt runs into a barrel.\nAnd the garden drinks it all summer.\n"


@pytest.fixture
def runs(monkeypatch):
    """Every ``rushes run`` that would start, by its style."""
    started = []
    monkeypatch.setattr(film, "_run", lambda take, prof, flags: started.append(prof.name) or {"ok": True})
    monkeypatch.setattr(film, "make_still", lambda run: None)
    return started


@pytest.fixture
def rushes(tmp_path, monkeypatch, capsys, runs):
    """``rushes idea ...`` in this process with the test's voice."""
    real = profiles.load
    voice = {"on": True}

    def load(name, *a, **k):
        return profile(tmp_path, name, voice=voice["on"]) if name in ("idea", "idea-tall") else real(name, *a, **k)

    def go(*argv):
        monkeypatch.setattr(profiles, "load", load)
        code = cli.main([*argv, "--json"])
        env = json.loads(capsys.readouterr().out)
        monkeypatch.setattr(profiles, "load", real)
        assert (code == 0) == env["ok"], env
        return env

    monkeypatch.chdir(tmp_path)
    go.voice, go.runs, go.tmp = voice, runs, tmp_path
    return go


def new(rushes, *more, text=LINES):
    (rushes.tmp / "script.txt").write_text(text)
    return rushes("idea", "new", "rain", "--idea", IDEA, "--script", "script.txt", *more)


def seen(rushes):
    return rushes("storyboard", "view", "rain", "-p", "idea")["data"]["approval"]


@pytest.mark.parametrize(
    ("level", "spoken", "runs_", "mode"),
    [("hands-on", False, [], "ask"), ("guided", True, [], "ask"), ("hands-off", True, ["idea", "idea-tall"], "auto")],
)
def test_the_level_says_where_it_stops(rushes, monkeypatch, level, spoken, runs_, mode):
    monkeypatch.setattr(film, "follow", lambda *a: "")
    env = new(rushes, "--level", level)
    assert env["ok"], env["error"]
    assert bool(said(rushes.tmp)) == spoken and rushes.runs == runs_
    assert approve._modes(rushes.tmp / "rain")["idea"] == mode
    assert ("storyboard" in env["data"]) == spoken and env["data"]["next"]


def test_without_any_model_or_agent(rushes):
    """Box 3 of #904: the same project by hand, one step after the other."""
    assert new(rushes)["data"]["script"]["by"] in ("person", "agent")  # a test has no terminal
    assert [p["text"] for p in rushes("storyboard", "view", "rain", "-p", "idea")["data"]["parts"]] == LINES.splitlines()
    env = rushes("idea", "film", "rain")
    assert not env["ok"] and "waiting for your approval" in env["error"]["message"] and rushes.runs == []
    assert rushes("storyboard", "approve", "rain", "-p", "idea", "--seen", seen(rushes)["seen"])["ok"]
    env = rushes("idea", "film", "rain")
    assert (
        env["ok"]
        and rushes.runs == ["idea", "idea-tall"]
        and env["data"]["film"]["vertical"].endswith("idea-tall/out/master.mp4")
    )


def test_nothing_heavy_before_the_plan_is_good(rushes):
    env = new(rushes, "--level", "hands-off", text="Rain falls on the roof.\nThat is 500 litres a day.\n")
    assert not env["ok"] and "500" in env["error"]["message"] and said(rushes.tmp) == [] and rushes.runs == []
    assert rushes("idea", "show", "rain")["data"]["ready"] is False  # the script is there, to be mended
    fix = json.dumps([{"do": "say", "line": 2, "text": "That is a lot of water."}])
    assert rushes("idea", "change", "rain", "--do", fix)["data"]["ready"]
    assert rushes("idea", "make", "rain")["ok"]


def test_a_change_after_the_approval_has_to_be_made_and_approved_again(rushes):
    new(rushes)
    rushes("storyboard", "approve", "rain", "-p", "idea", "--seen", seen(rushes)["seen"])
    rushes("idea", "change", "rain", "--do", json.dumps([{"do": "say", "line": 1, "text": "Rain falls on the old roof."}]))
    env = rushes("idea", "film", "rain")
    assert "changed since its storyboard was made" in env["error"]["message"] and rushes.runs == []
    rushes("idea", "make", "rain")
    assert "changed after it was approved" in rushes("idea", "film", "rain")["error"]["message"] and rushes.runs == []


def test_a_new_script_never_replaces_one(rushes):
    new(rushes, "--until", "script")
    before = (rushes.tmp / "rain" / "script.json").read_text()
    rushes("idea", "make", "rain", "--idea", "Something else")
    assert (rushes.tmp / "rain" / "script.json").read_text() == before
    for odd in ("2", "nan", "9999"):
        assert not rushes("idea", "new", "other", "--idea", IDEA, "--seconds", odd)["ok"]
    assert not (rushes.tmp / "other").exists()


def test_the_vertical_cut_is_what_was_approved(rushes, tmp_path):
    new(rushes)
    take = tmp_path / "rain"
    wide, tall = profile(tmp_path), profile(tmp_path, "idea-tall")
    steer.change(take, take / "_rushes/idea", wide, [{"do": "leave_out", "part": 2}, {"do": "title", "text": "Rain"}])
    rushes("storyboard", "approve", "rain", "-p", "idea", "--seen", seen(rushes)["seen"])
    assert film.follow(take, take / "_rushes/idea", wide, take / "_rushes/idea-tall", tall) == ""
    a, b = (approve.load(take / "_rushes" / n) for n in ("idea", "idea-tall"))
    assert [(p["id"], p["rev"]) for p in a["parts"]] == [(p["id"], p["rev"]) for p in b["parts"]] and len(b["parts"]) == 2
    assert a["by"] == b["by"] and b["title"] == "Rain"
    # a change nobody approved is not taken over
    steer.change(take, take / "_rushes/idea", wide, [{"do": "bring_back", "part": _left_out(take, wide)}])
    assert "not the storyboard you approved" in film.follow(take, take / "_rushes/idea", wide, take / "_rushes/idea-tall", tall)


def _left_out(take, prof):
    return steer.view(take, take / "_rushes/idea", prof)["left_out"][0]["id"]


def test_one_sentence_is_enough(rushes):
    env = rushes("idea", "new", "--idea", IDEA, "--until", "storyboard")
    d = env["data"]
    assert env["ok"] and d["script"]["by"] == "rules" and d["take"].endswith("how-the-rain-on-a-roof")
    assert [r["say"] for r in d["script"]["lines"]] == ["How the rain on a roof keeps a garden alive."]
    assert "only your own words" in d["script"]["note"]


def test_a_list_keeps_its_lines_without_a_model(rushes):
    idea = "Weekend sale!\n- 25% off every bicycle.\n- 10% off every helmet."
    env = rushes("idea", "new", "sale", "--no-model", "--idea", idea, "--until", "script")
    doc = env["data"]["script"]
    assert doc["ready"]
    assert [ln["say"] for ln in doc["lines"]] == ["Weekend sale!", "25% off every bicycle.", "10% off every helmet."]


def test_an_unclear_list_of_temperatures_leaves_no_project(rushes):
    idea = "Mountain readings:\n- 10 C at dawn\n- 5 C at noon"
    env = rushes("idea", "new", "winter", "--no-model", "--idea", idea, "--until", "script")
    assert not env["ok"] and "minus" in env["error"]["message"]
    assert not (rushes.tmp / "winter").exists()


def test_no_voice_is_told(rushes):
    rushes.voice["on"] = False
    env = new(rushes)
    assert env["ok"] and any("silent" in w for w in env["warnings"])


def test_folders_that_are_not_for_an_idea(rushes, tmp_path):
    new(rushes, "--until", "script")
    assert "has a script already" in new(rushes)["error"]["message"]
    (tmp_path / "talk").mkdir()
    (tmp_path / "talk" / "a.mp4").write_bytes(b"x")
    assert "holds recordings" in rushes("idea", "new", "talk", "--idea", IDEA)["error"]["message"]
    assert (tmp_path / "talk" / "a.mp4").read_bytes() == b"x"
    (tmp_path / "empty").mkdir()
    assert rushes("idea", "new", "empty", "--idea", IDEA, "--until", "script")["ok"]
    for argv in (["new", "x"], ["show"], ["make", "nowhere"], ["show", "empty2"]):
        assert not rushes("idea", *argv)["ok"]


def test_a_script_that_cannot_be_used_leaves_no_folder(rushes, tmp_path):
    assert not new(rushes, text='{"lines": [{"say": 3}]}')["ok"] and not (tmp_path / "rain").exists()
    assert new(rushes, "--until", "script")["ok"]


def test_two_that_begin_in_one_folder(rushes, tmp_path, monkeypatch):
    """The second one wrote its script over the first one's."""
    from rushes import cli as c

    real = c._whose_project

    def meanwhile(take, *a):
        script.save(take, script.new("Another idea", lines=[{"say": "I was first."}]))
        return real(take, *a)

    monkeypatch.setattr(c, "_whose_project", meanwhile)
    assert "has a script already" in new(rushes)["error"]["message"]
    assert script.load(tmp_path / "rain")["idea"] == "Another idea"


def test_drawings_are_listed(rushes):
    assert "flower" in rushes("idea", "drawings", "--find", "flower")["data"]["drawings"]


def test_a_run_that_fails_says_its_own_reason(tmp_path, monkeypatch):
    import subprocess

    env = {
        "ok": False,
        "error": {"kind": "gate_failed", "message": "The sound is too loud.", "stage": "qa", "fix": "turn it down"},
    }
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, json.dumps(env, indent=2)))
    with pytest.raises(RushesError, match="too loud") as e:
        film._run(tmp_path, profiles.load("idea"), [])
    assert (e.value.kind, e.value.stage, e.value.fix) == ("gate_failed", "qa", "turn it down")


def test_a_still_has_its_drawing_in_the_middle(tmp_path):
    a = np.zeros((100, 60, 3), np.uint8) + 20
    a[10:30, 20:40] = 200
    Image.fromarray(a).save(tmp_path / "s.png")
    film._centred(tmp_path / "s.png")
    rows = np.flatnonzero((np.asarray(Image.open(tmp_path / "s.png")) > 100).any(axis=(1, 2)))
    assert (rows[0], rows[-1]) in ((40, 59), (39, 58))


def test_the_styles_can_be_used():
    wide, tall = profiles.load("idea"), profiles.load("idea-tall")
    assert (tall.get("render.width"), tall.get("render.height")) == (1080, 1920) and wide.get("scenes.enabled")
    assert not script.there(__import__("pathlib").Path("/nowhere"))


@pytest.mark.parametrize(
    "bad",
    [
        {"do": "say", "line": 9, "text": "The end."},
        {"do": "title", "text": "a" * 101},
        {"do": "record", "line": 2, "file": "missing.wav"},
    ],
)
def test_a_rejected_batch_imports_no_recordings(rushes, bad):
    import soundfile as sf

    new(rushes, "--until", "script")
    sf.write("me.wav", np.zeros(8000), 8000)
    take = rushes.tmp / "rain"
    before = script.load(take)
    changes = [{"do": "record", "line": 1, "file": "me.wav"}, bad]
    assert not rushes("idea", "change", "rain", "--do", json.dumps(changes))["ok"]
    assert script.load(take) == before and not (take / "recordings").exists()


def test_a_recording_keeps_the_words_at_the_time_of_the_change(rushes):
    import soundfile as sf

    new(rushes, "--until", "script")
    sf.write("me.wav", np.zeros(8000), 8000)
    changes = [
        {"do": "record", "line": 1, "file": "me.wav"},
        {"do": "say", "line": 1, "text": "Snow falls."},
        {"do": "record", "line": 2, "file": "me.wav"},
        {"do": "speak", "line": 2},
    ]
    assert rushes("idea", "change", "rain", "--do", json.dumps(changes))["ok"]
    take = rushes.tmp / "rain"
    first, second, _ = script.load(take)["lines"]
    assert first["recorded"] == LINES.splitlines()[0] and "record" not in second
    assert [p.name for p in (take / "recordings").iterdir()] == [first["record"]]
