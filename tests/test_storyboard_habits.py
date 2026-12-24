"""The same answer three times is offered to the person's own profile once; and the level a profile starts with (#849)."""

import json

import pytest

from rushes import edit_log, share, style_learn
from rushes import profiles as P
from rushes.cli import main
from rushes.contract import RushesError
from rushes.storyboard import strategy

from .test_storyboard_strategy import WALK, sketch, spoken

NO, WARM = "none", "mood:warm"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("rushes.util.user_data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr("rushes.profiles.user_data_dir", lambda: tmp_path / "data")
    folder = tmp_path / "data" / "profiles"
    folder.mkdir(parents=True)
    monkeypatch.setattr("rushes.profile_builder.user_profiles_dir", lambda: folder)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "takes").mkdir()
    P.new("mine", "talking-head", folder)
    return tmp_path


def prof(home, name="mine"):
    return P.load(name, [str(home / "data/profiles")])


def video(home, n, what="sound", choice=NO, by="person", profile="mine", then=()):
    """One take where ``what`` was answered; ``then``: more operations after it."""
    take = home / "takes" / f"take-{n}"
    (take / "_rushes" / profile).mkdir(parents=True, exist_ok=True)
    at = f"2026-01-{n:02d}T10:00:00Z"
    ops = [{"op": "a", "set": [{"entry": f"strategy/{what}", "to": {"choice": choice, "by": by, "entries": []}}]}, *then]
    rows = [{"schema": edit_log.SCHEMA, "start": {}}, *({"schema": edit_log.SCHEMA, "by": "person", "at": at, **o} for o in ops)]
    (take / edit_log.LOG).write_text("".join(json.dumps(r) + "\n" for r in rows))
    return take


def learn(home, *args, capsys=None):
    takes = [str(p) for p in sorted((home / "takes").iterdir())]
    code = main(["profile", "learn", "mine", "--json", "--profile-path", str(home / "data/profiles"), "--takes", *takes, *args])
    out = json.loads(capsys.readouterr().out)
    return code, out.get("data") or out


def test_three_videos_with_one_answer_are_offered_once(home, capsys):
    for n in (1, 2):
        take = video(home, n)
        assert style_learn.offer(prof(home), take) is None
    take = video(home, 3)
    got = style_learn.offer(prof(home), take)
    assert got == {"what": "sound", "times": 3, "keys": ["sound.music"], "own": True, "name": "mine"}
    code, d = learn(home, "--write", "--accept", "sound.music", capsys=capsys)
    assert code == 0 and d["written"] == ["sound.music"] and d["undo"] == 1
    p = prof(home)
    assert p.get("sound.music") == "none" and [r["what"] for r in style_learn.settled(p)] == ["sound"]
    assert style_learn.offer(p, take) is None and style_learn.offer(p, video(home, 4)) is None


def test_a_settled_question_is_not_asked_and_can_be_asked_again(home, capsys):
    for n in (1, 2, 3):
        video(home, n)
    learn(home, "--write", "--accept", "sound.music", capsys=capsys)
    q = sketch(spoken(WALK))
    q.prof = prof(home)
    assert "sound" not in q.ask("hands-on") and q.rows()["sound"]["state"] == "known"
    code, d = learn(home, "--ask-again", "sound", capsys=capsys)
    assert code == 0 and d["asked_again"] == ["sound.music"] and d["settled"] == []
    q.prof = prof(home)
    assert "sound" in q.ask("hands-on") and q.prof.get("sound.music") == "auto"
    assert style_learn.offer(q.prof, video(home, 5)) is None  # asking again is a no to the offer as well


def test_a_no_is_remembered(home, capsys):
    for n in (1, 2, 3):
        take = video(home, n)
    learn(home, "--reject", "sound.music", capsys=capsys)
    assert style_learn.offer(prof(home), take) is None
    assert style_learn.offer(prof(home), video(home, 4)) is None  # one more of the same is no new question
    for n in (5, 6, 7):
        take = video(home, n, choice=WARM)
    assert style_learn.offer(prof(home), take)["keys"] == ["sound.music", "sound.music_mood"]  # another answer is


def test_only_the_last_three_answers_a_person_gave_count(home):
    video(home, 1), video(home, 2)
    assert style_learn.offer(prof(home), video(home, 3, choice=WARM)) is None
    video(home, 4), video(home, 5)
    undone = video(home, 6, then=[{"op": "b", "undo": "a"}])
    assert style_learn.offer(prof(home), undone) is None
    assert style_learn.offer(prof(home), video(home, 7, by="rushes")) is None  # "You decide" is no answer
    assert style_learn.offer(prof(home), video(home, 8))["what"] == "sound"


