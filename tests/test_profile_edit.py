"""rushes.profile_edit: one key set in a profile file by line edits, with its lock and provenance, comments kept."""

from __future__ import annotations

import tomllib

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import profile_edit, profiles
from rushes.contract import RushesError

PROFILE = """# my show: comments stay
description = "mine"
extends = "talking-head"

[captions]
# the band
size = 0.05   # small
max_chars = 28

[cut]
max_pause = 0.6
"""


def test_any_text_can_be_written_and_read_back(tmp_path):
    """An emoji has no short escape in TOML: written as in JSON, the profile no longer loaded."""
    f = tmp_path / "mine.toml"
    f.write_text(PROFILE)
    text = 'Fast \U0001f3ac "cuts" \\ é\n\t\u200b'
    profile_edit.set_keys(f, [("package.title", text, "p")])
    assert profiles.load("mine", [str(tmp_path)]).get("package.title") == text


@pytest.mark.parametrize(("key", "value"), [("captions.size", 0.06), ("cut.post_roll", 0.2), ("sound.music", "none")])
def test_set_key_edits_lines_and_keeps_comments(tmp_path, key, value):
    f = tmp_path / "mine.toml"
    f.write_text(PROFILE)
    profile_edit.set_key(f, key, value, provenance="note at 0:01.0")
    text = f.read_text()
    d = tomllib.loads(text)
    sec, name = key.split(".")
    assert d[sec][name] == value and d["locks"] == [key] and d["provenance"][key] == "note at 0:01.0"
    assert "# the band" in text and "# my show: comments stay" in text and d["captions"]["max_chars"] == 28
    profile_edit.set_key(f, "captions.position", 0.8, provenance="p2")
    assert "max_chars = 28\nposition = 0.8\n\n[cut]" in f.read_text()  # at the end of its table, not after the gap
    assert tomllib.loads(f.read_text())["locks"] == sorted({key, "captions.position"})


def test_set_key_refuses_a_layout_it_cannot_follow_and_writes_nothing(tmp_path):
    f = tmp_path / "inline.toml"
    f.write_text("captions = { size = 0.05 }\n")
    with pytest.raises(RushesError) as e:
        profile_edit.set_key(f, "captions.size", 0.06, provenance="x")
    assert e.value.kind == "usage" and f.read_text() == "captions = { size = 0.05 }\n"


@settings(max_examples=100, deadline=None)
@given(
    st.dictionaries(
        st.sampled_from(["cut", "captions", "sound"]),
        st.dictionaries(st.sampled_from(["a", "b", "c"]), st.integers(0, 9), max_size=3),
        max_size=3,
    ),
    st.sampled_from(["cut.b", "captions.z", "sound.a", "picture.lut"]),
    st.integers(10, 99),
)
def test_set_key_changes_only_the_key_its_lock_and_provenance(tmp_path_factory, tables, key, value):
    f = tmp_path_factory.mktemp("p") / "p.toml"
    f.write_text("".join(f"[{t}]\n" + "".join(f"{k} = {v}\n" for k, v in kv.items()) + "\n" for t, kv in tables.items()))
    before = tomllib.loads(f.read_text())
    profile_edit.set_key(f, key, value, provenance="why")
    after = tomllib.loads(f.read_text())
    sec, name = key.split(".")
    assert after.pop("locks") == [key] and after.pop("provenance") == {key: "why"}
    before.setdefault(sec, {})[name] = value
    assert after == before


def test_explain_marks_a_locked_key_and_shows_its_provenance(tmp_path):
    (tmp_path / "mine.toml").write_text(PROFILE)
    profile_edit.set_key(tmp_path / "mine.toml", "captions.size", 0.06, provenance="set by hand on 12-18")
    prof = profiles.load("mine", extra=[str(tmp_path)])
    rows = {k: label for k, _v, label in profiles.explain(prof)}
    assert prof.get("captions.size") == 0.06 and rows["captions.size"].endswith("(imported from set by hand on 12-18) [locked]")
    assert "[locked]" not in rows["captions.max_chars"]
