"""Find footage for a part of the storyboard, look at it, and put it in (#1100): what the page, ``rushes footage`` and
agents call.

The internet is asked by ``find`` (the words go out), by ``look`` and ``get`` (a file one of the answers named), and by
nothing else. Every address comes from an answer Rushes kept itself (``_rushes/.found``), never from a caller.

Invariants:
- A private project asks nobody, whichever way it is reached. Test: tests/test_footage_private.py::test_the_mark_holds_for_every_style_and_folder
- A search ends within ``SEARCH_S``. Test: tests/test_footage_find.py::test_a_search_takes_twenty_seconds_at_most
- Words that hold a secret or private data are not sent. Test: tests/test_footage_find.py::test_private_words_stay_here
- One library that does not answer spoils nothing. Test: tests/test_footage_find.py::test_one_library_may_fail
- Suggesting words asks nobody. Test: tests/test_footage_find.py::test_suggesting_words_asks_nobody
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import shutil
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import projects
from ..cache import atomic_write, read_text_shared
from ..contract import RushesError
from ..phrases import is_adverb, is_function, stem
from . import fetch, libraries, net, sources, stretch

SCRATCH = "_rushes/.found"
WORDS_MOST, WORDS_CHARS = 8, 80
KEEP = 400  # answers kept to look at again
SEARCH_S = 20.0  # a library has this long for a whole search, with everything it takes
ID = re.compile(r"[0-9a-f]{16}")
LOOKS = {"picture": "picture.jpg", "preview": "preview.mp4"}


COUNTS = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion first second third".split()
)


def scratch(take: Path) -> Path:
    return Path(take) / SCRATCH


# -------------------------------------------------------------------------------------------------------------- the words
NAMING = frozenset("a an the this that these those my your our his her its their of in on at from with into over under".split())


def _content(text: str) -> list[tuple[int, str]]:
    words = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", text)
    return [
        (i, w) for i, w in enumerate(words) if len(w) > 2 and w.lower() not in COUNTS and not is_function(w) and not is_adverb(w)
    ]


def suggest_words(text: str, everything: str = "") -> str:
    """One to three words of ``text`` to search with: neighbours that carry meaning, what the video is about first."""
    own = _content(text)
    if not own:
        return ""
    often = Counter(stem(w) for _, w in _content(everything or text))
    weight = lambda w: min(4, often[stem(w)]) + min(len(w), 9) / 6  # noqa: E731
    before = [""] + [w.lower() for w in re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", text)]
    runs: list[list[tuple[int, str]]] = [[own[0]]]
    for a, b in zip(own, own[1:]):
        if b[0] == a[0] + 1:
            runs[-1].append(b)
        else:
            runs.append([b])
    best: tuple[float, list[str]] = (0.0, [])
    for run in runs:
        for n in (1, 2, 3):
            for k in range(len(run) - n + 1):
                span = [w for _, w in run[k : k + n]]
                score = sum(map(weight, span)) / n + (0.0, 1.2, 0.9)[n - 1]
                score += 1.5 if before[run[k][0]] in NAMING else 0.0  # a thing is named after these, not a deed
                best = max(best, (score, span), key=lambda x: x[0])
    return " ".join(w.lower() if not w.isupper() else w for w in best[1])


def _table(take: Path, run: Path, prof: Any) -> Any:
    from ..storyboard.steer import Table  # noqa: PLC0415

    return Table(take, run, prof)


def words_for(take: Path, run: Path, prof: Any, part: Any) -> dict[str, Any]:
    """The words to search with for a part, before anybody is asked."""
    t = _table(take, run, prof)
    row = t.part(part)
    beat = t.beats[row["id"]]
    seen, heard = beat.get("seen") or {}, beat["heard"]["text"]
    everything = " ".join(b["heard"]["text"] for b in t.beats.values())
    wish = str(seen.get("say") or "") if seen.get("kind") == "missing" else ""
    words = suggest_words(wish) or suggest_words(heard, everything)
    return {"part": row["id"], "n": row["n"], "seconds": row["s"], "words": words, "text": heard}


def clean_words(words: str, prof: Any) -> str:
    """The words as they are sent: letters, digits and spaces only, so that none is a command to a library."""
    from ..detect import scan_text  # noqa: PLC0415

    private = prof.get("scan.words") if prof is not None else None
    words = unicodedata.normalize("NFKC", str(words))  # one way to write a letter, and none that cannot be seen
    words = "".join(c for c in words if unicodedata.category(c) != "Cf")
    text = " ".join(re.sub(r"[^\w\s'’-]|_", " ", words).split())
    text = " ".join(w for w in (x.strip("-'’") for x in text.split()) if w)
    if any(scan_text(t, True, True, private) for t in (words, text, text.replace("-", " "))):  # as typed, and as sent
        raise RushesError("usage", "These words look private. They were not sent.", fix="search with other words")
    if not text:
        raise RushesError("usage", "There are no words to search with.", fix="type one to three words")
    if len(text) > WORDS_CHARS or len(text.split()) > WORDS_MOST:
        raise RushesError("usage", "These are too many words.", fix="one to three words find the most")
    return text


# ------------------------------------------------------------------------------------------------------------- asking them
def refuse_private(take: Path, run: Path) -> None:
    """Asked before every single request, so that a mark set meanwhile holds at once."""
    why = projects.private_why(run, take)
    if why == "unreadable":
        raise RushesError(
            "usage", "A project file here is damaged, so Rushes treats the project as private and asks nobody on the internet.",
            fix="if it is not private: rushes project private <take> --clear",
        )  # fmt: skip
    if why:
        raise RushesError(
            "usage", "This project is private. Rushes asks nobody on the internet for it.", fix="take the private mark off first"
        )


def _marked_since(take: Path, run: Path, stop: Callable[[], bool] | None) -> Callable[[], bool]:
    """Whether to break off: ``stop``, or a private mark set while the file is on its way (looked for twice a second)."""
    seen = [0.0, False]

    def over() -> bool:
        if time.monotonic() - seen[0] > 0.5:
            seen[:] = [time.monotonic(), projects.is_private(run, take)]
        return bool(seen[1]) or (stop is not None and stop())

    return over


def _keep(take: Path, found: libraries.Found, words: str) -> dict[str, Any]:
    media = hashlib.sha256(json.dumps(vars(found), sort_keys=True).encode()).hexdigest()[:16]
    key = hashlib.sha256(f"{media}\n{words}".encode()).hexdigest()[:16]
    row = {"id": key, "media": media, "words": words, **vars(found)}
    folder = scratch(take) / "answers"
    with atomic_write(folder / f"{row['id']}.json") as tmp:
        tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    return row


def _prune(take: Path) -> None:
    fetch.tidy(scratch(take))
    for folder in ("answers", "looks"):
        dated = []
        for p in (scratch(take) / folder).glob("*"):
            if not ID.fullmatch(p.stem):
                continue
            try:
                dated.append((p.stat().st_mtime, p))
            except OSError:
                pass  # another search tidied it away
        for _, p in sorted(dated)[:-KEEP]:
            if folder == "answers":
                with contextlib.suppress(PermissionError):  # Windows, while another search has it open: a later one takes it away
                    p.unlink(missing_ok=True)
            else:
                shutil.rmtree(p, ignore_errors=True)


def kept(take: Path, key: str) -> dict[str, Any]:
    """An answer of an earlier search."""
    if ID.fullmatch(str(key)):
        try:
            row = json.loads(read_text_shared(scratch(take) / "answers" / f"{key}.json"))
            if isinstance(row, dict) and ID.fullmatch(str(row.get("media"))) and row.get("words"):
                return row
        except (OSError, ValueError):
            pass
    raise RushesError("usage", "This picture is not among the results.", fix="search again")


def shown(take: Path, row: dict[str, Any], here: dict[tuple[str, str], str]) -> dict[str, Any]:
    """A result as the page and a program see it."""
    lib = libraries.of(row["library"])
    return {
        **{k: row[k] for k in ("id", "kind", "title", "page", "maker", "terms", "seconds", "width", "height", "bytes", "people")},
        "library": lib.name, "picture": bool(row["picture"]), "preview": bool(row["preview"]),
        "file": here.get((row["library"], row["key"])),
    }  # fmt: skip


def asked() -> list[dict[str, Any]]:
    return [{"id": x.id, "name": x.name, "site": x.site, "kinds": list(x.kinds)} for x in libraries.LIBRARIES]


@net.room()
def find(take: Path, run: Path, prof: Any, words: str, kind: str = libraries.VIDEO) -> dict[str, Any]:
    """Ask every library for ``words``."""
    refuse_private(take, run)
    if kind not in (libraries.VIDEO, libraries.PHOTO):
        raise RushesError("usage", f"{kind!r} is not a kind of footage", fix="video or photo")
    text = clean_words(words, prof)
    to = [x for x in libraries.LIBRARIES if kind in x.kinds]
    end = time.monotonic() + SEARCH_S

    def one(lib: libraries.Library) -> tuple[libraries.Answer | None, str]:
        def ask(url: str) -> Any:
            refuse_private(take, run)
            if (left := end - time.monotonic()) <= 0:
                raise net.Refused("The library took too long.")
            return net.read_json(url, lib.hosts, seconds=left, stop=lambda: projects.is_private(run, take))

        try:
            answer = lib.search(text, kind, ask)
        except net.Refused as e:
            return None, e.message.replace("The library", lib.name, 1)
        except libraries.SPOILT:
            return None, f"{lib.name} gave an answer Rushes cannot read."
        return answer, f"{lib.name} did not answer for {answer.lost} more." if answer.lost else ""

    with ThreadPoolExecutor(len(to)) as pool:
        got = list(pool.map(one, to))
    refuse_private(take, run)
    left: Counter[str] = Counter()
    lists = []
    for answer, _ in got:
        if answer is not None:
            left.update(answer.left_out)
            lists.append(answer.found)
    turns = [x[k] for k in range(max(map(len, lists), default=0)) for x in lists if k < len(x)]  # one of each in turn
    here = {
        (d["library"], d["key"]): p.name for p in sources.files(take) if (d := sources.read(p)) and "library" in d and "key" in d
    }
    rows = [shown(take, _keep(take, f, text), here) for f in turns]
    _prune(take)
    return {
        "words": text, "kind": kind, "asked": [x.name for x in to], "results": rows, "left_out": dict(left),
        "problems": [why for _, why in got if why],
    }  # fmt: skip


def look(take: Path, run: Path, key: str, what: str) -> str:
    """The small picture or the preview of a result, as a path below the take."""
    row, name = kept(take, key), LOOKS[what]
    rel = f"{SCRATCH}/looks/{row['media']}/{name}"
    if not (Path(take) / rel).is_file():
        may = lambda: refuse_private(take, run)  # noqa: E731
        lib, dst = libraries.of(row["library"]), Path(take) / rel
        stop = _marked_since(take, run, None)
        if row[what] == row["best"]:
            fetch.bring(take, row, lib, scratch(take), may=may, stop=stop, preview=dst)
        elif what == "picture" and not row["picture"] and row["preview"]:
            fetch.poster(Path(take) / look(take, run, key, "preview"), dst, stop)
        else:
            fetch.look(row, lib, what, dst, may=may, stop=stop)
    return rel


def _said(
    take: Path, run: Path, row: dict[str, Any], lib: libraries.Library, stop: Callable[[], bool] | None = None
) -> list[tuple[float, float, str]]:
    """The library's captions of a clip, kept beside its other looks; none is no trouble."""
    p = scratch(take) / "looks" / row["media"] / "captions.txt"
    if not p.is_file():
        if not row["captions"] or projects.is_private(run, take):
            return []
        try:
            text = net.read(row["captions"], lib.hosts, most=2 << 20, stop=_marked_since(take, run, stop)).decode(
                "utf-8", errors="replace"
            )
        except net.Stopped:
            if stop is not None and stop():
                raise
            return []
        except net.Refused:
            return []
        with atomic_write(p) as tmp:
            tmp.write_text(text, encoding="utf-8")
    return stretch.captions(p.read_text(encoding="utf-8", errors="replace"))


