"""One thumbnail changed in Outputs (#1075): its words or its frame go into ``edits.json`` (``thumbnail.candidates``) as one
change in the history, and only the thumbnails are made again.

Invariants:
- A change to one thumbnail leaves what is set for the others. Test: tests/test_serve_thumbnails.py::test_one_thumbnail_is_changed_and_the_others_keep_theirs
- It can be undone like any other change. Test: tests/test_serve_thumbnails.py::test_a_change_is_one_step_in_the_history
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .. import edit_history, edit_log, origin
from ..contract import RushesError

MOST = 20  # thumbnails of one video
MOST_TEXT = 80
FIELDS = ("text", "frame")


def _refused(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix)


def asked(body: dict) -> dict[str, Any]:
    """What the page wants: ``{candidate, text?, frame?}``. None takes a person's own words or frame back."""
    example = '{"candidate": 2, "text": "WHY ICE MELTS"}'
    if body.keys() - {"candidate", "profile", *FIELDS} or not body.keys() & set(FIELDS):
        raise _refused("Give the words or the frame of one thumbnail.", example)
    number = body.get("candidate")
    if type(number) is not int or not 1 <= number <= MOST:
        raise _refused("candidate is the number of a thumbnail.", example)
    out: dict[str, Any] = {"candidate": number}
    if "text" in body:
        text = body["text"]
        if text is not None and not isinstance(text, str):
            raise _refused("The words are text.", example)
        text = " ".join((text or "").split())
        if len(text) > MOST_TEXT:
            raise _refused(f"These words are too long for a thumbnail: at most {MOST_TEXT} letters.", example)
        out["text"] = text or None
    if "frame" in body:
        at = body["frame"]
        if at is not None and (isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at) or at < 0):
            raise _refused("The frame is a moment of the recording in seconds.", '{"candidate": 2, "frame": 12.4}')
        out["frame"] = None if at is None else round(float(at), 3)
    return out


def changed(now: dict, want: dict) -> dict:
    """``edits.json`` ``thumbnail`` with the change ``want`` (`asked`) in it; the other thumbnails as they were."""
    number = want["candidate"]
    rows = [dict(row) for row in now.get("candidates") or []]
    mine: dict[str, Any] = {}
    for row in rows:
        if row["candidate"] == number:
            mine |= row
    mine |= want
    rows = [row for row in rows if row["candidate"] != number]
    mine = {name: value for name, value in mine.items() if value is not None}
    if mine.keys() & set(FIELDS):
        rows.append(mine)
    out = {name: value for name, value in now.items() if name != "candidates"}
    return {**out, **({"candidates": sorted(rows, key=lambda row: row["candidate"])} if rows else {})}


def said(want: dict) -> str:
    name = f"thumbnail {want['candidate']}"
    given = [word for field, word in (("text", "words"), ("frame", "picture")) if want.get(field) is not None]
    if given:
        return f"Changed the {' and the '.join(given)} of {name}"
    back = [word for field, word in (("text", "words"), ("frame", "picture")) if field in want]
    return f"Put the {' and the '.join(back)} of {name} back"


def write(take: Path, want: dict) -> bool:
    """Record the change; False when nothing is different."""
    before = edit_log.file_part(edit_log.sync(take)["entries"])
    value = changed(before.get("thumbnail") or {}, want)
    after = {name: entry for name, entry in before.items() if name != "thumbnail"}
    after |= {"thumbnail": value} if value else {}
    difference = edit_log.difference(before, after)
    if not difference:
        return False
    edit_log.write(take, [edit_history.row(origin.who(), say=said(want), **difference)])
    return True
