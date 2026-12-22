"""Text helpers in rushes.util: extract_json (model replies), mmss (chapter stamps) and srt_time (caption timecodes)."""

from __future__ import annotations

import json

import pytest

from rushes.util import extract_json, mmss, srt_time


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ('```json\n{"a": 1, "b": [2, 3]}\n```', {"a": 1, "b": [2, 3]}),
        ('```json\n[{"t": 1.5}, {"t": 2}]\n```', [{"t": 1.5}, {"t": 2}]),
        ('```\n{"a": 1}\n```', {"a": 1}),
        ('Sure, here it is: {"title": "Hi"} Hope that helps.', {"title": "Hi"}),
        ("The cuts are [1, 2, 3], as asked.", [1, 2, 3]),
        ('{"a": 1}', {"a": 1}),
    ],
    ids=["fenced-object", "fenced-array", "bare-fence", "prose-around-object", "prose-around-array", "bare-object"],
)
def test_extract_json_finds_the_json(reply, expected):
    assert extract_json(reply) == expected


@pytest.mark.parametrize(
    "reply",
    ["no json here at all", "", '{"a": 1, "b": ', '```json\n{"a": [1, 2\n```'],
    ids=["plain-text", "empty", "truncated", "truncated-in-fence"],
)
def test_extract_json_raises_without_valid_json(reply):
    with pytest.raises(json.JSONDecodeError):
        extract_json(reply)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "0:00"), (5, "0:05"), (59.9, "0:59"), (60, "1:00"), (3599, "59:59"), (3600, "1:00:00"), (3661, "1:01:01")],
)
def test_mmss(seconds, expected):
    assert mmss(seconds) == expected


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (-1, "00:00:00,000"),
        (0, "00:00:00,000"),
        (1.2345, "00:00:01,234"),
        (1.2346, "00:00:01,235"),
        (59.9999, "00:01:00,000"),
        (3661.0004, "01:01:01,000"),
        (3661.0006, "01:01:01,001"),
    ],
)
def test_srt_time_rounds_to_the_millisecond(seconds, expected):
    assert srt_time(seconds) == expected
