"""Whom a finished video owes a credit, for every way it leaves Rushes (#1100): the video, each Short, an editable
timeline, a reel, a wall of outputs, and what a person copies by hand.

``of_run`` and ``of_short`` name the pictures that are really in it, from what the stages wrote down (work/broll.json,
out/shorts.json) and from the source file beside a recording, an intro or an outro. ``block`` writes the credits so that
they fit; ``unnamed`` says which of them a text does not carry, and publishing refuses while there is one.

Invariants:
- No way out of Rushes loses a credit. Test: tests/test_credit_everywhere.py::test_every_way_out_names_whom_it_owes
- A credit is never cut to make it fit. Test: tests/test_credit_everywhere.py::test_many_credits_fit_what_youtube_takes
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..artifacts import read_artifact
from ..cache import read_text_shared
from ..contract import RushesError
from . import sources as S

HEAD = "Footage"
MOST = 5000  # characters YouTube takes in a description
NEAR_S = 0.5  # a Short begins and ends this much around its words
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
def of_file(path: Path, seen: frozenset[Path] = frozenset()) -> Shown:
    """What one file shows: a picture with a source; a wall or a reel, whose manifest names them; or an output of a run,
    also of a version that was kept. ``seen``: the runs on the way here; videos may open or end with each other."""
    out = S.shown({path.name: path})
    doc = _json(path.with_suffix(".json"))
    if isinstance(doc, dict) and isinstance(doc.get("sources_shown"), dict):
        out |= doc["sources_shown"]
    folder = next((f for f in path.parents if f.name == "out"), None)
    if folder is None or not ((folder / "master.json").is_file() or (folder.parent / "work").is_dir()):
        return out
    run = folder.parent.resolve()
    if run in seen:
        return out
    seen |= {run}
    shorts = folder / "shorts.json"
    items = read_artifact(shorts, "shorts") if shorts.is_file() else []
    item = next((s for s in items if Path(str(s.get("file"))).name == path.name), None)
    get = recorded(folder.parent)
    return out | (of_short(folder.parent, item, get, seen) if item else of_video(folder.parent, get, seen))


def files_with_a_source(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> list[Path]:
    """The recordings, the intro and the outro of a run that have a source file beside them (or should have one)."""
    seen |= {Path(run).resolve()}
    ing = _json(Path(run) / "work" / "ingest.json")
    named = json.dumps({k: v for k, v in ing.items() if k != "broll"}) if isinstance(ing, dict) else ""
    main = Path(str(ing["main"])) if isinstance(ing, dict) and ing.get("main") else None
    files = [Path(str(v)).expanduser() for k in ("render.intro", "render.outro") if (v := get(k))]
    if main is not None:
        files.append(main)
        if main.parent.is_dir():
            files += [p for p in sorted(main.parent.iterdir()) if p != main and json.dumps(p.name)[1:-1] in named]
    return [p for p in dict.fromkeys(files) if p.is_file() and (of_file(p, seen) or S.beside(p).exists())]


def notes(run: Path, get: Get) -> list[Path]:
    """The files that say so, for a stage's inputs."""
    there = files_with_a_source(run, get)
    return [f for p in there for f in (S.beside(p), p.with_suffix(".json")) if f.is_file()]


def others(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> Shown:
    """What the recordings, the intro and the outro show of others."""
    out: Shown = {}
    seen |= {Path(run).resolve()}
    for p in files_with_a_source(run, get, seen):
        out |= of_file(p, seen)
    return out


def of_run(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> Shown:
    """Every picture of others that the plan of a run shows (``work/``): what a stage makes its output from."""
    return {**(_broll(run).get("sources") or {}), **others(run, get, seen)}


def of_video(run: Path, get: Get, seen: frozenset[Path] = frozenset()) -> Shown:
    """Every picture of others in the finished video (``out/``). The render wrote down what it put in; the plan can be a
    newer one (after going back to an older version) or gone. A video older than that note goes by the plan, and without
    a plan nobody can tell: then a take with found footage has an unknown picture."""
    made = _json(Path(run) / "out" / "master.json")
    now = of_run(run, get, seen)
    if isinstance(made, dict) and isinstance(made.get("shown"), dict):
        return {n: now.get(n) or d for n, d in made["shown"].items()}
    if not (Path(run) / "work" / "broll.json").is_file() and any(S.ours(f) for p in Path(run).parents[:4] for f in S.files(p)):
        return {**now, "a found picture (work/broll.json is gone)": None}
    return now


def of_short(run: Path, item: dict[str, Any], get: Get, seen: frozenset[Path] = frozenset()) -> Shown:
    """Every picture of others in one Short (an item of out/shorts.json): the pictures laid over the voice that it kept,
    and the recordings. Only a reframed Short shows the former; where it does not say which, all that show meanwhile."""
    if isinstance(item.get("shown"), dict):
        return dict(item["shown"])  # what was put in when it was made
    doc = _broll(run)
    known = doc.get("sources") or {}
    a, b = float(item.get("t0") or 0.0) - NEAR_S, float(item.get("t1") or 0.0) + NEAR_S
    out: Shown = {}
    if item.get("fit", "reframe") == "reframe":
        kept = {str(o.get("id")) for o in item["overlays"]} if "overlays" in item else None
        for sp in doc.get("spans") or []:
            name = str(sp.get("insert"))
            here = str(sp.get("overlay")) in kept if kept is not None and sp.get("overlay") else sp["out0"] < b and sp["out1"] > a
            if name in known and here:
                out[name] = known[name]
    return {**out, **others(run, get, seen)}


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
    if lost := [n for n, d in shown.items() if d is None]:
        raise RushesError(
            "gate_failed", f"nobody knows where {', '.join(lost)} is from, so nobody can say what its terms ask for",
            fix="find the picture again (rushes footage), or leave it out",
        )  # fmt: skip


def write_beside(video: Path, shown: Shown) -> str:
    """Put the credits next to a video that has no description of its own; "" (and no old file) where none is owed."""
    refuse_unknown(shown)
    text, path = block(shown, 1 << 30), beside(video)
    if text:
        path.write_text(text + "\n", encoding="utf-8")
    else:
        path.unlink(missing_ok=True)
    return text
