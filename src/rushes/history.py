"""What each turn made (#42): ``<run>/history.json`` (``rushes.history/1``), one entry per run that changed the
outputs, with a short past-tense summary and a card per output (the main cut, each vertical cut, the thumbnails).

``record`` runs after a run that ended well (``rushes run``). It compares the outputs with the last turn's (each file's
size and modification time); unchanged outputs make no turn. A card's duration and size are read from what the stages
wrote (``out/master.json`` runtime and size, ``out/shorts.json`` length and crop, the thumbnail image's own header),
never estimated; the aspect is that size reduced. A turn names its run (the event stream's run id), the stages that
ran (``done`` events that were not cache hits) and the review-pack decision ids the feedback applied since the last
turn (``feedback_log.json``), so a card links back to why it changed.

Invariants:

- A summary is at most two sentences, in the past tense, built from the record (never a model's words).
- ``record`` never fails a run: an output it cannot read is left off its card's figures, not raised.
- The saved sentences belong to the main video. Test: tests/test_versions.py::test_a_new_thumbnail_keeps_the_sentences_of_the_video_it_goes_with
- Older videos use the edits saved with their first copy. Test: tests/test_versions.py::test_a_thumbnail_on_an_older_video_uses_the_cuts_from_its_render
"""

from __future__ import annotations

import json
import math
import os
import shutil
from pathlib import Path
from typing import Any

from .cache import read_text_shared
from .folders import move_folder, remove_folder
from .util import jsave

FILE = "history.json"


def _aspect(w: int | None, h: int | None) -> str | None:
    if not w or not h:
        return None
    g = math.gcd(int(w), int(h))
    return f"{int(w) // g}:{int(h) // g}"


def _jload(p: Path) -> Any:
    try:
        return json.loads(read_text_shared(p))
    except (OSError, ValueError):
        return None


def _image_size(p: Path) -> tuple[int | None, int | None]:
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(p) as im:  # reads the header only
            return im.size
    except Exception:  # noqa: BLE001 - a card without a size, never a failed run
        return None, None


