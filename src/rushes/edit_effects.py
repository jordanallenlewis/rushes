"""What an edit makes again, and about how long that takes (#850).

Nothing here is a list somebody keeps up to date: the stages that read an edit come from their declarations
(``@stage(edits=..., reads=...)``, the same ones their cache keys use), the stages after them from the stage graph, the
time from the seconds ``state.json`` measured in this project. ``markdown()`` prints docs/reference/edits.md.

Invariants:
- Every row of the table is what the cache keys do. Test: tests/test_edit_effects.py::test_the_table_is_what_the_keys_do
- A time is only said when every step was measured here. Test: tests/test_edit_effects.py::test_time_is_measured_or_not_known
- A step that keeps its pieces counts only the ones the edit touches. Test: tests/test_edit_effects.py::test_the_time_counts_only_the_touched_pieces
- A run that will ask for the cut first counts up to that question. Test: tests/test_edit_effects.py::test_the_time_ends_at_the_next_question
- So does one that will ask for the look or the package. Test: tests/test_edit_effects.py::test_the_time_of_a_look_change_ends_at_its_question
"""

from __future__ import annotations

import importlib
from collections.abc import Collection
from pathlib import Path
from typing import Any

from . import edit_log
from .artifacts import _validator, read_artifact
from .contract import RushesError
from .cut_spans import PATTERN
from .edit_log import _entries, difference
from .pipeline import (
    STAGE_NAMES,
    Ctx,
    Stage,
    cpu_slots,
    finished_record,
    load_stages,
    load_state,
    schedule_mode,
    stage_enabled,
    stage_graph,
)
from .profiles import Profile
from .signoff import GATED_STAGE, GROUPS, ORDER, asks_for_the_cut, enforced, holding, to_make_again
from .storyboard.bind import STEPS

NOT_KNOWN = "not known yet"
BY_PLACE = ("cut", "keep", "keep_trims", "cut_words", "cut_spans", "keep_spans")  # edits that name a place in the recording
BESIDE_S = 1.0  # a piece this close to a changed place may get another edge
TABLE_PROFILE = "talking-head"
PARTS = ("cut", "broll", "graphics", "moves", "qa")
# What an edit of the storyboard asks of the steps (``storyboard.bind.pins_of``), once it is approved: edit -> (what it
# is, the steps asked). The check of the finished video compares it with the storyboard, so it is always among them.
STORYBOARD = {
    "beats": ("Leave a part out, bring one back, or shorten it", PARTS),
    "camera": ("Decide the camera in a part", ("moves", "qa")),
    "seen": ("Add, change or take away a picture on a part", ("broll", "qa")),
    "offers": ("Leave a picture that is offered", ()),
    "large": ("Change the large words in a part", ("spokentype", "qa")),
    "order": ("Move a part", PARTS),
    "title": ("Change the title", ("package", "qa")),
    "sound": ("Decide the music or the sound of the place", ("audio", "cut", "qa")),
    "strategy": ("Answer a question about the whole video: what its own changes make", ()),
    "brief": ("Say what the video is for: a new storyboard is made from it", ()),
    "storyboard": ("Go to another version of the storyboard", (*STEPS, "qa")),
    "approval": ("Approve the storyboard for the first time, or take the approval back", (*STEPS, "qa")),
}
KINDS = {
    "cut": "Take a sentence out", "keep": "Keep a sentence, or bring one back", "keep_trims": "Keep a word or a pause",
    "cut_words": "Take a word out",
    "cut_spans": "Take a stretch of the recording out", "keep_spans": "Put a stretch of the recording in",
    "cold_open": "Choose the opening", "takes": "Choose another take of a script line", "chapters": "Set the chapters",
    "redact": "Hide an area (the first one, or taking the last one away)", "overlays": "Add a graphic", "graphics": "Change, move or hide a graphic",
    "captions": "Change or hide a caption", "moves": "Change or leave out a camera move", "broll": "Change or leave out a clip over the voice",
    "cards": "Change or leave out a source card", "layout": "Change the layout for a moment", "thumbnail": "Change the thumbnail",
    "shorts": "Choose the shorts", "scenes": "Draw, change or leave out a scene", "type": "Change, move or leave out words shown large",
}  # fmt: skip


