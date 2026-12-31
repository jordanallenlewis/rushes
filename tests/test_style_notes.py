"""Style notes to profile values (#391): the phrasebook, the mapping shown, and --write into the user's own profile."""

from __future__ import annotations

import json
import tomllib

import jsonschema
import pytest

from rushes import llm
from rushes import profiles as P
from rushes import style_notes as sn
from rushes.contract import RushesError
from rushes.setkeys import SAFE_SET_KEYS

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
        "label": "Longest pause kept (s)",
        "sure": True,
    }
    assert rows["captions.size"]["proposed"] == pytest.approx(0.0936) and rows["captions.size"]["phrase"] == "big bold captions"
    assert rows["sound.music"]["proposed"] == "none"
    assert [r["key"] for r in d["unchanged"]] == ["captions.bold"]  # already bold: shown, not proposed
    assert d["unmapped"] == [] and d["blocked_by_lock"] == []
    text = sn.text_report(d)
    assert 'you said "tight cuts", so cut.max_pause goes from 0.9 to 0.5' in text
    assert "nothing written" in text


def test_everyday_wishes_reach_the_settings_that_exist(tmp_path):
    _d, prof = _mine(tmp_path)

    def put(text):
        d = sn.propose(prof, text)
        assert not d["unmapped"] and not d["warnings"], (text, d)
        return {r["key"]: r["proposed"] for r in d["rows"]}

    got = put("Captions in yellow, portrait")
    assert got["brand_values.accent_color"] == "#FFD60A"
    assert (got["render.width"], got["render.height"]) == (1080, 1920) and got["captions.max_chars"] <= 18
    assert put("use a serif font") == {"brand_values.font": "Instrument Serif"}
    assert put("black and white") == {"picture.eq": "saturation=0"}
    assert put("music only at the start and the end") == {"sound.music_where": "bookends"}
    assert put("keep it under two minutes") == {"cut.selector_target_s": 120.0, "cut.selector": "earned-value"}
    assert put("subtitles at the top") == {"captions.position": 0.107}
    assert put("open with the strongest line") == {"cut.cold_open": "auto"}
    assert put("landscape") == {} and put("music a bit softer") == {"sound.music_under_db": 27.0}
    prof.values["picture.eq"] = "contrast=1.03:saturation=1.08"
    assert put("in black and white") == {"picture.eq": "contrast=1.03:saturation=0"}
    assert set(got) <= sn.proposable()


@pytest.mark.parametrize(
    "text", ["cut on the beat", "hold the last shot for about 3 seconds", "keep it under 5 seconds", "not in black and white"]
)
def test_a_wish_that_would_do_nothing_or_something_else_is_not_mapped(tmp_path, text):
    _d, prof = _mine(tmp_path)
    assert sn.propose(prof, text)["rows"] == [] and sn.propose(prof, text)["unmapped"] == [text]


def test_the_beat_is_a_setting_of_an_edit_cut_to_music(tmp_path):
    _d, prof = _mine(tmp_path, MINE + '\n[cut]\nengine = "highlights"\n')
    assert [r["key"] for r in sn.propose(prof, "cut on the beat")["rows"]] == ["cut.on_beat"]


def test_what_nothing_follows_is_named(tmp_path):
    _d, prof = _mine(tmp_path)
    assert sn.left_over(prof) == ""
    prof.values["style.notes"] = "Always end on my face. No music. Bigger captions."
    assert sn.left_over(prof) == (
        "No setting follows this from your notes: “always end on my face”. "
        "Your taste is set differently from this in your notes: “no music”. Check it in the video."
    )
    prof.values |= {"sound.music": "none", "style.notes": "No music."}
    assert sn.left_over(prof) == ""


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
    assert [(r["key"], r["proposed"]) for r in d["rows"]] == [("captions.size", pytest.approx(0.0936))]
    assert d["conflicts"][0]["phrase"] == "small captions" and d["conflicts"][0]["kept"] == "big captions"


def test_locked_key_is_blocked_not_proposed(tmp_path):
    _d, prof = _mine(tmp_path, 'locks = ["sound.music"]\n' + MINE)
    d = sn.propose(prof, "no music, tight cuts")
    assert [r["key"] for r in d["blocked_by_lock"]] == ["sound.music"]
    assert [r["key"] for r in d["rows"]] == ["cut.max_pause"]


