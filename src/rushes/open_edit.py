"""An edit that is not finished yet stays with the Rushes it began with (#1045).

A stage key holds the code of its stage, so after an update no key is the one before it. That is right for the next
edit, and wrong for one that waits for its person: an hour of finished work would be made again because of code that
changes nothing about it. While an edit is open, ``<run>/open-edit.json`` keeps what the update would take away:

- the code of every step in each Rushes that worked on this edit (``builds``), so that a finished step made by one of them
  is recognised, and its key can be computed again as that Rushes did (``carried``, used by ``pipeline.finished_key``);
- the built-in defaults it began with. The creative ones stay in force until it is finished, so that no two steps of one
  video follow different defaults (``frozen``).

The record lies in the project folder, and that may come from someone else. So it holds on to nothing that ``edits.json``
could not set either (``rushes.setkeys``): never a model, an address, a path, a plugin, publishing or a check, and no
locked key. Such a default is that of the Rushes that runs, and the steps made with another one are made again. ``redone``
names them before the update (``defaults`` in ``data/steps.json``).

Everything else in the key is as it is now. A finished step is made again when an input, a setting of the person, its
engine, its program (ffmpeg) or the ``version`` of the stage changed. ``version`` is how a change of the code says that
older results are wrong, also those of a step before the one that failed. ``--force`` makes a step again in any case.

An edit opens with its first run and ends when the video is finished. A step that failed, a stop and a run of a part leave
it open.

A project from before this file has no such record. ``data/released.json`` (scripts/gen_released.py) knows the code of the
versions that wrote none. With it the key of a finished step is computed again as each of them did; the one that comes out
the same proves what the step was made from.

``data/steps.json`` holds what each step of this Rushes makes its results from. The release list and the release tag have
the same of the next one, so ``redone`` can say before an update which finished steps it would make again.

Both records are files a person can copy, cut short or edit. What does not have its shape counts as not there.

Invariants:
- An update between two sign-offs runs no finished step again. Test: tests/test_open_edit.py::test_an_update_between_two_signoffs_runs_no_finished_step_again
- A changed input, setting, stage version or engine still makes the step again. Test: tests/test_open_edit.py::test_a_result_that_is_out_of_date_is_made_again
- One failed step costs that step alone, before and after an update. Test: tests/test_open_edit.py::test_one_failed_step_after_an_update_costs_only_that_step
- A project of a released version keeps what its keys prove. Test: tests/test_open_edit.py::test_a_project_of_a_released_version_keeps_its_steps
- A step that is made again because of its version says so. Test: tests/test_open_edit.py::test_a_project_of_an_unknown_version_says_that_it_starts_over
- A project folder chooses no address, path, plugin, publishing or check. Test: tests/test_open_edit.py::test_a_project_folder_sets_no_address_path_or_gate
- A look at the projects asks no address one of them names. Test: tests/test_open_edit.py::test_a_look_before_an_update_asks_no_address_of_a_project
- A damaged record stops no run and hides no other project. Test: tests/test_open_edit.py::test_one_damaged_project_hides_no_other
- A finished edit takes the new Rushes as a whole. Test: tests/test_open_edit.py::test_a_finished_edit_takes_the_new_code
- What an update makes again is said before it. Test: tests/test_open_edit.py::test_what_an_update_makes_again_is_known_before_it
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import importlib
import inspect
import io
import json
import shutil
import textwrap
import tokenize
import types
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__, cache, util
from .profiles import BUILTIN, Profile, _locked, _read, flatten, value_errors
from .setkeys import is_safe_set_key
from .util import jsave, log

if TYPE_CHECKING:
    from .pipeline import Ctx, Stage

FILE = "open-edit.json"
SCHEMA = "rushes.open_edit/1"
STEPS = Path(__file__).parent / "data" / "steps.json"
RELEASED = Path(__file__).parent / "data" / "released.json"
# in a stage key beside the settings, and decided by the Rushes that runs, never by the person
OF_THE_BUILD = ("llm.guidance", "llm.job_order", "rapidocr")


def jload(p: Path) -> Any:
    """``util.jload``; a file nested so deep that nobody wrote it is a ValueError, as any other that is no record."""
    try:
        return util.jload(p)
    except RecursionError:
        raise ValueError("nested too deep") from None


def _holds_on(key: str) -> bool:
    """Whether an open edit keeps the default of ``key``: what ``edits.json`` may set, without the device of a step."""
    return is_safe_set_key(key) and not key.startswith("hardware.")


def _texts(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _build(b: Any) -> bool:
    """A Rushes that worked on an edit: the code of its steps, or the name of a released one, and the settings it knew."""
    if not isinstance(b, dict) or not _texts(b.get("settings")) or not _texts(b.get("layers", [])):
        return False
    codes = b.get("codes")
    return isinstance(b.get("released"), str) if codes is None else isinstance(codes, dict) and bool(codes)


def read(outdir: Path) -> dict:
    """The open edit of a run folder, or {}: none was begun, or it is finished. Only what has its shape."""
    try:
        doc = jload(Path(outdir) / FILE)
    except FileNotFoundError:
        return _before(Path(outdir))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not doc.get("open"):
        return {}
    table = lambda k, fits: {n: v for n, v in doc[k].items() if fits(v)} if isinstance(doc.get(k), dict) else {}  # noqa: E731
    return {
        **doc,
        "defaults": table("defaults", lambda v: isinstance(v, dict)),
        "deps": table("deps", _texts),
        "chosen": doc["chosen"] if _texts(doc.get("chosen")) else [],
        "behind": doc["behind"] if _texts(doc.get("behind")) else None,
        "builds": [b for b in doc["builds"] if _build(b)] if isinstance(doc.get("builds"), list) else [],
    }


def records(outdir: Path) -> dict[str, dict]:
    """The steps in ``state.json``: {} when there are none, ValueError when it is damaged."""
    try:
        doc = jload(Path(outdir) / "state.json")
    except FileNotFoundError:
        return {}
    stages = doc.get("stages") if isinstance(doc, dict) else None
    if not isinstance(stages, dict) or not all(isinstance(r, dict) for r in stages.values()):
        raise ValueError("it does not have the shape of a state.json")
    return stages


def _finished(stages: dict[str, dict]) -> bool:
    """Every step up to the last was done or skipped. One a version did not have yet is not missing."""
    names = importlib.import_module("rushes.pipeline").STAGE_NAMES
    return names[-1] in stages and all(stages[n].get("status") in ("done", "skipped") for n in names if n in stages)


def _unreadable(outdir: Path, stages: dict[str, dict]) -> bool:
    """There is a record of an open edit that does not say what it was, or there has been one."""
    try:
        doc = jload(outdir / FILE)
    except FileNotFoundError:
        return any(r.get("made_of") for r in stages.values())
    except (OSError, ValueError):
        return True
    return not isinstance(doc, dict) or doc.get("schema") != SCHEMA


def made_from(record: dict) -> dict | None:
    """What a finished step was made from (``made_of``), None when its record does not say it."""
    m = record.get("made_of")
    fits = isinstance(m, dict) and isinstance(m.get("code"), str) and _texts(m.get("reads")) and _texts(m.get("edits"))
    return {**m, "tool": m.get("tool")} if fits and isinstance(m.get("own"), dict) else None


# --------------------------------------------------------------------------------------- a project from before this record
@functools.cache
def released() -> dict[str, dict]:
    """The versions that kept no record: version -> step -> its ``code``, ``reads`` and ``edits``."""
    return jload(RELEASED)


def _before(outdir: Path) -> dict:
    """The open edit of a version that kept no record: it may be any of them."""
    try:
        stages, values = records(outdir), jload(outdir / "state.json").get("profile_values")
    except (OSError, ValueError):
        return {}
    if not isinstance(values, dict) or not any(r.get("status") == "done" and not r.get("made_of") for r in stages.values()):
        return {}
    if _finished(stages):
        return {}
    builds = [{"released": v, "settings": sorted(values)} for v in released()]
    return {"schema": SCHEMA, "open": True, "defaults": {}, "deps": {}, "chosen": [], "builds": builds}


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


def _layers(prof: Profile) -> list[str]:
    """The built-in files a profile is made of."""
    return sorted({n for p in [*map(str, prof.chain), *prof.source.values()] if (n := layer(p))})


def frozen(prof: Profile, outdir: Path) -> Profile:
    """``prof`` with the creative built-in defaults this open edit began with. A value somebody chose or locked, and one that
    comes from another built-in style than before, stays as it is now. So does every key a project folder may not set."""
    was = {n: {k: v for k, v in d.items() if _holds_on(k)} for n, d in (read(outdir).get("defaults") or {}).items()}
    if not was:
        return prof
    here = [name for name in _layers(prof) if name in was]
    values, source = {}, {}
    for k in {k for name in here for k in was[name]}:
        from_ = [name for name in here if k in was[name]]
        now_from = layer(prof.source.get(k)) if k in prof.values else from_[0]
        if now_from not in was:
            continue  # somebody chose it, or it comes from another style than before
        name = now_from if now_from in from_ else from_[0]
        if prof.values.get(k, ...) != was[name][k]:
            values[k], source[k] = was[name][k], str(BUILTIN / name)
    locked = _locked(values, prof.get("locks") or [])
    values = {k: v for k, v in values.items() if k not in locked and not value_errors(prof, {k: v})}
    if not values:
        return prof
    return dataclasses.replace(prof, values={**prof.values, **values}, source={**prof.source, **{k: source[k] for k in values}})


# ------------------------------------------------------------------------------------------------ finished by an earlier one
def made_of(st: Stage, tool: str | None, values: dict) -> dict:
    """What the key of a result does not show, for its record in ``state.json``."""
    own = {k: values[k] for k in OF_THE_BUILD if k in values}
    code = cache.code_fingerprint(st.module or "rushes.pipeline")
    return {"version": st.version, "code": code, "tool": tool, "reads": list(st.reads), "edits": list(st.edits), "own": own}


def _makers(name: str, record: dict, doc: dict) -> Iterator[tuple[dict, dict]]:
    """The versions of this open edit that may have made a finished step: what it was made from there, and the version."""
    made = made_from(record)
    for build in doc.get("builds") or []:
        if made:
            if (build.get("codes") or {}).get(name) == made["code"]:
                yield made, build
        elif not record.get("made_of") and (then := released().get(build.get("released") or "", {}).get(name)):
            yield {**then, "own": {}}, build  # what the version itself decided is not known: as it is now


def carried(ctx: Ctx, st: Stage, record: dict, tool: str | None) -> Iterator[dict]:
    """What an earlier Rushes may have made the finished result of ``st`` from, for the key it had there. None at all when
    the edit is not open, this very Rushes made it, its program has another version now, or the step reads something now
    that it did not and that somebody chose."""
    now_ = cache.code_fingerprint(st.module or "rushes.pipeline")
    made = made_from(record)
    if made and (made["code"] == now_ or made["tool"] != tool):
        return
    counts = None
    for made, build in _makers(st.name, record, read(ctx.outdir)):
        before = ctx.profile.subset(made["reads"]).keys() & set(build["settings"])
        new = ctx.profile.subset(st.reads).keys() - before
        # a default of a style the edit did not follow there is a choice as well
        layers = build.get("layers")
        said = {k for k in new if (name := layer(ctx.profile.source.get(k))) is None or (layers and name not in layers)}
        if said and counts is None:  # the step may leave out what does not matter to it (``key_values``)
            counts = importlib.import_module("rushes.pipeline")._key_settings(ctx, st, st.reads).keys()
        if said & set(counts or ()):
            continue
        if not asked(ctx.take, set(st.edits) - set(made["edits"])):
            yield {**made, "new": new}


def asked(take: Path, sections: Iterable[str]) -> bool:
    """Whether the video's own edits say anything in ``sections``."""
    try:
        doc = jload(Path(take) / "edits.json")
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and any(doc.get(s.rstrip("?")) for s in sections)


