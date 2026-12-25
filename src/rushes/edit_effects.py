"""What an edit makes again, and about how long that takes (#850).

Nothing here is a list somebody keeps up to date: the stages that read an edit come from their declarations
(``@stage(edits=..., reads=...)``, the same ones their cache keys use), the stages after them from the stage graph, the
time from the seconds ``state.json`` measured in this project. ``markdown()`` prints docs/reference/edits.md.

Invariants:
- Every row of the table is what the cache keys do. Test: tests/test_edit_effects.py::test_the_table_is_what_the_keys_do
- A time is only said when every step was measured here. Test: tests/test_edit_effects.py::test_time_is_measured_or_not_known
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from . import edit_log
from .artifacts import _validator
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
from .storyboard.bind import STEPS

NOT_KNOWN = "not known yet"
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
MOMENTS = {"captions", "graphics", "overlays", "broll", "cards", "layout", "moves", "scenes", "type"}  # each at its own time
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
    """The stage keeps the result of every piece of the video on its own, and makes only the pieces that changed.
    The render copies the seconds that stay out of the last master (``render.splice``)."""
    from .render import splice  # noqa: PLC0415

    module = importlib.import_module(st.module)
    if getattr(module, "splice", None) is splice or hasattr(module, "range_cache"):
        return True
    return "range_cache" in Path(st.module_file).read_text("utf-8")


def effect(ctx: Ctx, before: dict, now: dict, *, was: dict | None = None, asks: dict | None = None, waits: bool = False) -> dict:
    """What going from the edits ``before`` to ``now`` makes again: ``stages`` in order, the ``pieces`` ones among them,
    ``seconds`` measured in this project (None: not known yet), ``kept``: every result is still there from before, so
    nothing is made again; ``say`` in a sentence. ``was`` and ``asks``: what the storyboard asks of the steps, before and
    now (``approve.wanted``); ``waits``, in the answer ``approve``: a person has to approve it before a run follows."""
    from . import kept  # noqa: PLC0415

    changed = {c["entry"] for c in _changed(before, now)}
    sections = {k.partition("/")[0] for k in changed} - {"profile"}
    flips = {s for s in ("redact",) if bool(before.get(s)) != bool(now.get(s))}
    values = {k.partition("/")[2] for k in changed if k.startswith("profile/")}
    stages = load_stages()
    was, asks = was or {}, asks or {}
    direct = readers(stages, sections, flips, values) | pinned(stages, was, asks)
    off = set(ctx.p("stages.skip") or [])
    names = [n for n in STAGE_NAMES if n in after(ctx.profile, stages, direct) and n not in off and stage_enabled(ctx, stages[n])]
    out: dict[str, Any] = {"stages": names, "pieces": [n for n in names if piecewise(stages[n])], "seconds": None, "kept": False}
    out["approve"] = waits and was != asks
    then = " Once the storyboard is approved." if out["approve"] else ""
    if not names:
        return out | {"seconds": 0.0, "say": "Nothing has to be made again."}
    if kept.still_there(ctx, now, _values(ctx, before, now), asks):
        return out | {
            "seconds": 0.0,
            "kept": True,
            "say": "Nothing has to be made again: the earlier result is still here." + then,
        }
    everywhere = "cut" in names or values or was != asks or sections - MOMENTS
    was_there = _entries(before)
    lasting = sum(_lasts(was_there.get(k)) + _lasts(_entries(now, was_there).get(k)) for k in changed)
    out["seconds"] = seconds(ctx, names, None if everywhere else len(changed), lasting)
    steps = "1 step" if len(names) == 1 else f"{len(names)} steps"
    return out | {"say": f"Makes {steps} again. Time: {spoken(out['seconds'])}.{then}"}


def _lasts(value: Any) -> float:
    """The seconds an entry says it is about; 0 for one that names a moment only."""
    if not isinstance(value, dict) or not isinstance(value.get("t1"), (int, float)):
        return 0.0
    return max(0.0, float(value["t1"]) - float(value.get("t0", value.get("t", 0.0)) or 0.0))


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
    return effect(ctx, edits, doc, was=was, asks=asks, waits=waits) if was != asks or _changed(edits, doc) else None


def _changed(before: dict, now: dict) -> list[dict]:
    was = _entries(before)
    got = difference(was, _entries(now, was))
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


def seconds(ctx: Ctx, names: list[str], moments: int | None = None, lasting: float = 0.0) -> float | None:
    """How long these stages take together, played with the lanes a run has, or None when one was never measured here.
    ``moments``: the change is about so many moments of the video, and the render makes only those (None: all of it),
    ``lasting`` seconds together."""
    from . import runplan  # noqa: PLC0415
    from .render import splice  # noqa: PLC0415

    records = load_state(ctx)["stages"]
    took = {n: r["secs"] for n in names if (r := finished_record(records.get(n))).get("secs") is not None}
    if len(took) < len(names) or any(finished_record(records[n]).get("note") == "take store" for n in names):
        return None
    if "render" in took and (expected := splice.expected(ctx, moments, lasting)) is not None:
        took["render"] = expected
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
        # a setting the render reads itself is about every second: it has nothing to copy then
        whole = {"render"} if edit.startswith("profile.") and "render" in direct else set()
        rows.append({"edit": edit, "say": say, "direct": [n for n in order if n in direct],
                     "after": [n for n in order if n not in direct], "pieces": [n for n in order if n not in whole and piecewise(stages[n])]})  # fmt: skip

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
        "frames, neighbours or settings changed. `render` copies every second that stays the same out of the last video and",
        "makes only the ones that changed ([how](../stages/render.md#only-what-changed)); a change of the length moves",
        "everything after it, so it makes the rest of the video. Every other step makes its whole file again.",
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
