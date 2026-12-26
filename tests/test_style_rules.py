"""The rules of a style (rushes.style_rules): seen, changed, switched off, undone, and which older one is in the way."""

from __future__ import annotations

import json
import threading
import tomllib

import pytest

from rushes import profile_edit, profile_history, style_learn
from rushes import profiles as P
from rushes import style_rules as R
from rushes.contract import RushesError

FILE = """# my own words stay
extends = "talking-head"
locks = ["sound.music"]

[captions]
size = 0.074074  # as big as on my first video
bold = true

[sound]
music = "none"

[style]
notes = "Big captions, no music. Keep my jokes."

[provenance]
"captions.size" = 'style note "big captions"'
"""


@pytest.fixture
def mine(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    d = tmp_path / "profiles"
    d.mkdir()
    (d / "mine.toml").write_text(FILE)

    class Mine:
        path = d / "mine.toml"

        def load(self):
            return P.load("mine", [str(d)])

        def rules(self) -> dict:
            return {r["key"]: r for r in R.rules(self.load())["rules"]}

        def change(self, **kw) -> dict:
            R.change(self.load(), **kw)
            return self.rules()

        def doc(self) -> dict:
            return tomllib.loads(self.path.read_text())

    return Mine()


def test_the_list_says_every_rule_and_where_it_came_from(mine) -> None:
    got = R.rules(mine.load())
    rows = {r["key"]: r for r in got["rules"]}
    assert (
        got["own"] and got["notes"].startswith("Big captions") and set(rows) == {"captions.size", "captions.bold", "sound.music"}
    )
    size = rows["captions.size"]
    assert size["says"] == "Captions 80 px high" and size["from"] == "from your style notes: “big captions”"
    assert size["on"] and size["undo"] is None and size["edit"] == {
        "kind": "number", "min": 0.01, "max": 0.2, "whole": False, "unit": "px", "scale": 1080, "offset": 0, "step": 1,
    }  # fmt: skip
    assert size["else"] == f"Captions {round(P.load('talking-head').get('captions.size') * 1080)} px high"
    assert rows["sound.music"]["state"] == "locked" and rows["captions.bold"]["edit"] == {"kind": "switch"}
    assert not profile_history.versions(mine.path) and mine.path.read_text() == FILE  # looking writes nothing


def test_a_change_touches_only_its_own_rule(mine) -> None:
    rows = mine.change(set_={"captions.size": 0.05})
    assert rows["captions.size"]["says"] == "Captions 54 px high" and rows["captions.size"]["from"] == "changed by you"
    assert rows["captions.size"]["undo"] == "Captions 80 px high" and rows["captions.size"]["at"]
    old = tomllib.loads(FILE)
    now = mine.doc()
    assert now.pop("provenance") == {"captions.size": R.BY_HAND} and old.pop("provenance")
    old["captions"]["size"] = 0.05
    assert now == old and mine.path.read_text().startswith("# my own words stay\n")


def test_off_and_on(mine) -> None:
    rows = mine.change(off=["captions.size"])
    assert not rows["captions.size"]["on"] and rows["captions.size"]["says"] == "Captions 80 px high"
    prof = mine.load()
    assert prof.get("captions.size") == P.load("talking-head").get("captions.size")
    assert mine.doc()["style"]["off"] == {"captions.size": 0.074074}
    rows = mine.change(on=["captions.size"])
    assert rows["captions.size"]["on"] and rows["captions.size"]["from"].startswith("from your style notes")
    assert mine.load().get("captions.size") == 0.074074 and not mine.doc()["style"].get("off")


def test_undo_is_about_one_rule(mine) -> None:
    mine.change(set_={"captions.size": 0.05})
    mine.change(set_={"cut.max_pause": 0.4})
    mine.change(off=["captions.bold"])
    rows = mine.change(undo=["captions.size"])
    assert rows["captions.size"]["value"] == 0.074074 and rows["captions.size"]["from"].startswith("from your style notes")
    assert rows["cut.max_pause"]["value"] == 0.4 and not rows["captions.bold"]["on"]  # what came after stays
    assert rows["cut.max_pause"]["undo"] == "This rule goes away"
    rows = mine.change(undo=["cut.max_pause", "captions.bold"])
    assert "cut.max_pause" not in rows and rows["captions.bold"]["on"]
    assert mine.change(undo=["captions.size"])["captions.size"]["value"] == 0.05  # and an undo can be undone


def test_a_rule_can_be_taken_out_and_come_back(mine) -> None:
    assert "captions.bold" not in mine.change(remove=["captions.bold"])
    with pytest.raises(RushesError, match="no rule"):
        mine.change(off=["captions.bold"])
    assert mine.change(undo=["captions.bold"])["captions.bold"]["value"] is True


def test_a_transition_is_a_rule_like_any_other(mine) -> None:
    rows = mine.change(set_={"transitions.cut": {"style": "dissolve", "duration_s": 0.3}})
    assert rows["transitions.cut"]["says"] == "At cuts: a 0.3 s dissolve"
    labels = {c["value"]: c["label"] for c in rows["transitions.cut"]["edit"]["choices"]}
    assert labels == {"": "What suits the picture", "none": "Straight cut", "dissolve": "Dissolve"}
    rows = mine.change(set_={"transitions.cut": {"style": "none"}})
    assert mine.doc()["transitions"]["cut"] == {"style": "none"}
    assert not mine.change(off=["transitions.cut"])["transitions.cut"]["on"]
    assert mine.change(on=["transitions.cut"])["transitions.cut"]["value"] == {"style": "none"}


def test_lock_and_let_the_ai_choose(mine) -> None:
    assert mine.change(lock=["captions.size"])["captions.size"]["state"] == "locked"
    assert mine.doc()["locks"] == ["captions.size", "sound.music"]
    rows = mine.change(unlock=["captions.size", "sound.music"])
    assert {rows[k]["state"] for k in ("captions.size", "sound.music")} == {"ai"}
    mine.path.write_text(mine.path.read_text().replace("[style]\n", '[style]\nchoose = ["captions.bold"]\n'))
    assert mine.rules()["captions.size"]["state"] == "fixed"
    mine.change(lock=["captions.size"])
    assert mine.change(unlock=["captions.size"])["captions.size"]["state"] == "ai"  # unlocking lets it choose
    assert mine.doc()["style"]["choose"] == ["captions.bold", "captions.size"]


@pytest.mark.parametrize(
    "bad",
    [
        {"set_": {"captions.size": "huge"}}, {"set_": {"captions.sise": 0.05}}, {"set_": {"llm.provider": "none"}}, {"on": ["cut.tail"]},
        {"set_": {"captions.size": 0.05}, "off": ["captions.size"]}, {"undo": ["captions.size"]}, {},
    ],
)  # fmt: skip
def test_a_wrong_change_writes_nothing(mine, bad) -> None:
    with pytest.raises(RushesError):
        R.change(mine.load(), **bad)
    assert mine.path.read_text() == FILE


def test_who_may_change_a_rule(mine, monkeypatch) -> None:
    with pytest.raises(RushesError, match="built-in"):
        R.change(P.load("talking-head"), set_={"captions.size": 0.05})
    assert R.rules(P.load("talking-head")) == {"profile": "talking-head", "own": False, "notes": "", "rules": []}
    prof = mine.load()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="agent"):
        R.change(prof, off=["captions.size"])
    assert mine.path.read_text() == FILE


