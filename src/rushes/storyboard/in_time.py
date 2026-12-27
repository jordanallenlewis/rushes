"""The part of a clip that is shown fits the sentence over it (#999): ``rushes.clip_time`` on a storyboard.

``settle`` runs once a storyboard is laid out, when it is known how long every picture really shows: the last years of a
map are its end only if the picture plays up to there. ``facts`` is what the page, the offers and ``rushes storyboard
edit`` know of a clip to do the same for a picture somebody adds by hand. ``fitted`` does it once more, each time the edits
are added up, for a part that got shorter or longer or got other pictures, from what ``follow`` wrote down with the edit;
the page does the same (both names in ui/src/lib/storyboard.ts).

Invariants:
- A clip that is fitted again is never written down as pictures somebody chose. Test: tests/test_clips_in_time.py::test_shortening_writes_no_picture_down
- After a part or a picture beside it changed, a clip still shows the years that fit; one placed by hand stays. Test: tests/test_clips_in_time.py::test_a_shortened_part_still_shows_the_years_that_fit
- A clip that runs on into the next part goes on there where it was, and is fitted again when that part changes. Test: tests/test_clips_in_time.py::test_whatever_happens_to_the_next_part_the_map_ends_with_its_year
- A clip that wants more time takes none from the least time of the picture before it. Test: tests/test_clips_in_time.py::test_the_least_time_of_a_clip_leaves_the_picture_before_it_its_own
- A clip with a running date shows the years that are said, and its end over words about now. Test: tests/test_clips_in_time.py::test_the_storyboard_shows_the_year_that_is_said
- Years that were read in the picture and noted with an edit hold also while they cannot be found. Test: tests/test_clips_in_time.py::test_years_read_in_the_picture_hold_while_they_cannot_be_found
- Years that were taken out of the style count no more from the next change of a part on. Test: tests/test_clips_in_time.py::test_years_removed_from_a_style_no_longer_count
- Where nothing says which part, a clip stays where it was. Test: tests/test_clips_in_time.py::test_other_clips_stay_where_they_were
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import clip_time as CT
from ..broll import DEFAULTS, insert_cfg, insert_for, insert_said, inserts_of, phrase_tokens
from ..cache import atomic_write, read_text_shared
from ..util import log
from .run_on import played, window

DECIDE = ("run", "read", "at_s", "window", "cumulative")  # of the ``facts`` of a clip: what chooses its part
PLACED = re.compile(r"beats/[^/]+/(?:start|end|seen|keep)|order/.+")  # what changes which parts and pictures play
COUNTER = "years.json"  # in a file's look folder
LONGEST_S = 900.0  # nobody lays a longer clip over a sentence; its counter is not looked for
FRAME_W = 1280
SAME_S = 0.06  # a clip that starts this close to the second that fits was put there by the rule, not by hand
ROUNDED_S = 0.1  # the length of a file nobody looked at yet is only known to a tenth
REACH_S = 0.5  # how much of its own word a picture that comes in earlier still shows


def _profiles(prof: Any) -> dict:
    return (prof.get("broll.inserts") or {}) if prof is not None and prof.get("broll.enabled", True) else {}


def facts(name: str, prof: Any, seen: CT.Run | None = None, word: str = "", insert: str = "") -> dict:
    """What decides which part of a clip shows: ``run`` (``clip_time.running``), ``read`` where it was read in the picture,
    ``at_s``, ``window``, ``cumulative``, and ``layout`` where the profile has one; only what there is."""
    raw = insert_for(_profiles(prof), name, word, insert)
    cfg = insert_cfg(raw)
    out = {"run": CT.running(cfg["years"], name, seen), "at_s": cfg["at_s"], "cumulative": cfg["cumulative"]}
    out["read"] = bool(seen) and not cfg["years"] and out["run"] == seen
    if cfg["window"] != "auto":
        out["window"] = cfg["window"]
    if raw and raw.get("layout"):
        out["layout"] = raw["layout"]
    return {k: v for k, v in out.items() if v is not None and v is not False and v != []}  # ``at_s`` may be 0


def ways(name: str, prof: Any, seen: CT.Run | None = None) -> dict:
    """What a picture row (``serve.storyboard.Boards.pictures``) says about a file: ``fit``, its ``facts``; and where several
    inserts of the profile show it, one after the other in ``fits``: ``{insert, phrases, fit}``. Which of them holds is
    decided for every picture on its own (``fit_of``)."""
    mine = inserts_of(_profiles(prof), name)
    out: dict[str, Any] = {"fit": facts(name, prof, seen)}
    if len(mine) > 1:
        out["fits"] = [
            {"insert": k, "phrases": [phrase_tokens(p) for p in v.get("phrases") or []], "fit": facts(name, prof, seen, "", k)}
            for k, v in mine.items()
        ]
    return {k: v for k, v in out.items() if v}


def _insert_of(pic: dict, clip: dict) -> str:
    """The insert that holds for a picture, the way ``broll.insert_for`` finds it for the build; "": the first."""
    rows = {x["insert"]: {"phrases": [" ".join(p) for p in x["phrases"]]} for x in clip.get("fits") or []}
    chosen = pic.get("insert") or ""
    return chosen if chosen in rows else insert_said(rows, (pic.get("start") or {}).get("word", ""))


def fit_of(pic: dict, clip: dict) -> dict:
    """The ``facts`` for one picture of a storyboard, by its word and its insert. ``clip``: its row (``ways``)."""
    name = _insert_of(pic, clip)
    return next((x["fit"] for x in clip.get("fits") or [] if x["insert"] == name), clip.get("fit") or {})


def meant_insert(clip: dict, words: list[list], t: float) -> dict:
    """``{insert}`` for a picture somebody lays on second ``t``: of several inserts of its file the one whose words are said
    from there on; empty where that says nothing."""
    said = " ".join(str(w[0]) for w in words if w[1] >= t - 0.02)
    name = _insert_of({"start": {"word": said}}, clip)
    return {"insert": name} if name else {}


def part_of(
    clip: dict, seconds: float, shown: float, marks: list, t0: float, t1: float, inside: tuple | None = None
) -> float | None:
    """Where a clip starts (``clip_time.fit``) when it shows ``shown`` seconds over the recording's ``t0`` to ``t1``."""
    how = {k: clip[k] for k in ("at_s", "window", "cumulative") if k in clip}
    return CT.fit(seconds, shown, clip.get("run") or [], CT.heard(marks, t0, t1), inside=inside, **how)