def after(profile: Profile, stages: dict[str, Stage], first: set[str]) -> set[str]:
    """``first`` and every stage that uses something they make."""
    graph, out = stage_graph(profile, stages), set(first)
    for n in STAGE_NAMES:  # in this order every stage comes after what it uses
        if graph[n] & out:
            out.add(n)
    return out


def readers(stages: dict[str, Stage], sections: set[str], flips: set[str], values: set[str]) -> set[str]:
    """The stages whose own key changes: they read one of ``sections``, only ask whether one of ``flips`` is there at
    all, or read one of the style ``values``."""
    out = set()
    for name, st in stages.items():
        edits = set(st.edits or ())
        style = any(r == v or v.startswith(r + ".") or r.startswith(v + ".") for r in st.reads for v in values)
        if edits & sections or {f"{s}?" for s in flips} & edits or style:
            out.add(name)
    return out


def pinned(stages: dict[str, Stage], was: dict, asks: dict) -> set[str]:
    """The stages asked for something else by the storyboard: step -> what it asks, before and now."""
    changed = {n for n in was.keys() | asks.keys() if was.get(n) != asks.get(n)}
    return {n for n, st in stages.items() if n in changed or changed & set(st.pins)}


def piecewise(st: Stage) -> bool:
    """The stage keeps the result of every piece of the video on its own, and makes only the pieces that changed."""
    return hasattr(importlib.import_module(st.module), "range_cache") or "range_cache" in Path(st.module_file).read_text("utf-8")


def effect(
    ctx: Ctx,
    before: dict,
    now: dict,
    *,
    was: dict | None = None,
    asks: dict | None = None,
    waits: bool = False,
    made: Collection[str] = (),
) -> dict:
    """What going from the edits ``before`` to ``now`` makes again: ``stages`` in order, the ``pieces`` ones among them,
    ``seconds`` measured in this project (None: not known yet), ``kept``: every result is still there from before, so
    nothing is made again; ``say`` in a sentence. ``was`` and ``asks``: what the storyboard asks of the steps, before and
    now (``approve.wanted``); ``made``: steps that did it already; ``waits``, in the answer ``approve``: a person has to approve it
    before a run follows."""
    from . import kept  # noqa: PLC0415

    changed = {c["entry"] for c in _changed(before, now)}
    sections = {k.partition("/")[0] for k in changed} - {"profile"}
    flips = {s for s in ("redact",) if bool(before.get(s)) != bool(now.get(s))}
    values = {k.partition("/")[2] for k in changed if k.startswith("profile/")}
    stages = load_stages()
    was, asks = was or {}, asks or {}
    direct = readers(stages, sections, flips, values) | pinned(stages, was, asks)
    off = set(ctx.p("stages.skip") or [])
    names = [
        n
        for n in STAGE_NAMES
        if n in after(ctx.profile, stages, direct) and n not in off and n not in made and stage_enabled(ctx, stages[n])
    ]
    every, names = names, until_the_question(ctx, names)
    out: dict[str, Any] = {"stages": names, "pieces": [n for n in names if piecewise(stages[n])], "seconds": None, "kept": False}
    out["approve"] = waits and was != asks
    then = " Once the storyboard is approved." if out["approve"] else ""
    if not every:
        return out | {"seconds": 0.0, "say": "Nothing has to be made again."}
    if not names and (enforced(ctx) or _waits(ctx)):
        return out | {"seconds": 0.0, "say": "Nothing is made again before Rushes asks you." + then}
    if not names:
        return out | {"seconds": 0.0, "say": "Nothing has to be made again: the steps it changes have not run yet." + then}
    if kept.still_there(ctx, now, _values(ctx, before, now), asks):
        return out | {
            "seconds": 0.0,
            "kept": True,
            "say": "Nothing has to be made again: the earlier result is still here." + then,
        }
    # a piece keeps its result when the edit names only other places; every other kind of edit may reach all of them
    share = touched(ctx, before, now) if changed and sections <= {*BY_PLACE} and not values and was == asks else 1.0
    out["seconds"] = seconds(ctx, names, share)
    steps = "1 step" if len(names) == 1 else f"{len(names)} steps"
    asks_next = len(names) < len(every) and (names[-1] in GROUPS["cut"] or (GATED_STAGE in every and GATED_STAGE not in names))
    question = " Then it asks you again." if asks_next else ""
    return out | {"say": f"Makes {steps} again. Time: {spoken(out['seconds'])}.{question}{then}"}


