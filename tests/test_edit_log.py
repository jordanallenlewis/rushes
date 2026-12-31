"""Shared replay contract and the take's append boundary."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rushes import edit_history, edit_log
from rushes.cache import EditsLock
from rushes.contract import RushesError

EXAMPLES = json.loads((Path(__file__).parent / "data/edit-log-examples.json").read_text())
OPS = EXAMPLES["operations"]


@pytest.mark.parametrize("case", EXAMPLES["cases"], ids=lambda case: case["name"])
def test_examples(case):
    got = edit_log.add_up(case["start"], [OPS[k] for k in case["ops"]])
    assert got == case["expected"]
    assert list(got["entries"]) == case.get("keys", list(got["entries"]))


@pytest.mark.parametrize("case", EXAMPLES["put_back"], ids=lambda case: case["name"])
def test_put_back(case):
    assert edit_history.put_back(case["rows"], case["op"]) == case["undo"]


@st.composite
def histories(draw):
    # A small key space forces collisions. Groups, drops, dependencies and
    # undo-of-undo can occur at any position in the history.
    keys = st.sampled_from(["beats/a", "beats/b", "beats/c", "beats/d"])
    values = st.fixed_dictionaries({"keep": st.booleans()})
    start = draw(st.dictionaries(keys, values))
    rows = []
    for i in range(draw(st.integers(0, 18))):
        if i and draw(st.booleans()):
            rows.append(dict(OPS["u"], op=str(i), undo=str(draw(st.integers(0, i - 1)))))
        else:
            group = draw(st.dictionaries(keys, values | st.none(), min_size=1))
            changes = [{"entry": k, "to": v} if v else {"entry": k, "drop": True} for k, v in group.items()]
            needs = draw(st.lists(keys, unique=True))
            rows.append(dict(OPS["show"], op=str(i), set=changes, needs=needs))
    return start, rows


def undo(rows):
    return [dict(OPS["u"], op="u" + row["op"], undo=row["op"]) for row in rows]


@given(histories())
def test_restore(history):
    start, rows = history
    assert edit_log.add_up(start, rows + undo(rows))["entries"] == start


@given(histories(), st.data())
def test_order(history, data):
    start, rows = history
    changes = undo(data.draw(st.permutations(rows))[: data.draw(st.integers(0, len(rows)))])
    assert edit_log.add_up(start, rows + changes) == edit_log.add_up(start, rows + changes[::-1])


@given(histories())
def test_repeat(history):
    original = deepcopy(history)
    assert edit_log.add_up(*history) == edit_log.add_up(*history)
    assert history == original


def records(take):
    return [json.loads(line) for line in (take / "edit-log.ndjson").read_bytes().splitlines()]


def test_import_and_external_edit(tmp_path):
    file = tmp_path / "edits.json"
    file.write_text('{"cut":[1,2],"captions":[{"t":2,"text":"Hi"}]}')
    first = edit_log.append(tmp_path, OPS["show"])
    assert first["entries"]["cut/1"] == 1
    assert first["entries"]["captions/2"]["text"] == "Hi"
    file.write_text('{"schema":"rushes.edits/2","cut":[2],"profile":{"sound.music":false}}')
    before = file.read_bytes()
    state = edit_log.sync(tmp_path)
    assert state == edit_log.sync(tmp_path)
    start, show, external = records(tmp_path)
    assert external["by"] == "file" and len(external["set"]) == 3
    assert state["entries"] == {"cut/2": 2, "profile/sound.music": False, "beats/a": {"keep": True}}
    restored = edit_log.append(tmp_path, dict(OPS["u"], undo=external["op"]))
    assert restored["entries"] == first["entries"]
    assert edit_log.sync(tmp_path) == restored
    assert file.read_bytes() == before


def test_crash(tmp_path):
    path = tmp_path / "edit-log.ndjson"
    first = edit_log.append(tmp_path, OPS["show"])
    good = path.read_bytes()
    path.write_bytes(good + b'{"op":"\xe2')
    assert edit_log.sync(tmp_path) == first
    assert path.read_bytes() == good
    path.write_bytes(good + b'{"op":')
    assert edit_log.append(tmp_path, OPS["u"])["entries"] == {}
    assert records(tmp_path)[1:] == [OPS["show"], OPS["u"]]


@pytest.mark.parametrize(
    "bad",
    [
        {"schema": "rushes.edit_log/9"},
        {"set": []},
        {"by": "other"},
        {"op": "show"},
        {"undo": "show"},
        {"set": [{"entry": "beats/a"}]},
        {"needs": [1]},
        {"set": [{"entry": "order/a", "to": {"rank": "2"}}]},
        {"at": "yesterday"},
        {"set": [{"entry": "beats/a", "to": {"keep": "yes"}}]},
    ],
)
def test_refused_before_repair_or_import(tmp_path, bad):
    edit_log.append(tmp_path, OPS["show"])
    path = tmp_path / "edit-log.ndjson"
    before = path.read_bytes() + b"{"
    path.write_bytes(before)
    (tmp_path / "edits.json").write_text('{"cut":[4]}')
    with pytest.raises(RushesError):
        edit_log.append(tmp_path, OPS["hide"] | bad)
    assert path.read_bytes() == before


@pytest.mark.parametrize("bad", [b"{}\n", b"{\n", b'{"schema":"rushes.edit_log/2","start":{}}\n'])
def test_bad_committed_line(tmp_path, bad):
    path = tmp_path / "edit-log.ndjson"
    path.write_bytes(bad)
    with pytest.raises(RushesError):
        edit_log.append(tmp_path, OPS["show"])
    assert path.read_bytes() == bad


def test_unknown_edits_version(tmp_path):
    (tmp_path / "edits.json").write_text('{"schema":"rushes.edits/99"}')
    with pytest.raises(RushesError):
        edit_log.append(tmp_path, OPS["show"])
    assert not (tmp_path / "edit-log.ndjson").exists()


def test_racing_writers_during_run(tmp_path):
    with EditsLock(tmp_path, shared=True), ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: edit_log.append(tmp_path, dict(OPS["show"], op=str(i))), range(20)))
    assert {r["op"] for r in records(tmp_path)[1:]} == set(map(str, range(20)))
    assert not (tmp_path / "edits.json").exists()


def test_reasons_name_the_entry_and_winner():
    state = edit_log.add_up({}, [OPS[k] for k in ["show", "hide", "pair"]])
    assert edit_log.reasons(state, "show") == ["A part of the video was changed again later."]
    assert edit_log.reasons(state, "pair") == ["Waiting: a caption is not in the video now."]
    named = edit_log.reasons(state, "show", {"a": "The first number"}, {"hide": "Removed it"})
    assert named == ["\u201cThe first number\u201d was changed again later: Removed it."]


def test_refuse_bad_history_before_import(tmp_path):
    edit_log.sync(tmp_path)
    path = tmp_path / "edit-log.ndjson"
    before = path.read_bytes() + json.dumps(OPS["u"]).encode() + b"\n"
    path.write_bytes(before)
    (tmp_path / "edits.json").write_text('{"cut":[1]}')
    with pytest.raises(RushesError):
        edit_log.sync(tmp_path)
    assert path.read_bytes() == before


def test_bad_first_append_creates_no_log(tmp_path):
    with pytest.raises(RushesError):
        edit_log.append(tmp_path, OPS["u"])
    assert not (tmp_path / "edit-log.ndjson").exists()


def test_existing_empty_thumbnail_and_repeated_cut(tmp_path):
    (tmp_path / "edits.json").write_text('{"schema":"rushes.edits/2","thumbnail":{},"cut":[2,2]}')
    assert edit_log.sync(tmp_path)["entries"] == {"thumbnail": {}, "cut/2": 2}


def test_file_changed_while_log_ahead(tmp_path):
    file = tmp_path / "edits.json"
    file.write_text('{"profile":{"sound.music":true}}')
    edit_log.append(tmp_path, dict(OPS["music"], needs=[]))
    file.write_text('{"profile":{"sound.music":true},"keep":[4]}')
    assert edit_log.sync(tmp_path)["entries"] == {"profile/sound.music": False, "keep/4": 4}


def test_log_link_is_not_a_log(tmp_path):
    target = tmp_path / "other"
    target.write_bytes(b"partial")
    try:
        (tmp_path / "edit-log.ndjson").symlink_to(target)
    except OSError:
        pytest.skip("Links are unavailable")
    with pytest.raises(RushesError):
        edit_log.sync(tmp_path)
    assert target.read_bytes() == b"partial"


def test_history_for_page(tmp_path):
    edit_log.append(tmp_path, OPS["show"])
    (tmp_path / "edits.json").write_text('{"keep":[1]}')
    history = edit_log.load(tmp_path)
    assert history["operations"][1]["by"] == "file"
    assert edit_log.add_up(**history) == edit_log.sync(tmp_path)


@pytest.mark.parametrize(
    "line",
    [
        b'{"schema":"rushes.edit_log/99","start":{}}',
        b'{"schema":"rushes.edit_log/99","schema":"rushes.edit_log/1","start":{}}\n',
        b'{"schema":"rushes.edit_log/1","start":{"profile/sound.music":NaN}}\n',
    ],
)
def test_do_not_discard_or_reinterpret_bad_records(tmp_path, line):
    path = tmp_path / "edit-log.ndjson"
    path.write_bytes(line)
    with pytest.raises(RushesError):
        edit_log.append(tmp_path, OPS["show"])
    assert path.read_bytes() == line


def test_complete_operation_without_terminator(tmp_path):
    path = tmp_path / "edit-log.ndjson"
    edit_log.append(tmp_path, OPS["show"])
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    assert edit_log.append(tmp_path, OPS["u"])["entries"] == {}
    assert records(tmp_path)[1:] == [OPS["show"], OPS["u"]]


def test_no_reason_names_an_internal_key():
    sections = edit_log._validator("edit_log").schema["$defs"]["entry"]["pattern"]
    for section in set(sections.replace("^(", "").replace("(", "").split(")/")[0].split("|")):
        entry = section if section in ("brief", "title", "cold_open", "thumbnail") else f"{section}/x@14.20"
        said = edit_log.plain(entry)
        assert said != "something else" and "/" not in said and "_" not in said and "@" not in said, entry


def test_the_large_words_of_a_part_have_a_name():
    assert edit_log.plain("beats/a/type@11415", {"a": "Records"}) == "the large type in \u201cRecords\u201d"
    for bad in ({}, "x", None):
        with pytest.raises(RushesError):
            edit_log.add_up({}, [OPS["words"] | {"set": [{"entry": "beats/a/type@1", "to": {"type": bad}}]}])


def test_several_at_once_or_none(tmp_path):
    state, history = edit_log.record(tmp_path, [OPS["show"], OPS["hide"]])
    assert state["entries"] == {"beats/a": {"keep": False}} and len(history["operations"]) == 2
    before = (tmp_path / "edit-log.ndjson").read_bytes()
    with pytest.raises(RushesError):
        edit_log.record(tmp_path, [OPS["title"], OPS["show"]])  # the second one is there already

    def refuse(_state, _history):
        raise RushesError("usage", "no")

    with pytest.raises(RushesError):
        edit_log.record(tmp_path, [OPS["title"]], refuse)
    assert (tmp_path / "edit-log.ndjson").read_bytes() == before


def test_a_changed_row_is_checked_again():
    good = {**OPS["show"]}
    edit_log.add_up({}, [good])
    with pytest.raises(RushesError):
        edit_log.add_up({}, [{**good, "by": "nobody"}])
    good["at"] = "yesterday"
    with pytest.raises(RushesError):
        edit_log.add_up({}, [good])


def test_every_list_of_edits_json_has_a_place_in_the_history(tmp_path):
    """Drawn scenes and large words written by hand once made the whole history of a take unreadable."""
    known = set(edit_log._validator("edits").schema["properties"]) - {"schema"}
    assert known <= set(edit_log._PLAIN)
    rows = {"scenes": [{"t": 1.5, "hide": True}], "type": [{"t": 2.5, "off": True}]}
    (tmp_path / "edits.json").write_text(json.dumps({"schema": edit_log.schema_id("edits"), **rows}))
    start = edit_log.load(tmp_path)["start"]
    assert start == {"scenes/1.5": rows["scenes"][0], "type/2.5": rows["type"][0]}
    entry = edit_log._validator("edit_log").schema["$defs"]["entry"]["pattern"]
    lists = [k for k in known if edit_log._validator("edits").schema["properties"][k].get("type") == "array"]
    assert [k for k in lists if not re.search(entry, f"{k}/x")] == []


HALF = "cut in two \ud83d"


@pytest.mark.parametrize(
    "change", [{"say": HALF}, {"set": [{"entry": "title", "to": HALF}]}, {"set": [{"entry": f"order/{HALF}", "to": {"rank": 1}}]}]
)
def test_half_a_character_is_refused(tmp_path, change):
    row = dict(OPS["show"], op="half") | change
    for add in (edit_log.append, lambda take, r: edit_log.write(take, [r])):
        with pytest.raises(RushesError, match="half a character"):
            add(tmp_path, row)
    assert not (tmp_path / edit_log.LOG).exists()
    edit_log.append(tmp_path, dict(row, say="whole 😀", set=[{"entry": "title", "to": "whole 😀"}]))


def test_a_log_with_half_a_character_can_be_read(tmp_path):
    """One that an earlier Rushes wrote: every answer to the page has to be text that can be sent."""
    rows = [{"schema": edit_log.SCHEMA, "start": {}}, dict(OPS["show"], op="old", say=HALF, set=[{"entry": "title", "to": HALF}])]
    raw = "".join(json.dumps(r) + "\n" for r in rows)
    (tmp_path / edit_log.LOG).write_text(raw)
    (tmp_path / "edits.json").write_text(json.dumps({"captions": [{"t": 1.0, "text": HALF}]}))
    for _ in range(2):
        history = edit_log.load(tmp_path)
        json.dumps(history, ensure_ascii=False).encode()
        assert edit_log.snapshot(tmp_path)["title"] == "cut in two \ufffd"
    edit_log.append(tmp_path, dict(OPS["show"], op="new", set=[{"entry": "title", "to": "New"}]))
    assert (tmp_path / edit_log.LOG).read_text().startswith(raw)  # what was recorded stays