def moment(spans: list[list[float]], s: float) -> float:
    """The second of the recording that is heard ``s`` seconds into these stretches."""
    for a, b in spans:
        if s <= b - a + 1e-6:
            return a + s
        s -= b - a
    return spans[-1][1] if spans else s


def begins(row: dict, pic: dict) -> float:
    """How far into its part (a row of ``edits.resolve``) a picture comes in."""
    return played(row["spans"], pic["start"]["t"]) if pic.get("start") else 0.0


def _span(row: dict, pics: list[dict], i: int) -> tuple[float, float, float, float]:
    """Start in the part, start in the recording, requested hold and gap to the next picture."""
    pic, at = pics[i], begins(row, pics[i])
    next_at = begins(row, pics[i + 1]) if i + 1 < len(pics) else None
    room = min(row["s"], next_at if next_at is not None else row["s"]) - at
    hold = min(float(pic.get("hold") or row["s"]), room)
    own = pic["start"]["t"] if pic.get("start") else None  # also where a cut ends right before this word
    t0 = own if own is not None and row["t0"] <= own <= row["t1"] else moment(row["spans"], at)
    return at, t0, hold, room - hold if next_at is not None else 0.0


def over(row: dict, pics: list[dict], i: int, longest: float, *, fill: bool = True) -> tuple[float, float, float]:
    """What is heard under the picture and for how long. A new proposal fills its gaps later in ``run_on.mend``."""
    at, t0, hold, gap = _span(row, pics, i)
    _, shown = window(0.0, hold, gap if fill else 0.0, longest)
    return t0, moment(row["spans"], at + shown), shown