def test_two_changes_at_once_both_count(mine) -> None:
    prof, keys = mine.load(), {"cut.max_pause": 0.4, "cut.min_piece": 0.8, "graphics.hold": 3.0, "moves.max_per_min": 4.0}
    ts = [threading.Thread(target=R.change, args=(prof,), kwargs={"set_": {k: v}}) for k, v in keys.items()]
    [t.start() for t in ts], [t.join() for t in ts]
    assert {k: mine.load().get(k) for k in keys} == keys


def test_a_layout_the_editor_cannot_follow_is_refused_whole(mine) -> None:
    text = FILE.replace(
        "[captions]\nsize = 0.074074  # as big as on my first video\nbold = true\n", "captions = { size = 0.07, bold = true }\n"
    )
    mine.path.write_text(text)
    with pytest.raises(RushesError, match="line edits"):
        mine.change(off=["captions.size"])
    assert mine.path.read_text() == text and not profile_history.versions(mine.path)


# ------------------------------------------------------------------------------------------------ an older rule in the way
def test_conflicts_name_the_older_rule(mine) -> None:
    prof = mine.load()
    kinds = {c["kind"]: c["says"] for c in R.conflicts(prof, "captions.size", 64 / 1080)}
    assert kinds["rule"] == "Replaces your rule “Captions 80 px high” (from your style notes: “big captions”)."
    assert kinds["notes"] == "Your style notes ask for “big captions”."
    assert not R.conflicts(prof, "captions.size", prof.get("captions.size"))  # the same value is no conflict
    assert not R.conflicts(prof, "cut.max_pause", 0.4)
    locked = {c["kind"] for c in R.conflicts(prof, "sound.music", "auto")}
    assert locked == {"rule", "notes", "lock"}
    mine.change(off=["captions.bold"])
    (c,) = R.conflicts(mine.load(), "captions.bold", False)
    assert c["kind"] == "off" and c["says"].startswith("You switched this rule off: “Bold captions”")