def test_every_phrasebook_value_validates_on_the_base_profile():
    prof = P.load("talking-head")
    for e in sn.phrasebook():
        if e["op"] == "none":
            continue
        named = {"choose": lambda e: list(e["value"].values()), "seconds": lambda e: [90.0]}.get(e["op"])
        for one in [{**e, "op": "set", "value": v} for v in named(e)] if named else [e]:
            for step in sn._steps(one, prof):
                v = sn.value(step, prof.get(step["key"]))
                assert P.value_errors(prof, {step["key"]: v}) == [], e["pattern"]
                assert step["key"] in P.known_keys() and step["key"] in sn.proposable()


class _Model:
    enabled = True

    def __init__(self, reply: dict):
        self.reply, self.calls = reply, []

    def complete(self, system, user, schema=None, **_kw):
        self.calls.append(user)
        return json.dumps(self.reply)


def test_model_maps_what_the_phrasebook_missed_and_bad_values_never_pass(tmp_path):
    _d, prof = _mine(tmp_path)
    m = _Model({"rows": [{"n": 1, "key": "captions.bold", "value": False}]})
    d = sn.propose(prof, "warm, no music", m)
    assert [r["source"] for r in d["rows"]] == ["phrasebook", "model"] and d["unmapped"] == []
    assert [r["sure"] for r in d["rows"]] == [True, False]  # what a model guessed is never taken for granted
    assert "1. warm" in m.calls[0] and "no music" not in m.calls[0].split("Wishes:")[1]
    bad = _Model({"rows": [{"n": 1, "key": "captions.size", "value": 9}]})
    d = sn.propose(prof, "warm", bad)
    assert d["rows"] == [] and d["unmapped"] == ["warm"]  # listed as not set, never dropped in silence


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


def test_common_wishes_need_no_model(tmp_path):
    _d, prof = _mine(tmp_path)
    text = (
        "relaxed pace, cut the ums, keep my jokes, short captions, colour the numbers, a few zooms on my face, "
        "quiet warm music, almost no sound effects, even out the light, no background blur, chapter cards, one short"
    )
    d = sn.propose(prof, text)
    got = {r["key"]: r["proposed"] for r in [*d["rows"], *d["unchanged"]]}
    assert got["moves.max_per_min"] == 3 and got["sound.music_mood"] == "warm" and got["bokeh.enabled"] is False
    assert got["captions.highlight"] == "keywords" and got["picture.exposure"] == "match" and got["shorts.count"] == 1
    assert "sound.sfx" not in got and got["sound.sfx_max_per_min"] >= 1  # almost none is not none
    assert d["unmapped"] == ["keep my jokes"]


def test_a_wish_without_a_setting_is_listed_and_no_model_is_asked_to_guess(tmp_path):
    _d, prof = _mine(tmp_path)
    m = _Model({"rows": [{"n": 1, "key": "cut.key_pause", "value": 0.4}]})
    d = sn.propose(prof, "keep my jokes", m)
    assert m.calls == [] and d["rows"] == [] and d["unmapped"] == ["keep my jokes"]


def test_long_notes_in_markdown_are_split_at_lines_and_headings_wish_nothing():
    wrapped = "I walk and talk to the camera and I would like the whole edit to\nfeel like a walk with me"
    assert sn.phrases(f"# My style\n\n- tight cuts\n- no music\n\n{wrapped}") == [
        "tight cuts",
        "no music",
        "i walk",
        "talk to the camera",
        "i would like the whole edit to feel like a walk with me",
    ]


