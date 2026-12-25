"""An edit that is not finished yet stays with the Rushes it began with (#1045).

A stage key holds the code of its stage, so after an update no key is the one before it. That is right for the next
edit, and wrong for one that waits for its person: an hour of finished work would be made again because of code that
changes nothing about it. While an edit is open, ``<run>/open-edit.json`` keeps what the update would take away:

- the code of every step in each Rushes that worked on this edit (``builds``), so that a finished step made by one of them
  is recognised, and its key can be computed again as that Rushes did (``carried``, used by ``pipeline.finished_key``);
- the built-in defaults it began with. They stay in force until it is finished, so that no two steps of one video follow
  different defaults (``frozen``).

Everything else in the key is as it is now. A finished step is made again when an input, a setting of the person, its
engine or the ``version`` of the stage changed. ``version`` is how a change of the code says that older results are wrong.

An edit opens with its first run and ends when the video is finished, or when a step failed: a fault may come from any
step before it, and the update may be there to repair it. ``--force`` makes a step again whatever is known of it.

``data/steps.json`` holds what each step of this Rushes makes its results from. The release list and the release tag have
the same of the next one, so ``redone`` can say before an update which finished steps it would make again.

Invariants:
- An update between two sign-offs runs no finished step again. Test: tests/test_open_edit.py::test_an_update_between_two_signoffs_runs_no_finished_step_again
- A changed input, setting, stage version or engine still makes the step again. Test: tests/test_open_edit.py::test_a_result_that_is_out_of_date_is_made_again
- A finished edit takes the new Rushes as a whole. Test: tests/test_open_edit.py::test_a_finished_edit_takes_the_new_code
- What an update makes again is said before it. Test: tests/test_open_edit.py::test_what_an_update_makes_again_is_known_before_it
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import inspect
import json
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__, cache
from .profiles import BUILTIN, Profile, value_errors
from .util import jload, jsave, log, now

if TYPE_CHECKING:
    from .pipeline import Ctx, Stage

FILE = "open-edit.json"
SCHEMA = "rushes.open_edit/1"
STEPS = Path(__file__).parent / "data" / "steps.json"
# in a stage key beside the settings, and decided by the Rushes that runs, never by the person
OF_THE_BUILD = ("llm.guidance", "llm.job_order", "rapidocr")


def read(outdir: Path) -> dict:
    """The open edit of a run folder, or {}: none was begun, or it is finished."""
    try:
        doc = jload(Path(outdir) / FILE)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA and doc.get("open") else {}


def layer(source: str | None) -> str | None:
    """The built-in profile file a value came from; None for a value somebody chose."""
    p = Path(source or "")
    return next((p.relative_to(b).as_posix() for b in (BUILTIN, BUILTIN.resolve()) if source and p.is_relative_to(b)), None)


# ------------------------------------------------------------------------------------------------------ the defaults
def _defaults(prof: Profile) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for k, v in prof.values.items():
        if name := layer(prof.source.get(k)):
            out.setdefault(name, {})[k] = v
    return out


def frozen(prof: Profile, outdir: Path) -> Profile:
    """``prof`` with the built-in defaults this open edit began with. A value somebody chose, and one that comes from
    another built-in style than before, stays as it is now."""
    was = read(outdir).get("defaults") or {}
    if not was:
        return prof
    here = {name for p in prof.chain if (name := layer(str(p)))} | {name for s in prof.source.values() if (name := layer(s))}
    values, source = {}, {}
    for name in was.keys() & here:
        for k, v in was[name].items():
            now_from = layer(prof.source.get(k)) if k in prof.values else name
            if now_from in was and prof.values.get(k, ...) != v:
                values[k], source[k] = v, str(BUILTIN / name)
    values = {k: v for k, v in values.items() if k not in prof.values or not value_errors(prof, {k: v})}
    if not values:
        return prof
    return dataclasses.replace(prof, values={**prof.values, **values}, source={**prof.source, **{k: source[k] for k in values}})


# ------------------------------------------------------------------------------------------------ finished by an earlier one
def made_of(st: Stage, tool: str | None, values: dict) -> dict:
    """What the key of a result does not show, for its record in ``state.json``."""
    own = {k: values[k] for k in OF_THE_BUILD if k in values}
    code = cache.code_fingerprint(st.module or "rushes.pipeline")
    return {"version": st.version, "code": code, "tool": tool, "reads": list(st.reads), "edits": list(st.edits), "own": own}


def carried(ctx: Ctx, st: Stage, record: dict, tool: str | None) -> dict | None:
    """What an earlier Rushes made the finished result of ``st`` from, for the key it had there. None: the edit is not
    open, this very Rushes made it, or the step reads something now that it did not and that somebody chose."""
    made = record.get("made_of")
    if not made or (made["code"], made["tool"]) == (cache.code_fingerprint(st.module or "rushes.pipeline"), tool):
        return None
    doc = read(ctx.outdir)
    build = next((b for b in doc.get("builds") or [] if b["codes"].get(st.name) == made["code"]), None)
    if build is None:
        return None
    before = ctx.profile.subset(made["reads"]).keys() & set(build["settings"])
    new = ctx.profile.subset(st.reads).keys() - before
    if any(layer(ctx.profile.source.get(k)) is None for k in new):
        return None
    if asked(ctx.take, set(st.edits) - set(made["edits"])):
        return None
    return {**made, "new": new}


def asked(take: Path, sections: Iterable[str]) -> bool:
    """Whether the video's own edits say anything in ``sections``."""
    try:
        doc = jload(Path(take) / "edits.json")
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and any(doc.get(s.rstrip("?")) for s in sections)