def step(ctx: Ctx, before: dict, now: dict) -> dict:
    """``effect`` of going from one state of the history to another (``edit_log`` entries, the storyboard's among them)."""
    from .storyboard import approve  # noqa: PLC0415

    own = lambda e: {k: v for k, v in e.items() if k not in edit_log.file_part(e)}  # noqa: E731
    asks, waits = approve.wanted(ctx, now)
    was = asks if own(before) == own(now) else approve.wanted(ctx, before)[0]
    return effect(ctx, edit_log.document(before), edit_log.document(now), was=was, asks=asks, waits=waits)


def waiting(ctx: Ctx, now: dict) -> dict | None:
    """What the next run makes: the entries ``now`` against what the finished video was made with. None: not known, or
    the video shows them already."""
    from . import kept  # noqa: PLC0415
    from .storyboard import approve  # noqa: PLC0415

    if (last := kept.last(ctx)) is None:
        return None
    (edits, was), doc, (asks, waits) = last, edit_log.document(now), approve.wanted(ctx, now)
    if was == asks and not _changed(edits, doc):
        return None
    # only a run that stopped at a question made a part of it, and only when it followed the storyboard as it is now
    made = _made(ctx) if _waits(ctx) and not waits and asks == approve.asked(ctx) else ()
    return effect(ctx, edits, doc, was=was, asks=asks, waits=waits, made=made)


def _made(ctx: Ctx) -> set[str]:
    """The finished steps that show the edits as they are now: a run that stopped for its person made them already. One whose
    record does not say what it was made from is not among them."""
    records, again = load_state(ctx)["stages"], to_make_again(ctx)
    return {n for n, r in records.items() if n not in again and r.get("status") == "done" and {"edits", "inputs"} <= r.keys()}


def _changed(before: dict, now: dict) -> list[dict]:
    got = difference(_entries(before), _entries(now))
    return [*got.get("set", []), *({"entry": k[0]} for k in got.get("lists", {}).values() if k)]


def _values(ctx: Ctx, before: dict, now: dict) -> dict:
    """The settings a run with the edits ``now`` would have: those of this project, with this video's own values."""
    values, was, own = dict(ctx.profile.values), before.get("profile") or {}, now.get("profile") or {}
    for key in was.keys() | own.keys():
        value = own[key] if key in own else _shared(ctx, key)
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    return values


def _shared(ctx: Ctx, key: str) -> Any:
    """The value of the style itself, without what this video sets."""
    from .profiles import load  # noqa: PLC0415

    return load(str(ctx.profile.path or ctx.profile.name)).get(key)