@net.room()
def get(
    take: Path, run: Path, prof: Any, key: str, part: Any = None, words: str = "", *, tell: net.Progress | None = None,
    stop: Callable[[], bool] | None = None, seconds: float | None = None, word: str = "",
) -> dict[str, Any]:  # fmt: skip
    """Bring a result into the project and say which seconds of it fit the part: ``{file, kind, stretches, source, ...}``."""
    from ..storyboard import in_time, steer  # noqa: PLC0415

    row = kept(take, key)
    if words and words != row["words"]:
        raise RushesError("usage", "These words belong to a different search.", fix="search again")
    lib = libraries.of(row["library"])

    hold = 6.0
    if part is not None:
        table = _table(take, run, prof)
        beat = table.part(part)
        hold = beat["s"]
        if word:
            hold -= in_time.played(beat["spans"], table.picture_start(beat, word)["t"])
    if seconds is not None:
        if not math.isfinite(seconds) or seconds <= 0:
            raise RushesError("usage", "Choose a length greater than zero.")
        hold = min(hold, seconds)
    if hold < steer.PICTURE_MIN_S:
        raise RushesError("usage", "There is no time to show this picture.", fix="allow at least half a second")
    searched = row["words"]

    def stretches(path: Path, facts: dict[str, Any], stop: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
        if row["kind"] == libraries.PHOTO:
            return []
        duration = sources.seconds(path, facts)
        if duration < steer.PICTURE_MIN_S:
            raise RushesError("usage", "This clip is shorter than half a second.", fix="choose a longer clip")
        return stretch.suggest(path, duration, hold, searched, _said(take, run, row, lib, stop), stop)

    there = fetch.there(take, row)
    if there is None:
        refuse_private(take, run)
        over = _marked_since(take, run, stop)
        try:
            path, doc, fits = fetch.bring(
                take, row, lib, scratch(take), tell=tell, stop=over, may=lambda: refuse_private(take, run),
                last=lambda new, facts: stretches(new, facts, over),
            )  # fmt: skip
        except net.Stopped:
            refuse_private(take, run)  # it was the mark that stopped it: say so
            raise
    else:
        (path, doc), fits = there, None
    return {
        "id": key, "file": path.name, "kind": "still" if row["kind"] == libraries.PHOTO else "clip", "seconds": doc.get("seconds"),
        "width": doc["width"], "height": doc["height"], "stretches": stretches(path, doc) if fits is None else fits,
        "source": source_of(doc),
    }  # fmt: skip


def source_of(doc: dict[str, Any]) -> dict[str, Any]:
    keys = ("title", "maker", "page", "licence", "library_name", "got", "sha256")
    return {k: doc.get(k) for k in keys} | {"credit": sources.line(doc) if sources.wants_credit(doc) else ""}


@net.room()
def use(
    take: Path, run: Path, prof: Any, key: str, part: Any, *, start: float | None = None, seconds: float | None = None,
    word: str = "", tell: net.Progress | None = None,
) -> dict[str, Any]:  # fmt: skip
    """``get``, then the picture over the part, as one change of the storyboard that one undo takes back."""
    from ..storyboard import steer  # noqa: PLC0415

    got = get(take, run, prof, key, part, tell=tell, seconds=seconds, word=word)
    at = got["stretches"][0]["from"] if start is None and got["stretches"] else start or 0.0
    change: dict[str, Any] = {"do": "picture", "part": part, "file": got["file"]}
    change |= {"from": at} if got["kind"] == "clip" else {}
    change |= ({"seconds": seconds} if seconds else {}) | ({"word": word} if word else {})
    return {**got, "from": at, "change": steer.change(take, run, prof, [change])}


def listing(take: Path) -> list[dict[str, Any]]:
    """What was found for this take, each with its source, or without one."""
    rows = []
    for p in sources.files(take):
        doc = sources.known(p)
        rows.append({"file": p.name, "known": doc is not None, "source": source_of(doc) if doc else None})
    return rows
