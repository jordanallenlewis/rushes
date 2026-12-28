"""Whom a finished video owes a credit, for every way it leaves Rushes (#1100): the video, each Short, an editable
timeline, a reel, a wall of outputs, and what a person copies by hand.

``of_run`` and ``of_short`` name the pictures that are really in it, from what the stages wrote down (work/broll.json,
out/shorts.json) and from the source file beside a recording, an intro or an outro. ``block`` writes the credits so that
they fit; ``unnamed`` says which of them a text does not carry, and publishing refuses while there is one.

Invariants:
- No way out of Rushes loses a credit. Test: tests/test_credit_everywhere.py::test_every_way_out_names_whom_it_owes
- Two pictures of the same name keep both their makers. Test: tests/test_credit_everywhere.py::test_equal_names_do_not_mix_up_makers
- A credit is never cut to make it fit. Test: tests/test_credit_everywhere.py::test_many_credits_fit_what_youtube_takes
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..artifacts import read_artifact
from ..cache import atomic_write, file_lock, read_text_shared
from ..contract import RushesError
from ..timeline import intro_frame_range, output_fps
from ..util import jsave, user_cache_dir
from . import sources as S

HEAD = "Footage"
VIDEO = ".mp4"  # what a wall and a reel are: one file of a name, so one list and one text of credits
MOST = 5000  # characters YouTube takes in a description
Shown = dict[str, dict[str, Any] | None]  # a picture's name -> its source; None: nobody knows where it is from
Get = Callable[[str], Any]  # a value of the profile


def _json(path: Path) -> Any:
    try:
        return json.loads(read_text_shared(path))
    except (OSError, ValueError, RecursionError):
        return None


def recorded(run: Path) -> Get:
    """The profile values a finished run wrote down (state.json), for a command that has only its folder."""
    doc = _json(Path(run) / "state.json")
    values = (doc.get("profile_values") if isinstance(doc, dict) else None) or {}

    def get(key: str) -> Any:
        if key in values:
            return values[key]
        at: Any = values
        for part in key.split("."):
            at = at.get(part) if isinstance(at, dict) else None
        return at

    return get


def _broll(run: Path) -> dict[str, Any]:
    p = Path(run) / "work" / "broll.json"
    return (read_artifact(p, "broll") if p.exists() else {}) or {}


# ------------------------------------------------------------------------------------------------------ what is in it
def join(out: Shown, more: Shown) -> list[str]:
    """Put ``more`` into ``out`` and lose none of them: a name that is taken by another picture gets a number, as in
    "launch (2)". The names they have there."""
    names = []
    for name, doc in more.items():
        free, n = name, 1
        while free in out and out[free] != doc:
            n += 1
            free = f"{name} ({n})"
        out[free] = doc
        names.append(free)
    return names


def _listed(path: Path) -> Shown:
    """What a wall or a reel says it shows, in the manifest beside it. Where only its credits are left, or the list is
    damaged, somebody is owed a credit and nobody can say who."""
    doc = _json(path.with_suffix(".json"))
    doc = doc if isinstance(doc, dict) else {}
    whose = Path(str(doc.get("clip") or doc.get("file") or path.name))
    if whose.stem == path.stem and whose.suffix.lower() != path.suffix.lower() and path.with_suffix(whose.suffix).is_file():
        return {}  # it is the list of the file next to it, which has the same name but for its ending
    said = doc.get("sources_shown")
    if isinstance(said, dict):
        return {str(n): S.sound(d) for n, d in said.items()}
    return {path.name: None} if said is not None or (path.suffix.lower() == VIDEO and beside(path).is_file()) else {}


def _in_a_run(path: Path, seen: frozenset[Path]) -> Shown:
    """What an output of a run shows, by the lists of that run."""
    folder = next((f for f in path.parents if f.name == "out"), None)
    if folder is None or not ((folder / "master.json").is_file() or (folder.parent / "work").is_dir()):
        return {}
    run = folder.parent.resolve()
    shorts = folder / "shorts.json"
    items = read_artifact(shorts, "shorts") if shorts.is_file() else []
    item = next((s for s in items if Path(str(s.get("file"))).name == path.name), None)
    # a Short no list names: from a build that was killed, or of an earlier build that made more of them
    if item is None and re.fullmatch(r"short_\d+(\.part)*\.mp4", path.name):
        made = _json(folder / "master.json")
        text = path.with_suffix(".txt")
        owes = text.is_file() and HEAD.encode() in text.read_bytes().splitlines()
        owes = owes or _found_for(run) or (isinstance(made, dict) and made.get("shown"))
        # a run can open or end with a Short of its own: to ask for its openers again would never end
        owes = owes or (_broll(run).get("sources") if run in seen else of_run(run, recorded(run), seen))
        return {path.name: None} if owes else {}
    if run in seen:  # what was written down when the file was made counts; to ask the plan again would never end
        made = item if item else _json(folder / "master.json") if path.name == "master.mp4" else None
        return dict(made["shown"]) if isinstance(made, dict) and isinstance(made.get("shown"), dict) else {}
    seen |= {run}
    get = recorded(folder.parent)
    return of_short(folder.parent, item, get, seen) if item else of_video(folder.parent, get, seen)


def _really(path: Path) -> list[Path]:
    """``path`` from the root on, and where its links lead to when that is another place."""
    return list(dict.fromkeys((path.absolute(), path.resolve())))


def of_file(path: Path, seen: frozenset[Path] = frozenset(), name: str = "") -> Shown:
    """What one file shows: a picture with a source; a wall or a reel, whose manifest names them; or an output of a run,
    also of a version that was kept; reached through a link the same. ``seen``: the runs on the way here; videos may
    open or end with each other. ``name``: what the picture itself is called, else as its file."""
    out: Shown = {}
    for p in _really(path):
        join(out, S.shown({name or path.name: p}))
        join(out, _listed(p))
    for p in _really(path):
        join(out, _in_a_run(p, seen))
    return out


def noted(files: dict[str, Path | None], seen: frozenset[Path] = frozenset()) -> dict[str, Any]:
    """What work/broll.json says about the pictures over the voice (insert -> its file; None: made here): ``sources``, and
    ``within``, the names there of an insert that shows other pictures than one of its own name: a reel, a wall, another
    video."""
    known: Shown = {}
    names = {k: join(known, of_file(f, seen, k)) if (f := files[k]) is not None else [] for k in sorted(files)}
    within = {k: v for k, v in names.items() if v != ([k] if k in known else [])}
    return ({"sources": known} if known else {}) | ({"within": within} if within else {})


def of_insert(broll: dict[str, Any], insert: str) -> Shown:
    """The pictures of others in one insert, from work/broll.json."""
    known = broll.get("sources") or {}
    return {n: known[n] for n in (broll.get("within") or {}).get(insert, [insert]) if n in known}


def notes_of(path: Path) -> list[Path]:
    """The files that say what ``path`` shows, for a stage's inputs."""
    at = [p for q in _really(path) for p in (S.beside(q), *([q.with_suffix(".json"), beside(q)] if _listed(q) else []))]
    return [p for p in at if p.is_file()]