def test_a_target_the_rule_keeps_out_of_reach_is_a_conflict(mine) -> None:
    mine.path.write_text(
        FILE + "\n[style.targets]\nzooms_per_min = { value = 6, tolerance = 1 }\nmusic_share = { value = 0.5 }\n"
    )
    prof = mine.load()
    assert [c["says"] for c in R.conflicts(prof, "moves.max_per_min", 3)] == ["Your style aims at 6 camera moves a minute."]
    assert not R.conflicts(prof, "moves.max_per_min", 5)
    assert [c["says"] for c in R.conflicts(prof, "moves.style", "off")] == ["Your style aims at 6 camera moves a minute."]


def test_a_proposal_from_corrections_is_one_sentence_with_its_conflicts(mine, tmp_path) -> None:
    takes = []
    for n in "abc":
        t = tmp_path / "takes" / n
        (t / "_rushes" / "mine").mkdir(parents=True)
        (t / "edits.json").write_text(json.dumps({"profile": {"captions.size": 0.05926}}))
        takes.append(t)
    (row,) = style_learn.propose(mine.load(), takes)["rows"]
    assert row["says"] == "Captions 64 px high instead of 80" and [c["kind"] for c in row["conflicts"]] == ["rule", "notes"]
    style_learn.settle(mine.load(), takes, ["captions.size"])
    assert style_learn.propose(mine.load(), takes)["rows"] == []  # answered another way: settled for this evidence