def _engines(record: dict) -> list[dict]:
    """The engines a finished step says it used."""
    used = record.get("engines")
    return [e for e in used if isinstance(e, dict)] if isinstance(used, list) else []


OLDER = (
    "An earlier version of Rushes made this step. It does not fit this version or what you changed since, so it is made again."
)


def why_again(ctx: Ctx, st: Stage, record: dict, tool: str | None) -> str | None:
    """Why a finished step is made again, when it is not for something the person did. ``OLDER`` once in a run."""
    made = made_from(record)
    if made:
        ports = importlib.import_module("rushes.engines").PORTS
        engines = ports[st.engine].engines() if st.engine in ports else {}
        used = [e for e in _engines(record) if e.get("engine") in engines]
        if made.get("version") != st.version or any(e.get("version") != engines[e["engine"]].manifest.version for e in used):
            return "The update changed how this step works, so it is made again."
        if made["tool"] != tool:
            return f"{st.tool or 'Its program'} has another version now, so this step is made again."
        if made["code"] == cache.code_fingerprint(st.module or "rushes.pipeline"):
            return None
        doc = read(ctx.outdir)
        if any(True for _ in _makers(st.name, record, doc)):  # it is taken over, so an input or a setting changed
            return (
                "The update changed a built-in setting of this step, so it is made again." if _new_default(ctx, st, doc) else None
            )
    if ctx._shared.get("said_older"):
        return None
    ctx._shared["said_older"] = True
    return OLDER


