"""Numbers on a part of the storyboard: the command line, an agent and the page write one row, which the build draws."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import edit_log
from rushes.agent import tools
from rushes.artifacts import read_artifact
from rushes.cli import main
from rushes.contract import RushesError
from rushes.edit_log import settle
from rushes.scenes import numbers
from rushes.storyboard import approve
from tests.number_scenes import folder

from .test_serve_storyboard import A, C, client, send, show, take  # noqa: F401 - the fixtures
from .test_storyboard_steer import it  # noqa: F401

DATA = {"kind": "bars", "file": "temperature.csv", "title": "It is getting warmer", "source": "NASA GISTEMP v4"}
CHANGE = {"do": "numbers", "part": 1, "data": DATA}


@pytest.fixture
def board(it):  # noqa: F811
    folder(it.take)
    return it


def rows(take):  # noqa: F811
    state = edit_log.add_up(**edit_log.load(take))["entries"]
    return {k: v for k, v in state.items() if k.startswith("scenes/")}


def test_numbers_come_change_and_go(board):
    board.do(CHANGE)
    ((entry, row),) = rows(board.take).items()
    assert row["file"] == "harbour.mov" and row["scene"]["data"]["sha256"] and entry.startswith('scenes/{"file":"harbour.mov"')
    (shown,) = board.view()["parts"][0]["numbers"]
    assert shown["data"]["title"] == DATA["title"] and shown["problem"] == ""
    assert [t["file"] for t in board.view()["tables"]] == [
        "carbon-dioxide.csv", "earthquakes.csv", "hurricane.csv", "temperature.csv"]  # fmt: skip
    board.do({**CHANGE, "data": {**DATA, "title": "Warmer every year"}, "word": "boat"})
    ((_, row),) = rows(board.take).items()  # one picture on a part: the new one stands in for the old one
    assert row["scene"]["data"]["title"] == "Warmer every year"
    board.do({"do": "no_numbers", "part": 1})
    assert rows(board.take) == {} and "numbers" not in board.view()["parts"][0]


@pytest.mark.parametrize(
    "data, says",
    [
        ({"file": "none.csv"}, "no none.csv"),
        ({"file": "../harbour.mov"}, "not the name of a table"),
        ({"kind": "pie"}, "pie"),
        ({"marks": [{"x": 2024, "word": "sailor"}]}, "not said"),
        ({"title": "Up by 7 degrees"}, "7"),
        ({"marks": [{"x": 2024, "t": 9999.0}]}, "is not said while"),
        ({"title": "Extraordinarilyunbreakablelongheadlineword"}, "cannot be drawn"),
    ],
)
def test_what_cannot_be_drawn_changes_nothing(board, data, says):
    with pytest.raises(RushesError) as e:
        board.do({"do": "title", "text": "Other"}, {**CHANGE, "data": {**DATA, **data}})
    assert says in e.value.message and not (board.take / "edit-log.ndjson").exists()


def test_one_document_everywhere(board, client, capsys):  # noqa: F811
    argv = ["storyboard", "edit", str(board.take), f"--do={json.dumps([CHANGE])}", "--json"]
    assert main(argv) == 0, capsys.readouterr().out
    capsys.readouterr()
    ((entry, by_hand),) = rows(board.take).items()
    mcp = tools.argv_for("rushes_storyboard_edit", {"take": str(board.take), "changes": [CHANGE]}, board.take.parent)
    assert json.loads(next(a for a in mcp if a.startswith("--do=")).removeprefix("--do=")) == [CHANGE]
    got = show(client)
    (scene,) = got["scenes"]
    assert scene["part"] == A and scene["entry"] == entry and scene["score"]["nodes"]
    assert got["numbers"]["parts"][A][0]["data"] == by_hand["scene"]["data"] and got["numbers"]["parts"][A][0]["problem"] == ""
    # the page takes it away and puts the same one back
    assert send(client, {"op": "x1", "say": "x", "set": [{"entry": entry, "drop": True}]}).status_code == 200
    assert show(client)["scenes"] == []
    assert send(client, {"op": "x2", "say": "x", "set": [{"entry": entry, "to": by_hand}]}).status_code == 200
    settle(board.take)
    assert read_artifact(board.take / "edits.json", "edits")["scenes"] == [by_hand]
    assert edit_log.load(board.take)["operations"][-1]["op"] == "x2"  # the file says what the log says: no change of its own


def test_the_page_sends_nothing_else(board, client):  # noqa: F811
    board.do(CHANGE)
    ((entry, row),) = rows(board.take).items()
    for bad in (
        {**row, "t": 5000.0, "until": 5001.0},
        {**row, "file": "x"},
        {"t": 1.0, "hide": True},
        {**row, "scene": {"data": {}}},
    ):
        assert send(client, {"op": "bad", "say": "x", "set": [{"entry": entry, "to": bad}]}).status_code == 400


def test_a_file_that_was_changed_is_said(board, client):  # noqa: F811
    board.do(CHANGE)
    path = board.take / "data" / "temperature.csv"
    stamp = show(client)["stamp"]
    path.write_text(path.read_text().replace("1.28", "1.29"))
    got = show(client, stamp=stamp)
    assert got["scenes"] == [] and "was changed" in got["numbers"]["parts"][A][0]["problem"]
    assert any("was changed" in n for n in board.view()["notices"])


def test_an_agent_adds_a_chart_with_the_same_change(board):
    """Not only the same argument: the tool is run, and writes the row the command line writes."""
    from rushes.agent import tools

    board.do(CHANGE)
    by_hand = rows(board.take)
    board.do({"do": "no_numbers", "part": 1})
    got = tools.call_tool("rushes_storyboard_edit", {"take": board.take.name, "changes": [CHANGE]}, root=board.take.parent)
    assert got["data"]["command_ok"], got  # the answer is withheld here: this made-up recording has no transcript to check
    assert rows(board.take) == by_hand


def test_an_approval_is_about_the_numbers_too(board):
    approve.approve(board.take, board.run, "talking-head", seen=board.view()["approval"]["seen"], profile=board.prof)
    board.do(CHANGE)
    got = board.view()["approval"]
    assert got["state"] == "changed" and [c["id"] for c in got["changes"]] == [A]
    approve.approve(board.take, board.run, "talking-head", seen=got["seen"], profile=board.prof)
    assert board.view()["approval"]["state"] == "approved"


def test_a_look_at_the_part_shows_them(board):
    from PIL import Image

    from rushes import looks

    board.do(CHANGE)
    got = looks._storyboard(board.take, board.run, board.prof, "1")[0]
    assert got[3]["drawn"] and got[3]["file"] == "temperature.csv" and Image.open(got[0]).size == (1920, 1080)


def test_two_recordings_with_a_word_at_the_same_second():
    row = {"file": "a.mp4", "t": 12.0}
    assert edit_log.key_of("scenes", row) == 'scenes/{"file":"a.mp4","t":12.0}'.removeprefix("scenes/")
    assert edit_log.key_of("scenes", {"t": 12.0}) == "12" != edit_log.key_of("scenes", row)
    assert numbers.is_one({"data": {}}) and not numbers.is_one({"steps": []}) and C


URL = "/api/takes/harbour/storyboard/numbers"


def test_a_request_in_words(board, monkeypatch):
    from rushes import origin
    from rushes.scenes.numbers import write

    asked = []
    monkeypatch.setattr(write, "write", lambda cfg, *a: (asked.append(cfg), (write.by_rule(*a), {"by": "rules", "why": ""}))[1])
    ask = {"do": "numbers", "part": 1, "file": "temperature.csv", "text": "show the change as bars, source NASA"}
    with origin.acting(origin.PERSON):
        board.do(ask)
    ((_, row),) = rows(board.take).items()
    assert row["scene"]["data"]["kind"] == "bars" and row["scene"]["data"]["source"] == "NASA"
    with origin.acting(origin.AGENT):
        board.do({**ask, "text": "show the change as lines, source NASA"})
    assert asked[0] is not None and asked[1] is None  # an agent is a model itself
    for bad, says in (
        ({"text": "bars"}, "where the numbers come from"),
        ({"file": None}, "which table"),
        ({"data": DATA}, "data or text"),
    ):
        with pytest.raises(RushesError) as e:
            board.do({k: v for k, v in {**ask, **bad}.items() if v is not None})
        assert says in e.value.message


def test_a_models_picture_that_cannot_be_drawn_gives_way(board, monkeypatch):
    from rushes import origin
    from rushes.scenes.numbers import write

    def bad(cfg, *a):  # noqa: ANN001, ANN002
        return {**write.by_rule(*a), "title": "Extraordinarilyunbreakablelongheadlineword"}, {"by": "model", "why": ""}

    monkeypatch.setattr(write, "write", bad)
    with origin.acting(origin.PERSON):
        board.do({"do": "numbers", "part": 1, "file": "temperature.csv", "text": "bars, source NASA"})
    ((_, row),) = rows(board.take).items()
    assert row["scene"]["data"]["title"] == "Change"
    assert board.ops()[-1]["by"] == "person"


def test_the_page_tries_before_it_saves(board, client):  # noqa: F811
    table = {"name": "tide.csv", "text": "hour,metres\n1,0.5\n2,1.5\n3,-0.5\n"}
    r = client.post(URL, json={"table": table})
    assert r.status_code == 200 and r.json()["data"]["file"] == "tide.csv"
    assert "tide.csv" in [t["file"] for t in r.json()["data"]["tables"]]
    r = client.post(URL, json={"part": A, "table": table, "file": "tide.csv", "text": 'bars, source "the harbour office"'})
    got = r.json()["data"]
    assert got["scene"]["score"]["nodes"] and got["by"] == "rules" and rows(board.take) == {}  # nothing was written
    data = {**got["row"]["scene"]["data"], "title": "High and low water"}
    got = client.post(URL, json={"part": A, "table": table, "data": data}).json()["data"]
    sent = {"op": "n1", "say": "Numbers", "set": [{"entry": got["entry"], "to": got["row"]}]}
    assert send(client, sent, table=table).status_code == 200
    assert (board.take / "data" / table["name"]).read_text() == table["text"]
    assert show(client)["numbers"]["parts"][A][0]["data"]["title"] == "High and low water"


@pytest.mark.parametrize(
    "body, status",
    [
        ({"table": {"name": "../x.csv", "text": "a,b\n1,2\n"}}, 400),
        ({"table": {"name": "x.csv", "text": "nothing"}}, 400),
        ({"part": A, "file": "none.csv", "text": "bars, source me"}, 400),
        ({"part": "nobody", "file": "temperature.csv", "text": "bars, source me"}, 400),
        ({"part": A, "data": "bars"}, 400),
        ({"wish": 1}, 400),
        ({"table": {"text": "a,b\n" + "1,2\n" * 1_500_000}}, 413),
    ],
)
def test_the_page_is_told_what_is_wrong(board, client, body, status):  # noqa: F811
    r = client.post(URL, json=body)
    assert r.status_code == status and r.json()["error"]["message"]
    assert rows(board.take) == {}


def test_a_file_as_windows_saves_it(board, client):  # noqa: F811
    import base64

    raw = "Ort;Höhe\r\nKöln;1,5\r\nGießen;2,5\r\n".encode("cp1252")
    sent = {"table": {"name": "orte.csv", "base64": base64.b64encode(raw).decode()}}
    (got,) = [t for t in client.post(URL, json=sent).json()["data"]["tables"] if t["file"] == "orte.csv"]
    assert not (board.take / "data" / "orte.csv").exists() and got["first"][0] == ["Köln", "1,5"]
    data = {**DATA, "file": "orte.csv", "title": "Height", "letters": "cp1252"}
    preview = client.post(URL, json={**sent, "part": A, "data": data}).json()["data"]
    edit = {"op": "save", "say": "Height", "set": [{"entry": preview["entry"], "to": preview["row"]}]}
    assert send(client, edit, **sent).status_code == 200
    assert (board.take / "data" / "orte.csv").read_bytes() == raw
    assert got["columns"][1] == {"name": "Höhe", "kind": "number", "least": 1.5, "most": 2.5, "gaps": 0}


def test_a_name_too_long_for_a_disk_is_answered(board, client):  # noqa: F811
    r = client.post(URL, json={"table": {"name": "\u6e29" * 100 + ".csv", "text": "a,b\n1,2\n2,3\n"}})
    assert r.status_code == 400 and "shorter" in r.json()["error"]["message"]


def test_a_number_that_can_be_two_is_asked_everywhere(board, client):  # noqa: F811
    table = {"name": "leute.csv", "text": "Jahr;Leute\n2001;1.234\n2002;2.345\n"}
    (got,) = [t for t in client.post(URL, json={"table": table}).json()["data"]["tables"] if t["file"] == "leute.csv"]
    assert got["columns"][1]["asks"]["cell"] == "1.234" and "least" not in got["columns"][1]
    numbers.T.keep(board.take, table["name"], table["text"].encode())
    data = {**DATA, "file": "leute.csv", "title": "People"}
    with pytest.raises(RushesError) as e:
        board.do({**CHANGE, "data": data})
    assert 'Line 2 of leute.csv says "2001;1.234"' in e.value.message and rows(board.take) == {}
    ask = {"part": A, "file": "leute.csv", "text": "bars, source the town"}
    assert client.post(URL, json=ask).status_code == 400
    got = client.post(URL, json={**ask, "decimal": ","}).json()["data"]
    assert got["row"]["scene"]["data"]["decimal"] == ","
    texts = json.dumps([n["format"] for n in got["scene"]["score"]["nodes"] if "format" in n]), got["scene"]["score"]["shapes"]
    assert texts and client.post(URL, json={"part": A, "data": got["row"]["scene"]["data"]}).status_code == 200


def test_a_change_keeps_the_words_a_picture_stands_on(board, client):  # noqa: F811
    board.do({**CHANGE, "word": "boat"})
    ((entry, row),) = rows(board.take).items()
    whole = client.post(URL, json={"part": A, "data": DATA}).json()["data"]["row"]
    got = client.post(URL, json={"part": A, "entry": entry, "data": {**DATA, "title": "Warmer"}}).json()["data"]
    assert (got["entry"], got["row"]["t"], got["row"]["until"]) == (entry, row["t"], row["until"]) and whole["t"] < row["t"]


def test_damaged_text_and_a_file_in_the_way(board, client):  # noqa: F811
    import shutil

    for body in (
        '{"part": "%s", "file": "temperature.csv", "text": "bars \\ud800, source me"}' % A,
        '{"table": {"text": "a,b\\n\\ud800,2"}}',
    ):
        r = client.post(URL, content=body, headers={"content-type": "application/json"})
        assert r.status_code == 400 and "damaged letter" in r.json()["error"]["message"]
    shutil.rmtree(board.take / "data")
    (board.take / "data").write_text("mine")
    r = client.post(URL, json={"table": {"name": "a.csv", "text": "a,b\n1,2\n"}})
    assert r.status_code == 400 and "file called data" in r.json()["error"]["message"]
    assert (board.take / "data").read_text() == "mine"


def test_two_files_of_one_name(board, tmp_path):
    from rushes import project_desk

    take = board.take  # noqa: F811
    for k in "ab":
        (tmp_path / k).mkdir()
        (tmp_path / k / "same.csv").write_text(f"x,v\n1,{ord(k)}\n2,3\n")
    with pytest.raises(RushesError, match="same name"):
        project_desk.add(take, [str(tmp_path / k / "same.csv") for k in "ab"])
    (tmp_path / "a" / "new.csv").write_text("x,v\n1,2\n2,3\n")
    project_desk.add(take, [str(tmp_path / "a" / "same.csv")])
    with pytest.raises(RushesError, match="another same.csv"):  # and nothing of it is kept
        project_desk.add(take, [str(tmp_path / "a" / "new.csv"), str(tmp_path / "b" / "same.csv")])
    assert not (take / "data" / "new.csv").exists()


def test_a_video_of_two_recordings(tmp_path):
    """Each recording has its own clock: the picture stands on the words of the one it names, wherever that part plays."""
    from rushes.storyboard import drawn
    from tests.number_scenes import case, row
    from tests.scene_words import timed
    from tests.test_scenes_storyboard import FIRST, Style

    words, data = case("bars")
    beats, said = [], {}
    for k, (file, heard) in enumerate(
        [("a.mp4", timed("Nothing is counted here, this is only the beginning of it.")), ("b.mp4", words)]
    ):
        end = heard[-1].t1 + 0.5
        beats.append({"id": f"p{k}", "at": {"file": file, "t0": 0.0, "t1": end}, "keep": True, "rank": k, "heard": {"trims": []}, "next": {"join": "cut"}, "seen": None, "cards": []})  # fmt: skip
        said[f"p{k}"] = {"words": [[w.text, w.t0, w.t1] for w in heard], "before": None, "after": None}
    doc, take = {"title": "Two", "beats": beats, "left_out": []}, folder(tmp_path)  # noqa: F811

    def play(entries, **more):
        why: dict = {}
        return drawn.scenes_of(doc, said, {**entries, **more}, Style(), FIRST, True, take=take, why=why), why

    mine = {'scenes/{"file":"b.mp4","t":0.2}': row(words, data, file="b.mp4")}
    (scene,), why = play(mine)
    assert (scene["part"], scene["at"], why) == ("p1", pytest.approx(words[0].t0, abs=0.09), {})
    (moved,), _ = play(mine, **{"order/p1": {"rank": -1}})  # its part plays first now
    assert moved["part"] == "p1" and moved["score"]["frames"] == scene["score"]["frames"]
    got, _ = play({"scenes/0.2": {k: v for k, v in mine.popitem()[1].items() if k != "file"}})
    assert got == []  # on the clock of a take nobody has cut yet, it could be either recording


@pytest.mark.parametrize(
    "data", [{"kind": "record"}, {"kind": "lines", "file": "carbon-dioxide.csv"}, {"kind": "map", "file": "earthquakes.csv"}]
)
def test_a_short_part_shows_any_kind_with_nothing_pointed_out(board, data):
    board.do({**CHANGE, "data": {**DATA, **data, "title": "It keeps changing"}})
    assert board.view()["parts"][0]["numbers"][0]["problem"] == ""


def test_the_source_in_an_old_file(tmp_path):
    from rushes.storyboard import numbers as board_numbers

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "a.csv").write_bytes("# Source: Météo-France\nannée;pluie\n2001;1,5\n2002;2,5\n".encode("cp1252"))
    ((doc, who),) = board_numbers.asked(tmp_path, "bars", None, [["Look", 0.0, 0.4], ["here.", 0.5, 0.9]], None)
    assert doc["source"] == "Météo-France" and who["by"] == "rules"


def test_the_form_begins_with_the_columns_a_picture_takes(board):
    found = {t["file"]: t["found"] for t in board.view()["tables"]}
    assert found["earthquakes.csv"] == {"x": "year", "y": "magnitude", "lat": "latitude", "lon": "longitude"}
    assert found["temperature.csv"] == {"x": "year", "y": "change"}


def test_a_picture_keeps_the_columns_it_was_drawn_from(board):
    raw = "date,Long,Short\n2024-01-01,500,100\n2024-01-02,600,110\n2024-01-03,650,90\n"
    (board.take / "data" / "positions.csv").write_text(raw)
    data = {"kind": "bars", "file": "positions.csv", "title": "Long positions", "source": "The desk"}
    board.do({**CHANGE, "data": data})
    ((entry, row),) = rows(board.take).items()
    assert row["scene"]["data"]["x"] == "date" and row["scene"]["data"]["y"] == ["Long"]
    with pytest.raises(RushesError, match="names the column 'Short'"):
        board.do({**CHANGE, "data": {**data, "title": "Short positions"}})
    sha = row["scene"]["data"]["sha256"]
    with pytest.raises(RushesError, match="names the column 'Rain'"):  # a checksum that is sent answers nothing
        (board.take / "data" / "rain.csv").write_text("year,Sun,Rain\n2001,5,1\n2002,6,2\n")
        board.do({**CHANGE, "data": {**data, "file": "rain.csv", "title": "Rain", "sha256": sha}})
    # as an earlier version kept it: no names of columns. It draws what it drew, and says which column that is
    old = {k: v for k, v in row["scene"]["data"].items() if k not in ("x", "y")}
    shown = numbers_view(board.take, {entry: {**row, "scene": {"data": old}}})
    assert shown["data"] == {**old, "x": "date", "y": ["Long"]}
    found = {t["file"]: t["found"] for t in board.view()["tables"]}["positions.csv"]
    assert found == {"x": "date", "unsure": ["Long"]}
    unclear = {**old, "title": "Positions"}  # two versions drew two columns: none is written down
    assert numbers_view(board.take, {entry: {**row, "scene": {"data": unclear}}})["data"] == unclear
    (board.take / "data" / "positions.csv").write_text("Long,Short,Flat\n500,1,3\n600,2,4\n")
    assert {t["file"]: t["found"] for t in board.view()["tables"]}["positions.csv"] == {"unsure": ["Long"]}


def numbers_view(take_, entries):
    from rushes.storyboard import numbers as board_numbers

    ((_, row),) = entries.items()
    doc = {"beats": [{"id": "b", "at": {"file": row["file"], "t0": row["t"], "t1": row["until"] + 1}}], "left_out": []}
    return board_numbers.view(doc, entries, {}, take_)["b"][0]


@pytest.mark.parametrize("reverse", [False, True])
def test_a_second_picture_cannot_hide_the_first(board, reverse):
    late = {**CHANGE, "part": 3, "data": {**DATA, "marks": [{"x": 2024, "word": "night"}]}}
    next_part = {**CHANGE, "part": 4}
    first, second = (next_part, late) if reverse else (late, next_part)
    board.do(first)
    before = rows(board.take)
    with pytest.raises(RushesError, match="pictures overlap"):
        board.do(second)
    assert rows(board.take) == before


def test_a_table_is_private_until_show_it(board, client):  # noqa: F811
    table = {"text": "year,change,notes\n2021,1,internal\n2022,2,private\n"}
    before = numbers.T.names(board.take)
    files = set(board.take.rglob("*"))
    name = client.post(URL, json={"table": table}).json()["data"]["file"]
    data = {**DATA, "file": name}
    got = client.post(URL, json={"part": A, "table": table, "data": data}).json()["data"]
    assert got["scene"] and numbers.T.names(board.take) == before
    assert set(board.take.rglob("*")) == files
    assert "internal" not in json.dumps(show(client)["numbers"])
    assert client.post(URL, json={"part": A, "data": data}).status_code == 400
    sent = {"op": "keep", "say": "Numbers", "set": [{"entry": got["entry"], "to": got["row"]}]}
    assert send(client, sent, table={"text": table["text"].replace("private", "other")}).status_code == 400
    assert numbers.T.names(board.take) == before
    assert send(client, sent, table=table).status_code == 200
    assert (board.take / "data" / name).read_text() == table["text"]
    assert "internal" not in json.dumps(board.ops())


@pytest.mark.parametrize("provider", ["openai", "anthropic", "cli:claude-code", "cli:codex", "openai-compatible"])
def test_a_preview_sends_only_the_columns_it_uses(board, client, monkeypatch, provider):  # noqa: F811
    from rushes import llm
    from rushes.artifacts import write_artifact

    sent = []
    monkeypatch.setattr("rushes.serve.storyboard._profile", lambda *_: board.prof)
    monkeypatch.setitem(board.prof.values, "llm.provider", provider)
    monkeypatch.setitem(board.prof.values, "llm.routing", "")
    monkeypatch.setattr(llm, "detect_local", lambda cfg: (None, None, "off"))
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "local"))
    monkeypatch.setattr(llm.Provider, "_send", lambda self, *args: sent.append(args) or "{}")
    work = board.run / "work/storyboard/work"
    work.mkdir()
    write_artifact(work / "sentences.json", "sentences", [{"id": 0, "text": "Yearly change", "t0": 0.0, "t1": 2.0}])
    table = {"text": "year,change,notes,budget\n2021,1,internal,81234\n2022,2,private,83456\n2023,3,hold until Friday,84567"}
    file = client.post(URL, json={"table": table}).json()["data"]["file"]
    assert not sent
    ask = {"part": A, "table": table, "file": file, "text": "show the yearly change as bars, source NASA"}
    assert client.post(URL, json=ask).json()["data"]["scene"]
    ((who, system, user, schema),) = sent
    assert who == provider
    assert all(v not in json.dumps(sent) for v in ("internal", "private", "hold until Friday", "81234", "83456", "84567"))
    assert json.loads(user.split("Table: ")[1].split("\n")[0]) == {
        "columns": {"year": "year", "change": "number", "notes": "text", "budget": "number"},
        "first": [{"year": str(2020 + i), "change": str(i)} for i in range(1, 4)],
    }
    assert file not in numbers.T.names(board.take) and not rows(board.take)


@pytest.mark.parametrize("provider", ["openai", "anthropic", "cli:claude-code", "cli:codex"])
def test_the_provider_checks_the_storyboard_transcript(board, monkeypatch, provider):
    from rushes import disclosure, llm, origin
    from rushes.artifacts import write_artifact

    sent = []
    monkeypatch.setattr(llm, "detect_local", lambda cfg: (None, None, "off"))
    monkeypatch.setitem(board.prof.values, "llm.provider", provider)
    monkeypatch.setitem(board.prof.values, "llm.routing", "")
    answer = {**DATA, "x": "year", "y": ["change"], "title": "Warmer"}
    monkeypatch.setattr(
        llm.Provider, "_send", lambda self, p, *args: sent.append((p, disclosure.current().take)) or json.dumps(answer)
    )
    work = board.run / "work/storyboard/work"
    work.mkdir()
    with origin.acting(origin.PERSON):
        for text in ("contact@example.com", "It is getting warmer"):
            write_artifact(work / "sentences.json", "sentences", [{"id": 0, "text": text, "t0": 0.0, "t1": 2.0}])
            board.do({"do": "numbers", "part": 1, "file": DATA["file"], "text": "show the yearly change as bars, source NASA"})
            assert disclosure.current() is None
            assert sent == ([] if "@" in text else [(provider, board.take)])
            (row,) = rows(board.take).values()
            assert row["scene"]["data"]["title"] == ("Warmer" if sent else "Change")


def test_two_charts_that_fit_can_be_saved_together(board, client):  # noqa: F811
    board.do({**CHANGE, "part": 3}, {**CHANGE, "part": 4})
    assert {s["entry"] for s in show(client)["scenes"]} == set(rows(board.take))


def test_a_chart_save_checks_the_other_charts_again(board, client):  # noqa: F811
    got = client.post(URL, json={"part": C, "data": {**DATA, "marks": [{"x": 2024, "word": "night"}]}}).json()["data"]
    board.do({**CHANGE, "part": 4})
    sent = {"op": "late", "say": "Numbers", "set": [{"entry": got["entry"], "to": got["row"]}]}
    assert send(client, sent).status_code == 400
    assert got["entry"] not in rows(board.take)


def test_a_large_table_travels_with_the_edit_outside_the_log(board, client):  # noqa: F811
    table = {"name": "rain.csv", "text": "# " + "rain " * 14000 + "\nyear,rain\n2019,10\n2020,20\n"}
    got = client.post(URL, json={"part": A, "table": table, "data": {**DATA, "file": "rain.csv"}}).json()["data"]
    sent = {"op": "rain", "say": "Rain", "set": [{"entry": got["entry"], "to": got["row"]}]}
    assert not (board.take / "data" / "rain.csv").exists()
    response = client.post(URL.replace("/numbers", "/edits?table=1"), json={"operations": [sent], "table": table})
    assert response.status_code == 200 and len(response.content) < 5000
    assert (board.take / "data" / "rain.csv").read_text() == table["text"]


def test_a_preview_leaves_existing_edits_alone(board, client):  # noqa: F811
    from rushes.artifacts import write_artifact

    write_artifact(board.take / "edits.json", "edits", edit_log.document({}))
    before = set(board.take.rglob("*"))
    assert client.post(URL, json={"part": A, "data": DATA}).json()["data"]["scene"]
    assert set(board.take.rglob("*")) == before


def test_storyboard_keeps_the_author_of_each_request(board, monkeypatch):
    from rushes import edit_history, origin
    from rushes.scenes.numbers import write

    def answer(cfg, *args):
        return write.by_rule(*args), {"by": "model" if cfg else "rules", "why": ""}

    monkeypatch.setattr(write, "write", answer)
    ask = {"do": "numbers", "part": 1, "file": "temperature.csv", "text": "bars, source NASA"}
    with origin.acting("person"):
        board.do({"do": "title", "text": "The harbour"}, ask)
    authors = {c["entry"].partition("/")[0]: row["by"] for row in board.ops() for c in row["set"]}
    assert authors["title"] == "person" and authors["scenes"] == "model"
    edit_history.act(board.take, "undo", by="person")
    assert not rows(board.take) and board.view()["title"] != "The harbour"
    with origin.acting("agent"):
        board.do({**ask, "text": "lines, source NASA"})
    assert board.ops()[-1]["by"] == "agent"


def test_keeping_a_models_preview_records_the_model(board, client, monkeypatch):  # noqa: F811
    from rushes.scenes.numbers import write

    monkeypatch.setattr(write, "write", lambda cfg, *a: (write.by_rule(*a), {"by": "model", "why": ""}))
    body = {"part": A, "file": "temperature.csv", "text": "bars, source NASA"}
    got = client.post(URL, json=body).json()["data"]
    assert got["by"] == "model"
    change = {"entry": got["entry"], "to": got["row"]}
    assert send(client, {"op": "n1", "say": "Numbers", "set": [change]}).status_code == 200
    assert board.ops()[-1]["by"] == "model"
    # A changed picture is the person's own choice.
    got["row"]["scene"]["data"]["title"] = "Yearly change"
    assert send(client, {"op": "n2", "say": "Numbers", "set": [change]}).status_code == 200
    assert board.ops()[-1]["by"] == "person"