def fits(row: dict, pics: list[dict], i: int, clip: dict | None, marks: list) -> float | None:
    """The second picture ``i`` starts its clip at so that it fits the words over it; None: nothing says which. ``clip``: its
    row (``ways``), ``marks``: the times that are named there."""
    if clip is None or clip["kind"] != "clip" or pics[i]["kind"] != "clip" or not clip["seconds"]:
        return None
    if pics[i].get("runs_on") and not pics[i].get("start"):
        return None  # it goes on where the part before leaves it
    at, t0, hold, gap = _span(row, pics, i)
    on = row.get("on", 0.0) if i == len(pics) - 1 else 0.0

    def choose(shown: float) -> float | None:
        t1 = moment(row["spans"], at + shown)
        return part_of(fit_of(pics[i], clip), clip["seconds"], shown + on, marks, t0, t1) if shown >= 0.2 else None

    return window(choose, hold, gap, clip["seconds"])[0]


def by_itself(row: dict, pics: list[dict], i: int, clip: dict | None, marks: list) -> bool:
    """Whether the part of the clip that picture ``i`` shows is the one that fits, so nobody chose another by hand."""
    to = fits(row, pics, i, clip, marks)
    return to is not None and abs(to - float(pics[i].get("from") or 0.0)) < SAME_S


def is_free(row: dict, pics: list[dict], i: int, clip: dict | None, marks: list) -> bool:
    """Whether the words may choose another part of the clip: as the edit says (``placed``), else because they chose this one,
    or none and it plays from its start."""
    if placed := pics[i].get("placed"):
        return placed == "words"
    to = fits(row, pics, i, clip, marks)
    return abs((to or 0.0) - float(pics[i].get("from") or 0.0)) < SAME_S


# ------------------------------------------------------------------------------- a part that changed is fitted again
def _written(entries: dict[str, Any], key: str) -> dict[str, dict]:
    return (entries.get(f"beats/{key}/fit") or {}).get("fit") or {}


def known(entries: dict[str, Any], key: str) -> dict[str, dict]:
    """What an edit wrote down about the clips over a part, for ``fits``: file -> its row."""
    return {n: {"kind": "clip", **c} for n, c in _written(entries, key).items()}


def _now(new: dict | None, old: dict, row: dict) -> dict:
    """What decides which part of a clip shows, after an edit that knew ``old``. What the style said before and says no more
    does not count; its entry stays, so that it is known that Rushes placed the clip. Years that were read in the picture
    still hold while they cannot be found (the file was copied, what was kept of it is gone), but not when the picture was
    looked at since (``looked`` in its ``row``) or the clip has another length."""
    new = new or {"seconds": row["seconds"] or old["seconds"], "fit": {}}
    if row.get("looked") or abs(new["seconds"] - old["seconds"]) > ROUNDED_S:
        return new

    def still(fit: dict, was: dict) -> dict:
        return {**fit, "run": was["run"], "read": True} if was.get("read") and "run" not in fit else fit

    before = {x["insert"]: x["fit"] for x in old.get("fits") or []}
    rows = [{**x, "fit": still(x["fit"], before.get(x["insert"], old["fit"]))} for x in new.get("fits") or []]
    return {**new, "fit": still(new["fit"], old["fit"]), **({"fits": rows} if rows else {})}


def _says(clip: dict | None) -> bool:
    return bool(clip) and any([clip["fit"], *(x["fit"] for x in clip.get("fits") or [])])


def _note(s: dict) -> list:
    return [s["file"], (s.get("start") or {}).get("t"), s["from"]]