def changed(st: Stage, record: dict) -> bool:
    """Whether a finished result is out of date because an update changed how the step works."""
    made = record.get("made_of")
    if not made:
        return False
    if made["version"] != st.version:
        return True
    ports = importlib.import_module("rushes.engines").PORTS
    engines = ports[st.engine].engines() if st.engine in ports else {}
    used = [e for e in record.get("engines") or [] if e.get("engine") in engines]
    return any(e.get("version") != engines[e["engine"]].manifest.version for e in used)


# ------------------------------------------------------------------------------------------------------ begin and end
def begin(ctx: Ctx, stages: dict[str, Stage]) -> None:
    """A run starts: go on with the open edit, or open one."""
    doc = read(ctx.outdir)
    codes = {n: cache.code_fingerprint(st.module or "rushes.pipeline") for n, st in stages.items()}
    build = {"version": __version__, "codes": codes, "settings": sorted(ctx.profile.values)}
    builds = [b for b in doc.get("builds") or [] if b != build]
    if builds:
        log("open edit: Rushes was updated since this edit began; its finished steps are kept")
    graph = importlib.import_module("rushes.pipeline").stage_graph(ctx.profile, stages)
    doc = {
        "schema": SCHEMA, "open": True, "since": doc.get("since") or now(),
        "defaults": _defaults(ctx.profile),
        "chosen": sorted(k for k in ctx.profile.values if layer(ctx.profile.source.get(k)) is None),
        "deps": {n: sorted(d) for n, d in graph.items()},
        "builds": [*builds, build],
    }  # fmt: skip
    _write(ctx.outdir, doc)


def end(ctx: Ctx) -> None:
    """The video is finished, or a step failed: the next run follows the Rushes that is there then."""
    if doc := read(ctx.outdir):
        _write(ctx.outdir, {**doc, "open": False})


def _write(outdir: Path, doc: dict) -> None:
    try:
        jsave(Path(outdir) / FILE, doc)
    except OSError as e:  # without it an update makes this edit again, which is no reason to stop it now
        log(f"open edit: not noted ({e})")


# ---------------------------------------------------------------------------------------------------- before an update
def _digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12]


def steps(names: dict[str, str]) -> dict[str, dict]:
    """What every step of this Rushes makes its results from, for ``data/steps.json``: a finished result stays right
    under another Rushes whose entry says the same. ``names``: what a person calls each step."""
    engines = importlib.import_module("rushes.engines")
    engines.builtin_ports()
    source = lambda f: inspect.getsource(f) if callable(f) else f  # noqa: E731
    out = {}
    for name, st in importlib.import_module("rushes.pipeline").load_stages().items():
        algorithm = getattr(importlib.import_module(st.module), "ALGO", None)
        family = engines.PORTS[st.engine].engines() if st.engine else {}
        own = {i: e for i, e in family.items() if type(e).__module__.startswith("rushes.")}
        out[name] = {
            "name": names.get(name, name),
            "is": _digest(st.version, source(st.inputs), source(st.key_values), algorithm, st.pins, st.outputs),
            "reads": sorted(st.reads),
            "edits": sorted(st.edits),
            "engines": {
                i: _digest(e.manifest.version, e.manifest.weights, getattr(e, "code_material", {}))
                for i, e in sorted(own.items())
            },
        }
    return out


