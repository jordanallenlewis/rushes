"""What everyday requests leave in the video, alone and one after the other with a new version after them (#1034)."""

import re

import pytest

pytest.importorskip("starlette")

from rushes.storyboard import wish

from . import storyboard_messages as messages
from .storyboard_table import BREAKER, CHAINS, EDITOR, FAMILY, OURS
from .test_storyboard_wish import it, over  # noqa: F401 - ``it`` is a fixture

ROWS = [*OURS, *CHAINS, *FAMILY, *EDITOR, *BREAKER]
CHECKS = {"unchanged", "out", "in", "count", "first", "last", "seconds", "says", "says_not", "tells"}


def test_the_table_is_large():
    chains = [r for r in ROWS if "new" in r]
    assert (
        len(ROWS) - len(chains) >= 150
        and len([r for r in chains if len(r["say"]) >= 2]) >= 40
        and len(FAMILY) == len(EDITOR) == 50
    )
    assert all(1 <= len(r["say"]) <= 4 and CHECKS & r.keys() and not r.keys() - CHECKS - {"say", "new"} for r in ROWS)
    assert len({tuple(r["say"]) for r in ROWS}) == len(ROWS)


@pytest.mark.parametrize("row", ROWS, ids=lambda r: " | ".join(r["say"])[:90])
def test_what_is_in_the_video_after_it(it, row):  # noqa: F811
    told = [it.ask(text)["text"] for text in row["say"]]
    if row.get("unchanged"):
        assert not it.ops() and "“" in told[-1], told
        return
    if "new" in row:
        over(it, "a", **{k: tuple(v) if isinstance(v, list) else v for k, v in row["new"].items()})
    now, titles = it.view(), it.titles()
    said = " ".join(re.findall(r"[a-z']+", " ".join(p["text"] for p in now["parts"]).lower()))
    assert row.get("tells", "") in told[-1], told
    assert not set(row.get("out", ())) & set(titles) and set(row.get("in", ())) <= set(titles), (titles, told)
    assert len(titles) == row.get("count", len(titles)), (titles, told)
    assert (row.get("first", titles[0]), row.get("last", titles[-1])) == (titles[0], titles[-1]), told
    low, high = row.get("seconds", (0, 10_000))
    assert low <= now["seconds"] <= high, (now["seconds"], told)
    assert row.get("says", "") in said and ("says_not" not in row or row["says_not"] not in said), (said, told)


MESSAGES = [
    (text, allowed)
    for group, allowed in [
        (messages.STOP, "none"),
        (messages.CHAT, "none"),
        (messages.CUT_FIVE, "leave_out"),
        (messages.TWO_MINUTES, "length"),
        (messages.FIRST_FROST, "title"),
        (messages.OPEN_FIVE, "open"),
        (["Make it 2 minutes longer."], "longer"),
        (["Make it 75 seconds shorter."], "shorter"),
        (["Make it a minute. Don't lose the snow."], "keep_snow"),
    ]
    for text in group
]


def test_message_counts():
    assert len(messages.STOP) + 1 == 150 and len({text for text, _ in MESSAGES}) == len(MESSAGES) == 300


@pytest.mark.parametrize("text, allowed", MESSAGES)
def test_only_the_requested_changes(it, text, allowed):  # noqa: F811
    before = it.view()
    got = it.ask(text)
    if not got["ops"]:
        assert not it.ops()
        return
    now = it.view()
    asks = wish.asked(it.take)
    assert allowed != "none", got
    if allowed == "keep_snow":
        assert [w["do"] for w in asks] == ["keep", "length"]
        assert "Snow in May" in it.titles() and asks[-1]["seconds"] == 60
        return
    (action,) = asks
    if allowed in ("length", "longer", "shorter"):
        target = {"length": 120, "longer": before["seconds"] + 120, "shorter": before["seconds"] - 75}
        assert action["do"] == "length" and action["seconds"] == pytest.approx(target[allowed], abs=0.001)
        return
    assert action["do"] == allowed
    parts = [p["id"] for p in before["parts"]]
    if allowed == "title":
        assert now["title"] == "First Frost"
    else:
        five = parts.pop(4)
        if allowed == "open":
            parts.insert(0, five)
    assert [p["id"] for p in now["parts"]] == parts