def test_answers_of_one_video_never_become_a_habit(home):
    p = prof(home)
    assert set(strategy.HABITS) == {"look", "sound"}
    for what, choice in (("title", "title:1"), ("order", "filmed"), ("out", "drop:x"), ("opening", "part:x"), ("point", "views"),
                         ("length", "short"), ("look", "closer")):  # fmt: skip
        assert strategy.habit(what, choice, p) == {}
        for n in (1, 2, 3):
            take = video(home, n, what=what, choice=choice)
        assert style_learn.offer(p, take) is None


@pytest.mark.parametrize(
    ("what", "choice"),
    [
        ("look", "still"),
        ("look", "as-is"),
        ("sound", NO),
        ("sound", WARM),
        ("sound", "as-is"),
        ("sound", "place"),
        ("sound", "front"),
    ],
)
def test_every_habit_settles_its_question(home, what, choice, capsys):
    for n in (1, 2, 3):
        take = video(home, n, what=what, choice=choice)
    got = style_learn.offer(prof(home), take)
    assert got["what"] == what
    code, d = learn(home, "--write", "--accept", ",".join(got["keys"]), capsys=capsys)
    assert code == 0 and d["written"] == got["keys"] and not P.validate(prof(home))
    q = sketch(spoken(WALK))
    q.prof = prof(home)
    assert what not in q.ask("hands-on") and [r["what"] for r in style_learn.settled(q.prof)] == [what]


def test_a_built_in_profile_is_not_written(home):
    for n in (1, 2, 3):
        take = video(home, n, profile="talking-head")
    got = style_learn.offer(P.load("talking-head"), take)
    assert got["own"] is False and got["name"] == "my-talking-head"
    takes = [str(p) for p in sorted((home / "takes").iterdir())]
    argv = ["profile", "learn", "talking-head", "--json", "--takes", *takes, "--write", "--accept", "sound.music"]
    assert main(argv) != 0
    assert main([*argv, "--as", got["name"]]) == 0
    assert prof(home, got["name"]).get("sound.music") == "none"
    assert style_learn.offer(P.load("talking-head"), take) is None  # asked once, also where the old profile is used again


def test_an_agent_cannot_settle_what_a_person_is_asked(home, monkeypatch, capsys):
    for n in (1, 2, 3):
        video(home, n)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    code, _ = learn(home, "--write", "--accept", "sound.music", capsys=capsys)
    assert code != 0 and prof(home).get("sound.music") == "auto"


def test_a_locked_setting_is_not_offered(home):
    f = home / "data/profiles/mine.toml"
    f.write_text('locks = ["sound.music"]\n' + f.read_text())
    for n in (1, 2, 3):
        take = video(home, n)
    assert style_learn.offer(prof(home), take) is None


# --------------------------------------------------------------------------------------------- the level of a profile
def test_a_profile_starts_with_a_level_and_a_shared_style_never_brings_one(home):
    from rushes.serve import storyboard

    f = home / "data/profiles/mine.toml"
    f.write_text(f.read_text() + '\n[review]\nlevel = "hands-on"\n')
    p = prof(home)
    assert not P.validate(p) and p.get("review.level") == "hands-on" and P.load("talking-head").get("review.level") == ""
    assert storyboard.levels({"mine": f, "talking-head": P.BUILTIN / "talking-head.toml"}, [str(f.parent)]) == {
        "mine": "hands-on"
    }
    for key in ("review.level", "review.storyboard", "review.signoff"):
        assert share.rule_of(key).cls == "never"
    f.write_text(f.read_text().replace("hands-on", "never"))
    with pytest.raises(P.ProfileError, match=r"review\.level"):
        prof(home)


def test_a_style_of_somebody_else_never_takes_a_question_away(home):
    p = prof(home)
    for source, settled in ((home / "data/profiles/mine.toml", True), (home / "data/hub/someone/calm/1.0.0.toml", False),
                            (P.BUILTIN / "talking-head.toml", False)):  # fmt: skip
        p.source["sound.music"] = str(source)
        assert strategy.own(p, "sound.music") is settled, source


def test_asking_again_about_nothing_is_refused(home):
    with pytest.raises(RushesError):
        style_learn.ask_again(prof(home), ["sound"])