def _stamp(p: Path) -> list[int] | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def outputs(run: Path) -> list[dict]:
    """A card per output in ``<run>/out``: ``{kind, label, path, duration_s, width, height, aspect, stamp}``."""
    out = Path(run) / "out"
    cards: list[dict] = []
    master = out / "master.mp4"
    if master.is_file():
        m = _jload(out / "master.json") or {}
        w, h = m.get("width"), m.get("height")
        dur = m.get("runtime")
        cards.append({"kind": "main", "label": "Main cut", "path": "out/master.mp4", "duration_s": dur, "width": w, "height": h})
    shorts = _jload(out / "shorts.json") or {}
    for i, s in enumerate(shorts.get("items") or [] if isinstance(shorts, dict) else []):
        # the step writes the whole path; in a kept version, or a project that was moved, the file lies beside this list
        f = out / Path(str(s.get("file") or "")).name
        if f.parent != out or not f.is_file():
            continue
        size = (s.get("crop") or {}).get("size") or [None, None]
        w, h = (size + [None, None])[:2] if isinstance(size, list) else (None, None)
        dur = s.get("dur") if s.get("dur") is not None else (s["t1"] - s["t0"] if "t0" in s and "t1" in s else None)
        cards.append(
            {
                "kind": "vertical",
                "label": f"Vertical cut {i + 1}",
                "path": f"out/{f.name}",
                "duration_s": dur,
                "width": w,
                "height": h,
            }
        )
    thumbs = sorted(out.glob("thumbnail_*.*"), key=lambda p: (len(p.name), p.name)) if out.is_dir() else []
    for i, f in enumerate(p for p in thumbs if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")):
        w, h = _image_size(f)
        cards.append(
            {
                "kind": "thumbnail",
                "label": f"Thumbnail {i + 1}",
                "path": f"out/{f.name}",
                "duration_s": None,
                "width": w,
                "height": h,
            }
        )
    for c in cards:
        if isinstance(c["duration_s"], (int, float)):
            c["duration_s"] = round(float(c["duration_s"]), 3)
        else:
            c["duration_s"] = None
        c["aspect"] = _aspect(c["width"], c["height"])
        c["stamp"] = _stamp(Path(run) / c["path"])
    return cards


def _events(run: Path) -> tuple[str | None, list[str]]:
    """The run id of ``work/events.ndjson`` and the stages that ran in it (done, not a cache hit), in pipeline order."""
    run_id, ran = None, []
    try:
        lines = read_text_shared(Path(run) / "work" / "events.ndjson").splitlines()
    except OSError:
        return None, []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "run_start":
            run_id, ran = ev.get("run"), []
        elif ev.get("type") == "done" and ev.get("cache") == "miss" and ev.get("stage"):
            ran.append(ev["stage"])
    # pipeline order, not finish order: stages run concurrently (ADR 0020), and the summary names the first one re-run
    from .pipeline import STAGE_NAMES  # noqa: PLC0415

    rank = {k: i for i, k in enumerate(STAGE_NAMES)}
    return run_id, sorted(dict.fromkeys(ran), key=lambda k: rank.get(k, len(rank)))


def _counted(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def summary(turn: dict, first: bool) -> str:
    """At most two sentences, past tense: what was applied and re-made, then what came out."""
    ran, decisions = turn["stages"], turn["decisions"]
    if first:
        one = "Made the first version."
    elif decisions:
        one = (
            f"Applied {_counted(len(decisions), 'change', 'changes')} and re-ran from {ran[0]}."
            if ran
            else (f"Applied {_counted(len(decisions), 'change', 'changes')}.")
        )
    else:
        one = f"Re-ran from {ran[0]}." if ran else "Updated the outputs."
    kinds = [c["kind"] for c in turn["outputs"]]
    parts = []
    if "main" in kinds:
        main = next(c for c in turn["outputs"] if c["kind"] == "main")
        parts.append("the main cut" + (f" ({_dur(main['duration_s'])})" if main["duration_s"] is not None else ""))
    if kinds.count("vertical"):
        parts.append(_counted(kinds.count("vertical"), "vertical cut", "vertical cuts"))
    if kinds.count("thumbnail"):
        parts.append(_counted(kinds.count("thumbnail"), "thumbnail", "thumbnails"))
    if not parts:
        return one
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{one} Rendered {listed}."


def _dur(s: float) -> str:
    m, sec = divmod(round(s), 60)
    return f"{m}:{sec:02d}"


def load(run: Path) -> dict:
    from .artifacts import read_artifact  # noqa: PLC0415

    p = Path(run) / FILE
    if not p.is_file():
        return {"schema": "rushes.history/1", "turns": []}
    return read_artifact(p, "history")


def record(run: Path, take: Path | None = None, *, prune: bool = True) -> dict | None:
    """Append the turn the last run made, when its outputs differ from the last turn's, and keep it as a version
    (``keep``) when the take folder is given. Returns the turn, else None."""
    from . import agent_rights  # noqa: PLC0415
    from .artifacts import read_artifact, write_artifact  # noqa: PLC0415
    from .util import now  # noqa: PLC0415

    run = Path(run)
    cards = outputs(run)
    if not cards:
        return None
    doc = load(run)
    turns = list(doc["turns"])
    last = turns[-1] if turns else None
    if last and _same(last["outputs"], cards):
        return None
    run_id, ran = _events(run)
    lp = run / "feedback_log.json"
    try:
        applied = read_artifact(lp, "feedback_log").get("applied") or [] if lp.is_file() else []
    except Exception:  # noqa: BLE001 - a broken log leaves the decisions off, never fails the run
        applied = []
    since = int(last.get("log_n", 0)) if last else 0
    decisions = list(dict.fromkeys(str(a["id"]) for a in applied[since:] if ":" in str(a.get("id", ""))))
    n = (last["n"] + 1) if last else 1
    turn = {"n": n, "run": run_id, "at": now(), "stages": ran, "decisions": decisions}
    turn |= {"outputs": cards, "log_n": len(applied)}
    turn["keys"] = agent_rights.video_steps(run, take) or {}  # what a sign-off of this video covers
    turn["cut_keys"] = agent_rights.video_steps(run, take, "vertical") or {}
    turn["summary"] = summary(turn, first=last is None)
    if take is not None:
        turn["version"] = keep(run, Path(take), n, last)
    write_artifact(run / FILE, "history", {"turns": [*turns, turn]})
    if take is not None and prune:
        _prune(run, [*turns, turn])
    return turn


def public(turn: dict) -> dict:
    """A turn as shown outside the record (run result, ``rushes status``, compare): each output's ``stamp``
    ([size, mtime_ns]) is the record's own change check, not a result, and its long digit runs read as personal data
    to the agent gate, which would withhold the whole result. ``keys`` say which sign-offs cover it (``rushes version``)."""
    return {k: v for k, v in turn.items() if k not in ("keys", "cut_keys")} | {
        "outputs": [{k: v for k, v in c.items() if k != "stamp"} for c in turn.get("outputs") or []]
    }


def _same(a: list[dict], b: list[dict]) -> bool:
    return [(c["path"], c["stamp"]) for c in a] == [(c["path"], c["stamp"]) for c in b]


# ------------------------------------------------------------------------------------------------ versions (#43)
# <run>/versions/<n>/: out/ (its files, not its folders), the take's edits.json then, `STEPS`, and state.json: what they were
# made from
VERSIONS = "versions"
STEPS = "steps.json"  # how the steps that make out/ had ended
SPOKEN = "spoken.json"  # sentences in this cut, while the transcript still belongs to it


def _out_files(folder: Path) -> list[Path]:
    left = (".revert",)  # copies of going back to a version that was stopped
    files = [p for p in folder.iterdir() if p.is_file() and not p.is_symlink()] if folder.is_dir() else []
    return sorted(p for p in files if p.suffix not in left)


def _state(run: Path) -> dict:
    """``state.json`` of the run; {} where there is none, or one of an older Rushes, whose steps are all made again."""
    from .pipeline import STATE_SCHEMA  # noqa: PLC0415 - and 2, as `pipeline.load_state` reads it

    doc = _jload(Path(run) / "state.json")
    fits = isinstance(doc, dict) and doc.get("schema") in (STATE_SCHEMA, 2) and isinstance(doc.get("stages"), dict)
    if not fits:
        return {}
    return doc | {"stages": {n: r for n, r in doc["stages"].items() if isinstance(r, dict)}}


def _finishing(state: dict) -> dict[str, dict]:
    """The records of the steps whose result lies in ``out/`` alone: render, qa, package, thumbnails and shorts."""
    from .pipeline import load_stages  # noqa: PLC0415

    mine = [n for n, st in load_stages().items() if st.outputs and all(o.startswith("out/") for o in st.outputs)]
    return {n: state["stages"][n] for n in mine if n in state.get("stages", {})}


def _leave(run: Path, back: dict[str, Path]) -> dict[str, dict]:
    """The files ``back`` (by name) are about to take the place of those in ``out/``: from now on no step whose files change
    counts as finished, or as what its key says. The records until now."""
    from .pipeline import _file_id  # noqa: PLC0415

    if not (state := _state(run)):
        return {}
    ends, files = _finishing(state), state.get("files") or {}
    for name, record in state["stages"].items():
        mine = {
            rel[4:]: f["id"] for rel, f in files.items() if f["stage"] == name and rel.startswith("out/") and rel.count("/") == 1
        }
        stays = all(f in back and _file_id(back[f]) == known == _file_id(run / "out" / f) for f, known in mine.items())
        if name in ends and not (mine and stays and record.get("status") == "done"):
            state["stages"][name] = {"status": "running", "at": record.get("at"), "key": None}
        elif not stays:
            state["stages"][name] = {**record, "key": None}
    jsave(run / "state.json", state)
    return ends


def _arrive(run: Path, version: Path, before: dict[str, dict], at: str) -> None:
    """The outputs of ``version`` are in ``out/``: its steps ended as they did then, and stand for no key, so the next run
    makes them again (or finds them by their key). ``before``: `_leave`, for a version that did not note how they ended."""

    if not (state := _state(run)):
        return
    then = _jload(version / STEPS)
    for name in then if isinstance(then, dict) else before:
        if name in before and state["stages"][name].get("status") != "running":
            continue  # its files are the same in both
        if not isinstance(then, dict):
            state["stages"][name] = {**before[name], "key": None}
            if before[name].get("status") == "running":  # going back was stopped before, or the build was
                state["stages"][name] |= {"status": "failed", "error": "interrupted", "kind": "interrupted"}
        elif then[name] in ("done", "skipped"):
            state["stages"][name] = {"status": then[name], "at": at, "key": None, "note": "went back to an earlier version"}
        else:
            why = {"error": "this version was kept before the step was finished", "kind": "interrupted"}
            state["stages"][name] = {"status": "failed", "at": at, "key": None, **why}
    for name in before:
        if isinstance(then, dict) and name not in then and state["stages"][name].get("status") == "running":
            del state["stages"][name]  # that version had no such step
    jsave(run / "state.json", state)


def _sentences(run: Path) -> dict[str, str]:
    """The optional transcript, keyed as in a JSON object. A broken one cannot prevent keeping a video."""
    lines = _jload(run / "work/sentences.json")
    if not isinstance(lines, dict) or not isinstance(lines.get("sentences"), list):
        return {}
    return {
        str(s["id"]): s["text"]
        for s in lines["sentences"]
        if isinstance(s, dict) and type(s.get("id")) is int and isinstance(s.get("text"), str)
    }


def _spoken(run: Path, last: dict | None) -> dict | None:
    """The sentences of the saved video. Another output may have changed since the last render."""
    from . import agent_rights  # noqa: PLC0415

    if last and agent_rights._is_in_place(run, last):
        return _jload(run / last["version"] / SPOKEN) if last.get("version") else None
    edl = _jload(run / "work/edl.json")
    if isinstance(edl, dict) and isinstance(edl.get("kept_sentences"), list) and (lines := _sentences(run)):
        kept = {str(i) for i in edl["kept_sentences"]}
        if kept <= lines.keys():
            return {i: text for i, text in lines.items() if i in kept}
    return None


def keep(run: Path, take: Path, n: int, last: dict | None = None) -> str:
    """Copy ``out/``, ``state.json`` and ``<take>/edits.json`` into ``<run>/versions/<n>`` (made beside it, then renamed in whole).
    Copies, never links: a stage may write an output in place, which would change a linked version too."""

    dest = Path(run) / VERSIONS / str(n)
    if dest.is_dir():
        return f"{VERSIONS}/{n}"
    tmp = dest.with_name(f".{n}.partial")
    remove_folder(tmp)
    (tmp / "out").mkdir(parents=True)
    for f in _out_files(Path(run) / "out"):
        shutil.copy2(f, tmp / "out" / f.name)
    edits = Path(take) / "edits.json"
    if edits.is_file():
        shutil.copy2(edits, tmp / "edits.json")
    if (Path(run) / "state.json").is_file():  # publish asks it when this version is back (publish.in_step)
        shutil.copy2(Path(run) / "state.json", tmp / "state.json")
    if steps := _finishing(_state(run)):
        jsave(tmp / STEPS, {name: record.get("status") for name, record in steps.items()})
    if (tmp / "out/master.mp4").is_file() and (spoken := _spoken(run, last)) is not None:
        jsave(tmp / SPOKEN, spoken)
    move_folder(tmp, dest)
    return f"{VERSIONS}/{n}"


def _prune(run: Path, turns: list[dict]) -> None:
    """Count each snapshot once, even when a revert references it again. Only prune recorded copies."""
    try:
        limit = int(os.getenv("RUSHES_VERSION_LIMIT", "10"))
    except ValueError:
        return
    root = run / VERSIONS
    if limit <= 0 or root.is_symlink():
        return
    current = turns[-1]["version"]
    copies = [run / t["version"] for t in turns if t.get("version") == f"{VERSIONS}/{t['n']}" and (run / t["version"]).is_dir()]
    remaining = len(copies)
    for folder in copies:
        if remaining <= limit:
            break
        if folder == run / current or folder.is_symlink() or (folder / ".pinned").exists():
            continue
        try:
            shutil.rmtree(folder)
        except OSError:
            continue
        remaining -= 1


def versions(run: Path) -> list[dict]:
    """Every kept version, oldest first, with its pin and snapshot size in bytes."""
    rows = []
    for t in load(run)["turns"]:
        if t.get("version") and (Path(run) / t["version"]).is_dir():
            row = {k: t.get(k) for k in ("n", "version", "at", "run", "summary", "decisions", "reverted_to")}
            folder = Path(run) / t["version"]
            row["pinned"] = (folder / ".pinned").is_file()
            try:
                files = _out_files(folder) + _out_files(folder / "out")
                row["size_bytes"] = sum(f.stat().st_size for f in files)
            except OSError:
                row["size_bytes"] = None
            rows.append(row | {"outputs": public(t)["outputs"]})
    return rows


def _turn(run: Path, n: int) -> dict:
    from .contract import RushesError  # noqa: PLC0415

    for t in load(run)["turns"]:
        if t["n"] == n and t.get("version") and (Path(run) / t["version"]).is_dir():
            return t
    have = ", ".join(str(v["n"]) for v in versions(run)) or "none yet"
    raise RushesError("usage", f"no kept version {n}", fix=f"rushes version list <take> (kept: {have})")


def compare(run: Path, a: int, b: int) -> dict:
    """Two versions side by side, the edits that differ and the sentences that went or came back from a to b."""
    ta, tb = _turn(run, a), _turn(run, b)

    def edits(folder: Path) -> dict:
        p = folder / "edits.json"
        return json.loads(read_text_shared(p)) if p.is_file() else {}

    folders = [Path(run) / t["version"] for t in (ta, tb)]
    ea, eb = map(edits, folders)
    changed = sorted(k for k in set(ea) | set(eb) if k != "schema" and ea.get(k) != eb.get(k))
    side = lambda t: {k: t.get(k) for k in ("n", "version", "at", "run", "summary")} | {"outputs": public(t)["outputs"]}  # noqa: E731
    result = {"a": side(ta), "b": side(tb), "edits_changed": changed}
    first, second = (_stamp(f / "out/master.mp4") for f in folders)
    if not first or not second:
        return result | {"note": "I could not compare the sentences because a saved video is missing."}
    if first == second:
        return result | {"left_out": [], "put_back": []}
    before, after = (_jload(f / SPOKEN) for f in folders)
    if not isinstance(before, dict) or not isinstance(after, dict):
        # Later copies of an older video can carry edits that have not been rendered.
        unsure = result | {"note": "I could not tell which sentences changed from the records saved with these videos."}
        turns = load(run)["turns"]
        originals = []
        for stamp in (first, second):
            turn = next((t for t in turns if any(c["kind"] == "main" and c.get("stamp") == stamp for c in t["outputs"])), None)
            if not turn or not turn.get("version"):
                return unsure
            folder = Path(run) / turn["version"]
            if _stamp(folder / "out/master.mp4") != stamp:
                return unsure
            originals.append(folder)
        keys = {_state(f).get("stages", {}).get("transcribe", {}).get("key") for f in [*originals, run]}
        ea, eb = map(edits, originals)
        if len(keys) != 1 or None in keys or ea.get("cut") == eb.get("cut") or not (lines := _sentences(run)):
            return unsure
        before, after = ({i: text for i, text in lines.items() if int(i) not in e.get("cut", [])} for e in (ea, eb))
    for key, here, there in (("left_out", before, after), ("put_back", after, before)):
        result[key] = [{"sid": int(i), "text": text} for i, text in here.items() if i.isdecimal() and there.get(i) != text]
    return result


def revert(run: Path, take: Path, n: int, prof: Any = None) -> dict:
    """Go back to version ``n``: its ``edits.json`` and its outputs replace the current ones, as a new turn that points
    at the version. Save current outputs first and apply retention only after the restore. A re-run afterwards
    re-keys the stages the restored edits touch and makes the same outputs again. ``prof``: the style (default: the one
    the folder is named after). An agent session goes back only to a version the person signed, where they asked to."""

    from . import agent_rights, edit_history, edit_log, origin  # noqa: PLC0415
    from .artifacts import read_artifact, write_artifact  # noqa: PLC0415
    from .cache import EditsLock, RunLock  # noqa: PLC0415
    from .util import now  # noqa: PLC0415

    run, take = Path(run), Path(take)
    edit_log.settle(take)
    with RunLock(run), EditsLock(take, shared=False):
        target = _turn(run, n)
        agent_rights.check_video(run, take, prof or run.name, agent_rights.version_steps(target), f"go back to version {n}")
        record(run, take, prune=False)  # protect the target until the restore commits
        turns = list(load(run)["turns"])
        last = turns[-1]
        if not last.get("version"):  # an older turn recorded without its files: keep what is there now
            last["version"] = keep(run, take, last["n"])
        src = run / target["version"]
        ep = take / "edits.json"
        before = run / VERSIONS / f"{last['n'] + 1}.edits-before.json"
        if ep.is_file():  # the edits as they were, even if applied since the last render
            before.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ep, before)
        out = run / "out"
        out.mkdir(exist_ok=True)
        # all copies first, then the videos, then what says what they show: a stop never leaves one beside the lists of another
        # version. A list goes before the texts of what it names, and comes after them.
        lists = {".json": 0, ".txt": 2}
        order = {".txt": 1, ".json": 2}
        back = {out / f".{f.name}.revert": f for f in sorted(_out_files(src / "out"), key=lambda f: order.get(f.suffix, 0))}
        for tmp in out.glob(".*.revert"):  # of a time it was stopped
            tmp.unlink()
        try:
            for tmp, f in back.items():
                shutil.copy2(f, tmp)
        except BaseException:
            for tmp in back:
                tmp.unlink(missing_ok=True)
            raise
        ended = _leave(run, {f.name: f for f in back.values()})
        keep_names = {f.name for f in back.values() if f.suffix not in lists} | {tmp.name for tmp in back}
        for f in sorted(_out_files(out), key=lambda f: lists.get(f.suffix, 1)):
            if f.name not in keep_names:
                f.unlink()  # kept in the newer version's folder
        for tmp, f in back.items():
            tmp.replace(out / f.name)
        _arrive(run, src, ended, now())
        kept = src / "edits.json"  # without one the version had no edits; the newer ones stay in the edit history
        edits = read_artifact(kept, "edits") if kept.is_file() else {}
        edit_history.become(take, edits, f"Went back to the finished version {n}", origin.who())
        if not kept.is_file():
            ep.unlink(missing_ok=True)
        turn = {"n": last["n"] + 1, "run": None, "at": now(), "stages": [], "decisions": [], "outputs": outputs(run)}
        turn |= {"log_n": last.get("log_n", 0), "version": target["version"], "reverted_to": n}
        turn |= {k: target.get(k) or {} for k in ("keys", "cut_keys")}
        turn["summary"] = (
            f"Went back to version {n}. Restored its edits and its {_counted(len(turn['outputs']), 'output', 'outputs')}."
        )
        write_artifact(run / FILE, "history", {"turns": [*turns, turn]})
        _prune(run, [*turns, turn])
    return {"turn": public(turn), "restored": target["version"], "edits_before": str(before) if before.is_file() else None}
