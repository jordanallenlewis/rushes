"""Earlier results of a run, kept so that an undone edit brings them back instead of making them again (#850).

``state.json`` holds one result per stage. Just before a stage writes over files, the results they belong to are copied
to ``<run>/.stages/<stage>/<key>/`` in the format of the take store (``rushes.stage_store``: a manifest with sizes and
SHA-256, read back only when every byte matches). Before a run chooses devices and models, every stage whose key is
there again gets its earlier files back. Nothing here can fail a run: without a copy the stage simply runs.

A stage may rewrite a file another one made (the scan writes its boxes into the cut plan). Its result is then found by
``asked_key``: the key with that file as it was handed over.

``RUSHES_UNDO_CACHE_GB`` is the most one run folder keeps (20; 0 keeps nothing); the results used longest ago go first.
Nothing is copied when less than ``FREE_GB`` would stay free on the disk.

Invariants:
- An undone edit runs no stage while its results are kept. Test: tests/test_kept.py::test_undo_runs_nothing
- The same for the storyboard, its approval and its withdrawal. Test: tests/test_undo_storyboard.py::test_undoing_a_storyboard_edit_makes_nothing_again
- A result comes back only for its own pins, settings and stage version. Test: tests/test_undo_storyboard.py::test_a_kept_result_belongs_to_its_pins_profile_and_version
- A copy that is gone or damaged only makes its stage run. Test: tests/test_kept.py::test_a_cleaned_or_damaged_copy_runs_the_stage
- Files of the newer result that the earlier one did not have are removed. Test: tests/test_kept.py::test_files_only_the_newer_result_had_are_gone
- What the next run would find again is told without changing a file, and as the run then does it. Test: tests/test_publish_shorts.py::test_the_answer_agrees_with_what_the_next_run_does
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import stage_store
from .contract import RushesError
from .skill_guides import one_look
from .util import log

if TYPE_CHECKING:
    from .pipeline import Ctx, Stage

LIMIT_GB = 20.0
FREE_GB = 5.0
LAST = "last.json"  # the edits the finished video was made with, and what the storyboard asked
STATES = "states.json"  # what each set of decisions made: digest of the decisions -> stage -> key; "shorts <digest>": what Shorts are of
MOST_STATES = 200


def _pipeline() -> Any:
    return importlib.import_module("rushes.pipeline")


def limit() -> float:
    """The most bytes one run folder keeps."""
    try:
        return max(0.0, float(os.environ.get("RUSHES_UNDO_CACHE_GB", LIMIT_GB))) * 1e9
    except ValueError:
        return LIMIT_GB * 1e9


def wanted(ctx: Ctx) -> bool:
    """Drafts work in a folder of their own that is made anew; only a full run keeps its earlier results."""
    return type(ctx) is _pipeline().Ctx and limit() > 0


def folder(ctx: Ctx) -> Path:
    return Path(ctx.outdir) / ".stages"


# ------------------------------------------------------------------------------------------------------------- keeping
def before_writing(ctx: Ctx, st: Stage) -> None:
    """Keep every finished result that ``st`` may write over: its own, and those whose files it rewrites."""
    if not wanted(ctx):
        return
    from .sched import matches  # noqa: PLC0415

    with _pipeline().as_runner():
        globs = _pipeline().footprint_globs(ctx, st)
        files = _pipeline().load_state(ctx).get("files") or {}
        owners = {(rec["stage"], rec["key"]) for rel, rec in files.items() if any(matches(g, rel) for g in globs)}
        for name, key in sorted(owners):
            _keep(ctx, name, key)


def _keep(ctx: Ctx, name: str, key: str) -> None:
    p = _pipeline()
    state = p.load_state(ctx)
    st, record = p.REGISTRY.get(name), state["stages"].get(name) or {}
    if st is None or st.share or record.get("status") != "done" or record.get("key") != key:
        return
    if (stage_store.entry(ctx, name, key, ctx.outdir) / stage_store.MANIFEST).exists():
        return
    mine = {r: rec for r, rec in (state.get("files") or {}).items() if rec["stage"] == name and rec["key"] == key}
    ids = {r: p._file_id(ctx.outdir / r) for r in mine}
    must = {*st.outputs, *(record.get("made") or [])}
    if not must <= {r for r, i in ids.items() if i} or any(i and i != mine[r]["id"] for r, i in ids.items()):
        return  # not whole any more (another stage rewrote a part before this was kept), or changed by hand
    there = [r for r, i in ids.items() if i]
    size = sum(ids[r][0] for r in there)
    if size > limit():
        return
    try:
        if shutil.disk_usage(ctx.outdir).free - size < FREE_GB * 1e9:
            log(f"{name}: the earlier result is not kept, the disk is nearly full; undoing this edit makes it again")
            return
    except OSError:
        return
    also = {"secs": record.get("secs"), "asked": record.get("asked_key") or key, "inputs": record.get("inputs")}
    if stage_store.save(ctx, name, key, there, record, home=ctx.outdir, **also):
        _prune(ctx)


def _entries(ctx: Ctx, name: str | None = None) -> list[tuple[Path, dict]]:
    out = []
    for f in folder(ctx).glob(f"{name or '*'}/*/{stage_store.MANIFEST}"):
        with contextlib.suppress(OSError, ValueError):
            man = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(man, dict) and man.get("schema") == stage_store.SCHEMA:
                out.append((f, man))
    return out


def _prune(ctx: Ctx) -> None:
    rows = []
    for f, man in _entries(ctx):
        with contextlib.suppress(OSError):
            rows.append((f.stat().st_mtime, sum(int(x.get("size") or 0) for x in man.get("files") or []), f.parent))
    total = 0
    for _, size, where in sorted(rows, key=lambda r: r[0], reverse=True):
        total += size
        if total > limit():
            shutil.rmtree(where, ignore_errors=True)


# -------------------------------------------------------------------------------------------------------- bringing back
def bring_back(
    ctx: Ctx, stages: dict[str, Stage], names: list[str], deps: dict[str, set[str]], *, wait: frozenset[str] = frozenset()
) -> list[str]:
    """Put back every kept result this run would make again, in stage order, each only when everything it depends on
    stands. ``wait``: stages whose sign-offs are looked at first, when it is their turn. The names of the stages brought back."""
    if not wanted(ctx) or not folder(ctx).is_dir():
        return []
    skip = ctx.p("stages.skip") or []
    stands, back = set(), []
    for n in (n for n in _pipeline().STAGE_NAMES if n in names):
        if n not in skip:
            if not deps.get(n, set()) <= stands:
                continue
            try:
                stood, key = _finished(ctx, stages[n])
                if not stood:
                    if n in wait or not _restore(ctx, stages[n], key):
                        continue
                    back.append(n)
            except (OSError, RushesError) as e:  # an input that cannot be read: the stage itself reports it
                log(f"{n}: the earlier result was not looked up ({e})")
                continue
        stands.add(n)
    if back:
        log(f"brought back from before: {', '.join(back)}")
    return back


def bring_one(ctx: Ctx, st: Stage, key: str) -> bool:
    """The same for one stage that is about to run: what it is asked was only known once those before it were done."""
    if not wanted(ctx) or not folder(ctx).is_dir():
        return False
    try:
        with _pipeline().as_runner():
            back = _restore(ctx, st, key)
    except (OSError, RushesError) as e:
        log(f"{st.name}: the earlier result was not brought back ({e})")
        return False
    if back:
        log(f"brought back from before: {st.name}")
    return back


def finished(ctx: Ctx, st: Stage) -> bool:
    """Whether the result in place is the one the stage would make now."""
    try:
        return _finished(ctx, st)[0]
    except (OSError, RushesError):
        return False


def _finished(ctx: Ctx, st: Stage) -> tuple[bool, str]:
    """Whether the result in place is the one the stage would make now, and the key it has now."""
    p = _pipeline()
    rec = p.load_state(ctx)["stages"].get(st.name) or {}
    made = [ctx.outdir / o for o in [*st.outputs, *(rec.get("made") or [])]]
    key = p.finished_key(ctx, st, rec) or p.cache_key(ctx, st)
    return rec.get("status") == "done" and key == rec.get("key") and all(f.exists() for f in made), key


def _found(ctx: Ctx, st: Stage, key: str) -> dict | None:
    """The manifest of the kept result that stands for the stage now. One an engine made stands with the device that
    made it, whatever is here now (``pipeline.finished_key``)."""
    p = _pipeline()
    if not (rows := [man for _, man in _entries(ctx, st.name)]):
        return None
    for man in rows:
        record = {**(man.get("record") or {}), "status": "done", "key": man["key"]}
        if record.get("chosen") and p.finished_key(ctx, st, record) == man["key"]:
            return man
    by_key = {m.get("asked"): m for m in rows} | {m["key"]: m for m in rows}
    return by_key.get(key) or by_key.get(p.cache_key(ctx, st, asked=True))


def _restore(ctx: Ctx, st: Stage, key: str) -> bool:
    from . import generated_media  # noqa: PLC0415

    with generated_media.replaced(ctx) if st.name == "package" else contextlib.nullcontext():
        return _put_back(ctx, st, key)


def _put_back(ctx: Ctx, st: Stage, key: str) -> bool:
    p = _pipeline()
    man = _found(ctx, st, key)
    if man is None:
        return False
    before_writing(ctx, st)  # what is there now stays available for a redo
    record = stage_store.restore(ctx, st.name, man["key"], home=ctx.outdir)
    if record is None:
        return False
    here = {f["path"] for f in man["files"]}
    with p.STATE_LOCK:
        state = p.load_state(ctx)
        files = state.setdefault("files", {})
        for rel in [r for r, rec in files.items() if rec["stage"] == st.name and r not in here]:
            if p._file_id(ctx.outdir / rel) == files.pop(rel)["id"]:
                (ctx.outdir / rel).unlink(missing_ok=True)
        for rel in here:
            files[rel] = {"stage": st.name, "key": man["key"], "id": p._file_id(ctx.outdir / rel)}
        p.write_artifact(p.state_path(ctx), "state", state)
    if any(p.stale_reason(ctx.outdir / o) or not (ctx.outdir / o).exists() for o in st.outputs):
        return False
    also = {"asked_key": man["asked"]} if man.get("asked") != man["key"] else {}
    p.mark(
        ctx, st.name, "done", key=man["key"], secs=man.get("secs") or 0.0, inputs=p._run_inputs(ctx, st),
        note="brought back", **record, **also,
    )  # fmt: skip
    return True


# ------------------------------------------------------------------------------------------ what the next run would find
def will_stand(
    ctx: Ctx, stages: dict[str, Stage], chain: set[str], records: dict[str, dict], made: dict[str, str], asks: dict, memo: dict
) -> bool:
    """Whether a run would make none of the steps ``chain`` again: the result of each is right where it is, or comes back
    from an earlier run (``made``: step -> key). The last of them is one of that run and has to be in place. Nothing is
    written: it goes from step to step as ``bring_back`` does, with the files each step would then read, and those of a
    result that comes back are read where they are kept.

    The key of a step is its own part (``pipeline.own_key``) and what it reads. A result is found again when the own part
    is today what it was, and the files it read are there again as they were (``inputs``, by the runner's own
    fingerprints: a cut plan counts by its content, whatever key the step that made it has). ``records``: the finished
    results in place. ``asks``: what the storyboard asks of each step. ``memo`` keeps what holds for every ``made``."""
    p = _pipeline()
    order, rows = [n for n in p.STAGE_NAMES if n in chain], dict(p.load_state(ctx).get("files") or {})
    where: dict[str, Path] = {}  # files that come back -> the kept folder they are in now
    gone: set[str] = set()  # files of a newer result, which go when the earlier one comes back

    def file(rel: str) -> Path:
        return where.get(rel, Path(ctx.outdir)) / rel

    def as_today(n: str, was: str | None, record: dict) -> bool:
        if was and (n, was, bool(record)) not in memo:
            memo[n, was, bool(record)] = was == p.own_key(ctx, stages[n], record, asks)
        return bool(was) and memo[n, was, bool(record)]

    def reads_again(n: str, inputs: dict[str, str], handed: set[str]) -> bool:
        for rel, was in inputs.items():
            root = where.get(rel, Path(ctx.outdir))
            if rel in gone or not file(rel).is_file() or p.run_file_fp(root, rows, file(rel), n) != was:
                return False
        if any(rel not in rows or rows[rel]["id"] != p._file_id(file(rel)) for rel in handed):
            return False  # half written, or changed by hand
        return not _one_more(ctx, stages, n, _reads(ctx, stages[n]) - inputs.keys() - handed - where.keys() - gone)

    for n in order:
        st, record, key = stages[n], p.finished_record(records.get(n)), made.get(n)
        if record and all((ctx.outdir / o).exists() for o in [*st.outputs, *(record.get("made") or [])]):
            read = _not_pins(record.get("inputs"))
            if read is not None and as_today(n, record.get("own_key"), record) and reads_again(n, read, set()):
                continue
        man = _whole(ctx, st, key) if key and n != order[-1] else None
        read = _not_pins(man["inputs"]) if man else None
        if man is None or read is None:
            return False
        # one that writes into a file of another step is found by the key of that step (``asked_key``), not by the file
        handed = {rel for rel in read if _writes_into(stages, n, rel)}
        read = {rel: fp for rel, fp in read.items() if rel not in handed}
        view = {} if st.share else {**man["record"], "status": "done", "key": key}  # the take's store: for today's device
        if not as_today(n, man["record"].get("own_key"), view) or not reads_again(n, read, handed):
            return False
        for rel in [r for r, row in rows.items() if row["stage"] == n and r not in man["ids"]]:
            if p._file_id(file(rel)) == rows.pop(rel)["id"]:
                gone.add(rel)
        for rel, fid in man["ids"].items():
            rows[rel], where[rel] = {"stage": n, "key": key, "id": fid}, man["folder"]
            gone.discard(rel)
    return True


def _not_pins(inputs: Any) -> dict[str, str] | None:
    """What a step read, without what the storyboard asked of it (``asks`` has that); None when it was not noted."""
    return {r: fp for r, fp in inputs.items() if not r.startswith("work/pins/")} if isinstance(inputs, dict) else None


def _writes_into(stages: dict[str, Stage], name: str, rel: str) -> bool:
    from .sched import matches  # noqa: PLC0415

    of_others = any(rel in st.outputs for n, st in stages.items() if n != name)
    return of_others and any(matches(g, rel) for g in stages[name].writes)


def _whole(ctx: Ctx, st: Stage, key: str) -> dict | None:
    """The manifest of a result the runner can bring back, with its ``folder`` and the ``ids`` of its files there. A step
    whose result every profile of the take shares comes from the take's own store."""
    if not st.share and not wanted(ctx):
        return None
    at = stage_store.entry(ctx, st.name, key, None if st.share else ctx.outdir)
    try:
        man = json.loads((at / stage_store.MANIFEST).read_text(encoding="utf-8"))
        ids = {f["path"]: (_pipeline()._file_id(at / "files" / f["path"]), f["size"]) for f in man["files"]}
        if man["key"] != key or not isinstance(man["record"], dict) or not all(i and i[0] == size for i, size in ids.values()):
            return None  # a damaged copy: the step runs
        return {
            "inputs": man.get("inputs"),
            "record": man["record"],
            "folder": at / "files",
            "ids": {r: i for r, (i, _) in ids.items()},
        }
    except (OSError, ValueError, LookupError, TypeError):
        return None