def known_steps(doc: Any) -> dict[str, dict] | None:
    """The steps of another Rushes as it published them, or None when that is not what this is."""
    keys = {"is": str, "reads": list, "edits": list, "engines": dict}
    if not isinstance(doc, dict) or not doc:
        return None
    fits = lambda v: isinstance(v, dict) and all(isinstance(v.get(k), t) for k, t in keys.items())  # noqa: E731
    return doc if all(fits(v) for v in doc.values()) else None


def open_edits(root: Path) -> list[dict]:
    """The edits below ``root`` that run or are stopped for their person: ``take``, ``profile``, ``outdir``, ``running``
    and the finished steps ``done``."""
    from .pipeline import STAGE_NAMES  # noqa: PLC0415
    from .serve.runs import _lock_held  # noqa: PLC0415

    out = []
    for file in sorted(Path(root).glob(f"*/_rushes/*/{FILE}")):
        run = file.parent
        if run.name.startswith(".") or not read(run):
            continue
        try:
            stages = jload(run / "state.json")["stages"]
        except (OSError, ValueError, KeyError):
            continue
        running = _lock_held(run)
        if not running and not any(r.get("status") == "held" for r in stages.values()):
            continue
        done = [n for n in STAGE_NAMES if stages.get(n, {}).get("status") == "done"]
        out.append({"take": run.parents[1].name, "profile": run.name, "outdir": run, "running": running, "done": done})
    return out


def redone(edit: dict, theirs: dict | None, ours: dict | None = None) -> list[str] | None:
    """The finished steps of an open edit that an update to the Rushes with the steps ``theirs`` makes again. None: that
    Rushes does not say what its steps are made from."""
    if theirs is None:
        return None
    ours = jload(STEPS) if ours is None else ours
    run, doc = edit["outdir"], read(edit["outdir"])
    stages, chosen = jload(run / "state.json")["stages"], doc.get("chosen") or []

    def differs(name: str) -> bool:
        record, new, old = stages[name], theirs.get(name), ours.get(name)
        if new is None or old is None or not record.get("made_of"):
            return new is not None
        ran = {e.get("engine") for e in record.get("engines") or []} | {(record.get("chosen") or {}).get("engine")}
        more = [r for r in new["reads"] if r not in old["reads"]]
        return (
            new["is"] != old["is"]
            or any(new["engines"].get(e) != old["engines"].get(e) for e in ran)
            or any(k == r or k.startswith(r + ".") for r in more for k in chosen)
            or asked(run.parents[1], set(new["edits"]) - set(old["edits"]))
        )

    again: set[str] = set()
    for name in edit["done"]:  # in the order of the steps: each comes after what it uses
        if differs(name) or again & set((doc.get("deps") or {}).get(name, ())):
            again.add(name)
    return [n for n in edit["done"] if n in again]


def before_update(root: Path, theirs: dict | None) -> dict:
    """What a person has to know before an update: the ``edits`` in work that would lose finished steps (``again``: which
    ones, None when the new Rushes does not say), and that in a sentence, ``say`` (None: nothing is lost)."""
    from .projects import display_name  # noqa: PLC0415

    ours, edits = jload(STEPS), []
    for edit in open_edits(root):
        again = redone(edit, theirs, ours)
        if again or (again is None and edit["done"]):
            name = display_name(edit["take"], edit["outdir"])["name"]
            edits.append({"take": edit["take"], "profile": edit["profile"], "name": name, "running": edit["running"],
                          "again": again, "names": [ours[n]["name"] for n in again or []]})  # fmt: skip
    return {"edits": edits, "say": _say(edits)}


def _say(edits: list[dict], most: int = 3) -> str | None:
    if not edits:
        return None
    known = [e for e in edits if e["again"]]
    first = (known or edits)[0]
    if known:
        names = [n if n[1:2].isupper() or n[1:2] == "-" else n[:1].lower() + n[1:] for n in first["names"]]
        more = len(names) - most
        listed = ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")
        steps_ = "1 finished step" if len(names) == 1 else f"{len(names)} finished steps"
        said = f"Updating now makes {steps_} of “{first['name']}” again: {listed}."
    else:
        said = f"This update may make the finished steps of “{first['name']}” again."
    others = len(edits) - 1
    return said + (f" {others} more {'edit has' if others == 1 else 'edits have'} the same problem." if others else "")
