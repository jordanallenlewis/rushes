"""Does the finished video show the storyboard that was approved? (``storyboard_match``, #849)

What every step says it did (``work/followed/<step>.json``) is where a reason may stand; it is not what is believed.
The asks are worked out again from the approval and the full words, the finished edit list, pictures, cards, moves and
captions are compared with them, and the finished file is looked at and listened to: the sound of every part against the
recording, a frame inside every picture against the file that was approved, every card against its own drawing.

A difference with a reason is a note. One without is a fault, and so is a step that says nothing. What the finished file
does not show clearly enough (short, silent, plain or much alike) is "could not tell": it is shown and never stops a video,
because a good video that is stopped is worse than a doubt that is shown.

Invariants:
- A part the finished video ignores is found, whatever the step says. Test: tests/test_storyboard_check.py::test_an_ignored_part_is_found
- Another file, a missing card and a swapped order are found in the finished file. Test: tests/test_storyboard_check.py::test_the_finished_file_is_looked_at
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .. import holds, plugin_proof, sdr
from ..broll import FLASH_S
from ..timeline import video_offset_s
from ..trims import envelope
from . import bind, follow

OWNERS = {"cut": "The cut", "broll": "The extra pictures", "graphics": "The cards", "moves": "The camera", "captions": "The captions",
          "audio": "The sound", "spokentype": "The large words"}  # fmt: skip
STAGE = {"cut": "scan"}  # the step that writes the record of an owner, where it has another name
WHOLE = {"chapters": "Chapters", "end": "The room for the end card", "only": "What else is shown", "spelling": "Names",
         "music": "Music", "sound": "Music and the sound of the place"}  # fmt: skip
WHAT = {
    "words": "What is said",
    "picture": "The picture",
    "join": "The dissolve",
    "camera": "The camera",
    "still": "The camera",
    "card": "The card",
    "plugin": "The plugin",
}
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


def _starts(span: dict, want: dict, fps: float) -> float:
    """The second of its file a picture has to play from: as approved, or a moment earlier where it ends with its file and
    its part plays a little longer than was thought (``follow.pictures``)."""
    got = int(span.get("clip_f0") or 0)
    ends = got + int(span["f1"]) - int(span["f0"]) >= int(span.get("clip_f1") or 1e9) - 1
    return got / fps if ends and 0 < want["from"] - got / fps <= follow.HOLD_SLACK_S + FLASH_S + 1 / fps else want["from"]


def _still(path: Path, t: float | None, size: tuple[int, int] | None) -> np.ndarray | None:
    """The picture of ``path`` at ``t`` (None: a still image) as RGB."""
    seek = [] if t is None else ["-ss", f"{max(0.0, t - EARLY_S):.6f}"]
    vf = ([f"scale={size[0]}:{size[1]}"] if size else []) + ([plain] if (plain := sdr.filters(path)) else [])
    scale = ["-vf", ",".join(vf)] if vf else []
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        *seek,
        "-i",
        str(path),
        "-frames:v",
        "1",
        *scale,
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "-",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=False).stdout
    if not raw:
        return None
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGB")).astype(np.float32)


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
            return None
        n, k = spots(details(seen), details(own))
        if n < 4 * SPOTS:
            return None
        size.append(k)
    return size[1] / size[0]


def match(
    approved: dict, docs: dict[str, Any], said: dict[str, list[dict] | None], film: Film | None, files: dict[str, Path | None],
    *, skipped: set[str] = frozenset(), own_music: str = "", inks: list[tuple[int, int, int]] = (),
) -> dict:  # fmt: skip
    """The result for ``out/qa.json``. ``docs``: artifacts by name; ``said``: each owner's record, None when there is none;
    ``files``: name -> file of what the storyboard shows; ``inks``: the colours of burned captions, none without them."""
    words = docs.get("words") or []
    asks = bind.pins_of(approved, bind.fit(approved, words, docs["ingest"]), docs["ingest"])
    asks = {k: v for k, v in asks.items() if k in OWNERS}  # the title and the thumbnail are made after this check: ``named``
    parts = {p["id"]: p for p in approved["parts"]}
    edl = docs["edl"]
    clock = follow.Clock(edl["pieces"], words, float(edl.get("out_fps") or edl["fps"]))
    look = _Look(clock, docs, film, files, parts, asks, own_music)
    found: list[dict] = []
    for owner, wanted in asks.items():
        rows = {r["key"]: r for r in said.get(owner) or []}
        off = STAGE.get(owner, owner) in skipped or owner in skipped
        for a in wanted:
            row = rows.get(a["key"])
            if off and a.get("plugin"):
                state, why = "fault", "graphics was switched off after the plugin was approved"
            elif off:
                state, why = "not_possible", "this step is switched off in the taste (stages.skip)"
            elif row is None:
                state, why = "fault", f"{OWNERS[owner]} says nothing about it, so the storyboard was not followed here"
            else:
                state, why = row["state"], row["why"]
                wrong = look.wrong(owner, a, state)
                if wrong:
                    state, why = "fault", wrong
                elif state != "followed" and not why:
                    state, why = "fault", "it is not as approved and no reason was given"
            if state != "followed":
                part = parts.get(a["id"])
                kind = a["key"].split("/")[-1].rstrip("0123456789")
                found.append(
                    {"part": part["n"] if part else None, "id": a["id"], "title": part["title"] if part else "",
                     "what": WHAT.get(kind) or WHOLE.get(kind, kind), "state": state, "why": why}
                )  # fmt: skip
    found += look.order([a for a in asks["cut"] if a["key"].endswith("/words")], said.get("cut") or [])
    look.captioned(inks)
    found.sort(key=lambda d: (d["part"] is None, d["part"] or 0))
    n, good = len(parts), len(parts) - len({d["id"] for d in found if d["id"]})
    lines = [(f"Part {d['part']}" if d["part"] else d["what"]) + f": {d['why'].rstrip('.')}." for d in found]
    unsure = [u for u in look.unsure if u["id"] not in {d["id"] for d in found}]
    text = f"Storyboard: {good} of {n} parts as approved." + "".join(f" {x}" for x in lines)
    if unsure:
        text += f" {len(unsure)} could not be told in the finished video."
    return {"parts": n, "as_approved": good, "faults": sum(d["state"] == "fault" for d in found), "differences": found, "unsure": unsure,
            **({"plugins": look.plugins} if look.plugins else {}),
            "looked_at": look.count, "nearest": look.nearest, "how": look.how(asks), "text": text}  # fmt: skip


def named(approved: dict, meta: dict | None, thumbs: list[dict] | None, said: dict[str, list[dict] | None]) -> dict:
    """The approved title and thumbnail idea against ``out/meta.json`` and ``out/thumbnails.json``, which are written after
    the video is checked: ``{differences, how}`` in the words of ``match``. Nothing is said of a file not made yet."""
    out: dict[str, list[dict]] = {"differences": [], "how": []}

    def add(what: str, owner: str, wrong: str) -> None:
        row = next(iter(said.get(owner) or []), None)
        state, why = (row["state"], row["why"]) if row else ("fault", "nothing was recorded about it")
        if state == "followed" and wrong:
            state, why = "fault", wrong
        if state == "followed":
            out["how"].append({"what": what, "how": "compared in the files for publishing", "seen": True})
        else:
            out["differences"].append({"part": None, "id": "", "title": "", "what": what, "state": state, "why": why})

    if approved["title"] and meta:
        got = str((meta.get("snippet") or {}).get("title") or "")
        same = got.casefold() == approved["title"].casefold()
        add("The title", "package", "" if same else f'it is "{got}", not "{approved["title"]}"')
    if approved.get("thumbnail") and thumbs is not None:
        row = next(iter(said.get("thumbnails") or []), {})
        if not thumbs:
            why = row.get("why") or "Rushes made no thumbnail"
            out["how"].append({"what": "The thumbnail idea", "how": why.rstrip(".") + ".", "seen": False})
            return out
        shown = [i.get("source_t") for i in thumbs]
        there = row.get("source_t") is not None and any(t is not None and abs(t - row["source_t"]) < 0.1 for t in shown)
        add("The thumbnail idea", "thumbnails", "" if there else "no thumbnail shows that moment")
    return out


def add_named(match: dict, run: Path) -> None:
    """Add what ``named`` finds in the finished run folder to a ``storyboard_match`` that is shown, in place."""
    from ..artifacts import read_artifact  # noqa: PLC0415
    from . import approve, pins  # noqa: PLC0415

    approved = approve.load(run)
    if approved is None:
        return
    read = lambda rel, kind: read_artifact(run / rel, kind) if (run / rel).is_file() else None  # noqa: E731
    said = {n: (read(f"work/{pins.DONE}/{n}.json", "followed") or {}).get("rows") for n in ("package", "thumbnails")}
    more = named(approved, read("out/meta.json", "meta"), read("out/thumbnails.json", "thumbnails"), said)
    match["differences"] = [*match["differences"], *more["differences"]]
    match["how"] = [*match.get("how", []), *more["how"]]
    match["faults"] += sum(d["state"] == "fault" for d in more["differences"])


class _Look:
    def __init__(  # noqa: PLR0913
        self, clock: follow.Clock, docs: dict, film: Film | None, files: dict, parts: dict, asks: dict, own: str
    ):  # fmt: skip
        self.clock, self.docs, self.film, self.files, self.own = clock, docs, film, files, own
        self.parts = parts
        self.words = [a for a in asks["cut"] if a["key"].endswith("/words")]
        others = {i for a in self.words if not a.get("again") for i in a["words"]}
        self.front = next((a["id"] for a in self.words[:1] if a.get("again") and a["words"] and set(a["words"]) <= others), None)
        gone = set(docs["edl"].get("trimmed_words") or [])
        body = [p for p in clock.pieces if not p.get("cold_open")]
        self.plays = {w["i"] for w in clock.words if w["i"] not in gone and _inside(body, (w["t0"] + w["t1"]) / 2)}
        self.count = {"sounds": 0, "pictures": 0, "cards": 0, "cameras": 0, "captions": 0}
        self.nearest: dict[str, dict] = {}
        self.unsure: list[dict] = []
        self.plugins: list[dict] = []
        self._points: dict[int, tuple] = {}

    def at(self, ask: dict) -> list[tuple[float, float, int, int]]:
        return self.clock.stretches({**ask, "front": ask["id"] == self.front})

    def wrong(self, owner: str, ask: dict, state: str) -> str:
        """What the finished video shows that differs from the ask, where the step says it followed it."""
        fn = getattr(self, f"_{owner}")
        return fn(ask, state)

    # ------------------------------------------------------------------------------------------------- what is said
    def _cut(self, a: dict, state: str) -> str:
        edl = self.docs["edl"]
        if a["key"] == "chapters":
            want = [c["title"] for c in a["chapters"]]
            got = [c["title"] for c in edl.get("chapters") or []]
            return (
                ""
                if state != "followed" or got == want
                else f"the chapters are {', '.join(got) or 'missing'}, not {', '.join(want)}"
            )
        if a["key"] == "end":
            return ""
        rows = self.at(a)
        if state == "followed":
            if not rows:
                return "the part is not in the video"
            lost = [i for i in a["sure"] if i not in self.plays] if a["id"] != self.front else []
            if lost:
                return f'"{" ".join(self.clock.words[i]["w"] for i in lost[:6])}" is missing'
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
        self.unsure.append({"part": p["n"], "id": a["id"], "title": p["title"], "what": what, "why": why})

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
        main = Path(str(self.docs["ingest"].get("main") or ""))
        if self.film is None or not rows or not main.is_file():
            return ""
        _, _, f0, f1 = max(rows, key=lambda r: r[3] - r[2])
        f, over = (f0 + f1) // 2, self._over()
        if any(s["f0"] <= f < s["f1"] for s in over):
            self.doubt(a, "The picture", "another picture lies over it")
            return ""
        seen, own = self.film.frame(f), self._recorded(f)
        if seen is None or own is None:
            self.doubt(a, "The picture", "its picture could not be read")
            return ""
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
            self._near("picture", fits, a)
        elif best >= SPOTS and best > CLEARLY * fits:
            return f"{who} is seen there instead"
        else:
            self.doubt(
                a,
                "The picture",
                f"it looks too much like {who}" if fits >= SPOTS else "its picture was changed too much to be recognised",
            )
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

    def captioned(self, inks: list) -> None:
        """Parts whose captions are not to be seen in the finished picture: one frame of the longest caption of each part.
        Never a fault: words in a light colour cannot be told from a bright picture, nor thin ones from none."""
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
            share = None if seen is None else _ink(seen, c["box"], inks)
            if share is None:
                continue
            self.count["captions"] += 1
            self._near("caption", share, a)
            if share < INK:
                self.doubt(a, "The captions", "its captions could not be seen in the picture")

    def how(self, asks: dict[str, list[dict]]) -> list[dict]:
        """What was compared and in what, in plain words: ``{what, how, seen}``; ``seen``: in the finished file itself."""
        n, keys = self.count, {a["key"].split("/")[-1].rstrip("0123456789") for rows in asks.values() for a in rows}
        plan = "compared in the plan of the edit, not in the finished video"
        plain = "too little to compare in the finished video, so only the plan of the edit was compared"
        rows = [("What is said", "sounds", "heard in the finished video", bool(self.words), plain)]
        rows += [("Extra pictures", "pictures", "seen in the finished video", "picture" in keys, plain)]
        rows += [("Cards", "cards", "seen in the finished video", "card" in keys, plain)]
        rows += [("Camera moves", "cameras", "measured in the finished video", "camera" in keys, plain)]
        rows += [("Captions", "captions", "seen in the finished video", n["captions"] > 0, "")]
        out = [
            {"what": w, "how": f"{good} ({n[k]} {'place' if n[k] == 1 else 'places'})" if n[k] else bad, "seen": n[k] > 0}
            for w, k, good, there, bad in rows if there
        ]  # fmt: skip
        out += [{"what": w, "how": plan, "seen": False} for k, w in
                (("join", "Dissolves"), ("spelling", "How names are written"), ("music", "Music"), ("sound", "Music and the sound of the place")) if k in keys]  # fmt: skip
        return out

    def order(self, asks: list[dict], rows: list[dict]) -> list[dict]:
        """Parts that play before one they should follow, and words that are on no part."""
        ok = {r["key"] for r in rows if r["state"] == "followed"}
        out, last, before = [], -1, None
        for a in asks:
            place = self.at(a) if a["key"] in ok and a["id"] != self.front else []
            if not place:
                continue
            if place[0][2] < last:
                p = self.parts[a["id"]]
                why = f"it plays before part {before}, and it was approved after it"
                out.append(
                    {"part": p["n"], "id": a["id"], "title": p["title"], "what": "The order", "state": "fault", "why": why}
                )
            elif place[0][2] >= last:
                last, before = place[0][2], self.parts[a["id"]]["n"]
        back = {i for r in rows for i in r.get("back", [])}  # words the person put back in Review
        extra = sorted(self.plays - back - {i for a in asks for i in a["words"]})
        extra = [
            i
            for i in extra
            if not any(
                s0 <= (self.clock.words[i]["t0"] + self.clock.words[i]["t1"]) / 2 < s1 for a in asks for s0, s1 in a["spans"]
            )
        ]
        if extra:
            said = " ".join(self.clock.words[i]["w"] for i in extra[:6])
            why = f'"{said}" is said in the video and is on no part of the storyboard'
            out.append({"part": None, "id": "", "title": "", "what": "What is said", "state": "fault", "why": why})
        return out

    # --------------------------------------------------------------------------------------------- what is laid over it
    def _broll(self, a: dict, state: str) -> str:
        spans = (self.docs.get("broll") or {}).get("spans") or []
        if a["key"] == "only":
            more = [s["insert"] for s in spans if not s.get("ask")]
            return f"{more[0]} is shown and is not on the storyboard" if more else ""
        mine = sorted((s for s in spans if s.get("ask") == a["key"]), key=lambda s: s["f0"])
        fps, rows = self.clock.fps, self.at(a)
        names = [s["file"] for s in a["shows"]]
        if state == "followed":
            if [s["insert"] for s in mine] != names:
                return f"{', '.join(s['insert'] for s in mine) or 'no extra picture'} is shown, not {', '.join(names)}"
            for s, want in zip(mine, a["shows"]):
                if not want["still"] and abs(int(s.get("clip_f0") or 0) / fps - _starts(s, want, fps)) > START_S:
                    return f"{want['file']} plays from {int(s.get('clip_f0') or 0) / fps:.1f} s, not from {want['from']:.1f} s"
                f0 = rows[0][2] if want["at"] is None else self.clock.frame(rows, want["at"])
                if abs(int(s["f0"]) - f0) / fps > max(START_S, follow.EDGE_S) + 1 / fps:
                    return f"{want['file']} starts {(int(s['f0']) - f0) / fps:+.1f} s from where it was approved"
                if want.get("layout") and s.get("layout") != want["layout"]:
                    stays = "is not" if want["layout"] == "screen+cam" else "is"
                    return f"the speaker {stays} over {want['file']}, which was approved the other way"
            for side, s in (("in", mine[0]), ("out", mine[-1])):
                want, got = a[side], (s.get("joins") or {}).get(side)
                near = s.get(f"join_{side}") or int(s["f0"]) == 0 or int(s["f1"]) >= int(self.clock.pieces[-1]["f1"])
                near = near or s.get("transition_s") == 0  # the profile cuts to and from this clip
                if want is not None and got is not None and not near and got != ("cut" if want in follow.HARD else want):
                    return f"the picture {'comes in' if side == 'in' else 'goes out'} with a {got}, not a {want}"
        return self._shown(a, mine)

    def _shown(self, a: dict, spans: list[dict]) -> str:
        """Frames inside every picture, against the approved file at that moment."""
        if self.film is None:
            return ""
        fps, wanted = self.clock.fps, {s["file"]: s for s in a["shows"]}
        for s in spans:
            want, path = wanted.get(s["insert"]), self.files.get(s["insert"])
            if want is None:
                return f"{s['insert']} is shown, which was not approved here"
            if path is None or not Path(path).is_file():
                continue
            most, clear = None, False  # clear: what was approved has enough detail to say no
            f0, n = int(s["f0"]), int(s["f1"]) - int(s["f0"])
            for share in (0.5, 0.25, 0.75):  # one clear look is enough: a flash or a fast move may spoil a frame
                seen = self.film.frame(f0 + round(n * share))
                still = _still(path, None if want["still"] else _starts(s, want, fps) + round(n * share) / fps, None)
                page = (s.get("picture") or {}).get("page")
                if still is not None and page and round(n * share) >= page["still"]:  # it went to the part that was chosen
                    x, y, w, h = (round(v) for v in page["end"])
                    still = still[max(0, y) : y + h, max(0, x) : x + w]
                if seen is None or still is None:
                    continue
                own = details(still)
                most, clear = max(most or 0, spots(details(seen), own)[0]), clear or len(own[0]) >= DETAIL
                if most >= KNOWN:
                    break
            self.count["pictures"] += most is not None
            if most is not None and most >= KNOWN:
                self._near("picture", most, a)
            elif most is not None and most < SPOTS and clear:
                return f"the finished video does not show {s['insert']} there"
            else:
                self.doubt(
                    a, "The picture", f"{s['insert']} could not be recognised: it has too little detail or was changed too much"
                )
        return ""

    def _graphics(self, a: dict, state: str) -> str:
        cues = (self.docs.get("graphics") or {}).get("cues") or []
        if a.get("plugin"):
            return self._plugin(a, state)
        if a["key"] == "only":
            more = [c for c in cues if not c.get("ask") and _profiles_own(c)]
            return (
                f'the card "{(more[0].get("params") or {}).get("title", "")}" is shown and is not on the storyboard'
                if more
                else ""
            )
        if state != "followed":
            return ""
        cue = next((c for c in cues if c.get("ask") == a["key"]), None)
        if cue is None:
            return f'the card "{a["text"]}" is missing'
        got = str((cue.get("params") or {}).get("title") or "")
        if got != a["text"]:
            return f'the card says "{got}", not "{a["text"]}"'
        rows = self.at(a)
        if a["kind"] == "callout" and a["at"] is not None and rows:
            off = float(cue["out0"]) - self.clock.frame(rows, a["at"]) / self.clock.fps
            if abs(off) > START_S + 1 / self.clock.fps:
                return f'the card "{a["text"]}" comes {off:+.1f} s from its word'
        return self._drawn(a, cue)

    def _plugin(self, a: dict, state: str) -> str:
        """Check the agreed recording or the drawing that actually made it into the master."""
        choice, doc = a["plugin"], self.docs.get("graphics") or {}
        mine = lambda name: [r for r in doc.get(name) or [] if r.get("ask") == a["key"]]  # noqa: E731
        entries, cues, skips = mine("plugins"), mine("cues"), mine("skipped")
        row = {
            "ask": a["key"],
            "part": self.parts[a["id"]]["n"],
            "title": self.parts[a["id"]]["title"],
            "licence": "",
            "suggested": choice["id"],
            "reason": choice["reason"],
            "references": choice["references"],
            "reference_state": choice["reference_state"],
            "used": "",
            "why": "",
            "comparison": "Could not tell",
            "similarity": None,
        }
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
            if (
                choice["fallback"] != "recording"
                or state != "adjusted"
                or cues
                or not row["why"]
                or len(skips) != 1
                or skips[0].get("fallback") != "recording"
                or skips[0].get("reason") != row["why"]
            ):
                return "the recording replaced the approved drawing without agreement or a reason"
            # Look at the approved interval even if the scene has another, longer stretch of speech.
            if end <= requested:
                return "the recording you chose is missing from the finished picture"
            master = self.docs.get("master") or {}
            known = {c["id"] for c in doc.get("cues") or []}
            for oid, read in (master.get("overlay_proof") or {}).items():
                if oid not in known and read["out0"] * fps < end and requested < read["out1"] * fps:
                    return "the finished video shows an unexplained drawing over the recording"
            before = self.count["pictures"], len(self.unsure)
            wrong = self._filmed(a, [(0.0, 0.0, requested, end)], recording=True)
            if wrong:
                row["comparison"] = "Different"
            elif self.count["pictures"] > before[0] and len(self.unsure) == before[1]:
                row["comparison"] = "Recording"
            return wrong
        if len(cues) != 1 or skips or state != "followed":
            return "the approved drawing is missing or was replaced without agreement"
        cue = cues[0]
        problem = plugin_proof.choice_problem(choice, row, cue, self.docs.get("master") or {})
        if problem:
            return problem
        start, n = cue["f0"], cue["frames"]
        trim = cue.get("auto_trim") or {}
        if abs(start - trim.get("head_frames", 0) - requested) > START_S * fps + 1:
            return "the drawing does not start at its approved words"
        if abs(cue["receipt"]["frames"] - (end - requested)) > 1:
            return "the drawing has a different duration from the approved one"
        if any(abs(cue[f"out{i}"] * fps - cue[f"f{i}"]) > 0.5 for i in (0, 1)):
            return "the drawing and the compositor disagree about when it plays"
        row.update({"version": cue["version"], "f0": start, "f1": cue["f1"]})
        errors = []
        if self.film is not None:
            for f in sorted({n // 2, (3 * n) // 4}):
                if (error := self.unlike(self.film.frame(start + f), cue, f / fps)) is not None:
                    errors.append(error)
        if not errors:
            self.doubt(a, "The plugin", "Could not tell whether the drawing is visible in the finished video")
            return ""
        self.count["cards"] += 1
        row["similarity"] = round(1 - max(errors) / 255, 3)
        if max(errors) > 2 * FAR:
            row["comparison"] = "Different"
            return "the finished video does not show the approved drawing"
        row["comparison"] = "Visible"
        return ""

    def _drawn(self, a: dict, cue: dict) -> str:
        """The card's own drawing against the finished frame, where it covers the picture."""
        clip = Path(str(cue.get("clip") or ""))
        if self.film is None or not clip.is_file():
            return ""
        f = (int(cue["f0"]) + int(cue["f1"])) // 2
        off = self.unlike(self.film.frame(f), cue, (f - int(cue["f0"])) / self.clock.fps)
        if off is None:
            return ""
        self.count["cards"] += 1
        return f'the finished video does not show the card "{a["text"]}"' if off > 2 * FAR else ""

    @staticmethod
    def unlike(seen: np.ndarray | None, cue: dict, t: float) -> float | None:
        """How far (8-bit levels) a frame is from the card's own drawing ``t`` seconds in, where the card is solid."""
        card = _rgba(Path(str(cue["clip"])), t)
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
        if cue.get("receipt"):
            # The panel is often most of the opaque area. Compare the contrasting letters as well,
            # or a panel with the title completely painted out would still look right.
            ink = np.abs(expected - np.median(expected, axis=0)).mean(axis=1) > 3 * FAR
            if ink.sum() >= 50:
                return max(whole, float(np.median(error[ink])))
        return whole

    # ------------------------------------------------------------------------------------ camera, names, music, joins
    def _moves(self, a: dict, state: str) -> str:
        if state != "followed":
            return ""
        doc, rows = self.docs.get("moves") or {}, self.at(a)
        if a["key"].endswith("/camera"):
            near = [
                m for m in doc.get("moves") or []
                if float(m["scale1"]) > float(m["scale0"]) + 1e-6 and any(m["f0"] < f1 and f0 < m["f1"] for _, _, f0, f1 in rows)
            ]  # fmt: skip
            return self._moved_in(a, near) if near else "the camera does not move in"
        if a["key"].endswith("/still"):
            move = [
                m for m in doc.get("moves") or []
                if m["kind"] not in ("cut-cover", "dissolve") and abs(float(m["scale1"]) - float(m["scale0"])) > 1e-6
                and any(min(m["f1"], f1) - max(m["f0"], f0) > (m["f1"] - m["f0"]) / 2 for _, _, f0, f1 in rows)
            ]  # fmt: skip
            return "the camera moves in there" if move else ""
        start = self.at(a["next"])
        at = {int(d["f"]) for d in doc.get("dissolves") or []}
        return "" if start and start[0][2] in at else "there is no dissolve"

    def _moved_in(self, a: dict, moves: list[dict]) -> str:
        """The approved move in the finished picture: the recording is larger at its end than at its start."""
        main = Path(str(self.docs["ingest"].get("main") or ""))
        if self.film is None or not main.is_file():
            return ""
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

    def _captions(self, a: dict, state: str) -> str:
        from ..broll import norm  # noqa: PLC0415

        text = [norm(str(w[2])) for w in self.docs.get("words_out") or []]
        for s in a["spelling"] if state == "followed" else []:
            old, new = [norm(x) for x in s["heard"].split()], [norm(x) for x in s["write"].split()]
            if old != new and any(text[i : i + len(old)] == old for i in range(len(text) - len(old) + 1)):
                return f'the captions say "{s["heard"]}", not "{s["write"]}"'
        return ""

    def _audio(self, a: dict, state: str) -> str:
        if state != "followed":
            return ""
        rep = self.docs.get("audio") or {}
        got, why = follow.sound(a, rep) if a["key"] == "sound" else follow.music(a, rep, self.own)
        return "" if got == "followed" else why


