"""What an edit makes again, and about how long that takes (#850).

Nothing here is a list somebody keeps up to date: the stages that read an edit come from their declarations
(``@stage(edits=..., reads=...)``, the same ones their cache keys use), the stages after them from the stage graph, the
time from the seconds ``state.json`` measured in this project. ``markdown()`` prints docs/reference/edits.md.

Invariants:
- Every row of the table is what the cache keys do. Test: tests/test_edit_effects.py::test_the_table_is_what_the_keys_do
- A time is only said when every step was measured here. Test: tests/test_edit_effects.py::test_time_is_measured_or_not_known
"""

from __future__ import annotations

import copy
import importlib
from pathlib import Path
from typing import Any

from .artifacts import _validator
from .edit_log import _PLAIN, _entries, difference
from .pipeline import STAGE_NAMES, Ctx, Stage, cpu_slots, load_stages, load_state, schedule_mode, stage_enabled, stage_graph
from .profiles import Profile

NOT_KNOWN = "not known yet"
TABLE_PROFILE = "talking-head"
STORYBOARD = ("beats", "order", "title", "brief", "joins", "needs", "files", "storyboard")  # no stage reads these yet
KINDS = {
    "cut": "Take a sentence out", "keep": "Keep a sentence, or bring one back", "keep_trims": "Keep a word or a pause",
    "cold_open": "Choose the opening", "takes": "Choose another take of a script line", "chapters": "Set the chapters",
    "redact": "Hide an area (the first one, or taking the last one away)", "overlays": "Add a graphic", "graphics": "Change, move or hide a graphic",
    "captions": "Change or hide a caption", "moves": "Change or leave out a camera move", "broll": "Change or leave out a clip over the voice",
    "cards": "Change or leave out a source card", "layout": "Change the layout for a moment", "thumbnail": "Change the thumbnail",
    "shorts": "Choose the shorts",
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


def piecewise(st: Stage) -> bool:
    """The stage keeps the result of every piece of the video on its own, and makes only the pieces that changed."""
    return hasattr(importlib.import_module(st.module), "range_cache") or "range_cache" in Path(st.module_file).read_text("utf-8")


def effect(ctx: Ctx, before: dict, now: dict) -> dict:
    """What going from the edits ``before`` to ``now`` makes again: ``stages`` in order, the ``pieces`` ones among them,
    ``seconds`` measured in this project (None: not known yet), ``kept``: every result is still there from before, so
    nothing is made again; ``say`` in a sentence."""
    from . import kept  # noqa: PLC0415

    changed = {c["entry"] for c in _changed(before, now)}
    sections = {k.partition("/")[0] for k in changed} - {"profile"}
    flips = {s for s in ("redact",) if bool(before.get(s)) != bool(now.get(s))}
    values = {k.partition("/")[2] for k in changed if k.startswith("profile/")}
    stages = load_stages()
    direct = readers(stages, sections, flips, values)
    off = set(ctx.p("stages.skip") or [])
    names = [n for n in STAGE_NAMES if n in after(ctx.profile, stages, direct) and n not in off and stage_enabled(ctx, stages[n])]
    out: dict[str, Any] = {"stages": names, "pieces": [n for n in names if piecewise(stages[n])], "seconds": None, "kept": False}
    if not names:
        return out | {"seconds": 0.0, "say": "Nothing has to be made again."}
    if kept.still_there(ctx, now, _values(ctx, before, now)):
        return out | {"seconds": 0.0, "kept": True, "say": "Nothing has to be made again: the earlier result is still here."}
    out["seconds"] = seconds(ctx, names)
    steps = "1 step" if len(names) == 1 else f"{len(names)} steps"
    return out | {"say": f"Makes {steps} again. Time: {spoken(out['seconds'])}."}


def waiting(ctx: Ctx, now: dict | None = None) -> dict | None:
    """What the next run makes: the edits now against those the finished video was made with. None: not known, or the
    video shows them already."""
    from . import kept  # noqa: PLC0415

    last = kept.last_edits(ctx)
    now = ctx.edits() if now is None else now
    return effect(ctx, last, now) if last is not None and _changed(last, now) else None


def _changed(before: dict, now: dict) -> list[dict]:
    got = difference(_entries(before), _entries(now))
    return [*got.get("set", []), *({"entry": k[0]} for k in got.get("lists", {}).values() if k)]


def _values(ctx: Ctx, before: dict, now: dict) -> dict:
    """The settings a run with the edits ``now`` would have: those of the last run, with this video's own values."""
    values = copy.deepcopy(load_state(Ctx(ctx.take, ctx.outdir, ctx.profile, apply_take_profile=False))["profile_values"])
    was, own = before.get("profile") or {}, now.get("profile") or {}
    for key in was.keys() | own.keys():
        if was.get(key) == own.get(key):
            continue
        where = values
        *path, last = key.split(".")
        for part in path:
            where = where.setdefault(part, {})
        value = own[key] if key in own else _shared(ctx, key)
        if value is None:
            where.pop(last, None)
        else:
            where[last] = value
    return values


def _shared(ctx: Ctx, key: str) -> Any:
    """The value of the style itself, without what this video sets."""
    from .profiles import load  # noqa: PLC0415

    return load(str(ctx.profile.path or ctx.profile.name)).get(key)


def seconds(ctx: Ctx, names: list[str]) -> float | None:
    """How long these stages take together, played with the lanes a run has, or None when one was never measured here."""
    from . import runplan  # noqa: PLC0415

    records = load_state(ctx)["stages"]
    took = {n: r["secs"] for n in names if (r := records.get(n) or {}).get("status") == "done" and r.get("secs") is not None}
    if len(took) < len(names) or any(records[n].get("note") == "take store" for n in names):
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
    for section in STORYBOARD:
        what = _PLAIN[section]
        add(section, f"Storyboard: {what}", set())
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
        place = f"`{r['edit']}`" if r["edit"] not in STORYBOARD else "in the history only"
        lines.append(f"| {r['say']} | {place} | {short(r['direct'])} | {short(r['after'])} | {short(r['pieces'])} |")
    lines += [
        "",
        "A style setting is read by the steps that declare its key, so one setting often makes fewer steps again than the",
        "row of its group says. The studio and `rushes edits` name the steps of the change at hand.",
        "",
    ]
    return "\n".join(lines)