def _noted(entries: dict[str, Any], key: str) -> list[list]:
    """The pictures the words placed, of an edit that does not say it itself (``placed``): from before that was written, or
    before it was known what decides the part of the clip. That edit is not written again: it can be undone by itself."""
    return (entries.get(f"beats/{key}/fit") or {}).get("free") or []


def _deciding(clip: dict) -> dict | None:
    """What of a clip's row (``ways``) decides which part of it shows; None: nothing does."""
    only = lambda fit: {k: fit[k] for k in DECIDE if k in fit}  # noqa: E731
    one, rows = only(clip.get("fit") or {}), [{**x, "fit": only(x["fit"])} for x in clip.get("fits") or []]
    if clip["kind"] != "clip" or not clip["seconds"] or not (one or any(x["fit"] for x in rows)):
        return None
    return {"seconds": clip["seconds"], "fit": one, **({"fits": rows} if rows else {})}


def _states(doc: dict, entries: dict[str, Any], said: dict[str, dict]) -> dict[str, tuple[dict, dict, dict]]:
    """Part -> (its beat, its row, its row as it was proposed, while nobody changed anything)."""
    from .edits import pictured, resolve  # noqa: PLC0415 - it reads this package's ``board``

    now, whole = ({r["id"]: r for r in resolve(d, said, e)["parts"]} for d, e in ((doc, entries), (pictured(doc, {}), {})))
    return {b["id"]: (b, now[b["id"]], whole[b["id"]]) for b in [*doc["beats"], *doc["left_out"]]}


def _starts(
    row: dict, whole: dict, pics: list[dict], chosen: bool, clips: dict[str, dict], marks: list, noted: list[list]
) -> list[float]:
    """The second each picture of a part starts its clip at now. ``chosen``: the pictures are an edit's, which says of each
    whether the words placed it; Rushes placed those it proposed itself, for the ``whole`` part."""
    out = []
    for i, s in enumerate(pics):
        clip, own, usual = clips.get(s["file"]), s["from"], None
        free = s.get("placed", "words") == "words" and ("placed" in s or _note(s) in noted)
        if not chosen:
            usual, free = fits(whole, pics, i, clip, marks), is_free(whole, pics, i, clip, marks)
        to = fits(row, pics, i, clip, marks) if free else None
        out.append(own if to is None or to == usual else to)
    return out


def fitted(doc: dict, entries: dict[str, Any], said: dict[str, dict]) -> dict:
    """A storyboard with its edits (``edits.pictured``), each clip from the second that fits the words of its part as it is
    now. Worked out here every time and never written down, so nothing can take it for a choice; ``fitted`` in
    ui/src/lib/storyboard.ts does the same."""
    from .bind import _shown  # noqa: PLC0415
    from .offers import pictures  # noqa: PLC0415

    if not any(k.startswith("beats/") and k.endswith("/fit") for k in entries):
        return _going_on(doc, entries, said)
    states = _states(doc, entries, said)

    def part(b: dict) -> dict:
        key = b["id"]
        if not (clips := known(entries, key)) or not (shown := _shown({"seen": b.get("seen") or {"kind": "speaker"}})):
            return b
        _, row, whole = states[key]
        pics, chosen = pictures(b), f"beats/{key}/seen" in entries
        to = _starts(row, whole, pics, chosen, clips, said.get(key, {}).get("times") or [], _noted(entries, key))
        new = {id(s): t for s, p, t in zip(shown, pics, to) if t != p["from"]}
        if not new:
            return b
        put = lambda s: {**s, "from": new[id(s)]} if id(s) in new else s  # noqa: E731
        seen: dict[str, Any] = put(b["seen"])
        if "more" in seen:
            seen = {**seen, "more": [put(s) for s in seen["more"]]}
        return {**b, "seen": seen, "proposed": b.get("proposed", b["seen"])}

    new = {**doc, "beats": [part(b) for b in doc["beats"]], "left_out": [part(b) for b in doc["left_out"]]}
    return _going_on(new, entries, said)