def test_the_command_lists_and_changes(mine, capsys, monkeypatch) -> None:
    from rushes.cli import main

    args = ["profile", "rules", "mine", "--profile-path", str(mine.path.parent)]
    assert main(args) == 0 and "Captions 80 px high" in capsys.readouterr().out
    assert main([*args, "--json", "--set", "captions.size=0.05", "--lock-keys", "captions.size", "--keys", "cut.max_pause"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert d["saved"] == {"captions.size": 0.05} and d["undo"] == 1 and d["own_keys"] == ["captions.size"]
    assert d["settings"][0]["key"] == "cut.max_pause" and d["settings"][0]["edit"]["kind"] == "number"
    assert main([*args, "--json", "--undo", "captions.size"]) == 0
    assert mine.load().get("captions.size") == 0.074074


def test_an_old_file_without_any_of_this_loads_as_before(tmp_path) -> None:
    (tmp_path / "old.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.5\n')
    prof = P.load("old", [str(tmp_path)])
    assert prof.get("style.off") == {} and [r["says"] for r in R.rules(prof)["rules"]] == ["Pauses of at most 0.5 s"]
    profile_edit.set_key(tmp_path / "old.toml", "transitions.cut", {"style": "none"}, provenance="x", lock=False)
    assert P.load("old", [str(tmp_path)]).get("transitions.cut") == {"style": "none"}


def test_saving_the_profile_again_from_the_studio_keeps_its_rules(tmp_path) -> None:
    """The sliders write a whole file. What they cannot show must not get lost on the way."""
    from rushes.profile_builder import defaults, save_profile

    given = {**defaults(), "name": "Mine", "base_profile": "talking-head"}
    path = save_profile(given, directory=tmp_path, keys={"moves.style": "off", "captions.size": 0.06})
    prof = lambda: P.load("mine", [str(tmp_path)])  # noqa: E731
    R.change(
        prof(),
        set_={"transitions.cut": {"style": "none"}, "broll.max_per_min": 3.0, "graphics.hold": 3.0},
        lock=["cut.max_pause"],
    )
    R.change(prof(), off=["graphics.hold"], set_={"style.notes": "calm"})
    path.write_text(path.read_text() + "\n[style.targets]\ncuts_per_min = { value = 9.0 }\n")
    save_profile(given, directory=tmp_path, overwrite=True, keys={"captions.size": 0.07}, cleared=["moves.style"])
    now = prof()
    assert now.get("transitions.cut") == {"style": "none"} and now.get("broll.max_per_min") == 3.0
    assert now.get("locks") == ["cut.max_pause"] and now.get("style.targets") == {"cuts_per_min": {"value": 9.0}}
    assert now.get("style.off") == {"graphics.hold": 3.0} and now.get("style.notes") == "calm"
    assert now.get("captions.size") == 0.07 and now.get("moves.style") == P.load("talking-head").get("moves.style")  # taken back
    assert now.provenance["broll.max_per_min"] == R.BY_HAND
    assert R.rules(now)["rules"] and R.change(now, on=["graphics.hold"])  # and the file can still be edited
    save_profile(given, directory=tmp_path, overwrite=True, keys={})  # another profile under this name: nothing stays
    assert prof().get("transitions.cut") == {} and not prof().get("locks")


def test_every_setting_can_be_typed_in_the_unit_it_is_said_in(mine) -> None:
    from rushes.style_rules import settable

    prof = mine.load()
    rows = {r["key"]: r for r in R.settings(prof, sorted(k for k in prof.values if settable(k)))}
    assert len(rows) > 60
    e = rows["captions.position"]["edit"]
    assert (
        round(e["offset"] + e["scale"] * prof.get("captions.position")) == 131 and "131 px" in rows["captions.position"]["says"]
    )
    assert rows["cut.max_pause"]["edit"]["unit"] == "s" and rows["sound.music_under_db"]["edit"]["unit"] == "dB"
    assert rows["moves.max_per_min"]["edit"]["unit"] == "" and rows["bokeh.strength"]["edit"]["unit"] == "%"
    assert not any(k.endswith(("library", "lut", "_env", "url")) for k in rows)  # never a file or an address
    for r in rows.values():
        assert r["label"] and r["says"], r["key"]


# ------------------------------------------------------------------------------------------------ files people write
def test_a_shared_file_never_changes(mine, monkeypatch) -> None:
    prof = mine.load()
    monkeypatch.setattr(P, "shared_file", lambda path: True)
    for call in (
        lambda: R.change(prof, set_={"captions.size": 0.05}),
        lambda: profile_edit.set_rules(mine.path, {"captions.size": None}, reason="x"),
        lambda: profile_edit.unset_keys(mine.path, ["captions.size"], reason="x"),
    ):
        with pytest.raises(RushesError, match="shared style"):
            call()
    assert mine.path.read_text() == FILE and not R.rules(prof)["own"]


def test_comments_and_line_ends_stay(mine) -> None:
    mine.path.write_bytes(FILE.replace("\n", "\r\n").encode())
    mine.change(set_={"captions.size": 0.05, "sound.music": "auto"}, unlock=["sound.music"])
    raw = mine.path.read_bytes()
    assert b"size = 0.05  # as big as on my first video\r\n" in raw and raw.count(b"\n") == raw.count(b"\r\n")
    profile_edit.set_key(mine.path, "captions.size", 0.06, provenance="a # b", lock=False)
    assert b"size = 0.06  # as big as on my first video\r\n" in mine.path.read_bytes()


def test_a_rule_that_stands_as_a_table_of_its_own(mine) -> None:
    mine.path.write_text(FILE + '\n[transitions.cut]\nstyle = "dissolve"\nduration_s = 0.4\n\n[cut]\nmax_pause = 0.5\n')
    assert mine.change(set_={"transitions.cut": {"style": "none"}})["transitions.cut"]["value"] == {"style": "none"}
    rows = mine.change(undo=["transitions.cut"])
    assert rows["transitions.cut"]["value"] == {"style": "dissolve", "duration_s": 0.4} and rows["cut.max_pause"]["value"] == 0.5
    mine.path.write_text(FILE + '\n[transitions.cut]\nstyle = "dissolve"\n')
    assert not mine.change(off=["transitions.cut"])["transitions.cut"]["on"]


def test_words_saved_alone_can_be_undone(mine) -> None:
    mine.change(set_={"style.notes": "calm"})
    mine.change(undo=["style.notes"])
    assert mine.doc()["style"]["notes"].startswith("Big captions") and "style.notes" not in mine.rules()


def test_a_version_that_cannot_be_read_says_nothing_about_a_rule(mine) -> None:
    mine.change(set_={"captions.size": 0.05})
    good = mine.path.read_text()
    mine.path.write_text("[captions\n")
    profile_history.snapshot(mine.path, "broken by hand")
    mine.path.write_text(good)
    rows = mine.rules()
    assert rows["captions.size"]["undo"] == "Captions 80 px high" and rows["captions.bold"]["undo"] is None
    assert mine.change(undo=["captions.size"])["captions.size"]["value"] == 0.074074


def test_a_wish_for_fewer_does_not_argue_with_fewer_still(mine) -> None:
    mine.path.write_text(FILE.replace("Big captions, no music. Keep my jokes.", "a few zooms"))
    mine.change(set_={"moves.max_per_min": 3})
    notes = lambda v: [c for c in R.conflicts(mine.load(), "moves.max_per_min", v) if c["kind"] == "notes"]  # noqa: E731
    assert not notes(2) and notes(6)


def test_a_slider_saved_while_a_rule_changes_loses_neither(tmp_path) -> None:
    from rushes.profile_builder import defaults, save_profile

    given = {**defaults(), "name": "Mine", "base_profile": "talking-head"}
    save_profile(given, directory=tmp_path, keys={})
    prof = P.load("mine", [str(tmp_path)])
    keys = {"cut.min_piece": 0.8, "graphics.hold": 3.0, "broll.max_per_min": 4.0, "moves.max_per_min": 4.0}
    ts = [threading.Thread(target=R.change, args=(prof,), kwargs={"set_": {k: v}}) for k, v in keys.items()]
    save = {"directory": tmp_path, "overwrite": True, "keys": {"captions.size": 0.07}, "cleared": []}
    ts[2:2] = [threading.Thread(target=save_profile, args=(given,), kwargs=save) for _ in range(3)]
    [t.start() for t in ts], [t.join() for t in ts]
    now = P.load("mine", [str(tmp_path)])
    assert {k: now.get(k) for k in keys} == keys and now.get("captions.size") == 0.07


def test_quoted_names_are_carried_over(tmp_path) -> None:
    from rushes.profile_builder import defaults, save_profile

    given = {**defaults(), "name": "Mine", "base_profile": "talking-head"}
    path = save_profile(given, directory=tmp_path, keys={})
    path.write_text(
        path.read_text()
        + '\n[style.targets]\n"cuts_per_min" = { value = 9.0 }\n\n["graphics"]\n"hold" = 3.0\n\n[lint.proper]\n"rocket 🚀" = "Rocket"\n'
    )
    save_profile(given, directory=tmp_path, overwrite=True, keys={"captions.size": 0.07}, cleared=[])
    now = P.load("mine", [str(tmp_path)])
    assert now.get("lint.proper")["rocket 🚀"] == "Rocket"
    assert now.get("graphics.hold") == 3.0 and now.get("style.targets") == {"cuts_per_min": {"value": 9.0}}


def test_every_way_of_writing_takes_a_table_of_its_own(mine) -> None:
    mine.path.write_text(
        FILE + '\n[transitions.cut]\n# I like it hard\nstyle = "none"\n\n# ---- my pace ----\n[cut]\nmax_pause = 0.5\n'
    )
    profile_edit.set_key(mine.path, "transitions.cut", {"style": "dissolve"}, provenance="kept", lock=False)
    text = mine.path.read_text()
    assert (
        mine.doc()["transitions"]["cut"] == {"style": "dissolve"} and "# I like it hard" in text and "# ---- my pace ----" in text
    )
    mine.path.write_text(FILE + '\n[transitions.cut]\nstyle = "none"\n')
    profile_edit.unset_keys(mine.path, ["transitions.cut"], reason="x")
    assert "transitions" not in {k: v for k, v in mine.doc().items() if v}


def test_a_comment_goes_off_and_comes_back_with_its_rule(mine) -> None:
    mine.change(off=["captions.size"])
    assert '"captions.size" = 0.074074  # as big as' in mine.path.read_text()
    mine.change(on=["captions.size"])
    text = mine.path.read_text()
    assert "size = 0.074074  # as big as on my first video\n" in text and text.count("# as big as") == 1


def test_a_lock_changed_on_another_page_stays_changed(mine) -> None:
    mine.path.write_text(FILE.replace('locks = ["sound.music"]', 'locks = ["captions.size", "sound.music"]'))
    old = mine.load()  # what a second page still holds
    mine.change(unlock=["captions.size"])
    R.change(old, lock=["cut.max_pause"])
    assert mine.doc()["locks"] == ["cut.max_pause", "sound.music"]


@pytest.mark.parametrize(
    ("notes", "key", "proposed", "against"),
    [
        ("fewer zooms", "moves.max_per_min", 2, False), ("fewer zooms", "moves.max_per_min", 6, False),
        ("fewer zooms", "moves.max_per_min", 12, True), ("a few zooms", "moves.max_per_min", 0, True),
        ("two line captions", "captions.lines", 3, True), ("two line captions", "captions.lines", 2, False),
    ],
)  # fmt: skip
def test_the_notes_are_read_the_way_they_are_meant(mine, notes, key, proposed, against) -> None:
    mine.path.write_text(f'extends = "talking-head"\n[style]\nnotes = "{notes}"\n')
    assert bool([c for c in R.conflicts(mine.load(), key, proposed) if c["kind"] == "notes"]) is against


@pytest.mark.parametrize(
    ("notes", "proposed", "against"),
    [("less b-roll", 0, True), ("less b-roll", 1, False), ("more b-roll", 0, False), ("lots of b-roll", 0, False), ("lots of b-roll", 1, True)],
)  # fmt: skip
def test_no_limit_at_all_is_more_than_any_number(mine, notes, proposed, against) -> None:
    mine.path.write_text(f'extends = "talking-head"\n[style]\nnotes = "{notes}"\n')
    assert bool([c for c in R.conflicts(mine.load(), "broll.max_per_min", proposed) if c["kind"] == "notes"]) is against


def test_a_file_replaced_at_the_same_moment_is_not_written_over(mine, monkeypatch) -> None:
    real = profile_history.snapshot

    def replaced(path, reason):
        real(path, reason)
        path.write_text('extends = "talking-head"\n')  # another page saves a new profile under this name

    monkeypatch.setattr(profile_history, "snapshot", replaced)
    with pytest.raises(RushesError, match="same moment"):
        mine.change(set_={"captions.size": 0.05})
    assert mine.path.read_text() == 'extends = "talking-head"\n'


# ------------------------------------------------------------------------------------------------ parents in several folders
@pytest.fixture
def spread(tmp_path, monkeypatch):
    """A profile whose parents are in two other folders, all named on the command line."""
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    dirs = [tmp_path / n for n in ("one", "two", "three")]
    for d, name, body in zip(
        dirs,
        ("mine", "middle", "root"),
        (
            'extends = "middle"\n[captions]\nsize = 0.07\n',
            'extends = "root"\n[captions]\nsize = 0.06\n',
            'extends = "talking-head"\n[captions]\nsize = 0.05\n[cut]\nmax_pause = 0.9\n',
        ),
        strict=True,
    ):
        d.mkdir()
        (d / f"{name}.toml").write_text(body)
    return dirs


def test_rules_of_a_profile_whose_parents_are_in_two_folders(spread, capsys) -> None:
    from rushes.cli import main

    flags = [x for d in spread for x in ("--profile-path", str(d))]
    said = lambda *more: (main(["profile", "rules", "mine", *flags, "--json", *more]), json.loads(capsys.readouterr().out))  # noqa: E731
    code, got = said()
    (size,) = got["data"]["rules"]
    assert code == 0 and size["else"] == f"Captions {round(0.06 * 1080)} px high"  # what the middle one says
    assert said("--off", "captions.size")[0] == 0 and said("--set", "cut.max_pause=0.5")[0] == 0
    prof = P.load("mine", [str(d) for d in spread])
    assert prof.get("captions.size") == 0.06 and prof.get("cut.max_pause") == 0.5
    assert R.without(prof, {"cut.max_pause"}).get("cut.max_pause") == 0.9
    assert R.without(prof, {"cut.max_pause"}).extra == prof.extra
    assert R.explained(prof, [{"key": "cut.max_pause", "current": 0.5, "proposed": 0.7}])[0]["conflicts"]


def test_a_parent_that_is_gone_stops_no_list(spread) -> None:
    prof = P.load("mine", [str(d) for d in spread])
    (spread[2] / "root.toml").unlink()
    assert R.rules(prof)["rules"][0]["else"] == ""  # nothing is known below it, and nothing fails


@pytest.mark.parametrize("answer", ["learn", "copy"])
def test_learn_reads_and_copies_a_profile_whose_parents_are_in_two_folders(spread, tmp_path, capsys, answer) -> None:
    from rushes.cli import main

    from .test_style_learn import _take

    takes = [str(_take(tmp_path / "takes", n, profile={"captions.position": 0.82})) for n in "abc"]
    flags = [x for d in spread for x in ("--profile-path", str(d))]
    more = ["--write", "--as", "other"] if answer == "copy" else []
    assert main(["profile", "learn", "mine", *flags, "--takes", *takes, "--json", *more]) == 0
    got = json.loads(capsys.readouterr().out)["data"]
    assert [r["key"] for r in got["rows"]] == ["captions.position"]
    if answer == "copy":
        assert P.load("other", [str(d) for d in spread]).get("captions.position") == 0.82


# ------------------------------------------------------------------------------------------------ files, comments and locks
def test_only_what_was_taken_back_leaves_the_file(tmp_path, monkeypatch) -> None:
    """The studio sends every question, also the ones it leaves empty: only ``cleared`` says what was taken back. A size
    set as a rule beside the open page, or a font folder written by hand, stays."""
    from rushes.profile_builder import defaults, save_profile

    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    given = {**defaults(), "name": "Mine", "base_profile": "talking-head", "accent_colour": ""}
    path = save_profile(given, directory=tmp_path, keys={})
    R.change(P.load("mine", [str(tmp_path)]), set_={"render.width": 1280, "render.height": 720})
    path.write_text(path.read_text() + '\n[brand_values]\nfont_dir = "/my/fonts"\nfont = "Mine"\n')
    said = lambda cleared: P.flatten(tomllib.loads(save_profile(  # noqa: E731
        given | {"pacing": "tight"}, directory=tmp_path, overwrite=True, keys={}, cleared=cleared).read_text()))  # fmt: skip
    now = said([])
    assert (now["render.width"], now["brand_values.font_dir"], now["brand_values.font"]) == (1280, "/my/fonts", "Mine")
    now = said(["render.width", "brand_values.font"])
    assert not {"render.width", "brand_values.font"} & now.keys() and now["render.height"] == 720


def test_a_byte_order_mark_costs_no_rule_when_the_studio_saves(tmp_path, monkeypatch) -> None:
    """Some editors put three bytes in front of a file. The profile loads with them, so a save has to read it too."""
    from rushes.profile_builder import defaults, save_profile

    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    given = {**defaults(), "name": "Mine", "base_profile": "talking-head"}
    path = save_profile(given, directory=tmp_path, keys={})
    text = 'locks = ["cut.max_pause"]\n' + path.read_text(encoding="utf-8")
    text += '\n[transitions]\ncut = { style = "none" }\n\n[style.off]\n"graphics.hold" = 3.0\n'
    path.write_text(text, encoding="utf-8-sig", newline="\r\n")
    save_profile(given, directory=tmp_path, overwrite=True, keys={"captions.size": 0.07}, cleared=[])
    now = P.load("mine", [str(tmp_path)])
    assert now.get("locks") == ["cut.max_pause"] and now.get("transitions.cut") == {"style": "none"}
    assert now.get("style.off") == {"graphics.hold": 3.0} and now.get("captions.size") == 0.07


@pytest.mark.parametrize("broken", [b'locks = ["cut.max_pause"\n', b'# caf\xe9\nlocks = ["cut.max_pause"]\n'])
def test_a_file_that_cannot_be_read_is_not_saved_over(tmp_path, monkeypatch, broken) -> None:
    from rushes.profile_builder import ProfileBuilderError, defaults, save_profile

    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    monkeypatch.setattr("rushes.cache._on_windows", lambda: False)
    given = {**defaults(), "name": "Mine", "base_profile": "talking-head"}
    path = save_profile(given, directory=tmp_path, keys={})
    path.write_bytes(broken)
    with pytest.raises(ProfileBuilderError, match="cannot be read") as e:
        save_profile(given, directory=tmp_path, overwrite=True, keys={}, cleared=[])
    assert "text editor" in e.value.fix  # the answers are not what is wrong
    assert path.read_bytes() == broken


@pytest.mark.parametrize("header", ["[[cards.sources]]", "[[ cards.sources ]]  # mine"])
def test_a_rule_before_a_list_of_tables_goes_off_on_and_back(mine, header) -> None:
    source = f'{header}\nphrase = "the paper"\nurl = "https://example.com"\n\n'
    mine.path.write_text(FILE.replace("[sound]\n", source + "[sound]\n"))
    sources = mine.doc()["cards"]
    assert mine.change(off=["captions.size"])["captions.size"]["on"] is False
    assert mine.change(on=["captions.size"])["captions.size"]["on"] is True
    mine.change(set_={"captions.size": 0.05, "captions.lines": 2})
    assert mine.change(undo=["captions.size"])["captions.size"]["value"] == 0.074074
    mine.change(remove=["captions.bold"])
    doc = mine.doc()
    assert doc["captions"] == {"size": 0.074074, "lines": 2} and doc["cards"] == sources and doc["sound"] == {"music": "none"}


def test_a_line_of_a_list_or_a_text_is_no_table(mine) -> None:
    """The last row of a list of lists, on a line of its own, looks like the start of a table."""
    rows = 'marks = [\n  [[1, 2]],  # ]\n  [\n    ["captions"],\n    ["sound"]\n  ],\n  [[3, 4]]\n]\n'
    text = 'words = """\n[captions]\n[sound]"""  # [sound]\n'
    for more in (rows, text, rows + text):
        lines = ("[own]\n" + more + FILE).splitlines()
        assert list(profile_edit._headers(lines).values()) == ["own", "captions", "sound", "style", "provenance"]
        lines = profile_edit._set_in_table(lines, "own", "last", "1")
        assert tomllib.loads("\n".join(lines))["own"]["last"] == 1
    mine.path.write_text(FILE.replace('locks = ["sound.music"]', 'locks = [\n["sound.music"]\n]'))
    lines = profile_edit._drop(mine.path.read_text().splitlines(), "captions", "size")
    assert tomllib.loads("\n".join(lines)) == {**mine.doc(), "captions": {"bold": True}}


def test_quotes_in_a_comment_lose_no_comment(mine) -> None:
    several = """locks = [\n  "sound.music",  # not ''' a text\n]  # the end"""
    mine.path.write_text(FILE.replace('locks = ["sound.music"]', several))
    mine.change(lock=["cut.max_pause"])
    assert "# not ''' a text  # the end" in mine.path.read_text()
    mine.path.write_text(
        FILE.replace('notes = "Big captions, no music. Keep my jokes."', 'notes = """\nBig # captions"""  # mine')
    )
    mine.change(set_={"style.notes": "calm"})
    assert 'notes = "calm"  # mine\n' in mine.path.read_text()
    for text in ('"""12" screens # 1 choice\n# no comment\ntight""" # c1 """ x', "'''don't # shout\n# no comment''' # c1 ''' x"):
        mine.path.write_text(FILE.replace('"Big captions, no music. Keep my jokes."', text))
        mine.change(set_={"style.notes": "calm"})
        line = next(x for x in mine.path.read_text().splitlines() if x.startswith("notes = "))
        assert line in ('notes = "calm"  # c1 """ x', "notes = \"calm\"  # c1 ''' x")


def test_a_new_profile_builds_on_one_from_another_folder(spread, tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from rushes import edit_effects
    from rushes.cli import main

    monkeypatch.chdir(tmp_path)
    flags = [x for d in spread for x in ("--profile-path", str(d))]
    assert main(["profile", "new", "other", "--extends", "mine", *flags]) == 0
    prof = P.with_take_values(P.load("mine", [str(d) for d in spread]), {"cut.max_pause": 0.4}, "edits.json")
    assert edit_effects._shared(SimpleNamespace(profile=prof), "cut.max_pause") == 0.9  # what the style itself says


def test_the_comments_of_a_table_go_off_and_come_back_with_its_rule(mine) -> None:
    mine.path.write_text(FILE + '\n[transitions.cut]  # mine\nstyle = "dissolve"  # soft\nduration_s = 0.4  # and slow\n')
    mine.change(off=["transitions.cut"])
    mine.change(on=["transitions.cut"])
    line = next(x for x in mine.path.read_text().splitlines() if x.startswith("cut = "))
    assert line.endswith("  # mine  # soft  # and slow") and mine.doc()["transitions"]["cut"]["duration_s"] == 0.4
    mine.path.write_text(FILE + '\n[transitions.cut]\nstyle = "dissolve"  # soft\n')
    mine.change(set_={"transitions.cut": {"style": "none"}})
    assert 'cut = { style = "none" }  # soft' in mine.path.read_text()


def test_a_list_over_several_lines_can_be_changed(mine) -> None:
    several = 'locks = [\n  "sound.music",  # a # in "words"\n  # on its own\n  "cut.max_pause",\n]  # the end'
    mine.path.write_text(FILE.replace('locks = ["sound.music"]', several))
    mine.change(lock=["captions.size"])
    assert mine.doc()["locks"] == ["captions.size", "cut.max_pause", "sound.music"]
    text = mine.path.read_text()
    assert all(x in text for x in ('# a # in "words"', "# on its own", "# the end"))
    mine.path.write_text(FILE.replace('locks = ["sound.music"]', several))
    mine.change(unlock=["sound.music", "cut.max_pause"])
    assert mine.doc()["locks"] == [] and mine.doc()["captions"]["bold"] is True


def test_a_value_over_several_lines_goes_and_comes_back(mine) -> None:
    mine.path.write_text(FILE + '\n[transitions]\nstyle = """\ndissolve"""\n[sound.duck]\n')
    before = mine.doc()["transitions"]["style"]
    mine.change(off=["transitions.style"])
    assert "transitions" not in {k: v for k, v in mine.doc().items() if v}
    profile_edit.set_key(mine.path, "captions.bold", False, provenance="x", lock=False)
    assert mine.doc()["style"]["off"]["transitions.style"] == before


def test_a_lock_must_name_a_setting(mine) -> None:
    before = mine.path.read_text()
    with pytest.raises(RushesError, match="captions.szie") as e:
        mine.change(lock=["captions.szie"])
    assert "captions.size" in e.value.fix and mine.path.read_text() == before
    with pytest.raises(RushesError, match="captoins"):
        mine.change(unlock=["captoins"])
    mine.change(lock=["cut.max_pause", "graphics"])  # a setting, or a whole section
    mine.path.write_text(mine.path.read_text().replace('"graphics"', '"grafics"'))  # misspelled by hand once
    mine.change(unlock=["grafics"])
    assert mine.doc()["locks"] == ["cut.max_pause", "sound.music"]
