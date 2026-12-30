"""Does the finished video show the storyboard that was approved? (``storyboard_match``, #849)

What every step says it did (``work/followed/<step>.json``) is where a reason may stand; it is not what is believed.
The asks are worked out again from the approval and the full words, the finished edit list, pictures, cards, moves and
captions are compared with them, and the finished file is looked at and listened to: the sound of every part against the
recording, a frame inside every picture against the file that was approved, every card against its own drawing.

Only an agreed replacement, an explicit edit in Review, or a yes to the step's own question (``approve.Gate``) can excuse a
difference. A camera move, a dissolve, a chapter and the sound of the place that a step cannot make are noted (``NOTED``).
An unreadable result is a fault.
A short, quiet or plain stretch may still give too little detail to identify it. Report that separately.

Invariants:
- A reason alone cannot excuse a missing result. Test: tests/test_storyboard_enforcement.py::test_reason_is_not_consent
- A part the finished video ignores is found, whatever the step says. Test: tests/test_storyboard_check.py::test_an_ignored_part_is_found
- Another file, a missing card and a swapped order are found in the finished file. Test: tests/test_storyboard_check.py::test_the_finished_file_is_looked_at
"""

from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .. import holds, overlays, plugin_proof, sdr
from ..artifacts import read_artifact
from ..contract import RushesError
from ..timeline import video_offset_s
from ..trims import envelope
from . import bind, follow, follow_cut, pins

if TYPE_CHECKING:
    from ..pipeline import Ctx

OWNERS = {"cut": "The cut", "broll": "The extra pictures", "graphics": "The cards", "moves": "The camera", "captions": "The captions",
          "audio": "The sound", "spokentype": "The large words", "scenes":"The data pictures"}  # fmt: skip
PUBLISHING = {"package": "The title", "thumbnails": "The thumbnail idea"}  # made after the video was checked
WHOLE = {"end": "The room for the end card", "only": "What else is shown",
         "music": "Music", "sound": "The sound of the place", "title": "The title", "thumbnail": "The thumbnail idea"}  # fmt: skip
WHAT = {"words": "What is said", "picture": "The picture", "join": "The dissolve", "camera": "The camera", "still": "The camera",
        "card": "The card", "plugin": "The plugin", "numbers": "The data picture", "type": "The large words", "chapter": "The chapter",
        "spelling": "Names"}  # fmt: skip
NOTED = ("camera", "join", "chapter", "sound")  # nothing anybody was promised to see or read is gone without these
START_S, LONG_S = 0.3, 0.5
RATE, VOICE_HZ, LAG_S = 16000, (200, 3400), 0.08
# The sound of a part and its recording are compared as waves in the range of a voice: music, noise removal and a voice
# finish leave most of the wave, another sentence shares none of it. On ten finished edits the right part had 0.73 at least
# and another one 0.16 at most (0.61 once, under 1.5 s); on made-up sound as low as 0.49. docs/stages/qa.md has the numbers.
SAME_SOUND, NO_SOUND = 0.35, 0.2
EARLY_S = 0.005  # ffmpeg shows the first frame at or after a time: asked a little early, it is the one meant
SPOKEN_S, LOOK_S = 1.0, 20.0  # seconds of words after which another sound is a fault, and the most of a stretch compared
SURE_S = 1.5  # a shorter stretch can be recognised, but its sound alone never makes a fault
# Pictures: points of detail that lie in the same arrangement in both, however the picture was fitted, moved in on, coloured
# or written over. On finished edits the right picture had 32 at least, one of another recording or clip 5 at most. Fewer
# than ``SPOTS`` is another picture, ``KNOWN`` the approved one, and what lies between cannot be told. Two moments of one
# place share points as well: which part it is shows only in which one shares most.
SPOTS, KNOWN, DETAIL, SPOT_PX = 6, 12, 200, 960
CLEARLY = 1.5  # times as many points as the right part has: then another part is shown
MOVED = 0.4  # of an approved push-in that has to be in the finished picture
GROWS = 0.03  # the least growth that can be told from none (measured where nothing moves: 0.9 % at most)
INK = 0.01  # of a caption's box that has its colours; a bright picture has them too, so this is never a fault
FAR = 22.0  # 8-bit levels: twice as far from its own drawing, a card is not there (finished edits: 20 at most)
CLEAR_DB = 3.0  # a stretch whose level moves less than this has nothing to compare


@dataclass
class Film:
    """The finished file on the clock of the edit. ``lead``: frames in front of it."""

    path: Path
    fps: float
    lead: int
    size: tuple[int, int]
    voice: Path | None = None
    _waves: dict[str, np.ndarray] = field(default_factory=dict)

    def frame(self, f: int) -> np.ndarray | None:
        return _still(self.path, (f + self.lead) / self.fps, None)

    def _wave(self, which: str) -> np.ndarray:
        if which not in self._waves:
            path = self.path if which == "film" else self.voice
            raw = b""
            if path is not None and Path(path).is_file():
                cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE)]
                raw = subprocess.run([*cmd, "-f", "s16le", "-"], capture_output=True, check=False).stdout
            if path is not None and not raw:
                raise OSError("the sound could not be read")
            self._waves[which] = np.frombuffer(raw, np.int16)
        return self._waves[which]

    def sounds_like(self, f0: int, f1: int, src0: float) -> float | None:
        """How much of the recording from ``src0`` on is heard in output frames ``f0..f1`` (0..1); None when the recording
        has nothing to compare there."""
        n, lag = round(min((f1 - f0) / self.fps, LOOK_S) * RATE), round(LAG_S * RATE)
        a, b = round((f0 + self.lead) / self.fps * RATE), max(0, round(src0 * RATE))
        x = _voice_band(self._wave("voice")[b : b + n])
        if len(x) < n or n < SPOKEN_S * RATE / 2 or float(np.maximum(envelope(x / 32768.0, RATE), -70.0).std()) < CLEAR_DB:
            return None
        y = _voice_band(self._wave("film")[max(0, a - lag) : a + n + lag])
        y = np.pad(y, (0, max(0, n + 2 * lag - len(y))))
        size = len(x) + len(y)
        both = np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(x, size)), size)[: 2 * lag + 1]
        power = np.concatenate([[0.0], np.cumsum(y**2)])
        level = np.sqrt(power[n : n + 2 * lag + 1] - power[: 2 * lag + 1]) * np.sqrt(float((x**2).sum()))
        return float((np.abs(both) / np.maximum(level, 1.0)).max())


def _voice_band(x: np.ndarray) -> np.ndarray:
    if not len(x):
        return np.zeros(0)
    wave, hz = np.fft.rfft(x.astype(np.float64)), np.fft.rfftfreq(len(x), 1 / RATE)
    wave[(hz < VOICE_HZ[0]) | (hz > VOICE_HZ[1])] = 0
    return np.fft.irfft(wave, len(x))


def _still(path: Path, t: float | None, size: tuple[int, int] | None, colours: str = "RGB") -> np.ndarray | None:
    """The picture of ``path`` at ``t`` (None: a still image)."""
    seek = [] if t is None else ["-ss", f"{max(0.0, t - EARLY_S):.6f}"]
    vf = ([f"scale={size[0]}:{size[1]}"] if size else []) + ([plain] if colours == "RGB" and (plain := sdr.filters(path)) else [])
    scale = ["-vf", ",".join(vf)] if vf else []
    cmd = ["ffmpeg", "-v", "error", "-nostdin", *seek, "-i", str(path), "-frames:v", "1", *scale]
    cmd += ["-f", "image2pipe", "-vcodec", "png", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=False).stdout
    if not raw:
        return None
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    return np.asarray(Image.open(io.BytesIO(raw)).convert(colours)).astype(np.float32)