def _going_on(doc: dict, entries: dict[str, Any], said: dict[str, dict]) -> dict:
    """A picture that runs on into the next part (``run_on``) starts there where the one before stops, whatever moved that one,
    and the speaker stays over it or not as before, where nobody chose the pictures of that next part."""
    from .bind import _shown  # noqa: PLC0415
    from .edits import r3, resolve  # noqa: PLC0415

    if not any((b.get("seen") or {}).get("runs_on") for b in doc["beats"]):
        return doc
    beats, kept = {b["id"]: b for b in doc["beats"]}, [r for r in resolve(doc, said, entries)["parts"] if r["keep"]]
    for a, b in zip(kept, kept[1:]):
        if "on" not in a or a["id"] not in beats or b["id"] not in beats:
            continue
        last, beat = _shown(beats[a["id"]])[-1], beats[b["id"]]
        first, new = beat["seen"], {}
        stops = r3(float(last.get("from") or 0.0) + min(float(last.get("hold") or a["s"]), a["s"] - begins(a, last)))
        if first["kind"] != "still" and abs(stops - float(first.get("from") or 0.0)) >= SAME_S:
            new["from"] = stops
        if f"beats/{b['id']}/seen" not in entries and last.get("layout") != first.get("layout"):
            new["layout"] = last.get("layout")
        if new:
            seen = {k: v for k, v in {**first, **new}.items() if k != "layout" or v}
            beats[b["id"]] = {**beat, "seen": seen, "proposed": beat.get("proposed", first)}
    return {**doc, "beats": [beats[b["id"]] for b in doc["beats"]]}


def _placed(
    now: tuple[dict, list[dict]], was: list[tuple[dict, bool]], clips: dict[str, dict], marks: list,
    fixed: tuple[str, float | None] | None, believe: bool,
) -> list[dict]:  # fmt: skip
    """The pictures an edit lays on a part, each clip with ``placed``: ``words`` where they chose its part, ``hand`` where
    somebody did. ``now``: the part and these pictures. ``was``: those that showed before, and whether each was free.
    ``believe``: what the edit says of a picture itself holds."""
    row, pics = now
    if not believe:
        pics = [{k: v for k, v in s.items() if k != "placed"} if s["file"] in clips else s for s in pics]
    at = lambda s: (s["file"], (s.get("start") or {}).get("t"))  # noqa: E731
    stays = {}
    for i, s in enumerate(pics):
        if (k := next((k for k, (x, _) in enumerate(was) if at(x) == at(s) and x["from"] == s["from"]), None)) is not None:
            stays[i] = k
    out = []
    for i, s in enumerate(pics):
        if s["kind"] != "clip" or s["file"] not in clips or "placed" in s:
            out.append(s)
            continue
        # one that went to another word; not the start of another picture of the same file, which is still there
        went = (k for k, (x, _) in enumerate(was) if k not in stays.values() and (x["file"], x["from"]) == (s["file"], s["from"]))
        k = None if at(s) == fixed else stays.get(i, next(went, None))
        free = was[k][1] if k is not None else is_free(row, pics, i, clips[s["file"]], marks)
        out.append({**s, "placed": "words" if free else "hand"})
    return out


