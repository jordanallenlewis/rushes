"""One thumbnail changed in Outputs (#1075): its words, frame, layout or idea go into ``edits.json`` (``thumbnail.candidates``) as one
change in the history, and only the thumbnails are made again.

Invariants:
- A change to one thumbnail leaves what is set for the others. Test: tests/test_serve_thumbnails.py::test_one_thumbnail_is_changed_and_the_others_keep_theirs
- What cannot be made is refused before it is saved. Test: tests/test_serve_thumbnails.py::test_what_cannot_be_made_is_refused_before_it_is_saved
- Another idea brings its own words and layout. Test: tests/test_serve_thumbnails.py::test_a_layout_and_an_idea_can_be_chosen
- It can be undone like any other change. Test: tests/test_serve_thumbnails.py::test_a_change_is_one_step_in_the_history
"""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import edit_history, edit_log, origin
from ..cache import read_text_shared
from ..contract import RushesError
from ..schema import THUMB_FORMATS
from ..thumbs import own

if TYPE_CHECKING:
    from ..pipeline import Ctx

MOST = 20  # thumbnails of one video
MOST_TEXT = own.MOST_LETTERS
FIELDS = {"text": "words", "frame": "picture", "format": "layout", "idea": "idea"}  # and what a person calls them
IDEA = re.compile(r"i\d{1,3}")


def _refused(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix)


def asked(body: dict) -> dict[str, Any]:
    """What the page wants: ``{candidate, text?, frame?, format?, idea?}``. None takes a person's own choice back."""
    example = '{"candidate": 2, "text": "WHY ICE MELTS"}'
    if body.keys() - {"candidate", "profile", *FIELDS} or not body.keys() & set(FIELDS):
        raise _refused("Give the words, the frame, the layout or the idea of one thumbnail.", example)
    number = body.get("candidate")
    if type(number) is not int or not 1 <= number <= MOST:
        raise _refused("candidate is the number of a thumbnail.", example)
    out: dict[str, Any] = {"candidate": number}
    if "text" in body:
        text = body["text"]
        if text is not None and not isinstance(text, str):
            raise _refused("The words are text.", example)
        if (text or "").strip() and not own.shows(text):
            raise _refused("These words have no letter that can be seen.", example)
        text = own.clean(text)
        if len(text) > MOST_TEXT:
            raise _refused(f"These words are too long for a thumbnail: at most {MOST_TEXT} letters.", example)
        out["text"] = text or None
    if "frame" in body:
        at = body["frame"]
        if at is not None and (isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= at < 1e9):
            raise _refused("The frame is a moment of the recording in seconds.", '{"candidate": 2, "frame": 12.4}')
        out["frame"] = None if at is None else round(float(at), 3)
    if "format" in body:
        if body["format"] is not None and body["format"] not in THUMB_FORMATS:
            raise _refused(f"The layout is one of {', '.join(THUMB_FORMATS)}.", '{"candidate": 2, "format": "number"}')
        out["format"] = body["format"]
    if "idea" in body:
        if body["idea"] is not None and not (isinstance(body["idea"], str) and IDEA.fullmatch(body["idea"])):
            raise _refused("The idea is one of ideas in thumbnails.json.", '{"candidate": 2, "idea": "i4"}')
        out["idea"] = body["idea"]
    return out


def check(ctx: Ctx, want: dict) -> None:
    """Refuse what cannot be made for this video, before it is saved: a thumbnail there is none of, words that cannot be
    drawn or look private, a moment that is not in the recording."""
    from ..stages import thumbnails as step  # noqa: PLC0415 - loads the picture libraries

    doc: dict = {}  # while a run makes them, or when they cannot be read, nobody knows how many there will be
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        doc = dict(json.loads(read_text_shared(ctx.o("thumbnails.json"))))
    items = list(doc.get("items") or [])
    there = len(items)
    if 0 < there < want["candidate"]:
        have = "1 thumbnail" if there == 1 else f"{there} thumbnails"
        raise _refused(f"There is no thumbnail {want['candidate']}: this video has {have}.", "Choose one of them.")
    if want.get("text") and (why := step.words_fault(ctx, want["text"])):
        raise _refused(_sentence(why), "Change these words.")
    if items and (want.get("format") or want.get("idea")):
        if not items[want["candidate"] - 1].get("design"):
            raise _refused(_sentence(step.NO_LAYOUT), "Change its words or its picture instead.")
        if want.get("idea") and want["idea"] not in {row.get("id") for row in doc.get("ideas") or []}:
            raise _refused("This idea is not one of this video.", "Choose one of the ideas.")
        if want.get("format") and want["format"] not in {row.get("id") for row in doc.get("layouts") or []}:
            why = ((doc.get("formats") or {}).get(want["format"]) or {}).get("why") or "this recording does not support it"
            raise _refused(f"This layout does not fit this video: {why}.", "Choose another layout.")
    if want.get("frame") is not None and items and step.shows_no_frame(items[want["candidate"] - 1]):
        raise _refused(_sentence(step.NO_PICTURE), "Change its words instead.")
    if want.get("frame") is not None and ctx.w("ingest.json").exists():
        if why := step.moment_fault(ctx, want["frame"]):
            raise _refused(_sentence(why), "Choose another moment.")


def _sentence(why: str) -> str:
    return f"{why[0].upper()}{why[1:]}."


def changed(now: dict, want: dict) -> dict:
    """``edits.json`` ``thumbnail`` with the change ``want`` (`asked`) in it; the other thumbnails as they were."""
    number = want["candidate"]
    rows = [dict(row) for row in now.get("candidates") or []]
    mine: dict[str, Any] = {}
    for row in rows:
        if row["candidate"] == number:
            mine |= row
    if want.get("idea"):  # another idea has its own words and its own layout
        mine = {name: value for name, value in mine.items() if name not in ("text", "format")}
    mine |= want
    rows = [row for row in rows if row["candidate"] != number]
    mine = {name: value for name, value in mine.items() if value is not None}
    if mine.keys() & set(FIELDS):
        rows.append(mine)
    out = {name: value for name, value in now.items() if name != "candidates"}
    return {**out, **({"candidates": sorted(rows, key=lambda row: row["candidate"])} if rows else {})}


def said(want: dict) -> str:
    name = f"thumbnail {want['candidate']}"
    given = [word for field, word in FIELDS.items() if want.get(field) is not None]
    if given:
        return f"Changed the {' and the '.join(given)} of {name}"
    back = [word for field, word in FIELDS.items() if field in want]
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