def bumpers(get: Get) -> list[Path]:
    return [Path(str(v)).expanduser() for k in ("render.intro", "render.outro") if (v := get(k))]


def _recordings(run: Path, base: str = "", spans: list[tuple[float, float]] | None = None) -> list[Path]:
    if spans == []:
        return []
    ing = _json(Path(run) / "work" / "ingest.json")
    if not isinstance(ing, dict):
        return []
    roles = (base, "audio_file") if base else ("main", "cam", "audio_file")
    files = [Path(str(ing[k])) for k in roles if ing.get(k)]
    take, joined, clips = Path(run).resolve().parent.parent, ing.get("clip_files"), ing.get("clips")
    if base in ("", "cam") and (camera := (ing.get("originals") or {}).get("cam")):  # a plain copy is read in its place
        state = _json(Path(run) / "state.json")
        if isinstance(state, dict) and state.get("take"):
            take = Path(state["take"])
        files.append(take / camera)
    if base == "cam":
        return files
    if isinstance(joined, list) and (spans is None or not clips):
        files += [Path(c) for c in joined if isinstance(c, str)]
    elif isinstance(clips, list):
        for i, clip in enumerate(clips):
            if not isinstance(clip, dict) or not clip.get("file"):
                continue
            if spans is not None and not any(clip["t0"] < b and clip["t1"] > a for a, b in spans):
                continue
            files.append(Path(joined[i]) if isinstance(joined, list) and i < len(joined) else take / clip["file"])
    return files


