import json

import pytest

from rushes.cli import main
from rushes.scenes.numbers import table as T


def test_a_plain_table():
    t = T.parse("a.csv", b"\xef\xbb\xbfYear,Mean\n1880,-.17\n1881,***\n")
    assert t.columns == ("Year", "Mean") and t.number(0, "Mean") == -0.17 and t.decimals("Mean") == 2
    assert t.about()["columns"][1] == {"name": "Mean", "kind": "number", "least": -0.17, "most": -0.17, "gaps": 1}


@pytest.mark.parametrize(
    "raw, columns, value",
    [
        (b"# made by a machine\nA title, here\nyear;share;x\n2001;1,5;a\n2002;2,5;b\n", ("year", "share", "x"), 1.5),
        (b"year\tpeople\n2001\t1,250,000\n", ("year", "people"), 1250000.0),
        ("Jahr|Wert\n2001|\u22123.5\n".encode(), ("Jahr", "Wert"), -3.5),
        (b'year,"a, b"\n2001,"12%"\n', ("year", "a, b"), 12.0),
    ],
)
def test_the_ways_people_save_tables(raw, columns, value):
    t = T.parse("a.csv", raw)
    assert t.columns == columns and t.number(0, columns[1]) == value


def test_a_gap_is_no_zero():
    t = T.parse("a.csv", b"year,v\n1,\n2,n/a\n3,***\n4,inf\n5,0\n")
    assert [t.number(r, "v") for r in range(5)] == [None, None, None, None, 0.0]


@pytest.mark.parametrize(
    "raw, says",
    [
        (b"a,b\n", "no rows"),
        (b"one\ntwo\n", "one column"),
        (b"1,2\n3,4\n", "name the columns"),
        (b"PK\0\0,x\n1,2\n", "plain text"),
        (b"a,b\n" + b"1,2\n" * 20_001, "more than"),
        (b"x" * ((2 << 20) + 1), "larger"),
    ],
)
def test_what_is_no_table_says_why(raw, says):
    with pytest.raises(T.BadTable, match=says):
        T.parse("a.csv", raw)


def test_only_a_file_of_the_folder(tmp_path):
    (tmp_path / "secret.csv").write_text("a,b\n1,2\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "link.csv").symlink_to(tmp_path / "secret.csv")
    for name in ("../secret.csv", "/etc/passwd", "link.csv", "none.csv", ".hidden.csv", "a/b.csv", "x.exe", None):
        with pytest.raises(T.BadTable):
            T.read(tmp_path, name)
    assert T.names(tmp_path) == []


def test_a_table_is_never_replaced(tmp_path):
    a = T.keep(tmp_path, "a.csv", b"a,b\n1,2\n")
    assert T.keep(tmp_path, "a.csv", b"a,b\n1,2\n").sha256 == a.sha256
    with pytest.raises(T.BadTable, match="another name"):
        T.keep(tmp_path, "a.csv", b"a,b\n1,3\n")
    assert T.pasted(tmp_path, "a,b\n1,2").name.startswith("table-") and len(T.names(tmp_path)) == 2


def test_dates_are_read_as_they_are_said():
    assert T.day_of("2012-10-29 18:00") == "29 October 2012" and T.day_of("2012-10") == "October 2012"
    assert T.moment("2012-10-29 12:00") - T.moment("2012-10-29") == 0.5 and T.moment("2012-13-01") is None


def test_added_with_the_recordings(tmp_path, capsys):
    (take := tmp_path / "take").mkdir()
    (good := tmp_path / "good.csv").write_text("a,b\n1,2\n")
    (bad := tmp_path / "bad.csv").write_text("nothing\n")
    assert main(["project", "add", str(take), "--file", str(good), "--file", str(bad), "--json"]) != 0
    assert "bad.csv" in json.loads(capsys.readouterr().out)["error"]["message"] and T.names(take) == []
    assert main(["project", "add", str(take), "--file", str(good), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["added"] == ["data/good.csv"] and T.names(take) == ["good.csv"]


def test_a_name_too_long_for_a_disk_is_answered_in_words(tmp_path):
    raw = b"year,v\n2001,1\n2002,2\n"
    for letters in (79, 85, 110):  # three bytes each: a disk takes 255, and a file is first written beside its place
        with pytest.raises(T.BadTable, match="shorter"):
            T.keep(tmp_path, "\u6e29" * letters + ".csv", raw)
        with pytest.raises(T.BadTable):
            T.read(tmp_path, "\u6e29" * letters + ".csv")
        (tmp_path / T.FOLDER).mkdir(exist_ok=True)
    assert T.keep(tmp_path, "\u6e29" * 78 + ".csv", raw).name in T.names(tmp_path)


def test_a_name_too_long_on_the_command_line(tmp_path, capsys):
    (take := tmp_path / "take").mkdir()
    (long := tmp_path / ("\u6e29" * 80 + ".csv")).write_text("a,b\n1,2\n2,3\n")
    assert main(["project", "add", str(take), "--file", str(long)]) != 0
    assert "shorter" in "".join(capsys.readouterr())
