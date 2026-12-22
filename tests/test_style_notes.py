"""Style notes to profile values (#391): the phrasebook, the mapping shown, and --write into the user's own profile."""

from __future__ import annotations

import json
import tomllib

import pytest

from rushes import profiles as P
from rushes import style_notes as sn
from rushes.contract import RushesError

MINE = """# my house style: comments stay
description = "mine"
extends = "talking-head"

[captions]
max_chars = 28  # my line length
"""


def _mine(tmp_path, body: str = MINE):
    d = tmp_path / "profiles"
    d.mkdir(exist_ok=True)
    (d / "mine.toml").write_text(body)
    return d, P.load("mine", [str(d)])


class _NoModel:
    enabled = False


def test_phrases_split_at_punctuation_and_conjunctions():
    assert sn.phrases("Tight cuts, big bold captions and no music.\nNo B-roll!") == [
        "tight cuts",
        "big bold captions",
        "no music",
        "no b-roll",
    ]


def test_phrasebook_maps_one_sentence_with_the_mapping_shown(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "tight cuts, big bold captions, no music")
    rows = {r["key"]: r for r in d["rows"]}
    assert rows["cut.max_pause"] == {
        "phrase": "tight cuts",
        "key": "cut.max_pause",
        "current": 0.9,
        "proposed": 0.5,
        "why": "a lower pause limit tightens the pacing",
        "source": "phrasebook",
    }
    assert rows["captions.size"]["proposed"] == 0.065 and rows["captions.size"]["phrase"] == "big bold captions"
    assert rows["sound.music"]["proposed"] == "none"
    assert [r["key"] for r in d["unchanged"]] == ["captions.bold"]  # already bold: shown, not proposed
    assert d["unmapped"] == [] and d["blocked_by_lock"] == []
    text = sn.text_report(d)
    assert 'you said "tight cuts", so cut.max_pause goes from 0.9 to 0.5' in text
    assert "nothing written" in text


def test_at_most_never_loosens_a_value_that_is_already_tighter(tmp_path):
    _d, prof = _mine(tmp_path, MINE + "\n[cut]\nmax_pause = 0.3\n")
    d = sn.propose(prof, "tight cuts")
    assert d["rows"] == [] and d["unchanged"][0]["current"] == 0.3


def test_fewer_and_add_follow_the_current_value_inside_the_schema_bounds(tmp_path):
    _d, prof = _mine(tmp_path, MINE + "\n[moves]\nmax_per_min = 6\n\n[sound]\nmusic_under_db = 39\n")
    rows = {r["key"]: r["proposed"] for r in sn.propose(prof, "fewer zooms; quieter music")["rows"]}
    assert rows["moves.max_per_min"] == 3
    assert rows["sound.music_under_db"] == 40  # 39 + 3, held at the schema's maximum


def test_negated_phrase_is_unmapped_not_turned_round(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "i don't want big captions")
    assert d["rows"] == [] and d["unmapped"] == ["i don't want big captions"]


def test_unknown_phrase_is_unmapped_and_no_model_says_so(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "warm and friendly, no music", _NoModel())
    assert d["unmapped"] == ["warm", "friendly"]
    assert [r["key"] for r in d["rows"]] == ["sound.music"]
    assert any("provider" in w for w in d["warnings"])


def test_two_phrases_on_one_key_keep_the_first_and_list_the_conflict(tmp_path):
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "big captions, small captions")
    assert [(r["key"], r["proposed"]) for r in d["rows"]] == [("captions.size", 0.065)]
    assert d["conflicts"][0]["phrase"] == "small captions" and d["conflicts"][0]["kept"] == "big captions"


def test_locked_key_is_blocked_not_proposed(tmp_path):
    _d, prof = _mine(tmp_path, 'locks = ["sound.music"]\n' + MINE)
    d = sn.propose(prof, "no music, tight cuts")
    assert [r["key"] for r in d["blocked_by_lock"]] == ["sound.music"]
    assert [r["key"] for r in d["rows"]] == ["cut.max_pause"]


def test_every_phrasebook_value_validates_on_the_base_profile():
    prof = P.load("talking-head")
    for e in sn.phrasebook():
        v = sn.value(e, prof.get(e["key"]))
        assert P.value_errors(prof, {e["key"]: v}) == [], e["pattern"]
        assert e["key"] in P.known_keys()


class _Model:
    enabled = True

    def __init__(self, reply: dict):
        self.reply, self.calls = reply, []

    def complete(self, system, user, schema=None, **_kw):
        self.calls.append(user)
        return json.dumps(self.reply)


def test_model_maps_what_the_phrasebook_missed_and_bad_values_never_pass(tmp_path):
    _d, prof = _mine(tmp_path)
    m = _Model({"rows": [{"phrase": "warm", "key": "captions.bold", "value": False, "why": "a calmer line"}]})
    d = sn.propose(prof, "warm, no music", m)
    assert [r["source"] for r in d["rows"]] == ["phrasebook", "model"] and d["unmapped"] == []
    assert "- warm" in m.calls[0] and "no music" not in m.calls[0].split("Phrases:")[1]
    bad = _Model({"rows": [{"phrase": "warm", "key": "captions.size", "value": 9, "why": "x"}]})
    d = sn.propose(prof, "warm", bad)
    assert d["rows"] == [] and d["unmapped"] == ["warm"] and d["warnings"]


def test_cli_proposes_and_writes_nothing_without_write(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _mine(tmp_path)
    before = (d / "mine.toml").read_text()
    rc = main(["profile", "notes", "mine", "--profile-path", str(d), "--text", "tight cuts, no music", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and {r["key"] for r in env["data"]["rows"]} == {"cut.max_pause", "sound.music"}
    assert (d / "mine.toml").read_text() == before


def test_cli_write_accept_keeps_comments_and_stores_the_notes(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _mine(tmp_path)
    args = ["profile", "notes", "mine", "--profile-path", str(d), "--text", "tight cuts, no music", "--write"]
    rc = main([*args, "--accept", "sound.music"])
    out = capsys.readouterr().out
    text = (d / "mine.toml").read_text()
    doc = tomllib.loads(text)
    assert rc == 0 and "wrote 2 key(s)" in out
    assert doc["sound"]["music"] == "none" and "cut" not in doc
    assert doc["style"]["notes"] == "tight cuts, no music"
    assert doc["provenance"]["sound.music"] == 'style note "no music"' and "locks" not in doc
    assert "# my house style: comments stay" in text and "# my line length" in text
    assert P.load("mine", [str(d)]).get("sound.music") == "none"


def test_cli_maps_the_profiles_own_style_notes_and_refuses_a_builtin(tmp_path, capsys):
    from rushes.cli import main

    d, _prof = _mine(tmp_path, MINE + '\n[style]\nnotes = "no music"\n')
    assert main(["profile", "notes", "mine", "--profile-path", str(d), "--json"]) == 0
    assert [r["key"] for r in json.loads(capsys.readouterr().out)["data"]["rows"]] == ["sound.music"]
    assert main(["profile", "notes", "talking-head", "--text", "no music", "--write", "--json"]) != 0
    env = json.loads(capsys.readouterr().out)
    assert not env["ok"] and "built-in" in env["error"]["message"]


def test_accept_naming_no_row_is_refused(tmp_path):
    from rushes.profile_proposal import select

    with pytest.raises(RushesError, match="cut.nope"):
        select([{"key": "cut.max_pause"}], "cut.nope")