def _new_default(ctx: Ctx, st: Stage, doc: dict) -> bool:
    """Whether a built-in setting ``st`` reads is another one now than when the edit began (one that is not held on to)."""
    was = doc.get("defaults") or {}
    now_ = ctx.profile.subset(st.reads)
    return any(k in (d := was.get(layer(ctx.profile.source.get(k)) or "") or {}) and d[k] != v for k, v in now_.items())


# ------------------------------------------------------------------------------------------------------ begin and end
def begin(ctx: Ctx, stages: dict[str, Stage]) -> None:
    """A run starts: go on with the open edit, or open one."""
    doc, was_finished = read(ctx.outdir), ended(ctx.outdir)
    codes = {n: cache.code_fingerprint(st.module or "rushes.pipeline") for n, st in stages.items()}
    build = {"version": __version__, "codes": codes, "settings": sorted(ctx.profile.values), "layers": _layers(ctx.profile)}
    builds = [b for b in doc.get("builds") or [] if b != build]
    if any(b.get("codes") != codes for b in builds):
        log("open edit: Rushes was updated since this edit began; what it finished is kept as long as it still fits")
    graph = importlib.import_module("rushes.pipeline").stage_graph(ctx.profile, stages)
    # what is noted stays: a default somebody's own value hides now is there again when that is taken back
    defaults = _defaults(ctx.profile)
    for name, was in (doc.get("defaults") or {}).items():
        defaults[name] = {**defaults.get(name, {}), **was}
    doc = {
        "schema": SCHEMA, "open": True,
        "defaults": defaults,
        "chosen": sorted(k for k in ctx.profile.values if layer(ctx.profile.source.get(k)) is None),
        "deps": {n: sorted(d) for n, d in graph.items()},
        "builds": [*builds, build],
        # of a video that was finished: the steps that do not follow yet from those made again since
        "behind": [] if was_finished else doc.get("behind"),
    }  # fmt: skip
    _write(ctx.outdir, doc)


