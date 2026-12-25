"""Learn from my corrections (#392): a profile diff from fixes repeated across takes, with evidence."""

from __future__ import annotations

import json
import tomllib

from rushes import feedback as fb
from rushes import profiles as P
from rushes import style_learn as sl


def _profile(tmp_path, body: str = 'extends = "talking-head"\n'):
    d = tmp_path / "profiles"
    d.mkdir(exist_ok=True)
    (d / "mine.toml").write_text("# mine\n" + body)
    return d, P.load("mine", [str(d)])


def _take(root, name: str, *, profile: dict | None = None, log: list | None = None):
    t = root / name
    (t / "_rushes" / "mine").mkdir(parents=True)
    (t / "edits.json").write_text(json.dumps({"profile": profile or {}}))
    (t / "_rushes" / "mine" / "feedback_log.json").write_text(
        json.dumps({"schema": "rushes.feedback_log/1", "applied": log or []})
    )
    return t


def _entry(i: str, path: str, value, action: str = "reject") -> dict:
    return {
        "entry": i,
        "id": i,
        "action": action,
        "rev": "r",
        "changes": [{"path": path, "op": "set", "value": value, "source": "x"}],
    }


def _move(i: str, kind: str) -> dict:
    return _entry(i, "moves", {"kind": kind, "t": 1.0, "hide": True})


def _takes(tmp_path):
    root = tmp_path / "takes"
    return [
        _take(
            root,
            "a",
            profile={"captions.position": 0.8, "sound.music": "none"},
            log=[_entry("music:a", "profile.sound.music", "none"), _move("move:a1", "ken-burns"), _move("move:a2", "flow")]
            + [_entry("graphic:lower_third:a", "graphics", {"kind": "lower_third", "hold": 3.0}, "change")]
            + [_entry("graphic:title_card:a", "graphics", {"kind": "title_card", "hold": 4.0}, "change")],
        ),
        _take(
            root,
            "b",
            profile={"captions.position": 0.82, "sound.music": "none"},
            log=[_move("move:b1", "ken-burns"), _move("move:b2", "flow")]
            + [_entry("graphic:lower_third:b", "graphics", {"kind": "lower_third", "hold": 3.0}, "change")],
        ),
        _take(
            root,
            "c",
            profile={"captions.position": 0.85, "sound.music": "none", "sound.sfx_mute": ["sfx:1"]},
            log=[_move("move:c1", "ken-burns")]
            + [_entry("graphic:lower_third:c", "graphics", {"kind": "lower_third", "hold": 2.5}, "change")],
        ),
        _take(root, "d", profile={}, log=[]),
    ]


def test_repeated_corrections_propose_a_diff_with_evidence(tmp_path):
    _d, prof = _profile(tmp_path)
    d = sl.propose(prof, _takes(tmp_path))
    rows = {r["key"]: r for r in d["rows"]}
    assert d["takes"] == ["a", "b", "c", "d"]
    assert rows["captions.position"]["proposed"] == 0.82 and rows["captions.position"]["current"] == 0.879
    assert rows["captions.position"]["confidence"] == 0.75 and rows["captions.position"]["evidence"]["takes"] == ["a", "b", "c"]
    assert rows["sound.music"]["proposed"] == "none" and rows["sound.music"]["evidence"]["decisions"] == ["music:a"]
    assert rows["moves.max_per_min"]["proposed"] == 4  # half the subtle preset of 8
    assert rows["moves.max_per_min"]["evidence"]["decisions"] == ["move:a1", "move:b1", "move:c1"]
    assert rows["graphics.hold"]["proposed"] == 3.0  # median of the takes' medians 3.5, 3.0, 2.5
    assert "moves.flow" not in rows  # 2 of 4 takes: under the 60 % share
    assert "sound.sfx_mute" not in rows  # one take's sound ids are never a house-style value
    assert "captions.position: 0.879 -> 0.82" in sl.text_report(d)


def test_a_rule_needs_min_takes_and_min_share(tmp_path):
    _d, prof = _profile(tmp_path)
    takes = _takes(tmp_path)
    assert sl.propose(prof, takes[:2])["rows"] == []  # 2 takes: under the 3-take floor
    more = [*takes, _take(tmp_path / "takes", "e"), _take(tmp_path / "takes", "f")]
    assert sl.propose(prof, more)["rows"] == []  # 3 of 6 takes: under the 60 % share
    assert "moves.flow" not in {r["key"] for r in sl.propose(prof, takes, min_share=0.5)["rows"]}  # 2 < 3 takes
    rows = {r["key"]: r for r in sl.propose(prof, takes, min_share=0.5, min_takes=2)["rows"]}
    assert rows["moves.flow"]["proposed"] is False and rows["moves.flow"]["confidence"] == 0.5


