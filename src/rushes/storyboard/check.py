"""Does the finished video show the storyboard that was approved? (``storyboard_match``, #849)

What every step says it did (``work/followed/<step>.json``) is where a reason may stand; it is not what is believed.
The asks are worked out again from the approval and the full words, the finished edit list, pictures, cards, moves and
captions are compared with them, and the finished file is looked at and listened to: the sound of every part against the
recording, a frame inside every picture against the file that was approved, every card against its own drawing.

A difference with a reason is a note. One without is a fault, and so is a step that says nothing.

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

from ..timeline import video_offset_s
from ..trims import envelope
from . import bind, follow

OWNERS = {"cut": "The cut", "broll": "The extra pictures", "graphics": "The cards", "moves": "The camera", "captions": "The captions",
          "audio": "The sound"}  # fmt: skip
STAGE = {"cut": "scan"}  # the step that writes the record of an owner, where it has another name
WHOLE = {"chapters": "Chapters", "end": "The room for the end card", "only": "What else is shown", "spelling": "Names",
         "music": "Music"}  # fmt: skip
WHAT = {"words": "What is said", "picture": "The picture", "join": "The dissolve", "camera": "The camera", "card": "The card"}
START_S, LONG_S = 0.3, 0.5
GRID = (32, 18)
# Two pictures are the same with this correlation (moved in on: the second, since one of many crops is easily a bit alike),
# or with this median distance (8-bit levels).
LIKE, LIKE_CROP, FAR = 0.6, 0.85, 22.0
CLEAR_DB = 3.0  # a stretch whose level moves less than this has nothing to compare


@dataclass
class Film:
    """The finished file on the clock of the edit. ``lead``: frames in front of it."""

    path: Path
    fps: float
    lead: int
    size: tuple[int, int]
    voice: Path | None = None
    _levels: dict[str, np.ndarray] = field(default_factory=dict)

    def frame(self, f: int) -> np.ndarray | None:
        return _still(self.path, (f + self.lead + 0.5) / self.fps, None)

    def _env(self, which: str) -> np.ndarray:
        if which not in self._levels:
            path = self.path if which == "film" else self.voice
            raw = b""
            if path is not None and Path(path).is_file():
                cmd = [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    str(path),
                    "-map",
                    "0:a:0",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-f",
                    "f32le",
                    "-",
                ]
                raw = subprocess.run(cmd, capture_output=True, check=False).stdout
            self._levels[which] = envelope(np.frombuffer(raw, np.float32), 16000) if raw else np.zeros(0)
        return self._levels[which]

    def sounds_like(self, f0: int, f1: int, src0: float) -> float | None:
        """How closely the sound of output frames ``f0..f1`` follows the recording from ``src0`` on (-1..1); None when
        there is too little sound to tell."""
        a, n = round((f0 + self.lead) / self.fps * 100), round((f1 - f0) / self.fps * 100)
        film, voice, b = self._env("film"), self._env("voice"), round(src0 * 100)
        x = np.maximum(voice[max(0, b) : b + n], -70.0)
        if len(x) < min(n, 80) or len(x) < 80 or float(x.std()) < CLEAR_DB:
            return None
        best = -1.0
        for lag in range(-8, 9):
            y = np.maximum(film[max(0, a + lag) : max(0, a + lag) + len(x)], -70.0)
            if len(y) == len(x) and float(y.std()) > 1e-3:
                best = max(best, float(np.corrcoef(x, y)[0, 1]))
        return best


def _still(path: Path, t: float | None, size: tuple[int, int] | None) -> np.ndarray | None:
    """The picture of ``path`` at ``t`` (None: a still image) as RGB."""
    seek = [] if t is None else ["-ss", f"{max(0.0, t):.6f}"]
    scale = ["-vf", f"scale={size[0]}:{size[1]}"] if size else []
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


def _small(rgb: np.ndarray) -> np.ndarray:
    from PIL import Image  # noqa: PLC0415

    return np.asarray(Image.fromarray(rgb.clip(0, 255).astype(np.uint8)).resize(GRID, Image.Resampling.BOX)).astype(np.float32)


def _views(rgb: np.ndarray, ratio: float) -> list[tuple[float, np.ndarray]]:
    """How a picture may lie in the frame (filling it, whole inside it, or moved in on) and how alike it has to be then."""
    h, w = rgb.shape[:2]
    out = []
    cw, ch = min(w, round(h * ratio)), min(h, round(w / ratio))
    for zoom in (1.0, 1.15, 1.35, 1.7, 2.2):
        zw, zh = max(8, round(cw / zoom)), max(8, round(ch / zoom))
        steps = (0.5,) if zoom == 1.0 else (0.0, 0.25, 0.5, 0.75, 1.0)
        for ax in steps:
            for ay in steps:
                x, y = round((w - zw) * ax), round((h - zh) * ay)
                out.append((LIKE if zoom == 1.0 else LIKE_CROP, _small(rgb[y : y + zh, x : x + zw])))
    if (w, h) != (cw, ch):  # whole, with something beside it: only the part it covers is compared
        gw, gh = GRID
        iw, ih = (gw, max(1, round(gh * ratio * h / w))) if w / h > ratio else (max(1, round(gw * w / h / ratio)), gh)
        from PIL import Image  # noqa: PLC0415

        inner = np.asarray(Image.fromarray(rgb.clip(0, 255).astype(np.uint8)).resize((iw, ih), Image.Resampling.BOX))
        whole = np.full((gh, gw, 3), np.nan, np.float32)
        whole[(gh - ih) // 2 : (gh - ih) // 2 + ih, (gw - iw) // 2 : (gw - iw) // 2 + iw] = inner
        out.append((LIKE, whole))
    return out


def same_picture(seen: np.ndarray, wanted: np.ndarray) -> bool:
    """Whether a frame of the film shows ``wanted``, however it was fitted, moved in on or graded; captions and a small
    camera picture over it do not matter."""
    a = _small(seen)
    for like, b in _views(wanted, seen.shape[1] / seen.shape[0]):
        there = ~np.isnan(b[..., 0])
        x, y = a[there], b[there]
        if float(np.median(np.abs(x - y).mean(axis=1))) <= FAR:
            return True
        gx, gy = x.mean(axis=1), y.mean(axis=1)
        if gx.std() > 4 and gy.std() > 4 and float(np.corrcoef(gx, gy)[0, 1]) >= like and _near_colour(x, y):
            return True
    return False


def _near_colour(x: np.ndarray, y: np.ndarray) -> bool:
    """The balance of the colours is alike: a grade moves it a little, another picture a lot."""
    tone = lambda v: v.mean(axis=0) - v.mean()  # noqa: E731
    return float(np.abs(tone(x) - tone(y)).max()) <= 30.0


def match(
    approved: dict, docs: dict[str, Any], said: dict[str, list[dict] | None], film: Film | None, files: dict[str, Path | None],
    *, skipped: set[str] = frozenset(), own_music: str = "",
) -> dict:  # fmt: skip
    """The result for ``out/qa.json``. ``docs``: artifacts by name; ``said``: each owner's record, None when there is none;
    ``files``: name -> file of what the storyboard shows."""
    words = docs.get("words") or []
    asks = bind.pins_of(approved, bind.fit(approved, words, docs["ingest"]))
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
            if off:
                state, why = "not_possible", "this step is switched off in the profile (stages.skip)"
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
    found.sort(key=lambda d: (d["part"] is None, d["part"] or 0))
    n, good = len(parts), len(parts) - len({d["id"] for d in found if d["id"]})
    lines = [(f"Part {d['part']}" if d["part"] else d["what"]) + f": {d['why']}." for d in found]
    text = f"Storyboard: {good} of {n} parts as approved." + "".join(f" {x}" for x in lines)
    return {"parts": n, "as_approved": good, "faults": sum(d["state"] == "fault" for d in found), "differences": found,
            "looked_at": look.count, "text": text}  # fmt: skip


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
        self.count = {"sounds": 0, "pictures": 0, "cards": 0}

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
        for x, _, f0, f1 in rows:
            own = self.film.sounds_like(f0, f1, x)
            if own is None:
                continue
            self.count["sounds"] += 1
            if own >= 0.6:
                continue
            for b in self.words:
                for u, v, _, _ in self.at(b) if b["id"] != a["id"] else []:
                    n = min(f1 - f0, round((v - u) * self.clock.fps))
                    other = self.film.sounds_like(f0, f0 + n, u)
                    if other is not None and other >= 0.75 and other > own + 0.25:
                        return f"part {self.parts[b['id']]['n']} is heard there instead"
            if own < 0.2 and (f1 - f0) / self.clock.fps >= 1.5:
                return "something else is heard there than was recorded"
        return ""

    def _filmed(self, a: dict, rows: list) -> str:
        """A part without words, by its picture: another part's picture there is a fault, one that was reframed is not."""
        ing = self.docs["ingest"]
        main = Path(str(ing.get("main") or ""))
        if self.film is None or not rows or not main.is_file():
            return ""
        x, y, f0, f1 = max(rows, key=lambda r: r[3] - r[2])
        seen, add = self.film.frame((f0 + f1) // 2), video_offset_s(ing, "main")
        own = _still(main, (x + y) / 2 + add, None)
        over = [*((self.docs.get("broll") or {}).get("spans") or []), *((self.docs.get("graphics") or {}).get("cues") or [])]
        if seen is None or own is None or any(s["f0"] <= (f0 + f1) // 2 < s["f1"] for s in over):
            return ""
        self.count["pictures"] += 1
        if same_picture(seen, own):
            return ""
        for b in self.words:
            for u, v, _, _ in self.at(b) if b["id"] != a["id"] else []:
                other = _still(main, (u + v) / 2 + add, None)
                if other is not None and same_picture(seen, other):
                    return f"part {self.parts[b['id']]['n']} is seen there instead"
        return ""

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
                f0 = rows[0][2] if want["at"] is None else self.clock.frame(rows, want["at"])
                if abs(int(s["f0"]) - f0) / fps > max(START_S, follow.EDGE_S) + 1 / fps:
                    return f"{want['file']} starts {(int(s['f0']) - f0) / fps:+.1f} s from where it was approved"
            for side, s in (("in", mine[0]), ("out", mine[-1])):
                want, got = a[side], (s.get("joins") or {}).get(side)
                near = s.get(f"join_{side}") or int(s["f0"]) == 0 or int(s["f1"]) >= int(self.clock.pieces[-1]["f1"])
                if want is not None and got is not None and not near and got != ("cut" if want in follow.HARD else want):
                    return f"the picture {'comes in' if side == 'in' else 'goes out'} with a {got}, not a {want}"
        return self._shown(a, mine)

    def _shown(self, a: dict, spans: list[dict]) -> str:
        """A frame in the middle of every picture, against the approved file at that moment."""
        if self.film is None:
            return ""
        fps, wanted = self.clock.fps, {s["file"]: s for s in a["shows"]}
        for s in spans:
            want, path = wanted.get(s["insert"]), self.files.get(s["insert"])
            if want is None:
                return f"{s['insert']} is shown, which was not approved here"
            mid = (int(s["f0"]) + int(s["f1"])) // 2
            seen = self.film.frame(mid)
            t = None if want["still"] else want["from"] + (mid - int(s["f0"])) / fps
            still = _still(path, t, None) if path is not None and Path(path).is_file() else None
            if seen is None or still is None:
                continue
            self.count["pictures"] += 1
            if not same_picture(seen, still):
                return f"the finished video does not show {s['insert']} there"
        return ""

    def _graphics(self, a: dict, state: str) -> str:
        cues = (self.docs.get("graphics") or {}).get("cues") or []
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

    def _drawn(self, a: dict, cue: dict) -> str:
        """The card's own drawing against the finished frame, where it covers the picture."""
        clip = Path(str(cue.get("clip") or ""))
        if self.film is None or not clip.is_file():
            return ""
        f = (int(cue["f0"]) + int(cue["f1"])) // 2
        seen, card = self.film.frame(f), _rgba(clip, (f - int(cue["f0"]) + 0.5) / self.clock.fps)
        if seen is None or card is None:
            return ""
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
            return ""
        self.count["cards"] += 1
        if float(np.median(np.abs(part[solid] - card[..., :3][solid]).mean(axis=1))) > 2 * FAR:
            return f'the finished video does not show the card "{a["text"]}"'
        return ""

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
            return "" if near else "the camera does not move in"
        start = self.at(a["next"])
        at = {int(d["f"]) for d in doc.get("dissolves") or []}
        return "" if start and start[0][2] in at else "there is no dissolve"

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
        got, why = follow.music(a, self.docs.get("audio") or {}, self.own)
        return "" if got == "followed" else why


def _inside(pieces: list[dict], t: float) -> bool:
    return any(float(p["src0"]) <= t < float(p["src1"]) for p in pieces)


def _profiles_own(cue: dict) -> bool:
    """A card the profile would have added: not one the person placed (edits.json), nor an end screen for links."""
    why = str(cue.get("reason") or "")
    return (cue.get("kind") in ("title-card", "end-card") and why in ("start", "after the cold open", "end")) or why.startswith(
        "callout "
    )


def _rgba(path: Path, t: float) -> np.ndarray | None:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.6f}", "-i", str(path), "-frames:v", "1"]
    raw = subprocess.run([*cmd, "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=False).stdout
    if not raw:
        return None
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA")).astype(np.float32)