def _ink(seen: np.ndarray, box: list[float], inks: list) -> float | None:
    """The share of a caption's box in one of its colours, or None when most of the box has it anyway."""
    h, w = seen.shape[:2]
    x, y = round(box[0] * w), round(box[1] * h)
    part = seen[max(0, y) : y + max(1, round(box[3] * h)), max(0, x) : x + max(1, round(box[2] * w))]
    if not part.size:
        return None
    share = max(float((np.abs(part - np.float32(c)).max(axis=2) < 48).mean()) for c in inks)
    return None if share > 0.8 else share


def _inside(pieces: list[dict], t: float) -> bool:
    return any(float(p["src0"]) <= t < float(p["src1"]) for p in pieces)


def _profiles_own(cue: dict) -> bool:
    """A card the profile would have added: not one the person placed (edits.json), nor an end screen for links."""
    why = str(cue.get("reason") or "")
    return (cue.get("kind") in ("title-card", "end-card") and why in ("start", "after the cold open", "end")) or why.startswith(
        "callout "
    )


def _rgba(path: Path, t: float) -> np.ndarray | None:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t - EARLY_S):.6f}", "-i", str(path), "-frames:v", "1"]
    raw = subprocess.run([*cmd, "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=False).stdout
    if not raw:
        return None
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA")).astype(np.float32)