def follow(
    doc: dict, was: dict[str, Any], entries: dict[str, Any], said: dict[str, dict], clips: Callable[[], dict[str, dict]],
    fixed: tuple[str, float | None] | None = None, *, believe: bool = False,
) -> list[dict]:  # fmt: skip
    """What an edit writes down besides itself, so that ``fitted`` can fit the clips over the parts it shortens, lengthens or
    lays pictures on: what decides which part of each shows (``beats/<id>/fit``) and, for pictures the edit itself lays there,
    whether the words or a person placed them. Never a picture nobody chose. ``was`` and ``entries``: before and after it.
    ``clips``: file -> its row, asked for only where it is needed; every clip is noted, so that a part is right as well after
    an undo that brings back another storyboard. What a style said before and says no more does not count (``_now``). ``fixed``: the file and the start of a picture whose part of the clip was
    named in this very edit. ``believe``: the edit comes from a page that worked this out itself, maybe from a part that
    somebody else changed since: who it says placed a clip did."""
    from .edits import pictured  # noqa: PLC0415
    from .offers import laid, pictures  # noqa: PLC0415

    of = lambda e, key: [e.get(f"beats/{key}/{k}") for k in ("start", "end", "seen")]  # noqa: E731
    keys = {k.split("/")[1] for k in {*was, *entries} if k.startswith("beats/")}
    touched = {k for k in keys if of(was, k) != of(entries, k)}
    if any(was.get(k) not in (None, v) for k, v in entries.items() if k.startswith("storyboard/")):
        # another version of the storyboard has other pictures; one that is whole now can be short again after an undo
        touched = {b["id"] for b in [*doc["beats"], *doc["left_out"]]}
    first, now = _states(pictured(doc, {}), {}, said), _states(pictured(doc, entries), entries, said)
    before = _states(fitted(pictured(doc, was), was, said), was, said)
    # a part whose last picture runs on for another time now, or no more, because of what changed in the next one
    touched |= {k for k in now if k in before and now[k][1].get("on") != before[k][1].get("on")}
    if any(PLACED.fullmatch(k) and was.get(k) != entries.get(k) for k in {*was, *entries}):
        # and one that was proposed to, with every such change: an undo can bring it back after the next one went
        touched |= {k for k in first if "on" in first[k][1]}
    stored = {b["id"]: b for d in [pictured(doc, was)] for b in [*d["beats"], *d["left_out"]]}
    out = []
    for key in sorted(touched & set(first)):
        entry, marks = f"beats/{key}/seen", said.get(key, {}).get("times") or []
        old, new, own = (pictures(x[key][0]) for x in (before, now, first))
        there = clips()
        facts = {n: c for n, row in sorted(there.items()) if (c := _deciding(row))}
        written = _written(was, key)
        facts |= {n: _now(facts.get(n), c, there[n]) if n in there else c for n, c in written.items()}
        if not facts:
            continue
        rows = {n: {"kind": "clip", **c} for n, c in facts.items()}
        # who placed a clip before is judged by what was known then
        then = {**rows, **{n: c for n, c in known(was, key).items() if _says(c)}}
        noted = _noted(was, key)
        if entry in entries and new:
            _, row, whole = before[key]
            if entry in was:
                raw = pictures(stored[key])
                free = [
                    ("placed" not in s and _note(raw[i]) in noted) or is_free(row, old, i, then.get(s["file"]), marks)
                    for i, s in enumerate(old)
                ]
                for s, f in zip(raw, free):
                    if f and "placed" not in s and s["file"] in rows and _note(s) not in noted:
                        noted = [*noted, _note(s)]
            else:  # what was proposed was made for the whole part; by years the style does not say any more, too
                lost = {n for n in written if n in rows and not _says(then[n])}
                free = [s["file"] in lost or is_free(whole, own, i, then.get(s["file"]), marks) for i, s in enumerate(own)]
            if was.get(entry) != entries[entry]:
                got = _placed((now[key][1], new), list(zip(old, free)), rows, marks, fixed, believe)
                if got != new:
                    out.append({"entry": entry, "to": laid(got)})
        out.append({"entry": f"beats/{key}/fit", "to": {"fit": facts, **({"free": noted} if noted else {})}})
    return out