def _reads(ctx: Ctx, st: Stage) -> set[str]:
    """The files of the run folder that a step would read as the folder is now."""
    return {
        q.relative_to(ctx.outdir).as_posix()
        for q in map(Path, st.input_paths(ctx))
        if q.is_relative_to(ctx.outdir) and q.is_file()
    }


def _one_more(ctx: Ctx, stages: dict[str, Stage], name: str, more: set[str]) -> bool:
    """Whether ``more``, which the step ``name`` would read and did not then, has a file of another step: an overlay that
    a step drew when it was made again, or had just written when it was stopped. What no step makes is in ``own_key``."""
    from .sched import matches  # noqa: PLC0415

    skip = ctx.p("stages.skip") or []
    globs = [g for n, s in stages.items() if n != name and n not in skip for g in s.footprint]
    return any(matches(g, rel) for rel in more for g in globs)


# ------------------------------------------------------------------------------------- which decisions made which results
def _code() -> str:
    """This Rushes: after an update no result of the one before is promised (their keys decide what really comes back)."""
    here = Path(__file__).parent
    files = [(p.relative_to(here).as_posix(), p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(here.rglob("*.py"))]
    return hashlib.sha256(json.dumps(files).encode()).hexdigest()[:16]


def decisions(ctx: Ctx, edits: dict | None = None, values: dict | None = None, asks: dict | None = None) -> str:
    """A digest of everything a person decides: the edits, the settings with this video's own values in them, and what
    the approved storyboard asks (``asks``: step -> its pins; None: as the last run had them)."""
    from .storyboard import approve  # noqa: PLC0415

    doc = ctx.edits() if edits is None else edits
    doc = {k: v for k, v in doc.items() if k not in ("schema", "profile") and (v or v == 0)}
    asks = approve.asked(ctx) if asks is None else asks
    values = ctx.profile.values if values is None else values
    values = {k: v for k, v in values.items() if k != "review.storyboard"}  # who is asked first changes no result
    said = json.dumps([doc, values, asks, _code()], sort_keys=True, default=str)
    return hashlib.sha256(said.encode()).hexdigest()[:20]


@one_look()
def remember(ctx: Ctx, names: list[str]) -> None:
    """After a run of the stages ``names`` that finished: these decisions made these results. A run of a part says it
    only when the stages it left out stand as well: otherwise the video is still the one from before."""
    if not wanted(ctx):
        return
    remember_shorts(ctx)
    p, skip = _pipeline(), ctx.p("stages.skip") or []
    if not all(n in names or n in skip or finished(ctx, st) for n, st in p.load_stages().items()):
        return
    from .storyboard import approve  # noqa: PLC0415

    records = _pipeline().load_state(ctx)["stages"]
    made = {n: r["key"] for n, r in sorted(records.items()) if r.get("status") == "done" and r.get("key")}
    try:
        _note(ctx, decisions(ctx), made)
        with importlib.import_module("rushes.cache").atomic_write(folder(ctx) / LAST) as tmp:
            tmp.write_text(json.dumps({"edits": ctx.edits(), "asks": approve.asked(ctx)}), encoding="utf-8")
    except (OSError, RushesError) as e:
        log(f"edits: which results belong to these decisions was not noted ({e})")


def remember_shorts(ctx: Ctx) -> None:
    """The results the Shorts are right with, also when no whole run ever had them together (``--to qa``, then ``--only
    shorts``), so that they are known again after an undone edit (``will_stand``). Noted beside the decisions, whenever
    the key of the Shorts is the one of now."""
    if not wanted(ctx):
        return
    p = _pipeline()
    records = p.load_state(ctx)["stages"]
    key = (records.get("shorts") or {}).get("key")
    try:
        if not key or p.cache_key(ctx, p.load_stages()["shorts"]) != key:
            return
        made = {n: r["key"] for n, rec in sorted(records.items()) if (r := p.finished_record(rec)).get("key")} | {"shorts": key}
        _note(ctx, f"shorts {hashlib.sha256(json.dumps(made).encode()).hexdigest()[:20]}", made)
    except (OSError, RushesError) as e:
        log(f"shorts: what they were made from was not noted ({e})")


def _note(ctx: Ctx, name: str, made: dict[str, str]) -> None:
    with _pipeline().STATE_LOCK:
        states = _states(ctx)
        states.pop(name, None)
        states[name] = made
        folder(ctx).mkdir(exist_ok=True)
        with importlib.import_module("rushes.cache").atomic_write(folder(ctx) / STATES) as tmp:
            tmp.write_text(json.dumps(dict(list(states.items())[-MOST_STATES:])), encoding="utf-8")


def last(ctx: Ctx) -> tuple[dict, dict] | None:
    """The edits the last finished run was made with, and what the storyboard asked of its steps; None when that is not
    known (a project from before)."""
    try:
        got = json.loads((folder(ctx) / LAST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return (got["edits"], got["asks"]) if isinstance(got, dict) and got.keys() == {"edits", "asks"} else None


def _states(ctx: Ctx) -> dict[str, dict[str, str]]:
    try:
        got = json.loads((folder(ctx) / STATES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def still_there(ctx: Ctx, edits: dict, values: dict, asks: dict) -> bool:
    """Whether a run with these decisions finished before and every result it made is in place or kept."""
    made = _states(ctx).get(decisions(ctx, edits, values, asks))
    if not made:
        return False
    p = _pipeline()
    now = p.load_state(ctx)["stages"]
    return all(
        p.finished_record(now.get(n)).get("key") == key
        or (stage_store.entry(ctx, n, key, ctx.outdir) / stage_store.MANIFEST).exists()
        for n, key in made.items()
    )