def after(ctx: Ctx, names: list[str], ok: bool, graph: dict[str, set[str]]) -> bool | None:
    """A run of the steps ``names`` ended, ``ok`` or not. Whether a video that was finished is finished again: a part of it
    was made again, and nothing is left that uses that part as it was. None: it was not finished before."""
    doc = read(ctx.outdir)
    if doc.get("behind") is None:
        return None
    ran, behind = ctx._shared["ran"], set(doc["behind"])
    for _ in graph:  # as deep as the graph can be
        behind |= {n for n, needs in graph.items() if needs & (ran | behind)}
    try:
        stages = records(ctx.outdir)
    except (OSError, ValueError):
        stages = {}
    behind -= set(names) if ok else {n for n in ran if (stages.get(n) or {}).get("status") == "done"}
    behind |= {n for n in ran if not ok and (stages.get(n) or {}).get("status") != "done"}
    _write(ctx.outdir, {**doc, "behind": sorted(behind)})
    return ok and not behind


def end(ctx: Ctx) -> None:
    """The video is finished: the next run follows the Rushes that is there then."""
    if doc := read(ctx.outdir):
        _write(ctx.outdir, {**doc, "open": False})


def ended(outdir: Path) -> bool:
    """Whether the edit of a run folder was finished when it was last worked on."""
    try:
        return not read(outdir) and not _unreadable(outdir, {}) and _finished(records(outdir))
    except (OSError, ValueError):
        return False