def least_of(pic: dict, prof: Any, seconds: float | None) -> float:
    """How long a picture has to stay up: ``min_s`` of its insert, else ``broll.min_on_screen_s``; not longer than it can."""
    raw = insert_for(_profiles(prof), pic["file"], (pic.get("start") or {}).get("word", ""), pic.get("insert", "")) or {}
    usual = (prof.get("broll.min_on_screen_s") if prof is not None else None) or DEFAULTS["min_on_screen_s"]
    most = [x for x in (pic.get("hold"), seconds) if x]
    return min([float(raw.get("min_s") or usual), *map(float, most)])


def settle(beats: list[dict], look: dict, prof: Any) -> Callable[[int, dict, float, float], float | None]:
    """Every clip laid over a part, from the second that fits what is said, for as long as it really shows. Gives back
    ``place(beat, picture, at, seconds)`` for ``run_on.mend``: where a clip starts that shows for longer than its part has
    room, from ``at`` seconds into it; None: it stays where it is."""
    from .bind import _shown  # noqa: PLC0415
    from .edits import resolve, taken_out, words_of  # noqa: PLC0415 - it reads this package's ``board``

    if not any(_shown(b) for b in beats):
        return lambda k, s, at, seconds: None
    rows = {r["name"]: r for r in [*look.get("library", []), *look["files"]]}
    doc = {"title": "", "beats": beats, "left_out": []}
    said = words_of(doc, {n: r.get("words") or [] for n, r in rows.items()})
    parts = {r["id"]: r for r in resolve(doc, said, {})["parts"]}
    seen = look.get("counter") or (lambda name: None)
    of = lambda s: insert_for(_profiles(prof), s["file"], (s.get("start") or {}).get("word", ""), s.get("insert", ""))  # noqa: E731

    def begin(b: dict, s: dict, clip: dict, seconds: float, t0: float, t1: float) -> float | None:
        raw, word = of(s), (s.get("start") or {}).get("word", "")
        cuts = [c for c in clip.get("shots") or [] if c["t0"] <= (s.get("from") or 0.0) < c["t1"]]
        inside = (cuts[0]["t0"], cuts[0]["t1"]) if raw is None and cuts and len(clip["shots"]) > 1 else None
        here = facts(s["file"], prof, None if raw and raw.get("years") else seen(s["file"]), word, s.get("insert", ""))
        inside = None if here.get("run") else inside  # its years run through all of it
        return part_of(here, clip["duration"], seconds, said[b["id"]].get("times") or [], t0, t1, inside)

    def place(k: int, s: dict, at: float, seconds: float) -> float | None:
        clip, row = rows.get(s["file"]) or {}, parts[beats[k]["id"]]
        if s["kind"] != "clip" or s.get("runs_on") or not clip.get("duration"):
            return None
        t0 = s["start"]["t"] if s.get("start") else moment(row["spans"], at)
        return begin(beats[k], s, clip, seconds, t0, moment(row["spans"], min(row["s"], at + seconds)))

    for b in beats:
        row, shown = parts[b["id"]], _shown(b)
        clips = [
            (k, s, c) for k, s in enumerate(shown) if s["kind"] == "clip" and (c := rows.get(s["file"])) and c.get("duration")
        ]
        for k, s, clip in clips:  # first where each comes in: how long one shows depends on the next
            raw = of(s)
            if raw and raw.get("min_s"):
                before = shown[k - 1] if k else None
                floor = least_of(before, prof, (rows.get(before["file"]) or {}).get("duration")) if before else 0.0
                heard = [w for w in said[b["id"]]["words"] if not taken_out(w[1], w[2], b["heard"]["trims"])]
                after = next(iter(shown[k + 1 : k + 2]), None)
                earlier(s, float(raw["min_s"]), row, heard, before, floor, after, clip["duration"])
        for k, s, clip in clips:
            t0, t1, secs = over(row, shown, k, clip["duration"], fill=False)
            if secs >= 0.5 and (start := begin(b, s, clip, secs, t0, t1)) is not None:
                s["from"], s["hold"] = start, round(secs, 2)
    return place