def details(rgb: np.ndarray) -> tuple:
    """The points of detail of a picture (SIFT): where they are and what they look like."""
    import cv2  # noqa: PLC0415

    grey = cv2.cvtColor(rgb.clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2GRAY)
    k = SPOT_PX / max(grey.shape)
    grey = cv2.resize(grey, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    at, look = cv2.SIFT_create(2000, contrastThreshold=0.01).detectAndCompute(grey, None)
    return np.float32([p.pt for p in at]).reshape(-1, 2), look


def spots(seen: tuple, wanted: tuple) -> tuple[int, float]:
    """``(how many points of ``wanted`` lie in ``seen`` in the same arrangement, how much larger they are there)``: one
    size and place for all of them, not turned."""
    import cv2  # noqa: PLC0415

    (at, look), (there, want) = wanted, seen
    if look is None or want is None or len(at) < 4 or len(there) < 4:
        return 0, 1.0
    near = [p for p in cv2.BFMatcher().knnMatch(want, look, k=2) if len(p) == 2 and p[0].distance < 0.8 * p[1].distance]
    if len(near) < 4:
        return 0, 1.0
    a = np.float32([at[p[0].trainIdx] for p in near])
    b = np.float32([there[p[0].queryIdx] for p in near])
    how, ok = cv2.estimateAffinePartial2D(a, b, ransacReprojThreshold=4, maxIters=3000)
    if how is None:
        return 0, 1.0
    size, turn = float(np.hypot(how[0, 0], how[1, 0])), abs(float(np.degrees(np.arctan2(how[1, 0], how[0, 0]))))
    if not 0.2 < size < 5 or turn > 4:
        return 0, 1.0
    return len({(round(float(x)), round(float(y))) for x, y in a[ok.ravel().astype(bool)]}), size


def source_s(piece: dict, f: int, fps: float) -> float:
    """The time of the recording that output frame ``f`` of a piece shows: a held stretch shows one frame all along."""
    k = f - int(piece["f0"])
    for at, first, n, held in holds.split(0, int(piece["f1"]) - int(piece["f0"]), piece.get("hold") or ()):
        if at <= k < at + n:
            k = first if held else first + k - at
            break
    return float(piece["src0"]) + k / fps


def growth(film: Film, main: Path, pieces: list[dict], over: list[dict], add: float, ends: tuple[int, int]) -> float | None:
    """How much larger the recording is in the last of two finished frames than in the first; None when it cannot be told:
    another picture is over it, a cut lies between them or there is too little detail."""
    piece = next((p for p in pieces if p["f0"] <= ends[0] and ends[1] < p["f1"]), None)
    if piece is None or any(s["f0"] <= f < s["f1"] for s in over for f in ends):
        return None
    size = []
    for f in ends:
        seen, own = film.frame(f), _still(main, source_s(piece, f, film.fps) + add, None)
        if seen is None or own is None:
            raise OSError("the picture of the camera move could not be read")
        n, k = spots(details(seen), details(own))
        if n < 4 * SPOTS:
            return None
        size.append(k)
    return size[1] / size[0]


def _compare(look: _Look, owner: str, a: dict, rows: list[dict], off: bool) -> tuple[str, str]:
    """What became of one approved item: ``followed``, ``adjusted`` by a person or as agreed, or ``fault``, and why. Judged
    from what was made, now and again in the finished film; the step's own words only say why it is not there."""
    if off and a["key"] != "only":
        return look.left_out(a, f"{owner} is switched off")
    mine = [r for r in rows if r["key"] == a["key"]]
    if a["key"] != "only" and not mine:
        return "fault", f"{OWNERS[owner]} says nothing about it, so the storyboard was not followed here"
    if len(mine) > 1 or (mine and mine[0]["id"] != a["id"]):
        return "fault", "the result is repeated or belongs to another part"
    row = mine[0] if mine else {}
    try:
        wrong = "" if off or (a["key"] == "only" and owner not in ("graphics", "broll")) else look.wrong(owner, a)
    except OSError as e:  # the finished video, the recording or a drawing
        wrong = str(e)
    if wrong and owner != "cut" and look.clock.out(a):
        look.off.add(a["key"])
        return "adjusted", "its part is not in the video"
    if wrong and row.get("why") and row["why"] != pins.WAITED and not row.get("broken"):  # the step's own rule
        return look.left_out(a, row["why"])
    if wrong:
        return "fault", row.get("why") or wrong
    said = row.get("note") or look.note.get(a["key"]) or row.get("why")
    return ("adjusted", said) if said else ("followed", "")


def _finished(run: Path, approved: dict) -> set[str]:
    """The steps for publishing that are done with what is approved now."""
    from ..pipeline import run_file_fp
    from . import approve

    if not (run / "state.json").is_file():
        return set(PUBLISHING)
    stamp, stages = run / "work" / pins.DIR / ".approval", read_artifact(run / "state.json", "state")["stages"]
    if not stamp.is_file() or stamp.read_text(encoding="utf-8") != approve.said_rev(approved):
        return set()
    out = set()
    for owner in PUBLISHING:
        record, path = stages.get(owner, {}), pins.path(run / "work", owner)
        saved = (record.get("inputs") or {}).get(path.relative_to(run).as_posix())
        ended = record.get("status") in ("done", "skipped") or record.get("storyboard_missing")
        if ended and path.is_file() and saved == run_file_fp(run, {}, path, owner):
            out.add(owner)
    return out


def missing(
    ctx: Ctx, owner: str, approved: dict, expected: dict[str, str] | None = None, *, pending: bool = False,
    open_: list[dict] | None = None,
) -> list[str]:  # fmt: skip
    """Check one producer's files before releasing its consumers. Also used by the live view. ``pending``: a scan still has
    to say whether what an earlier one took out stays out. ``open_`` receives what the step cannot make by its own rule and
    nobody answered yet (``{id, key, why}``), which is otherwise missing like the rest."""
    if expected is None:
        expected = bind.items(approved)[owner]
    if not expected:
        return []
    label = next(iter(expected.values()))
    try:
        wanted = pins.asks(ctx, owner)
        bind.require({owner: expected}, {owner: wanted})
        off = owner in (ctx.p("stages.skip") or [])
        if off and owner == "cut":
            return [f"{label} is missing because {owner} is switched off."]
        path = ctx.work / pins.DONE / f"{owner}.json"
        rows = read_artifact(path, "followed")["rows"] if path.is_file() else []
        name = {"cut": "edl", "captions": "words_out", "spokentype": "type", "package": "meta"}.get(owner, owner)
        path = ctx.o(f"{name}.json") if owner in PUBLISHING else ctx.w(f"{name}.json")
        docs = {name: {} if off else read_artifact(path, name), "edits": dict(ctx.edits()), "run": ctx.outdir}
        if owner == "cut":
            docs["sentences"] = read_artifact(ctx.w("sentences.json"), "sentences")
        if owner == "captions" or docs["edits"].get("cut_words"):
            docs["trims"] = read_artifact(ctx.w("trims.json"), "trims") if ctx.w("trims.json").is_file() else {}
        if owner in ("graphics", "broll", "moves", "captions", "scenes", "spokentype"):
            docs["edl"] = read_artifact(ctx.w("edl.json"), "edl")
        edl = docs.get("edl", {"pieces": [], "fps": 1})
        words = read_artifact(ctx.w("words.json"), "words") if "edl" in docs else []
        clock = follow.Clock(edl["pieces"], words, float(edl.get("out_fps") or edl["fps"]))
        look = _Look(clock, docs, None, {}, approved, {"cut": [], owner: wanted}, Path(str(ctx.p("audio.music") or "")).name)
        look.asks_first = open_ is not None
        out, waited = [], []
        for a in wanted:
            if a["key"] not in expected:
                continue
            label = expected[a["key"]]
            state, why = _compare(look, owner, a, rows, off)
            if pending and why == follow_cut.PRIVATE:
                continue
            if state == "open":
                open_.append({"id": a["id"], "key": a["key"], "why": why})
                continue
            if why == pins.WAITED:
                waited.append(f"{label} {'are' if owner == 'spokentype' else 'is'} missing: {why}.")
                continue
            if state == "fault":
                tool = OWNERS.get(owner, "Rushes")
                if owner == "graphics":
                    tool = "HyperFrames" if "Node" in why or "HyperFrames" in why else "The drawing tool"
                    tool = a.get("plugin", {}).get("name") or docs[name].get("engine") or tool
                    tool = {"graphics/hyperframes": "HyperFrames", "graphics/cinetic": "Cinetic"}.get(tool, tool)
                are, it = ("are", "them") if owner == "spokentype" else ("is", "it")
                there = any(r["key"] == a["key"] and not r["why"] for r in rows)
                said = f"not as you approved {it}:" if there else f"missing. {tool} reported"
                out.append(f"{label} {are} {said} {why.rstrip('.')}.")
        if owner == "cut" and not out and not open_ and not pending:
            errors = look.order(look.words, rows)
            name = lambda e: f"Part {e['part']}" if e["part"] else "The cut"  # noqa: E731
            out = [f"{name(e)} is not as you approved it: {e['why']}." for e in errors]
        return out or waited
    except RushesError as e:
        if e.kind == "gate_failed":
            return [e.message]
    except (OSError, KeyError, ValueError, TypeError, IndexError):
        pass
    return [f"{label} is missing. The result from {owner} could not be read."]


def _found(what: str, why: str, part: dict | None = None, *, state: str = "fault", title: str = "", **key: str) -> dict:
    """One row of ``differences``."""
    own = {"part": part["n"], "id": part["id"]} if part else {"part": None, "id": ""}
    return {**own, **key, "title": title, "what": what, "state": state, "why": why}


def failed(approved: dict, why: str) -> dict:
    """A comparison that could not be made is never a pass."""
    problem = _found("Storyboard", why)
    return {"parts": len(approved["parts"]), "as_approved": 0, "faults": 1, "differences": [problem], "unsure": [],
            "looked_at": {}, "nearest": {}, "how": [], "text": why}  # fmt: skip


def match(
    approved: dict, docs: dict[str, Any], said: dict[str, list[dict] | None], film: Film | None, files: dict[str, Path | None],
    *, skipped: set[str] = frozenset(), own_music: str = "", inks: list[tuple[int, int, int]] = (),
) -> dict:  # fmt: skip
    """The result for ``out/qa.json``. ``docs``: artifacts by name; ``said``: each owner's record, None when there is none;
    ``files``: name -> file of what the storyboard shows; ``inks``: the colours of burned captions, none without them."""
    from . import approve  # noqa: PLC0415

    words = docs.get("words") or []
    try:
        expected = bind.items(approved)
        asks = bind.pins_of(approved, bind.fit(approved, words, docs["ingest"]), docs["ingest"])
    except RushesError as e:
        return failed(approved, e.message)
    errors = bind.assignment_errors(expected, docs.get("pins", asks))
    edl = docs["edl"]
    clock = follow.Clock(edl["pieces"], words, float(edl.get("out_fps") or edl["fps"]))
    look = _Look(clock, docs, film, files, approved, asks, own_music)
    found: list[dict] = []
    states = {key: "pending" for owner in expected.values() for key in owner}
    for owner in expected:
        off = owner in skipped
        by_key = {a["key"]: a for a in asks.get(owner, [])}
        keys = list(expected[owner])
        if "only" in by_key:
            keys.append("only")
        for key in keys:
            if key not in by_key:
                return failed(approved, f"{expected[owner][key]} has no assignment.")
            a = by_key[key]
            if key in errors:
                state, why = "fault", errors[key]
            elif owner not in OWNERS:
                continue  # publishing comes after QA (add_named)
            else:
                state, why = _compare(look, owner, a, said.get(owner) or [], off)
            if key in states:
                states[key] = "missing" if state == "fault" else "off" if key in look.off else "done"
            if state != "followed":
                part, kind = look.parts.get(a["id"]), a["key"].split("/")[-1].split(":")[0]
                title = part["title"] if part and owner != "cut" else ""
                found.append(_found(WHAT.get(kind) or WHOLE.get(kind, kind), why, part, state=state, title=title, key=a["key"]))
    for error in look.order(look.words, said.get("cut") or []):
        if "key" in error:
            states[error["key"]] = "missing"
        found.append(error)
    if fault := look.captioned(inks):
        return failed(approved, fault)
    found.sort(key=lambda d: (d["part"] is None, d["part"] or 0))
    n, good = len(look.parts), len(look.parts) - len({d["id"] for d in found if d["id"]})
    names = {key: name for own in expected.values() for key, name in own.items()}

    def line(d: dict) -> str:
        name = names.get(d.get("key"), "")
        if d["part"] and name.split(", ", 1)[-1] not in d["why"]:  # the reason does not say which thing it is about
            return approve._sentence(name, d["why"])
        return (f"Part {d['part']}" if d["part"] else d["what"]) + f": {d['why'].rstrip('.')}."

    lines = [line(d) for d in found]
    unsure = [u for u in look.unsure if u["key"] not in {d.get("key") for d in found}]
    text = f"Storyboard: {good} of {n} parts as approved." + "".join(f" {x}" for x in lines)
    if unsure:
        text += f" {len(unsure)} could not be told in the finished video."
    return {"parts": n, "as_approved": good, "items": len(states), "states": states, "faults": sum(d["state"] == "fault" for d in found), "differences": found, "unsure": unsure,
            **({"plugins": look.plugins} if look.plugins else {}),
            "looked_at": look.count, "nearest": look.nearest, "how": look.how(asks), "text": text}  # fmt: skip


def add_named(match: dict, run: Path, edits: dict, *, waits: bool = False) -> None:
    """Bring a ``storyboard_match`` that is shown up to date, in place: the title and the thumbnail of the finished run
    folder, and what was approved since, which nobody has checked yet. ``waits``: what was changed in Review since the
    thumbnails were made is still to be made."""
    from . import approve  # noqa: PLC0415

    approved = approve.load(run)
    if approved is None:
        return
    read = lambda rel, kind: read_artifact(run / rel, kind) if (run / rel).is_file() else None  # noqa: E731
    items = bind.items(approved)
    done = _finished(run, approved)
    docs = {"meta": read("out/meta.json", "meta"), "thumbnails": read("out/thumbnails.json", "thumbnails"), "edits": edits}
    look = _Look(follow.Clock([], [], 1), docs | {"run": run}, None, {}, approved, {"cut": []}, "")
    before, found, how = match.get("states", {}), [], []
    match["states"] = {key: before.get(key, "pending") for owner in items.values() for key in owner}
    for owner in PUBLISHING:
        if owner not in done or (waits and owner == "thumbnails"):
            continue
        rows = (read(f"work/{pins.DONE}/{owner}.json", "followed") or {}).get("rows") or []
        for a in (read(f"work/{pins.DIR}/{owner}.json", "pins") or {}).get("asks", []):
            verdict, why = _compare(look, owner, a, rows, False)
            match["states"][a["key"]] = "missing" if verdict == "fault" else "off" if a["key"] in look.off else "done"
            if verdict == "followed":
                how.append({"what": PUBLISHING[owner], "how": "compared in the files for publishing", "seen": True})
            else:
                found.append(_found(PUBLISHING[owner], why, state=verdict, key=a["key"]))
    match["items"] = len(match["states"])
    still = [d for d in match["differences"] if "/" not in d.get("key", "") or d["key"] in match["states"]]
    match["differences"] = [*still, *found]
    match["how"] = [*match.get("how", []), *how]
    match["faults"] = sum(d["state"] == "fault" for d in match["differences"])


class _Look:
    def __init__(  # noqa: PLR0913
        self, clock: follow.Clock, docs: dict, film: Film | None, files: dict, approved: dict, asks: dict, own: str
    ):  # fmt: skip
        self.clock, self.docs, self.film, self.files, self.own = clock, docs, film, files, own
        self.parts, self.asks = {p["id"]: p for p in approved["parts"]}, asks
        self.words = [a for a in asks["cut"] if a["key"].endswith("/words")]
        others = {i for a in self.words if not a.get("again") for i in a["words"]}
        self.front = next((a["id"] for a in self.words[:1] if a.get("again") and a["words"] and set(a["words"]) <= others), None)
        gone = set(docs.get("edl", {}).get("trimmed_words") or [])
        self.plays = clock.kept[False] - gone
        self.off: set[str] = set()
        # what a person said yes to, each with its reason: another reason is another question
        self.yes = {(u.get("key"), u["why"]) for u in approved.get("unsupported") or [] if u["accepted"]}
        self.asks_first = False  # whether somebody can still be asked; after the video is made it is a fault
        self.note: dict[str, str] = {}  # what a person changed in Review, or what was agreed
        self.count = {"sounds": 0, "pictures": 0, "cards": 0, "cameras": 0, "captions": 0}
        self.nearest: dict[str, dict] = {}
        self.unsure: list[dict] = []
        self.plugins: list[dict] = []
        self._points: dict[int, tuple] = {}
        self._drawn_by: dict[str, set[str]] = {}

    @cached_property
    def removed(self) -> set[int]:
        return follow_cut.removed_words(self.docs, self.clock.words)

    @cached_property
    def _chapters(self) -> dict[str, str]:
        asks = [a for a in self.asks["cut"] if "/chapter:" in a["key"]]
        of_word = {i: s["id"] for s in self.docs.get("sentences") or [] for i in range(s["w0"], s["w1"] + 1)}
        edits = self.docs.get("edits") or {}
        return follow_cut.chapters(asks, self.words, self.clock.words, self.plays, of_word, self.docs["edl"], edits)

    @cached_property
    def type_edits(self) -> dict[str, dict]:
        from ..stages import spokentype  # noqa: PLC0415

        return spokentype.changes(self.asks["spokentype"], self.docs.get("edits") or {})

    def at(self, ask: dict) -> list[tuple[float, float, int, int]]:
        return self.clock.stretches({**ask, "front": ask.get("front") or ask["id"] == self.front})

    def wrong(self, owner: str, ask: dict) -> str:
        """What was made that differs from the ask and from what a person changed since."""
        return getattr(self, f"_{owner}")(ask)

    def left_out(self, ask: dict, why: str) -> tuple[str, str]:
        """What its step cannot make by its own rule: noted, answered, or still to be asked (``open``)."""
        key = ask["key"]
        if key.split("/")[-1].split(":")[0] not in NOTED and (key, why) not in self.yes:
            return "open" if self.asks_first else "fault", why
        self.off.add(key)
        return "adjusted", why

    def _by_person(self, key: str, *, off: bool = False, why: str = "changed by you in Review") -> str:
        self.note[key] = why
        self.off.update([key] if off else [])
        return ""

    def _placed(self, owner: str, oid: str | None, clip: str | None) -> str:
        """Look at the drawing of one approved item: its file is there and has something in it, it is laid over the video, and
        the finished video was made with it. The same look for pictures, cards, data pictures and large words."""
        path = Path(self.docs.get("run", "")) / (clip or "")
        if not clip or not path.is_file() or not path.stat().st_size:
            return "its drawing could not be read"
        if oid not in self._laid(owner):
            return "its drawing was not laid over the video"
        if "master" in self.docs and oid not in (self.docs["master"].get("overlay_ids") or []):
            return "its drawing is missing from the finished video"
        return ""

    def _laid(self, owner: str) -> set[str]:
        if owner in self._drawn_by:
            return self._drawn_by[owner]
        path = Path(self.docs.get("run", "")) / "work" / overlays.DIR / f"{owner}.json"
        rows = read_artifact(path, "overlays")["overlays"] if path.is_file() else []
        self._drawn_by[owner] = {o["id"] for o in rows if o.get("clip")}
        return self._drawn_by[owner]

    # ------------------------------------------------------------------------------------------------- what is said
    def _cut(self, a: dict) -> str:
        edl = self.docs["edl"]
        edits = self.docs.get("edits") or {}
        if a["key"] in self._chapters:
            return self._by_person(a["key"], off=True, why=said) if (said := self._chapters[a["key"]]) else ""
        if a["key"] == "end":
            return ""
        front = a["id"] == self.front
        if front and (opening := edits.get("cold_open")) is not None:
            if opening == "off":
                return "the opening still plays" if self.clock.kept[True] else self._by_person(a["key"], off=True)
            if (edl.get("cold_open") or {}).get("sids") != [opening]:
                return "the opening does not match the edit"
            a = a | {"words": sorted(self.clock.kept[True])}
        elif set(a["sure"]) - (self.clock.kept[True] if front else self.plays) - self.removed:
            return "some of the approved words are missing"
        if not a["words"] and (why := follow_cut.missing_footage(a, edl, edits)):
            return why
        earlier = self.words[: self.words.index(a)] if a in self.words else []
        before = {i for b in earlier if b["id"] != self.front for i in b["words"]}
        if not front and before & set(a["sure"]):
            return "its words already play in another part"
        rows = self.at(a)
        if not rows:
            gone = not a["words"] or set(a["words"]) <= self.removed  # a person took out all of it
            return self._by_person(a["key"], off=True) if gone else "the part is not in the video"
        return self._heard(a, rows) if a["words"] else self._filmed(a, rows)

    def _heard(self, a: dict, rows: list) -> str:
        """The sound of the finished file where the part plays, against the recording."""
        if self.film is None:
            return ""
        fps, known, doubt = self.clock.fps, False, False
        for x, y, f0, f1 in rows:
            own = self.film.sounds_like(f0, f1, x)
            if own is None:
                continue
            sure = self._spoken(x, y) >= SPOKEN_S and y - x >= SURE_S
            if own >= SAME_SOUND or sure:
                self.count["sounds"] += 1
                self._near("sound", own, a)
            if own >= SAME_SOUND:
                known = True
                continue
            for b in self.words if sure else []:
                for u, v, _, _ in self.at(b) if b["id"] != a["id"] else []:
                    n = min(f1 - f0, round((v - u) * fps))
                    other = self.film.sounds_like(f0, f0 + n, u) if self._spoken(u, u + n / fps) >= SPOKEN_S else None
                    if other is not None and other >= SAME_SOUND:
                        return f"part {self.parts[b['id']]['n']} is heard there instead"
            if sure and own < NO_SOUND:
                return "something else is heard there than was recorded"
            doubt = True
        if doubt or (rows and not known):
            why = "its sound is too short, too quiet or too much covered to be recognised"
            self.doubt(a, "What is said", why)
        return ""

    def doubt(self, a: dict, what: str, why: str) -> None:
        """The finished file does not tell whether this is as approved."""
        p = self.parts[a["id"]]
        self.unsure.append({"part": p["n"], "id": a["id"], "key": a["key"], "title": p["title"], "what": what, "why": why})

    def _spoken(self, t0: float, t1: float) -> float:
        return sum(max(0.0, min(t1, w["t1"]) - max(t0, w["t0"])) for w in self.clock.words)

    def _near(self, what: str, value: float, a: dict) -> None:
        """Keep how close the nearest right part came to being taken for a wrong one."""
        if what not in self.nearest or value < self.nearest[what]["value"]:
            limit = {"sound": SAME_SOUND, "picture": KNOWN, "caption": INK}[what]
            self.nearest[what] = {"value": round(value, 2), "limit": limit, "part": self.parts[a["id"]]["n"]}

    def _filmed(self, a: dict, rows: list, *, recording: bool = False) -> str:
        """A part without words, by its picture: another part's picture there is a fault, one that was reframed is not. Two
        parts of one place are alike, so the part is known by which picture fits best, not by one that fits."""
        main = Path(str(self.docs.get("ingest", {}).get("main") or ""))
        if self.film is None or not rows:
            return ""
        if not main.is_file():
            return "the recording could not be read"
        _, _, f0, f1 = max(rows, key=lambda r: r[3] - r[2])
        f, over = (f0 + f1) // 2, self._over()
        if any(s["f0"] <= f < s["f1"] for s in over):
            self.doubt(a, "The picture", "another picture lies over it")
            return ""
        seen, own = self.film.frame(f), self._recorded(f)
        if seen is None or own is None:
            return "its picture could not be read"
        shown, there = details(seen), details(own)
        fits = spots(shown, there)[0]
        if recording and fits < SPOTS and len(there[0]) >= DETAIL:
            return "the recording you chose is missing from the finished picture"
        if fits < SPOTS and min(len(shown[0]), len(there[0])) < DETAIL:
            self.doubt(a, "The picture", "it has too little detail to be recognised")
            return ""
        self.count["pictures"] += 1
        best, who = 0, ""
        for b in self.words:
            for _, _, g0, g1 in self.at(b) if b["id"] != a["id"] and (fits < SPOTS or not b["words"]) else []:
                n = spots(shown, self._detail((g0 + g1) // 2))[0]
                if n > best:
                    best, who = n, f"part {self.parts[b['id']]['n']}"
        if fits >= KNOWN and fits >= best:
            return self._near("picture", fits, a) or ""
        if best >= SPOTS and best > CLEARLY * fits:
            return f"{who} is seen there instead"
        why = f"it looks too much like {who}" if fits >= SPOTS else "its picture was changed too much to be recognised"
        self.doubt(a, "The picture", why)
        return ""

    def _over(self) -> list[dict]:
        return [*((self.docs.get("broll") or {}).get("spans") or []), *((self.docs.get("graphics") or {}).get("cues") or [])]

    def _recorded(self, f: int) -> np.ndarray | None:
        """What the recording shows at output frame ``f`` (a held stretch: the frame it holds)."""
        ing = self.docs["ingest"]
        piece = next((p for p in self.clock.pieces if p["f0"] <= f < p["f1"]), None)
        if piece is None:
            return None
        return _still(Path(str(ing["main"])), source_s(piece, f, self.clock.fps) + video_offset_s(ing, "main"), None)

    def _detail(self, f: int) -> tuple:
        if f not in self._points:
            got = self._recorded(f)
            self._points[f] = ([], None) if got is None else details(got)
        return self._points[f]

    def captioned(self, inks: list) -> str:
        """Parts whose captions are not to be seen in the finished picture: one frame of the longest caption of each part.
        Only a failed read is a fault: light words cannot be told from a bright picture, nor thin ones from none."""
        cues = [c for c in ((self.docs.get("captions") or {}).get("placement") or {}).get("cues") or [] if c.get("box")]
        for a in self.words if self.film is not None and inks else []:
            rows, fps = self.at(a), self.clock.fps
            mine = [c for c in cues if any(c["t0"] * fps < f1 and f0 < c["t1"] * fps for _, _, f0, f1 in rows)]
            if not mine:
                if a["words"] and sum(self._spoken(x, y) for x, y, _, _ in rows) >= SPOKEN_S:
                    self.doubt(a, "The captions", "it has no captions")
                continue
            c = max(mine, key=lambda c: c["t1"] - c["t0"])
            seen = self.film.frame(int((c["t0"] + c["t1"]) / 2 * fps))
            if seen is None:
                return "The picture under the captions could not be read."
            share = _ink(seen, c["box"], inks)
            if share is None:
                continue
            self.count["captions"] += 1
            self._near("caption", share, a)
            if share < INK:
                self.doubt(a, "The captions", "its captions could not be seen in the picture")
        return ""

    def how(self, asks: dict[str, list[dict]]) -> list[dict]:
        """What was compared and in what, in plain words: ``{what, how, seen}``; ``seen``: in the finished file itself."""
        n, keys = self.count, {a["key"].split("/")[-1].split(":")[0] for rows in asks.values() for a in rows}
        plan = "compared in the plan of the edit, not in the finished video"
        plain = "too little to compare in the finished video, so only the plan of the edit was compared"
        rows = [("What is said", "sounds", "heard in the finished video", bool(self.words), plain)]
        rows += [("Extra pictures", "pictures", "seen in the finished video", bool({"picture", "numbers"} & keys), plain)]
        rows += [("Cards", "cards", "seen in the finished video", "card" in keys, plain)]
        rows += [("Camera moves", "cameras", "measured in the finished video", "camera" in keys, plain)]
        rows += [("Captions", "captions", "seen in the finished video", n["captions"] > 0, "")]
        out = [
            {"what": w, "how": f"{good} ({n[k]} {'place' if n[k] == 1 else 'places'})" if n[k] else bad, "seen": n[k] > 0}
            for w, k, good, there, bad in rows if there
        ]  # fmt: skip
        out += [{"what": w, "how": plan, "seen": False} for k, w in
                (("chapter", "Chapters"), ("type", "Large words"), ("join", "Dissolves"), ("spelling", "How names are written"), ("music", "Music"), ("sound", "The sound of the place")) if k in keys]  # fmt: skip
        return out

    def order(self, asks: list[dict], rows: list[dict]) -> list[dict]:
        """Parts that play before one they should follow, and words that are on no part."""
        ok = {r["key"] for r in rows if not r["why"]}
        out, last, before = [], -1, None
        for a in asks:
            place = self.at(a) if a["key"] in ok and a["id"] != self.front else []
            if not place:
                continue
            # the part before may run a moment into a stretch without words: that is not where it begins
            start = place[0][2] if a["words"] else max(place, key=lambda r: r[3] - r[2])[2]
            if start < last:
                why = f"it plays before part {before}, and it was approved after it"
                out.append(_found("The order", why, self.parts[a["id"]], key=a["key"]))
            else:
                last, before = start, self.parts[a["id"]]["n"]
        back = {i for r in rows for i in r.get("back", [])}  # words the person put back in Review
        extra = sorted(self.plays - back - {i for a in asks for i in a["words"]})
        middle = lambda w: (w["t0"] + w["t1"]) / 2  # noqa: E731
        spans = [s for a in asks for s in a["spans"]]
        if any(not any(s0 <= middle(self.clock.words[i]) < s1 for s0, s1 in spans) for i in extra):
            out.append(_found("What is said", "the video contains speech that is on no part of the storyboard"))
        return out

    # --------------------------------------------------------------------------------------------- what is laid over it
    @cached_property
    def _expected_pictures(self) -> tuple[dict[str, dict], dict[str, str], dict[str, str]]:
        """Rebuild every window together. A short gap can change either neighbour's timing."""
        asked = [a for a in self.asks["broll"] if a["key"] != "only"]
        frames = {n: x["frames"] for n, x in ((self.docs.get("broll") or {}).get("inserts") or {}).items()}
        edits = (self.docs.get("edits") or {}).get("broll") or []
        spans, wrong, by_person = follow.pictures(asked, self.clock, frames, edits, self.clock.gaps(), layout="", floor_s=0)
        return {s["ask"]: s for s in spans}, wrong, by_person

    def _broll(self, a: dict) -> str:
        spans = (self.docs.get("broll") or {}).get("spans") or []
        key = a["key"]
        if key == "only":
            known = {ask["key"] for ask in self.asks["broll"] if ask["key"] != "only"}
            more = [s["insert"] for s in spans if s.get("ask") not in known]
            return f"{more[0]} is shown and is not on the storyboard" if more else ""
        shown, wrong, by_person = self._expected_pictures
        want, name = shown.get(key), a["show"]["file"]
        mine = [s for s in spans if s.get("ask") == key]
        if key in wrong:
            return wrong[key]
        if key in by_person:
            self._by_person(key, off=not want, why=by_person[key])
        if not want:
            return f"{name} is still shown after you switched it off" if mine else ""
        if len(mine) != 1:
            return f"{name} is missing or repeated"
        s = mine[0]
        if s["insert"] != name or s.get("part") != a["id"]:
            return f"{name} is not shown here"
        if lost := self._placed("broll", s.get("overlay"), s.get("clip")):
            return lost
        if any(s.get(k) != want[k] for k in ("clip_f0", "clip_f1", "f0", "f1", "out0", "out1")):
            return f"{name} does not play at the approved time, for the approved length or from the approved place in the file"
        if want["layout"] and s.get("layout") != want["layout"]:
            stays = "is not" if want["layout"] == "screen+cam" else "is"
            return f"the speaker {stays} over {name}, which was approved the other way"
        for side, style in want["joins"].items():
            got = (s.get("joins") or {}).get(side)
            if style is not None and not want.get(f"join_{side}") and s.get("transition_s") != 0:
                if got != ("cut" if style in follow.HARD else style):
                    return f"the picture {'comes in' if side == 'in' else 'goes out'} with a {got}, not a {style}"
        return self._shown(a, s, name, self.files.get(name), still=a["show"]["still"])

    def _shown(self, a: dict, s: dict, name: str, path: Path | None, *, still: bool = False) -> str:
        """Compare the approved file inside this showing, at this showing's source offset."""
        if self.film is None:
            return ""
        fps = self.clock.fps
        if path is None or not Path(path).is_file():
            return f"{name} could not be read"
        most, clear = None, False  # clear: what was approved has enough detail to say no
        f0, n = int(s["f0"]), int(s["f1"]) - int(s["f0"])
        for share in (0.5, 0.25, 0.75):  # one clear look is enough: a flash or a fast move may spoil a frame
            seen = self.film.frame(f0 + round(n * share))
            there = _still(path, None if still else (s.get("clip_f0", 0) + round(n * share)) / fps, None)
            page = (s.get("picture") or {}).get("page")
            if there is not None and page and round(n * share) >= page["still"]:  # it went to the part that was chosen
                x, y, w, h = (round(v) for v in page["end"])
                there = there[max(0, y) : y + h, max(0, x) : x + w]
            if seen is None or there is None:
                continue
            own = details(there)
            most, clear = max(most or 0, spots(details(seen), own)[0]), clear or len(own[0]) >= DETAIL
            if most >= KNOWN:
                break
        self.count["pictures"] += most is not None
        if most is None:
            return f"the picture of {name} could not be read"
        if most < SPOTS and clear:
            return f"the finished video does not show {name} there"
        if most >= KNOWN:
            self._near("picture", most, a)
        else:
            self.doubt(a, "The picture", f"{name} could not be recognised: it has too little detail or was changed too much")
        return ""

    def _scenes(self, a: dict) -> str:
        request = a["request"]
        data = request["scene"]["data"]
        mine = [s for s in (self.docs.get("scenes") or {}).get("scenes", []) if s.get("ask") == a["key"]]
        if len(mine) != 1:
            return f"the drawing of {data['file']} is missing or repeated"
        scene = mine[0]
        table = scene.get("table") or {}
        same = table.get("sha256") and table["sha256"] == data.get("sha256", table["sha256"])
        if not same or scene["scene"] != request["scene"] or Path(table.get("file", "")).name != data["file"]:
            return "the drawing or its table changed"
        rows = self.at(a)
        there = request["t"] - 0.03 <= scene["t"] <= request.get("until", request["t"]) + 0.03
        if not rows or not there or abs(scene["f0"] - self.clock.frame(rows, scene["t"])) > 1:
            return "the data picture does not play on the approved words"
        clip = Path(self.docs["run"]) / scene["clip"]
        return self._placed("scenes", scene["id"], scene["clip"]) or self._shown(a, scene, f"the {data['kind']}", clip)

    def _spokentype(self, a: dict) -> str:
        """The large words say what was approved, or what Review made of it, at their word, in a drawing that is there."""
        doc, edit = self.docs.get("type") or {}, self.type_edits.get(a["key"], {})
        shown = [g for g in doc.get("groups") or [] if g["id"] == a["key"]]
        if edit:
            self._by_person(a["key"], off=bool(edit.get("off")))
        if edit.get("off"):
            return "the large words you turned off are still shown" if shown else ""
        if len(shown) != 1:
            return "the large words are missing or repeated"
        g = shown[0]
        said = " ".join(w["text"] for w in g["words"])
        if text := edit.get("text") or a["edit"].get("text"):
            same = _letters(said) == _letters(text)
        else:  # the full transcript may write a word in its own way
            wanted = " ".join(w["text"] for w in a["shown"]["words"])
            heard = " ".join(w["w"] for w in self.clock.words[g["w0"] : g["w1"] + 1])
            known = {bind.norm(w) for w in f"{wanted} {heard}".split()}
            same = {bind.norm(w) for w in said.split()} <= known | {""} and ("words" in edit or bind.alike(said, wanted))
        if not same:
            return f'the large words say "{said}"'
        fps, rows = self.clock.fps, self.at(a)
        late = g["f0"] / fps - self.clock.frame(rows, a["at"]) / fps if rows else math.inf
        shift = edit.get("shift", a["edit"].get("shift", 0.0))  # as far as the words beside it leave room
        if not min(shift, 0) - START_S - 1 / fps <= late <= max(shift, 0) + START_S + 1 / fps:
            return "the large words do not come at their word"
        holds = lambda s: s["id"] == g["scene"] and s["f0"] <= g["f0"] < g["f1"] <= s["f1"]  # noqa: E731
        scene = next(filter(holds, doc.get("scenes") or []), {})
        return self._placed("spokentype", scene.get("id"), scene.get("clip"))

    @cached_property
    def cards(self) -> dict[str, dict]:
        from ..stages.graphics import board_cards

        edits = (self.docs.get("edits") or {}).get("graphics") or []
        plan = board_cards(self.asks["graphics"], self.clock, self.docs["edl"], edits)
        return {card["key"]: card for group in plan.values() for card in group}

    def _graphics(self, a: dict) -> str:
        cues = (self.docs.get("graphics") or {}).get("cues") or []
        if a.get("plugin"):
            return self._plugin(a)
        if a["key"] == "only":
            more = [(c.get("params") or {}).get("title", "") for c in cues if not c.get("ask") and _profiles_own(c)]
            return f'the card "{more[0]}" is shown and is not on the storyboard' if more else ""
        mine = [c for c in cues if c.get("ask") == a["key"]]
        edit = (card := self.cards[a["key"]])["edit"]
        hidden = bool(edit.get("hide"))
        if edit:
            self._by_person(a["key"], off=hidden, why=f"you {'hid' if hidden else 'changed'} the card in Review")
        if hidden:
            return "the hidden card is still shown" if mine else ""
        if len(mine) != 1:
            return f'the card "{a["text"]}" is missing or repeated'
        cue = mine[0]
        params = {"title": a["text"], "subtitle": a["sub"], **(edit.get("params") or {})}
        for name in ("title", "subtitle"):
            got = (cue.get("params") or {}).get(name) or ""
            if got != params[name]:
                return f'the card says "{got}", not "{params[name]}"'
        fps = self.clock.fps
        if wrong := self._timed(cue):
            return wrong
        if a["kind"] != "end-card":
            at = edit.get("time", card["t"])
            if at is None:
                return "the part for the card is missing"
            off = (cue["f0"] - (cue.get("auto_trim") or {}).get("head_frames", 0)) / fps - at
            aside = cue.get("text_trimmed") and off > 0  # it waits until the text under it is gone, as the taste has it
            if abs(off) > (0 if "time" in edit else START_S) + 1 / fps and not aside:
                return f'the card "{params["title"]}" comes {off:+.1f} s from its word'
        return self._drawn(a, cue)

    def _timed(self, cue: dict) -> str:
        apart = any(f"out{i}" in cue and abs(cue[f"out{i}"] * self.clock.fps - cue[f"f{i}"]) > 0.5 for i in (0, 1))
        return "the drawing and the compositor disagree about when it plays" if apart else ""

    def _plugin(self, a: dict) -> str:
        """Check the agreed recording or the drawing that actually made it into the master."""
        choice, doc, part = a["plugin"], self.docs.get("graphics") or {}, self.parts[a["id"]]
        mine = lambda name: [r for r in doc.get(name) or [] if r.get("ask") == a["key"]]  # noqa: E731
        entries, cues, skips = mine("plugins"), mine("cues"), mine("skipped")
        row = {"ask": a["key"], "part": part["n"], "title": part["title"], "suggested": choice["id"], "licence": "", "used": "", "why": "",
               **{k: choice[k] for k in ("reason", "references", "reference_state")}, "comparison": "Could not tell", "similarity": None}  # fmt: skip
        self.plugins.append(row)
        if self.docs.get("plugin_intact") is False:
            row["why"] = "The original plugin receipt or drawing is missing or changed."
            return row["why"]
        if len(entries) != 1 or any(entries[0].get(k) != row[k] for k in ("suggested", "reason", "references")):
            return "the plugin choice or its references are missing or changed"
        row.update(entries[0])
        rows = self.at(a)
        if not rows:
            return "the approved words for the plugin are missing"
        fps = self.clock.fps
        requested = self.clock.frame(rows, a["at"]) if a["at"] is not None else rows[0][2]
        end = min(self.clock.pieces[-1]["f1"], requested + round(choice["duration"] * fps))
        if row["used"] == "recording":
            said = [(s.get("fallback"), s.get("reason")) for s in skips]
            if choice["fallback"] != "recording" or cues or not row["why"] or said != [("recording", row["why"])]:
                return "the recording replaced the approved drawing without agreement or a reason"
            self.note[a["key"]] = f"{row['why']} Kept the recording as agreed."
            # Look at the approved interval even if the scene has another, longer stretch of speech.
            if end <= requested:
                return "the recording you chose is missing from the finished picture"
            master = self.docs.get("master") or {}
            known = {c["id"] for c in doc.get("cues") or []}
            for oid, read in (master.get("overlay_proof") or {}).items():
                if oid not in known and read["out0"] * fps < end and requested < read["out1"] * fps:
                    return "the finished video shows an unexplained drawing over the recording"
            before = self.count["pictures"], len(self.unsure)
            if wrong := self._filmed(a, [(0.0, 0.0, requested, end)], recording=True):
                row["comparison"] = "Different"
            elif self.count["pictures"] > before[0] and len(self.unsure) == before[1]:
                row["comparison"] = "Recording"
            return wrong
        if len(cues) != 1 or skips:
            return "the approved drawing is missing or was replaced without agreement"
        cue = cues[0]
        master = self.docs.get("master", {}) if self.film is not None else self.docs.get("master")
        if problem := plugin_proof.choice_problem(choice, row, cue, master):
            return problem
        start, n, trim = cue["f0"], cue["frames"], cue.get("auto_trim") or {}
        if abs(start - trim.get("head_frames", 0) - requested) > START_S * fps + 1:
            return "the drawing does not start at its approved words"
        if abs(cue["receipt"]["frames"] - (end - requested)) > 1:
            return "the drawing has a different duration from the approved one"
        if wrong := self._timed(cue):
            return wrong
        row.update({"version": cue["version"], "f0": start, "f1": cue["f1"]})
        if self.film is None:
            return ""
        errors = [self.unlike(self.film.frame(start + f), cue, f / fps) for f in sorted({n // 2, (3 * n) // 4})]
        if None in errors:
            return "the approved drawing could not be read in the finished video"
        self.count["cards"] += 1
        row["similarity"] = round(1 - max(errors) / 255, 3)
        if max(errors) > 2 * FAR:
            row["comparison"] = "Different"
            return "the finished video does not show the approved drawing"
        row["comparison"] = "Visible"
        return ""

    def _drawn(self, a: dict, cue: dict) -> str:
        """The card's own drawing against the finished frame, where it covers the picture."""
        if (wrong := self._placed("graphics", cue.get("id"), cue.get("clip"))) or self.film is None:
            return wrong
        f = (int(cue["f0"]) + int(cue["f1"])) // 2
        off = self.unlike(self.film.frame(f), cue, (f - int(cue["f0"])) / self.clock.fps)
        if off is None:
            return f'the card "{a["text"]}" could not be read in the finished video'
        self.count["cards"] += 1
        return f'the finished video does not show the card "{a["text"]}"' if off > 2 * FAR else ""

    @staticmethod
    def unlike(seen: np.ndarray | None, cue: dict, t: float) -> float | None:
        """How far (8-bit levels) a frame is from the card's own drawing ``t`` seconds in, where the card is solid."""
        card = _still(Path(str(cue["clip"])), t, None, "RGBA")
        if seen is None or card is None:
            return None
        h, w = seen.shape[:2]
        b = cue["box"]
        x, y = round(b["x"] * w), round(b["y"] * h)
        part = seen[y : y + max(1, round(b["h"] * h)), x : x + max(1, round(b["w"] * w))]
        if part.shape[:2] != card.shape[:2]:
            from PIL import Image  # noqa: PLC0415

            small = Image.fromarray(card.astype(np.uint8)).resize((part.shape[1], part.shape[0]), Image.Resampling.BILINEAR)
            card = np.asarray(small).astype(np.float32)
        solid = card[..., 3] > 200
        if solid.sum() < 50:
            return None
        expected = card[..., :3][solid]
        error = np.abs(part[solid] - expected).mean(axis=1)
        whole = float(np.median(error))
        # The panel is often most of the opaque area. Compare the contrasting letters as well,
        # or a panel with the title completely painted out would still look right.
        ink = np.abs(expected - np.median(expected, axis=0)).mean(axis=1) > 3 * FAR
        return max(whole, float(np.median(error[ink]))) if ink.sum() >= 50 else whole

    # ------------------------------------------------------------------------------------ camera, names, music, joins
    @cached_property
    def _move_edits(self) -> list[dict]:
        from ..picture import review_moves as moves  # noqa: PLC0415

        by = lambda end: [a for a in self.asks["moves"] if a["key"].endswith(end)]  # noqa: E731
        spots = {"push-in": follow.pushes(by("/camera"), self.clock), "dissolve": follow.dissolves(by("/join"), self.clock)}
        return moves.name_edits((self.docs.get("edits") or {}).get("moves") or [], spots, self.clock.pieces)

    def _moves(self, a: dict) -> str:
        from ..picture import review_moves as moves  # noqa: PLC0415

        doc, rows = self.docs.get("moves") or {}, self.at(a)
        key = a["key"]
        edits = self._move_edits
        kind = "push-in" if key.endswith("/camera") else "dissolve"
        mine = [m for m in doc.get("moves" if kind == "push-in" else "dissolves") or [] if m.get("ask") == key]
        edit = {} if key.endswith("/still") else next((e for e in edits if e.get("ask") == key), {})
        if not mine and (edit.get("hide") or (kind == "push-in" and edit.get("scale") == 1)):
            return self._by_person(key, off=True, why="you took it out in Review")
        if kind == "push-in":
            near = [m for m in mine if moves.shows_push(m, edits)
                    and any(m["f0"] < f1 and f0 < m["f1"] for _, _, f0, f1 in rows)]  # fmt: skip
            for m in near if edits else []:
                if not (edit := moves.move_edit(edits, key, kind, m["src0"])):
                    continue
                cap = moves.scale_cap(doc["headroom"], doc["max_upscale"], doc["over_headroom"])
                up = next((q["scale0"] for q in doc["moves"] if q.get("close") and q["f0"] == m["f1"]), float("inf"))
                expected = dict(m)
                moves.reframe(expected, edit, min(cap, up - doc.get("min_cut_step", 0)), doc["headroom"])
                if edit.get("hide") or any(expected[k] != m[k] for k in ("scale1", "centre")):
                    return "the camera framing does not match Review"
            return self._moved_in(a, near) if near else "the camera does not move in"
        if a["key"].endswith("/still"):
            move = [
                m for m in doc.get("moves") or []
                if m["kind"] not in ("cut-cover", "dissolve") and abs(float(m["scale1"]) - float(m["scale0"])) > 1e-6
                and any(min(m["f1"], f1) - max(m["f0"], f0) > (m["f1"] - m["f0"]) / 2 for _, _, f0, f1 in rows)
            ]  # fmt: skip
            return "the camera moves in there" if move else ""
        start = self.at(a["next"])
        at = {int(d["f"]) for d in mine if not moves.move_edit(edits, key, kind, d["src0"]).get("hide")}
        return "" if start and any(abs(start[0][2] - f) <= 1 for f in at) else "there is no dissolve"

    def _moved_in(self, a: dict, moves: list[dict]) -> str:
        """The approved move in the finished picture: the recording is larger at its end than at its start."""
        main = Path(str(self.docs.get("ingest", {}).get("main") or ""))
        if self.film is None:
            return ""
        if not main.is_file():
            return "the recording could not be read"
        over = self._over()
        add = video_offset_s(self.docs["ingest"], "main")
        for m in moves:
            ends = (int(m["f0"]), int(m["f1"]) - 1)
            size = growth(self.film, main, self.clock.pieces, over, add, ends)
            if size is None or float(m["scale1"]) / float(m["scale0"]) - 1 < GROWS:
                continue  # too little detail, or too small a move, to measure
            self.count["cameras"] += 1
            if size - 1 < MOVED * (float(m["scale1"]) / float(m["scale0"]) - 1):
                return "the camera does not move in there in the finished video"
        return ""

    @cached_property
    def _caption_words(self) -> tuple[list[list], list[int]]:
        """The caption words of the finished cut before any name was written, on the clock of ``words_out.json``."""
        from ..stages.captions import caption_stream  # noqa: PLC0415

        items = (self.docs.get("trims") or {}).get("items") or []
        return caption_stream(self.clock.words, self.docs["edl"], items, names=self.asks["captions"])[:2]

    def _captions(self, a: dict) -> str:
        """The caption where this name is heard says it as approved. Where the name could not be told, its words stay."""
        if not a["indices"]:
            return ""
        ow, src = self._caption_words
        at = [ow[k] for k in follow.occurrence(ow, src, a, self.docs["edl"])]
        if not at:
            return ""  # its words are not in the video
        lo, hi = at[0][0], at[-1][1]
        over = lambda w: min(w[1], hi) - max(w[0], lo) > min(w[1] - w[0], hi - lo) / 2  # noqa: E731
        whole = " ".join(w[2] for w in self.docs.get("words_out") or [] if over(w))
        shown = whole.strip(bind.PUNCTUATION)
        same = shown == a["write"].strip(bind.PUNCTUATION) and a["write"] in whole
        return "" if same else f'the captions say "{shown}", not "{a["write"]}"'

    def _audio(self, a: dict) -> str:
        return follow.sound(a, self.docs.get("audio") or {}, self.own)

    # ------------------------------------------------------------------------------------------------- for publishing
    def _package(self, a: dict) -> str:
        got = str(((self.docs.get("meta") or {}).get("snippet") or {}).get("title") or "")
        return "" if got.casefold() == a["title"].casefold() else f'it is "{got}", not "{a["title"]}"'

    def _thumbnails(self, a: dict) -> str:
        """Look at the JPEG that shows the approved moment, or the one chosen in Review since."""
        from PIL import Image  # noqa: PLC0415

        from ..made_facts import sha256_of  # noqa: PLC0415

        chosen = ((self.docs.get("edits") or {}).get("thumbnail") or {}).get("frame")
        at = a["at"] if chosen is None else chosen
        run, rows = Path(self.docs["run"]), self.docs.get("thumbnails") or []
        said = run / "work" / pins.DONE / "thumbnails.json"
        row = read_artifact(said, "followed")["rows"][0] if said.is_file() else {}
        facts = run / "work/analysis.json"
        looked = (read_artifact(facts, "analysis") if facts.is_file() else {}).get("rushes") or {}
        shift = float((looked.get(row.get("role", "main")) or {}).get("offset") or 0.0)
        shows = lambda t: at is not None and t.get("source_t") is not None and abs(t["source_t"] - float(at) - shift) < 0.1  # noqa: E731
        item = next(filter(shows, rows), None)
        if item is None:
            return "no thumbnail shows that moment" if rows else "Rushes made no thumbnail"
        if chosen is not None:
            self._by_person(a["key"])
        path = Path(item.get("file") or "")
        try:
            with Image.open(path, formats=["JPEG"]) as image:
                if image.size != tuple(row.get("size", ())):
                    return f"{path.name} has the wrong size"
                image.load()
            return f"{path.name} changed after it was made" if sha256_of(path) != item.get("sha256") else ""
        except (OSError, ValueError):
            return f"{path.name or 'the JPEG'} could not be read"


def _letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _ink(seen: np.ndarray, box: list[float], inks: list) -> float | None:
    """The share of a caption's box in one of its colours, or None when most of the box has it anyway."""
    h, w = seen.shape[:2]
    x, y = round(box[0] * w), round(box[1] * h)
    part = seen[max(0, y) : y + max(1, round(box[3] * h)), max(0, x) : x + max(1, round(box[2] * w))]
    if not part.size:
        return None
    share = max(float((np.abs(part - np.float32(c)).max(axis=2) < 48).mean()) for c in inks)
    return None if share > 0.8 else share


def _profiles_own(cue: dict) -> bool:
    """A card the profile would have added: not one the person placed (edits.json), nor an end screen for links."""
    why, card = str(cue.get("reason") or ""), cue.get("kind") in ("title-card", "end-card")
    return (card and why in ("start", "after the cold open", "end")) or why.startswith("callout ")