def _write(outdir: Path, doc: dict) -> None:
    try:
        jsave(Path(outdir) / FILE, doc)
    except (OSError, ValueError, RecursionError) as e:
        # without it an update makes this edit again, which is no reason to stop it now. ValueError and RecursionError: a
        # damaged record can hold what cannot be written back (half a character, or lists nested too deep)
        log(f"open edit: not noted ({e})")


# ---------------------------------------------------------------------------------------------------- before an update
def _digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _bare(f: Callable) -> str:
    """The source of a function without its comments and empty lines: they change no result."""
    text = textwrap.dedent(inspect.getsource(f))
    lines = text.splitlines()
    try:
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.COMMENT:
                lines[t.start[0] - 1] = lines[t.start[0] - 1][: t.start[1]]
    except (tokenize.TokenError, IndentationError):  # a lambda in the middle of a call
        pass
    return "\n".join(x.rstrip() for x in lines if x.strip())


# they read and write files and settings for everyone: a change there says nothing about one step
_PLUMBING = ("rushes.artifacts", "rushes.cache", "rushes.util")


def _plain(v: Any) -> Any:
    """A constant as JSON, the same in every run; ValueError for anything that is not one."""
    if v is None or isinstance(v, str | int | float):
        return v
    if isinstance(v, set | frozenset):
        return sorted(map(_plain, v), key=repr)
    if isinstance(v, tuple | list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return [[_plain(k), _plain(x)] for k, x in v.items()]
    raise ValueError(type(v).__name__)


def sources(f: Callable) -> dict[str, Any]:
    """What decides the key of a step that names ``f`` as its ``inputs`` or ``key_values``: the source of ``f``, of the
    functions of its own module it calls, of those they call in other modules, and the constants all of them name."""
    found: dict[str, Any] = {}
    todo = [f]
    while todo:
        one = inspect.unwrap(todo.pop())
        name = f"{one.__module__}.{one.__qualname__}"
        if name in found:
            continue
        found[name] = _bare(one)
        codes, names = [one.__code__], set()
        while codes:
            code = codes.pop()
            names |= set(code.co_names)
            codes += [c for c in code.co_consts if isinstance(c, types.CodeType)]
        near = {n: one.__globals__[n] for n in names if n in one.__globals__}
        for n, v in near.items():
            if n.strip("_").isupper():
                with contextlib.suppress(ValueError):
                    found[f"{one.__module__}.{n}"] = _plain(v)
        if one.__module__ != f.__module__:
            continue
        # ``soundrun.library_files``: a function of a module that is named here
        there = [vars(m) for m in near.values() if isinstance(m, types.ModuleType)]
        for v in [*near.values(), *(m[n] for m in there for n in names if n in m)]:
            if isinstance(v, types.FunctionType) and v.__module__.startswith("rushes.") and v.__module__ not in _PLUMBING:
                todo.append(v)
    return dict(sorted(found.items()))


def _digests(reads: list[str], layers: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Per built-in profile file one digest of the defaults a step reads and an open edit does not hold on to."""
    out = {}
    for name, values in layers.items():
        mine = {k: v for k, v in values.items() if any(k == r or k.startswith(r + ".") for r in reads) and not _holds_on(k)}
        if mine:
            out[name] = _digest(mine)
    return out


def steps(names: dict[str, str]) -> dict[str, dict]:
    """What every step of this Rushes makes its results from, for ``data/steps.json``: a finished result stays right
    under another Rushes whose entry says the same. ``names``: what a person calls each step."""
    engines = importlib.import_module("rushes.engines")
    engines.builtin_ports()
    source = lambda f: sources(f) if callable(f) else f  # noqa: E731
    layers = {p.relative_to(BUILTIN).as_posix(): flatten(_read(p)) for p in sorted(BUILTIN.rglob("*.toml"))}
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
            "defaults": _digests(st.reads, layers),
            "engines": {
                i: _digest(e.manifest.version, e.manifest.weights, getattr(e, "code_material", {}))
                for i, e in sorted(own.items())
            },
        }
    return out


def known_steps(doc: Any) -> dict[str, dict] | None:
    """The steps of another Rushes as it published them, or None when that is not what this is."""
    if not isinstance(doc, dict) or not doc:
        return None

    def fits(v: Any) -> bool:
        there = isinstance(v, dict) and isinstance(v.get("is"), str) and isinstance(v.get("engines"), dict)
        return there and _texts(v.get("reads")) and _texts(v.get("edits")) and isinstance(v.get("defaults", {}), dict)

    return doc if all(fits(v) for v in doc.values()) else None


def run_folders(root: Path) -> list[Path]:
    """The edits below ``root``: a folder of projects, one project, or the folder of one edit (``--out``)."""
    root = Path(root)
    found = [*root.glob("*/_rushes/*/state.json"), *root.glob("_rushes/*/state.json"), *root.glob("state.json")]
    return [f.parent for f in sorted(found) if f.parent == root or not f.parent.name.startswith(".")]


_DAMAGED: set[tuple] = set()


def _said_damaged(run: Path, why: Exception) -> None:
    """Once for each state of the file: the studio asks every few seconds."""
    file = run / "state.json"
    key = (str(file), file.stat().st_mtime_ns if file.exists() else 0)
    if key not in _DAMAGED:
        _DAMAGED.add(key)
        log(f"open edit: {file} is damaged, so this edit is left out ({why})")


def open_edits(root: Path) -> list[dict]:
    """The edits below ``root`` that are not finished, running or not: ``take``, ``profile``, ``outdir``, ``running`` and
    ``done``, the finished steps this Rushes would keep. An edit without one has nothing to lose."""
    from .pipeline import STAGE_NAMES, finished_record  # noqa: PLC0415
    from .serve.runs import _lock_held  # noqa: PLC0415

    out = []
    for run in run_folders(root):
        try:
            stages = records(run)
            # also one that is held until its person answered: its result is still there
            finished = {n: made for n, r in stages.items() if n in STAGE_NAMES and (made := finished_record(r))}
            if doc := read(run):
                kept = _standing(run, finished, doc)
                if any(not r.get("made_of") for r in finished.values()) and not doc["deps"]:
                    doc |= _follows(run, (run / "state.json").stat().st_mtime_ns)
            elif not _finished(stages) and _unreadable(run, stages):
                kept, doc = set(finished), {"unreadable": True}
            else:
                continue
        except Exception as e:  # noqa: BLE001 - whatever is wrong with one project, the others are still looked at
            _said_damaged(run, e)
            continue
        if done := [n for n in STAGE_NAMES if n in kept]:
            home = run.parent.name == "_rushes"
            take, profile = (run.parents[1].name if home else run.name), run.name
            out.append({"take": take, "profile": profile, "outdir": run, "running": _lock_held(run), "done": done, "doc": doc,
                        "stages": finished, "folder": _take(run)})  # fmt: skip
    return out


def _take(run: Path) -> Path:
    """The project folder of an edit; one kept elsewhere (``--out``) names it. A name on another computer is not followed:
    just looking at one signs in there on Windows."""
    if run.parent.name == "_rushes":
        return run.parents[1]
    named = str(jload(run / "state.json").get("take") or "")
    return Path(named) if named and not named.replace("\\", "/").startswith("//") else run


def _profile(run: Path) -> Profile:
    """The settings the last run of an edit had. Where they came from was not noted: those of ``base`` are taken for it. The
    folder may be from someone else, and working out a key can ask the address in a setting. So a setting that a project
    may not choose, and that no built-in style has, is the one of ``base`` here."""
    state, base = jload(run / "state.json"), _base()
    file = str(BUILTIN / "base.toml")
    values = {k: v for k, v in state["profile_values"].items() if not _of_someone(k, v)}
    values = {**{k: v for k, v in base.items() if k in state["profile_values"]}, **values}
    source = {k: file for k, v in values.items() if k in base and base[k] == v}
    return Profile(name=str(state.get("profile") or run.name), path=run / "state.json", values=values, source=source)


def _of_someone(key: str, value: Any) -> bool:
    """A setting only a person can have chosen, of the kind a project folder may not decide."""
    return not _holds_on(key) and all(value != layer_[key] for layer_ in _shipped() if key in layer_)


@functools.cache
def _shipped() -> tuple[dict[str, Any], ...]:
    """The values of ``base`` and of every built-in profile file."""
    return (_base(), *(flatten(_read(p)) for p in sorted(BUILTIN.rglob("*.toml"))))


@functools.cache
def _base() -> dict[str, Any]:
    from .profiles import load  # noqa: PLC0415

    return load("base").values


@functools.lru_cache(maxsize=4096)
def _follows(run: Path, mtime_ns: int) -> dict:  # noqa: ARG001 - a newer file is asked anew
    """``deps`` and ``chosen`` of a project from before the record. Which values somebody chose was not noted: each that is
    not the one of ``base`` may be."""
    prof, base = _profile(run), _base()
    graph = importlib.import_module("rushes.pipeline").stage_graph(prof)
    chosen = sorted(k for k, v in prof.values.items() if k not in base or base[k] != v)
    return {"deps": {n: sorted(d) for n, d in graph.items()}, "chosen": chosen}


_TOOLS: dict[str, tuple] = {}


def _tool_now(tool: str | None) -> str | None:
    """The version of a program now. ``tool_fingerprint`` asks once per process, and the studio runs for days."""
    ask = importlib.import_module("rushes.pipeline").tool_fingerprint
    if tool and hasattr(ask, "cache_clear"):
        where = Path(shutil.which(tool) or tool)
        stat = where.stat() if where.exists() else None
        file = (str(where.resolve()), stat and (stat.st_mtime_ns, stat.st_size))
        if _TOOLS.get(tool) != file:
            ask.cache_clear()
            _TOOLS[tool] = file
    return ask(tool)


def _standing(run: Path, finished: dict[str, dict], doc: dict) -> set[str]:
    """The finished steps whose maker this Rushes knows. Those of a project from before the record are proved by key."""
    pipeline = importlib.import_module("rushes.pipeline")
    stages = pipeline.load_stages()
    kept, unknown = set(), {}
    for n, r in finished.items():
        if made := made_from(r):
            code = cache.code_fingerprint(stages[n].module or "rushes.pipeline")
            same = made["tool"] == _tool_now(stages[n].tool)
            if same and (made["code"] == code or any(True for _ in _makers(n, r, doc))):
                kept.add(n)
        elif not r.get("made_of") and any(True for _ in _makers(n, r, doc)):
            unknown[n] = r
    return kept | (_proved(run, tuple(sorted(unknown)), (run / "state.json").stat().st_mtime_ns) if unknown else set())


def _names_another_computer(run: Path) -> bool:
    """Whether a file a key may be worked out from names a path on another computer: looking at one signs in there on
    Windows. So does, for all anybody knows, a file that cannot be read."""
    todo: list[Any] = []
    for f in [*_take(run).glob("*.json"), *run.rglob("*.json")]:
        try:
            todo.append(jload(f))
        except (OSError, ValueError):
            return True
    while todo:
        v = todo.pop()
        if isinstance(v, str) and v.replace("\\", "/").startswith("//"):
            return True
        if isinstance(v, dict):
            todo += [*v, *v.values()]
        elif isinstance(v, list):
            todo += v
    return False


_PROVED: dict[tuple, set[str]] = {}


def _proved(run: Path, names: tuple[str, ...], mtime_ns: int) -> set[str]:
    """The steps whose key an earlier Rushes gives with the settings and files that are there. One that cannot be looked
    at, on a drive that is away say, may stand: it counts, and is asked again."""
    if (key := (run, names, mtime_ns)) in _PROVED:
        return _PROVED[key]
    if _names_another_computer(run):
        return set(names)  # it is not looked at, so all of it may stand
    pipeline = importlib.import_module("rushes.pipeline")
    ctx = pipeline.Ctx(take=_take(run), outdir=run, profile=_profile(run), apply_take_profile=False)
    stages, was, out, sure = pipeline.load_stages(), records(run), set(), True
    chosen = [k for k, v in jload(run / "state.json")["profile_values"].items() if _of_someone(k, v)]
    for n in names:
        if any(k == r or k.startswith(r + ".") for k in chosen for r in stages[n].reads):
            out.add(n)  # made with a setting that is not looked into (``_profile``): it may stand
            continue
        try:
            if pipeline.finished_key(ctx, stages[n], was[n]) is not None:
                out.add(n)
        except Exception:  # noqa: BLE001
            out.add(n)
            sure = False
    if sure:
        _PROVED[key] = out
    return out


def redone(edit: dict, theirs: dict | None, ours: dict | None = None) -> list[str] | None:
    """The finished steps of an open edit that an update to the Rushes with the steps ``theirs`` makes again. None: that
    Rushes does not say what its steps are made from."""
    if theirs is None or edit["doc"].get("unreadable"):
        return None
    ours = jload(STEPS) if ours is None else ours
    doc, stages = edit["doc"], edit["stages"]
    chosen = doc["chosen"]
    followed = next((b["layers"] for b in reversed(doc["builds"]) if b.get("layers")), ["base.toml", f"{edit['profile']}.toml"])
    default = lambda step, name: (step.get("defaults") or {}).get(name)  # noqa: E731

    def differs(name: str) -> bool:
        record, new, old = stages[name], theirs.get(name), ours.get(name)
        if new is None or old is None:
            return new is not None
        choice = record.get("chosen")
        ran = {str(e.get("engine")) for e in _engines(record)}
        ran |= {str(choice.get("engine"))} if isinstance(choice, dict) else set()
        more = [r for r in new["reads"] if r not in old["reads"]]
        return (
            new["is"] != old["is"]
            or any(new["engines"].get(e) != old["engines"].get(e) for e in ran)
            or any(k == r or k.startswith(r + ".") for r in more for k in chosen)
            or ("defaults" in new and any(default(new, x) != default(old, x) for x in followed))
            or asked(edit["folder"], set(new["edits"]) - set(old["edits"]))
        )

    again: set[str] = set()
    for name in edit["done"]:  # in the order of the steps: each comes after what it uses
        if differs(name) or again & set(doc["deps"].get(name, ())):
            again.add(name)
    return [n for n in edit["done"] if n in again]


def before_update(root: Path, theirs: dict | None) -> dict:
    """What a person has to know before an update: the ``edits`` in work that would lose finished steps (``again``: which
    ones, None when the new Rushes does not say), and that in a sentence, ``say`` (None: nothing is lost)."""
    from .projects import display_name  # noqa: PLC0415

    ours, edits = jload(STEPS), []
    for edit in open_edits(root):
        again = redone(edit, theirs, ours)
        if again is None or again:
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