def test_locked_key_is_blocked_and_rejected_rows_are_not_offered_again(tmp_path):
    _d, prof = _profile(tmp_path, 'extends = "talking-head"\nlocks = ["sound.music"]\n')
    takes = _takes(tmp_path)
    d = sl.propose(prof, takes)
    assert [r["key"] for r in d["blocked_by_lock"]] == ["sound.music"]
    row = next(r for r in d["rows"] if r["key"] == "graphics.hold")
    sl.remember_rejected(prof.name, [row])
    d = sl.propose(prof, takes)
    assert [r["key"] for r in d["rejected"]] == ["graphics.hold"] and "graphics.hold" not in {r["key"] for r in d["rows"]}
    (takes[3] / "_rushes" / "mine" / "feedback_log.json").write_text(
        json.dumps({"applied": [_entry("graphic:x:d", "graphics", {"kind": "x", "hold": 3.0}, "change")]})
    )
    assert "graphics.hold" in {r["key"] for r in sl.propose(prof, takes)["rows"]}  # new evidence: offered again


def test_cli_learn_writes_only_accepted_rows(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _profile(tmp_path)
    takes = [str(t) for t in _takes(tmp_path)]
    base = ["profile", "learn", "mine", "--profile-path", str(d), "--takes", *takes]
    assert main([*base, "--json"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert {r["key"] for r in env["data"]["rows"]} >= {"captions.position", "sound.music"}
    assert tomllib.loads((d / "mine.toml").read_text()) == {"extends": "talking-head"}  # nothing written
    assert main([*base, "--write", "--accept", "captions.position"]) == 0
    doc = tomllib.loads((d / "mine.toml").read_text())
    assert doc["captions"] == {"position": 0.82} and "sound" not in doc
    assert doc["provenance"]["captions.position"].startswith("learned from corrections")
    assert (d / "mine.toml").read_text().startswith("# mine\n")


def test_cli_learn_says_whether_the_profile_can_take_the_rows(tmp_path, capsys):
    """The studio's offer after feedback apply shows Accept only for a profile a row can be written into."""
    from rushes.cli import main

    d, _prof = _profile(tmp_path)
    takes = [str(t) for t in _takes(tmp_path)]
    assert main(["profile", "learn", "mine", "--profile-path", str(d), "--takes", *takes, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["own"] is True
    assert main(["profile", "learn", "talking-head", "--takes", *takes, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["own"] is False


def _join_rows(*takes: list[tuple], joins: list | None = None) -> list[dict]:
    """``rule_transitions`` over takes whose log holds ``(join, t, style, scope)`` one after the other."""
    recs = []
    for n, log in enumerate(takes):
        rows, now = [], {}
        for k, (join, t, style, scope) in enumerate(log):
            v = {"join": join, "t": t, "rush": "main", "style": style}
            now[t] = v
            rows.append({"id": f"transition:{n}-{k}", "changes": [{"path": "transitions", "op": "set", "value": v} | scope]})
        recs.append({"take": f"t{n}", "log": rows, "joins": list(now.values()) if joins is None else joins})
    return sl.rule_transitions(P.load("base"), recs, 3, 0.5)


def test_an_answer_in_the_cold_open_does_not_replace_the_one_later() -> None:
    v = {"join": "cut", "t": 6.0, "rush": "main", "style": "none"}
    said = [v, {**v, "t": 9.0, "style": "dissolve"}, {**v, "cold_open": True}]
    log = [{"id": f"transition:{n}", "changes": [{"path": "transitions", "op": "set", "value": x}]} for n, x in enumerate(said)]
    recs = [{"take": n, "log": log, "joins": said} for n in "abc"]
    (row,) = sl.rule_transitions(P.load("base"), recs, 3, 0.5)
    assert row["proposed"] == {"style": "none"}  # two of the three; merged into one it would be a tie


def test_a_changed_chapter_start_teaches_the_chapter_entry() -> None:
    take = [("cut", 6.0, "dissolve", {"scope": fb.CHAPTER})]
    assert [r["key"] for r in _join_rows(take, take, take)] == ["transitions.chapter"]


def test_only_the_last_answer_for_a_join_counts_and_only_while_it_stands() -> None:
    changed_back = [("cut", 6.0, "dissolve", {}), ("cut", 6.0, "none", {})]
    (row,) = _join_rows(changed_back, changed_back, changed_back)
    assert row["proposed"] == {"style": "none"}
    once = [("cut", 6.0, "none", {})]
    assert _join_rows(once, once, once) and not _join_rows(once, once, once, joins=[])  # taken back since


def test_after_an_undo_the_answer_before_it_is_learned() -> None:
    dissolve = {"join": "cut", "t": 6.0, "rush": "main", "style": "dissolve"}
    twice = [("cut", 6.0, "dissolve", {}), ("cut", 6.0, "none", {})]
    (row,) = _join_rows(twice, twice, twice, joins=[dissolve])
    assert row["proposed"] == {"style": "dissolve"}