def touched(ctx: Ctx, before: dict, now: dict) -> float:
    """The share of the edit whose pieces are cut anew when its edits go from ``before`` to ``now``: the pieces at or
    beside the places that changed, and what comes back into the edit. 1.0 when a place is not known."""
    try:
        pieces = read_artifact(ctx.w("edl.json"), "edl")["pieces"]
        said = {r["id"]: r for r in read_artifact(ctx.w("sentences.json"), "sentences")}
    except (OSError, KeyError, RushesError):
        return 1.0
    places = []
    for name in BY_PLACE:
        for x in set(before.get(name) or []) ^ set(now.get(name) or []):
            if name in ("cut", "keep"):
                if x not in said:
                    return 1.0
                places.append(("main", said[x]["t0"], said[x]["t1"]))
            elif m := PATTERN.match(str(x).removeprefix("word:").removeprefix("trim:")):
                places.append((m[1], int(m[2]) / 1000, int(m[3]) / 1000))
            else:  # a trim by its review id
                return 1.0
    length = lambda p: p["src1"] - p["src0"]  # noqa: E731
    near = [
        p for p in pieces if any(p["rush"] == r and p["src0"] < b + BESIDE_S and a - BESIDE_S < p["src1"] for r, a, b in places)
    ]
    new = [b - a for r, a, b in places if not any(p["rush"] == r and p["src0"] < b and a < p["src1"] for p in pieces)]
    return min(1.0, (sum(map(length, near)) + sum(new)) / max(1e-6, sum(map(length, pieces))))


def _measured(st: Stage, record: dict, share: float) -> float | None:
    """The seconds a finished step takes when ``share`` of the edit is new to it. One that keeps its pieces measured only
    those it made last time."""
    if record.get("secs") is None or record.get("note") == "take store":
        return None
    if not piecewise(st):
        return float(record["secs"])
    kept = record.get("range_cache") or {}
    found, made = record.get("pieces_kept") or (int(kept.get("hits") or 0), int(kept.get("misses") or 0))
    if found and not made:
        return None  # it only looked its pieces up, so nobody knows how long one takes
    return float(record["secs"]) * (made + found) / max(1, made) * share


def _waits(ctx: Ctx) -> bool:
    """Whether the last run stopped for a sign-off, whatever the settings here say."""
    return any(r.get("status") == "held" and r.get("waits_for") in ORDER for r in load_state(ctx)["stages"].values())


def until_the_question(ctx: Ctx, names: list[str]) -> list[str]:
    """Those of ``names`` that a run makes before it asks its person: a new cut is asked for before anything after it, a
    new look or package before the final video. Steps that an edit which already waits has not come to yet are not made
    *again*."""
    records, waits = load_state(ctx)["stages"], _waits(ctx)
    signs, asks = enforced(ctx), asks_for_the_cut(ctx)  # an agent may be asked for the final video alone
    if not (waits or signs):
        return names
    if (asks or not signs) and any(n in GROUPS["cut"] for n in names):
        return [n for n in names if n in GROUPS["cut"]]
    unsigned = {r["group"] for r in holding(ctx)} if signs or waits else set()
    if asks and "cut" in unsigned:
        return []
    if unsigned or any(n in GROUPS[g] for g in ORDER for n in names):
        names = [n for n in names if STAGE_NAMES.index(n) < STAGE_NAMES.index(GATED_STAGE)]
    return [n for n in names if finished_record(records.get(n))] if waits else names


def seconds(ctx: Ctx, names: list[str], share: float = 1.0) -> float | None:
    """How long these stages take together, played with the lanes a run has, or None
    when one was never measured here. ``share``: of the edit whose pieces are new (``touched``)."""
    from . import runplan  # noqa: PLC0415

    records, stages = load_state(ctx)["stages"], load_stages()
    took = {n: s for n in names if (s := _measured(stages[n], finished_record(records.get(n)), share)) is not None}
    if len(took) < len(names):
        return None
    graph = stage_graph(ctx.profile)
    steps = {n: runplan.Step(n, float(s), "measured") for n, s in took.items()}
    slots = cpu_slots(ctx)
    return round(runplan.play(steps, graph, names, slots=lambda lane: slots, serial=schedule_mode(ctx) == "serial").total, 1)


def spoken(secs: float | None) -> str:
    """A time as a person says it; never more exact than it is."""
    if secs is None:
        return NOT_KNOWN
    if secs < 10:
        return "a few seconds"
    if secs < 55:
        return f"about {round(secs / 10) * 10} seconds"
    minutes = max(1, round(secs / 60))
    return "about a minute" if minutes == 1 else f"about {minutes} minutes"


