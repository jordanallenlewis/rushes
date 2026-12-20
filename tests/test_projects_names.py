import json

import pytest

from rushes import projects
from rushes.contract import RushesError


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("My Take", "My Take"),
        ("  my   take ", "my take"),
        ("one\ttwo\nthree", "one two three"),
        ("one\x00two\x7fthree", "one two three"),
    ],
)
def test_check_name_cleans_whitespace_and_controls(name, expected):
    assert projects.check_name(name) == expected


def test_check_name_accepts_max_length():
    name = "x" * projects.NAME_MAX
    assert projects.check_name(name) == name


@pytest.mark.parametrize("name", ["", "   ", None, 5, "x" * (projects.NAME_MAX + 1)])
def test_check_name_rejects_invalid_names(name):
    with pytest.raises(RushesError) as exc:
        projects.check_name(name)
    assert exc.value.kind == "usage"


def test_video_title_without_meta(tmp_path):
    (tmp_path / "out").mkdir()
    assert projects.video_title(tmp_path) is None


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        "{}",
        '{"title": "Wrong level"}',
        '{"snippet": {}}',
        '{"snippet": {"title": ""}}',
        '{"snippet": {"title": "  "}}',
    ],
)
def test_video_title_without_usable_title(tmp_path, content):
    out = tmp_path / "out"
    out.mkdir()
    (out / "meta.json").write_text(content, encoding="utf-8")
    assert projects.video_title(tmp_path) is None


@pytest.mark.parametrize("title", ["My Take", "  My   \n Take  "])
def test_video_title_reads_and_cleans_title(tmp_path, title):
    out = tmp_path / "out"
    out.mkdir()
    (out / "meta.json").write_text(json.dumps({"snippet": {"title": title}}), encoding="utf-8")
    assert projects.video_title(tmp_path) == "My Take"