def earlier(
    s: dict, least: float, row: dict, words: list[list], before: dict | None = None, keep: float = 0.0, after: dict | None = None,
    clip_s: float = math.inf,
) -> None:  # fmt: skip
    """A clip the profile wants up for ``least`` seconds comes in on an earlier word where its part ends, or the picture
    ``after`` it comes in, too soon after its own word. The picture ``before`` it is left the ``keep`` seconds it needs, and a
    clip of ``clip_s`` seconds never comes in so early that it is over before its own word is said."""
    if not s.get("start"):
        return
    least, own = min(least, clip_s), begins(row, s)
    end = begins(row, after) if after else row["s"]
    if end - own >= least:
        return
    floor = begins(row, before) + keep if before else 0.0
    until = own + min(REACH_S, end - own)
    there = [
        (at, w) for w in words if w[1] < s["start"]["t"] and floor <= (at := played(row["spans"], w[1])) and until - at <= clip_s
    ]
    long = [x for x in there if end - x[0] >= least]
    if not there:
        return
    at, w = long[-1] if long else there[0]  # the part is shorter than that: all of it
    s["start"] = {"word": w[0].strip(".,;:!?"), "t": w[1]}
    s["hold"] = round(max(float(s.get("hold") or 0.0), least, until - at), 2)


# ------------------------------------------------------------------------------------------------ the year on screen
def _reader() -> Callable[[Any], list[str]] | None:
    """What reads the text in a picture on this computer, or None."""
    from ..screen import ocr_boxes, tesseract_available  # noqa: PLC0415
    from ..stages.scan import _ocr_engine  # noqa: PLC0415

    if (engine := _ocr_engine()) is not None:
        import numpy as np  # noqa: PLC0415

        return lambda im: list(getattr(engine(np.asarray(im)[:, :, ::-1]), "txts", None) or [])
    if tesseract_available():
        return lambda im: [b["text"] for b in ocr_boxes(im)[0]]
    return None


def kept_counter(folder: Path) -> CT.Run | None:
    """The year counter found in a clip before; None: nobody looked yet."""
    try:
        return json.loads(read_text_shared(Path(folder) / COUNTER))["run"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def counter(path: Path, folder: Path, seconds: float) -> CT.Run:
    """The years a clip's own counter runs through (``clip_time.counter``), looked for once and kept beside its light copy.
    Without anything here that reads text it stays unknown, and is tried again another time."""
    if (old := kept_counter(folder)) is not None:
        return old
    if not 1.0 <= seconds <= LONGEST_S or (read := _reader()) is None:
        return []
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    frames: list[tuple[float, list[str]]] = []
    for n, k in enumerate((CT.READS - 1, CT.READS // 2, *(k for k in range(CT.READS - 1) if k != CT.READS // 2))):
        share = 0.02 + 0.96 * k / (CT.READS - 1)
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{share * seconds:.3f}", "-i", str(path), "-frames:v", "1"]
        cmd += ["-vf", f"scale={FRAME_W}:-2", "-f", "image2pipe", "-c:v", "png", "-"]
        got = subprocess.run(cmd, capture_output=True, check=False)
        if got.returncode == 0 and got.stdout:
            frames.append((share, read(Image.open(io.BytesIO(got.stdout)).convert("RGB"))))
        if n == 1 and frames and not any(CT.years_in(texts) for _, texts in frames):
            break  # no year in the middle nor at the end: no counter, and nothing more to read
    if not frames:
        return []  # it could not be read now: that says nothing about the clip
    run = CT.counter(sorted(frames, key=lambda f: f[0]))
    Path(folder).mkdir(parents=True, exist_ok=True)
    with atomic_write(Path(folder) / COUNTER) as tmp:
        tmp.write_text(json.dumps({"run": run}), encoding="utf-8")
    if run:
        log(f"storyboard: {Path(path).name} runs from {run[0][1]} to {run[-1][1]}")
    return run