# ----------------------------------------------------------------------------------------------------------- the table
def table(profile: Profile) -> list[dict]:
    """Every kind of edit: ``{"edit", "say", "direct", "after", "pieces"}``. A section this does not know is an error,
    so a new kind of edit cannot be left out."""
    stages = load_stages()
    known = [k for k in _validator("edits").schema["properties"] if k not in ("schema", "profile")]
    if missing := set(known) - KINDS.keys():
        raise KeyError(f"say what an edit of {', '.join(sorted(missing))} is (edit_effects.KINDS)")
    rows = []

    def add(edit: str, say: str, direct: set[str]) -> None:
        every = after(profile, stages, direct)
        order = [n for n in STAGE_NAMES if n in every]
        rows.append({"edit": edit, "say": say, "direct": [n for n in order if n in direct],
                     "after": [n for n in order if n not in direct], "pieces": [n for n in order if piecewise(stages[n])]})  # fmt: skip

    for section in KINDS:
        add(section, KINDS[section], readers(stages, {section}, {section}, set()))
        if section == "redact":
            add("redact", "Hide one more area, or change one", readers(stages, {section}, set(), set()))
    for group in sorted({r.partition(".")[0] for st in stages.values() for r in st.reads}):
        add(f"profile.{group}.*", f"Change a style setting under `{group}`", readers(stages, set(), set(), {group}))
    for edit, (say, asked) in STORYBOARD.items():
        add(edit, say, {n for n, st in stages.items() if n in asked or set(asked) & set(st.pins)})
    return rows


def markdown() -> str:
    """docs/reference/edits.md."""
    from .profiles import load  # noqa: PLC0415

    rows = table(load(TABLE_PROFILE))
    names = [n for n, st in load_stages().items() if piecewise(st)]
    names = [n for n in STAGE_NAMES if n in names]
    short = lambda xs: ", ".join(f"`{x}`" for x in xs) or "nothing"  # noqa: E731
    lines = [
        "# What each edit makes again",
        "",
        "Generated from the stage declarations by `rushes edits table --markdown > docs/reference/edits.md`; do not edit it by",
        f"hand. The steps are those of the `{TABLE_PROFILE}` profile. A step that is switched off does nothing.",
        "",
        "**Reads it** are the steps whose own input is the edit. **Comes after** are the steps that use what those make. All",
        "other steps keep their result. A step that comes after may keep its own as well, when this video has nothing of the",
        "kind for it (no camera move, no clip, no graphic), or when the step before it decided the same as before. When an edit is undone, every step gets its earlier result back",
        "and none of this runs, as long as the earlier result is still kept (see [caching](../explanation/caching.md)).",
        "",
        f"**Pieces**: {short(names)} keep each piece of the video on its own and make only the pieces whose",
        "frames, neighbours or settings changed. Every other step makes its whole file again.",
        "",
        "| Edit | In `edits.json` | Reads it | Comes after | Only changed pieces |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        place = f"`{r['edit']}`" if r["edit"] not in STORYBOARD else "the storyboard"
        lines.append(f"| {r['say']} | {place} | {short(r['direct'])} | {short(r['after'])} | {short(r['pieces'])} |")
    lines += [
        "",
        "A style setting is read by the steps that declare its key, so one setting often makes fewer steps again than the",
        "row of its group says. The studio and `rushes edits` name the steps of the change at hand.",
        "",
        "An edit of the storyboard, and its undo, reach the steps when the storyboard is approved as it is then; until then a",
        "run waits. A step is made again only when what is asked of it changed: the cut hears of the music only when it cuts on",
        "the beat, and moving a part changes the pictures and cards only where there are some. The same storyboard approved",
        "again, whoever approves it, makes nothing again. A project without an approved storyboard, where nobody is asked for",
        'one (`review.storyboard = "off"`), makes nothing for these edits.',
        "",
    ]
    return "\n".join(lines)