def test_the_model_reply_is_bounded_and_can_only_name_real_keys_and_options():
    """The 3-minute wait ended in cut-off JSON: every row repeated a long phrase and a reason, up to the token limit."""
    schema = sn._schema(3)
    row = {"n": 3, "key": "captions.highlight", "value": "keywords"}
    longest = max(len(json.dumps({"n": 80, "key": k, "value": "x" * 12})) for k in sn.MODEL_KEYS)
    assert schema["properties"]["rows"]["maxItems"] * longest / 2.5 < sn.MODEL_TOKENS * 1.0  # 2.5 characters a token
    jsonschema.validate({"rows": [row]}, schema)
    for bad in ({**row, "value": "numbers"}, {**row, "key": "captions.colour"}, {**row, "n": 4}, {**row, "why": "x"}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"rows": [bad]}, schema)
    assert set(sn.MODEL_KEYS) <= SAFE_SET_KEYS and all(sn.about(k) for k in sn.MODEL_KEYS)


def test_the_model_question_has_one_time_limit_and_a_failure_is_a_plain_sentence(tmp_path, monkeypatch):
    seen = {}

    def slow(self, system, user, schema=None, **_kw):
        seen.update(timeout=self.cfg["timeout"], max_tokens=self.cfg["max_tokens"], calls=seen.get("calls", 0) + 1)
        return '{"rows": [{"n": 1, "key'  # cut off in the middle

    monkeypatch.setattr(llm, "probe", lambda *_a, **_k: (True, "local"))
    monkeypatch.setattr(llm.Provider, "complete", slow)
    _d, prof = _mine(tmp_path)
    d = sn.propose(prof, "warm, no music", llm.Provider({"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1"}))
    # the time left is a difference of two clock readings: its last digits are rounded
    assert (
        seen["calls"] == 1
        and 0 < seen["timeout"] <= sn.MODEL_SECONDS + 1e-6
        and sn.MODEL_SECONDS <= 60
        and seen["max_tokens"] == sn.MODEL_TOKENS
    )
    assert [r["key"] for r in d["rows"]] == ["sound.music"] and d["unmapped"] == ["warm"]
    assert d["ai"]["state"] == "failed" and not any(c in d["ai"]["message"] for c in "{}[]_")


def test_cli_writes_the_approved_rows_and_never_asks_again(tmp_path, capsys, monkeypatch):
    from rushes.cli import main

    d, _prof = _mine(tmp_path)
    monkeypatch.setattr(sn, "propose", lambda *_a, **_k: pytest.fail("mapped again: the second answer can differ"))
    rows = json.dumps([{"key": "moves.max_per_min", "value": 3, "phrase": "a few zooms"}])
    args = ["profile", "notes", "mine", "--profile-path", str(d), "--text", "a few zooms", "--write", "--json"]
    assert main([*args, "--rows", rows]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["saved"] == {"moves.max_per_min": 3, "style.notes": "a few zooms"}
    doc = tomllib.loads((d / "mine.toml").read_text())
    assert doc["moves"]["max_per_min"] == 3 and doc["provenance"]["moves.max_per_min"] == 'style note "a few zooms"'
    before = (d / "mine.toml").read_text()
    for bad in (
        '[{"key": "llm.base_url", "value": "http://x"}]',
        '[{"key": "moves.max_per_min", "value": 99}]',
        "[]",
        "{",
        '[{"key": 1}]',
    ):
        assert main([*args, "--rows", bad]) != 0
        assert not json.loads(capsys.readouterr().out)["ok"]
    assert (d / "mine.toml").read_text() == before


def test_explain_names_each_setting_in_words(capsys):
    from rushes.cli import main

    assert main(["profile", "explain", "talking-head", "--keys", "cut.max_pause", "captions.halo_above", "--json"]) == 0
    rows = {r["key"]: r for r in json.loads(capsys.readouterr().out)["data"]}
    assert rows["cut.max_pause"]["label"] == "Longest pause kept (s)"
    assert rows["cut.max_pause"]["about"] == "Pauses longer than this are tightened"
    assert rows["captions.halo_above"]["label"] == "Captions: halo above" and rows["captions.halo_above"]["about"]


def test_saving_a_profile_from_the_studio_keeps_approved_notes(tmp_path):
    from rushes.profile_builder import build_profile

    doc = tomllib.loads(
        build_profile({"name": "Mine", "base_profile": "vlog"}, {"cut.fillers": "remove", "style.notes": "cut the ums"})
    )
    assert doc["cut"]["fillers"] == "remove" and doc["style"]["notes"] == "cut the ums"