def files_with_a_source(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> list[Path]:
    """The recordings, the intro and the outro of a run that have a source file beside them (or should have one)."""
    seen |= {Path(run).resolve()}
    files = bumpers(get) + _recordings(run)
    return [p for p in dict.fromkeys(files) if p.is_file() and (of_file(p, seen) or S.beside(p).exists())]


def notes(run: Path, get: Get) -> list[Path]:
    """The files that say so, for a stage's inputs."""
    there = files_with_a_source(run, get)
    return [f for p in there for f in notes_of(p)]


def others(run: Path, get: Get, seen: frozenset[Path] = frozenset(), *, unknown: list[str] | None = None) -> Shown:
    """What the recordings, the intro and the outro show of others."""
    out: Shown = {}
    seen |= {Path(run).resolve()}
    ends = bumpers(get)
    for p in dict.fromkeys(ends + _recordings(run)):
        if not p.is_file():
            continue
        inside = of_file(p, seen)
        if unknown is not None and not inside and p in ends:
            unknown.append(p.name)
        join(out, inside)
    return out


def of_run(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> Shown:
    """Every picture of others that the plan of a run shows (``work/``): what a stage makes its output from."""
    out: Shown = dict(_broll(run).get("sources") or {})
    join(out, others(run, get, seen))
    return out


def lost(shown: Shown) -> list[str]:
    """The pictures nobody knows the source of."""
    return [n for n, d in shown.items() if d is None]


def _found_for(run: Path) -> bool:
    """Whether Rushes ever brought a picture for the take of this run."""
    return any(S.ours(f) for p in Path(run).parents[:4] for f in S.files(p))


def of_video(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> Shown:
    """Every picture of others in the finished video (``out/``). The render wrote down what it put in; the plan can be a
    newer one (after going back to an older version, or before the next render) or gone, so it says something about the
    video only where it shows the very same clip: then its source may have been put right since. A video older than that
    note goes by the plan, and without a plan nobody can tell: then a take with found footage has an unknown picture."""
    made, state = (_json(Path(run) / f) for f in ("out/master.json", "state.json"))
    noted = isinstance(made, dict) and isinstance(made.get("shown"), dict)
    render = (state.get("stages") or {}).get("render") if isinstance(state, dict) else None
    stopped = (render or {}).get("status") in ("running", "failed")
    try:
        now = of_run(run, get, seen)
    except (OSError, ValueError, RushesError):  # a damaged plan: the note says what is in the video, when it is its own
        if not noted or stopped:
            raise
        now = {}
    if noted:
        clips = {d["sha256"]: d for d in now.values() if d and d.get("sha256")}
        said = {n: clips.get(d.get("sha256"), d) if d else None for n, d in made["shown"].items()}
        if stopped:
            join(said, now)  # the new video can lie there already, beside the note of the old one
        return said
    if not (Path(run) / "work" / "broll.json").is_file() and _found_for(run):
        return {**now, "a found picture (work/broll.json is gone)": None}
    if stopped and (now or _found_for(run)):  # it can be the one of an earlier version, put back without its note
        return {**now, "out/master.mp4": None}
    return now


def of_short(
    run: Path, item: dict[str, Any], get: Get, seen: frozenset[Path] = frozenset(), *, window: tuple[float, float] | None = None
) -> Shown:
    """Every picture of others in one Short (an item of out/shorts.json): the pictures laid over the voice that it kept,
    and the recordings. Only a reframed Short shows the former; where it does not say which, all that show meanwhile."""
    if isinstance(item.get("shown"), dict):
        return dict(item["shown"])  # what was put in when it was made
    doc = _broll(run)
    a, b = window or (float(item.get("t0") or 0.0), float(item.get("t1") or 0.0))
    out: Shown = {}
    if item.get("fit", "reframe") == "reframe":
        kept = {str(o.get("id")) for o in item["overlays"]} if "overlays" in item else None
        for sp in doc.get("spans") or []:
            name = str(sp.get("insert"))
            here = str(sp.get("overlay")) in kept if kept is not None else sp["out0"] < b and sp["out1"] > a
            if here:
                out |= of_insert(doc, name)
    edl = _json(Path(run) / "work" / "edl.json") or {}
    pieces = edl.get("pieces") or []
    spans = [
        (p["src0"] + max(0, a - p["out0"]), p["src1"] - max(0, p["out1"] - b)) for p in pieces if p["out0"] < b and p["out1"] > a
    ]
    files = _recordings(run, item.get("base", "main"), spans if pieces else None)
    if intro := intro_frame_range(edl):
        fps = output_fps(edl)
        if intro[0] < round(b * fps) and intro[1] > round(a * fps) and (path := get("render.intro")):
            files.append(Path(path).expanduser())
    for p in files:
        if p.is_file():
            join(out, of_file(p, seen | {Path(run).resolve()}))
    return out


# ------------------------------------------------------------------------------------------------------ how it is said
def lines(shown: Shown, room: int = MOST) -> list[str]:
    """The credits in at most ``room`` characters: whole; or with what they share said once and shorter titles. Never a
    name, a licence or an address less."""
    docs = S.owing(shown)
    full = [S.line(d) for d in docs]
    if len("\n".join([HEAD, *full])) <= room:
        return full
    terms = [t for d in docs if (t := S.T.whole(d["licence"]))]
    once = [f"{t['label']}: {t['url']}" for t in terms if t["url"]] + [t["note"] for t in terms if t["note"]]
    return [*(S.line(d, short=True) for d in docs), *dict.fromkeys(once), "All of it was shortened or changed."]


def block(shown: Shown, room: int = MOST) -> str:
    """The credits as they stand in a description, "" where nobody is owed one."""
    said = lines(shown, room)
    return "\n".join([HEAD, *said]) if said else ""


def unnamed(text: str, shown: Shown) -> list[str]:
    """The pictures whose credit ``text`` does not carry: whom to name, the terms and the address."""
    out = []
    for name, doc in shown.items():
        if doc is None:
            out.append(name)
        elif S.wants_credit(doc):
            terms = S.T.whole(doc["licence"]) or {}
            if not all(x in text for x in (S.name(doc), terms["label"], terms["url"], doc["page"])):
                out.append(name)
    return out


def check(text: str, shown: Shown, fix: str) -> None:
    """Refuse to let a video go with a text that leaves out a credit."""
    if left := unnamed(text, shown):
        raise RushesError(
            "gate_failed",
            f"publish refused: the description does not credit {', '.join(left)}, and the terms ask for it",
            fix=fix,
        )


def short_text(item: dict[str, Any], shown: Shown, more: str = "") -> str:
    """The text that goes with a Short: what is said in it, then the credits. The words give way to them. ``more``: the
    credit line of the profile, for footage it tags itself."""
    said = str(item.get("text") or "").strip()
    owed = "\n\n".join(x for x in (more.strip(), block(shown, MOST - 200)) if x)
    if not owed:
        return said[: MOST - 100]
    room = MOST - 100 - len(owed) - 2
    if room < 0:
        raise RushesError(
            "gate_failed", f"the credits of this Short have {len(owed)} characters, more than a description takes",
            fix="show fewer pictures of others in it",
        )  # fmt: skip
    return f"{said[:room].strip()}\n\n{owed}".strip()


def beside(video: Path) -> Path:
    """The file with the credits next to a video that has no description of its own."""
    return video.with_name(f"{video.stem}.credits.txt")


def refuse_unknown(shown: Shown) -> None:
    if gone := lost(shown):
        raise RushesError(
            "gate_failed", f"nobody knows where {', '.join(gone)} is from, so nobody can say what its terms ask for",
            fix="find the picture again (rushes footage), make a Short again, or leave it out",
        )  # fmt: skip


def write_beside(video: Path, shown: Shown) -> str:
    """Put the credits next to a video that has no description of its own; "" (and no old file) where none is owed."""
    refuse_unknown(shown)
    text, path = block(shown, 1 << 30), beside(video)
    if text:
        with atomic_write(path) as tmp:
            tmp.write_text(text + "\n", encoding="utf-8")
    else:
        path.unlink(missing_ok=True)
    return text


def _which(video: Path) -> tuple[int, int, int] | None:
    """Tells the file that lies there from one put in its place; None: none."""
    try:
        st = video.stat()
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


@contextmanager
def goes_along(video: Path, shown: Shown, manifest: dict[str, Any]) -> Iterator[str]:
    """Around the moment such a video is put in its place: its credits (what this gives) and its manifest come with it.
    Where that fails, the ones of the video that is still there stay. Rushes can be killed at any moment: while one video
    takes the place of another, the text and the list name the makers of both, and whether it was generated is open."""
    refuse_unknown(shown)
    listed = video.with_suffix(".json")
    spot = hashlib.sha256(str(video.resolve()).encode()).hexdigest()[:32]
    with file_lock(user_cache_dir() / "locks" / f"{spot}.lock"):  # two may write the same one at once
        old = {p: p.read_bytes() if p.is_file() else None for p in (beside(video), listed)}
        there, new = _which(video), block(shown, 1 << 30)
        both: Shown = _listed(video) if there else {}
        was = ((old[beside(video)] or b"").decode("utf-8", "replace").strip() or block(both, 1 << 30)) if both else ""
        join(both, shown)
        try:
            if was:
                with atomic_write(beside(video)) as tmp:
                    tmp.write_text("\n\n".join([was, *([new] if new not in was else [])]) + "\n", encoding="utf-8")
            else:
                write_beside(video, shown)
            jsave(listed, manifest | ({"sources_shown": both, "generated": None} if there else {}))
            yield new
        except BaseException:
            if _which(video) != there:  # stopped after the new one was put there: what names both stays
                raise
            for p, was in old.items():
                if was is None:
                    p.unlink(missing_ok=True)
                elif not p.is_file() or p.read_bytes() != was:
                    with atomic_write(p) as tmp:
                        tmp.write_bytes(was)
            raise
        if there:  # the new one is in its place: only its own
            jsave(listed, manifest)
            write_beside(video, shown)


def new_name(video: Path) -> Path:
    """Where such a video is made before it goes to its place: a name nobody else writes to."""
    if video.suffix.lower() != VIDEO:
        raise RushesError("usage", f"{video.name} does not end in {VIDEO}", fix=f"--out {video.stem}{VIDEO}")
    return video.with_name(f".{video.stem}-{uuid4().hex[:8]}.part{video.suffix}")
