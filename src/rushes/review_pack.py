"""``rushes review-pack``: every reviewable decision of an edit with a stable id (review-loop.md, point 2).

The pack is ``work/draft/review.json`` (``rushes.review_pack/1``) plus ``review.md``, a readable summary. It lists the
kept pieces (``cut:``), the sentences the edit left out (``removed:``), the word-level trims inside kept sentences
(``trim:``: fillers, repeats, false starts, cut or kept), chapters (``chapter:``), joins where the sound leads or trails (``split:``), caption cues
(``caption:``), graphics (``graphic:<kind>:``), the other overlays (``overlay:<kind>:``), when the moves stage placed
any, the camera moves (``move:``; push-in, punch-in, ken-burns; ``cover:``; the quiet cut covers, static reframe and dissolve), and the soundscape's choices (``sound``: ``music:``
per section, ``ambience:``, ``sfx:`` per sound), each with its source and output times.
Feedback refers to decisions by these ids.

Scheme ``rushes.decision-id/1`` (docs/reference/review-pack.md). Every entry has two hashes:

- ``id`` answers *which decision*: ``<kind>:<h>``, ``h`` the first 10 hex digits of SHA-256 over the canonical JSON of
  the decision's ``key``, a take-time anchor only (never output time, never list position):
  cut = rush + source span; removed = the sentence's span; trim = rush + the removed words' span; chapter = the plan's sentence (its start word);
  caption = the source word it starts on; graphic = kind + the word (or sentence, or the end) it is tied to;
  overlay = owner + kind + source start; move = kind + rush + the Take time of its first frame;
  music = its section (intro / body / outro); ambience = the bed (one); sfx = the event kind + rush + the take time
  of the event.
- ``rev`` answers *what it is now*: 8 hex digits over everything a person can change about it (text, title, params,
  box, placement, duration, end ...). Editing a caption's text keeps its id and changes its rev.

Distinct keys whose hashes share a prefix all get longer hashes until they differ (as git abbreviates); only truly
identical keys are numbered ``-2``, ``-3`` ..., ordered by rev. Neither depends on position. Each entry carries its
``key``, so a consumer can refuse an id whose anchor no longer matches. Entries with no take-time anchor (outside
every piece) have ``anchor: "out"`` and ``src: null``.

The pack reads only files a run already wrote; it never runs a stage. Entries from a file older than the current
``work/edl.json`` (a stage that has not re-run since the cut changed) are marked ``stale``. ``rushes review``
(``out/review/``: filmstrips at each cut, the gate table) is a different artifact for checking a finished master.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Collection

from . import cut_spans, edges, why_cut, word_cuts
from . import trims as trimlib
from .artifacts import read_artifact, write_artifact
from .contract import RushesError
from .decision_id import HASH_LEN, ID_SCHEME, REV_LEN, _ord_key, assign_ids, canon, decision_key, digest, ms, rev_of  # noqa: F401
from .timeline import _EPS, Piece, from_dicts, heard_pieces, master_offset_s, output_fps
from .util import jload

KINDS = (
    "cuts",
    "removed",
    "trims",
    "chapters",
    "captions",
    "graphics",
    "overlays",
    "moves",
    "sound",
    "broll",
    "cards",
    "layout",
    "intro",
    "cold_open",
    "joins",
)
PREFIX = {
    "cuts": "cut",
    "removed": "removed",
    "trims": "trim",
    "chapters": "chapter",
    "captions": "caption",
    "intro": "intro",
    "cold_open": "cold_open",
    "joins": "split",
}
SNAP_TOL = 0.005  # a take time within 5 ms of a word start is that word
DRAFT_DIR = "draft"  # work/draft/: where the draft tier (R1) writes, and the pack's default home


def norm_kind(kind: object) -> str:
    """A kind as it appears in an id: lower case, ``[a-z0-9-]`` only (never ':')."""
    return re.sub(r"[^a-z0-9]+", "-", str(kind).lower()).strip("-") or "item"


def text_key(text: str) -> str:
    return " ".join(re.findall(r"\w+", str(text).casefold()))


class Anchors:
    """Output frames and times -> take time, for anchoring decisions that live in output time."""

    def __init__(self, pieces: list[Piece], fps: float, words: list[dict] | None = None):
        self.pieces, self.fps = pieces, float(fps)
        ws = sorted((float(w["t0"]), float(w["t1"])) for w in words or [])
        self.starts = [a for a, _ in ws]
        self.ends = [b for _, b in ws]

    def piece_of_out(self, t_out: float) -> Piece | None:
        """The piece showing output time ``t_out``, as ``timeline.to_take`` picks it (at a cut instant: the next)."""
        for i, p in enumerate(self.pieces):
            last = i == len(self.pieces) - 1
            if p.out0 - _EPS <= t_out and (t_out < p.out1 or (last and t_out <= p.out1 + _EPS)):
                return p
        return None

    def take_of_out(self, t_out: float) -> tuple[str, float] | None:
        """Output time -> (rush, take time), rush and time from the same piece."""
        p = self.piece_of_out(t_out)
        return None if p is None else (p.rush, min(p.src1, max(p.src0, p.src0 + (t_out - p.out0))))

    def _piece_of_frame(self, f: int, end: bool) -> Piece | None:
        for p in self.pieces:
            if (p.f0 < f <= p.f1) if end else (p.f0 <= f < p.f1):
                return p
        return None

    def src_of_frame(self, f: int, end: bool = False) -> tuple[str, float] | None:
        """Take time of output frame ``f`` (``end``: the frame a span ends on belongs to the piece it closes). Integer
        frame offsets inside the piece, so the value is bit-identical while that piece is unchanged."""
        p = self._piece_of_frame(int(f), end)
        return None if p is None else (p.rush, p.src0 + (int(f) - p.f0) / self.fps)

    def at_frame(self, f: int, end: bool = False) -> tuple[str, int] | None:
        s = self.src_of_frame(f, end)
        return None if s is None else (s[0], ms(s[1]))

    def word_at(self, t: float, tol: float = SNAP_TOL) -> float | None:
        """The start of the source word at take time ``t``: the word that contains it (the latest start at or before
        ``t + tol`` whose end is not before ``t - tol``; its start may lie before a piece when the word is clipped),
        else the next word to start. None past the last word or without words."""
        k = bisect.bisect_right(self.starts, t + tol) - 1
        if k >= 0 and self.ends[k] >= t - tol:
            return self.starts[k]
        return self.starts[k + 1] if k + 1 < len(self.starts) else None

    def snap_ms(self, t: float, tol: float = SNAP_TOL) -> int:
        """ms of the word at take time ``t``; without words the time itself, past the last word on a 100 ms grid."""
        if not self.starts:
            return ms(t)
        w = self.word_at(t, tol)
        return ms(w) if w is not None else 100 * math.floor(t * 10 + 0.4863)

    def snap(self, rush: str, t: float, tol: float = SNAP_TOL) -> tuple[str, int]:
        """(rush, ms) of the word at ``t`` (``snap_ms``)."""
        return (rush, self.snap_ms(t, tol))

    def at_out(self, t_out: float, tol: float = SNAP_TOL) -> tuple[str, int] | None:
        s = self.take_of_out(t_out)
        return None if s is None else self.snap(s[0], s[1], tol)

    def at_graphic(self, f0: int) -> tuple[str, int] | None:
        """A graphic's first frame -> the word it opens on (half a frame of slack: the graphics stage rounds its start
        to the output frame grid). For graphics.json files without the stage's own ``anchor``."""
        s = self.src_of_frame(f0)
        return None if s is None else self.snap(s[0], s[1], 0.5 / self.fps + 0.001)


def caption_cues(words_out: list[list], max_chars: int, lines: int, cuts: list[float] | None = None) -> list[dict]:
    """The captions stage's cues (``t0``, ``t1``, ``text``) rebuilt from the output-time words, chunked as the stage
    does (``cuts``: the output times of the joins between pieces). Only for captions.json files without their own
    ``cues`` list (older runs)."""
    from .stages.captions import chunk_words, cue_records  # noqa: PLC0415

    chunks = chunk_words(words_out, int(max_chars), int(lines), cuts=cuts or ())
    recs = cue_records(chunks, [], max_chars, lines)
    # t0 is the first word's start (how older runs timed it): the id anchor snaps to that word, never to a frame-snapped
    # or pushed cue start
    return [{"t0": ch[0][0], "t1": c["t1"], "text": c["text"]} for ch, c in zip(chunks, recs)]


# ------------------------------------------------------------------------------------------------ ids
def _r(x: float) -> float:
    return round(float(x), 6)


PART_S = 0.25  # a piece that reaches this far into a sentence keeps a part of it; less is only the room around a cut
FILLER_ONLY = {"uh", "um", "er", "and", "so"}  # a sentence of these alone goes with a cut neighbour (stages/cut.py)
_DROPPED = re.compile(r"dropped sentence (\d+)\b(.*)", re.S)
_SILENT = re.compile(r"dropped sentences \[([\d, ]+)\]: no sound")
_ENDING = re.compile(r"\(dropped sentences? ([\d, ]+), ending")


def noted_reasons(warnings: list[str]) -> dict[int, str]:
    """Sentence id -> reason code, for the sentences the cut dropped with a note in ``edl.json`` ``warnings``."""
    out: dict[int, str] = {}
    for w in warnings:
        if m := _ENDING.search(w):
            out |= {int(x): "fragment" for x in m[1].split(",")}
        elif m := _SILENT.search(w):
            out |= {int(x): "no_voice" for x in m[1].split(",")}
        elif m := _DROPPED.search(w):
            rest = m[2]
            known = (
                (" (no_voice):", "no_voice"),
                ("): the recording cuts it off", "cut_off"),
                ("): the source picture", "damaged"),
            )
            if code := next((c for part, c in known if part in rest), "no_clean_cut" if rest.startswith(":") else None):
                out[int(m[1])] = code
    return out


def board_reasons(work: Path, sentences: list[dict]) -> dict[int, str] | None:
    """Sentence id -> why an approved storyboard's cut (``work/pins/cut.json``) does not play it: ``storyboard`` when it is
    on no part, else what the cut said about its words. None without an approved storyboard."""
    if not (work / "pins/cut.json").exists():
        return None
    asks = {a["key"]: set(a["words"]) for a in read_artifact(work / "pins/cut.json", "pins")["asks"] if a.get("words")}
    done = work / "followed/cut.json"
    said = {r["key"]: r["why"] for r in read_artifact(done, "followed")["rows"]} if done.exists() else {}
    known = (("damaged", "damaged"), ("no clean cut", "no_clean_cut"), ("no sound", "no_voice"), ("private", "scan"))
    out = {}
    for s in sentences:
        own = set(range(int(s["w0"]), int(s["w1"]) + 1))
        whys = [said.get(k, "") for k, words in asks.items() if words & own]
        out[int(s["id"])] = next((c for part, c in known if any(part in w for w in whys)), "unknown") if whys else "storyboard"
    return out


def why_removed(s: dict, edl: dict, pieces: list[Piece], noted: dict[int, str], shortened: set[int], scanned: set[int]) -> str:
    """Why sentence ``s`` is out when no flag and no edit says so, from the record that knows it; else ``unknown``."""
    sid = int(s["id"])
    if sid in scanned:
        return "scan"
    if sid in shortened:
        return "length"
    if sid in noted:
        return noted[sid]
    engine = edl.get("engine", "words")
    if engine != "words" and any(min(p.src1, float(s["t1"])) - max(p.src0, float(s["t0"])) > PART_S for p in pieces):
        return "partly"
    if engine in ("silence", "auto-editor", "highlights"):
        return "not_chosen" if engine == "highlights" else "quiet"
    said = {re.sub(r"[^a-z']", "", w) for w in str(s.get("text", "")).lower().split()} - {""}
    return "filler" if said and said <= FILLER_ONLY and said != {"and"} else "unknown"


# ------------------------------------------------------------------------------------------------ the words that stayed
STAYS_WORDS = 8  # as many of them are named
NEAR_WORDS = 4  # a restart begins at most this many words after what was cut
NEAR_SENTENCES = 8  # a retake is said again within this many sentences
SAME_SHARE = 0.6  # of the words of a sentence that is cut, so many are in the one that stayed
_AGAIN = {"retake", "other_take", "false_start"}


def _longest(a: list[str], b: list[str]) -> tuple[int, int]:
    """The longest run of words that ``a`` and ``b`` share: where it starts in ``b`` and how long it is."""
    m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match()
    return m.b, m.size


class Stayed:
    """The words that stayed for a repeat, a false start or a take that is cut, and when they are said (#1107). None where
    nothing in the edit clearly says the same: a wrong link is worse than none."""

    def __init__(
        self,
        words: list[dict],
        sentences: dict[int, dict],
        pieces: list[Piece],
        gone: set[int],
        lang: str = "en",
        trims: list[dict] | None = None,
    ):
        self.lang = lang or "en"
        self.words, self.sentences, self.pieces = words, sentences, [p for p in pieces if not p.copy]
        self.gone = gone
        self.ends = {s["w1"] for s in sentences.values()}
        self.fillers = {
            i
            for t in trims or []
            if t.get("reason") == "filler" and t.get("action") == "keep" and "w0" in t
            for i in range(t["w0"], t["w1"] + 1)
        }
        self.ids = sorted(sentences, key=lambda k: float(sentences[k]["t0"]))
        self.at = {sid: n for n, sid in enumerate(self.ids)}
        self._where: dict[str, list[int]] | None = None  # word -> the sentences that say it
        self._read: dict[int, tuple[list[int], list[str]]] = {}  # sentence -> its words that are heard, and what they say
        # the parts of the edit in the order of the recording, to look a word up in a long take
        self.main = sorted((p for p in self.pieces if p.rush == "main"), key=lambda p: p.src0)
        self.starts = [p.src0 for p in self.main]

    def _out(self, i: int) -> float | None:
        """When word ``i`` is heard in the edit."""
        w = self.words[i]
        if i in self.gone or w.get("unheard"):
            return None
        mid = (float(w["t0"]) + float(w["t1"])) / 2
        k = bisect.bisect_right(self.starts, mid) - 1
        if k < 0 or mid >= self.main[k].src1:
            return None
        p = self.main[k]
        return p.out0 + max(0.0, float(w["t0"]) - p.src0)

    def _of(self, run: list[int]) -> dict | None:
        run = run[:STAYS_WORDS]
        if not run or (at := self._out(run[0])) is None:
            return None
        if run[-1] - run[0] + 1 > len(run):
            # Quote the words as heard, including any hesitation skipped while matching.
            run = [i for i in self._playing(run[0], 1, STAYS_WORDS) if i <= run[-1]]
        a, b = self.words[run[0]], self.words[run[-1]]
        text = " ".join(str(self.words[i]["w"]) for i in run).strip(" ,.;:…-")
        return {"text": text, "src0": _r(a["t0"]), "src1": _r(b["t1"]), "out0": _r(at)} if text else None

    def _ends(self, i: int) -> bool:
        """Whether word ``i`` is the last one of its sentence."""
        return i in self.ends or (not self.ends and bool(edges.SENTENCE_END.search(self.words[i]["w"])))

    def _playing(self, i: int, step: int, most: int, *, skip_fillers: bool = False) -> list[int]:
        """The next words that are heard, from ``i`` on. ``skip_fillers``: without the hesitations, and no further than a
        sentence that ends on a word which is not in the answer (a hesitation, or a word that is cut): who reads the answer
        could not see that end, and would take the next sentence for the rest of this one."""
        found: list[int] = []
        begun = False  # a word of this sentence is in ``found``
        while 0 <= i < len(self.words) and len(found) < most:
            filler = skip_fillers and (i in self.fillers or trimlib.is_filler(self.words[i]["w"], self.lang))
            if self._out(i) is not None and not filler:
                found.append(i)
                begun = not self._ends(i)
            elif skip_fillers and begun and self._ends(i):
                break
            i += step
        return found

    def _same(self, said: list[str], heard: list[int]) -> list[int]:
        """The words of ``heard`` that say ``said`` from its first word on ("we are seeing" is "we're seeing")."""
        out: list[int] = []
        k = 0
        for i in heard:
            t = trimlib.tokens(self.words[i]["w"], self.lang)
            if not t or k >= len(said) or said[k : k + len(t)] != t[: len(said) - k]:
                break
            out.append(i)
            k += len(t)
        return out

    def trim(self, t: dict) -> dict | None:
        if t.get("action") != "cut" or t.get("reason") not in ("repeat", "false_start") or "w0" not in t:
            return None
        if t.get("why") in ("opener", "hand"):
            return None
        a, b = int(t["w0"]), int(t["w1"])
        if not 0 <= a <= b < len(self.words):
            return None
        cut = [i for i in range(a, b + 1) if not trimlib.is_filler(self.words[i]["w"], self.lang)]
        said = [x for i in cut for x in trimlib.tokens(self.words[i]["w"], self.lang)]
        if not said:
            return None
        limit = max(NEAR_WORDS + STAYS_WORDS, 2 * len(said) + 2)
        after = self._playing(b + 1, 1, limit, skip_fillers=t["reason"] == "false_start")
        start = 0
        if t["reason"] == "false_start" and self.lang.split("-")[0].lower() == "en":
            # The cut can take stranded openers along with the abandoned phrase.
            while start < len(said) and said[start] in trimlib.OPENERS:
                start += 1
            # Like trims._restarts, look one attempt plus two tokens past the shared opening.
            opening = self._tokens(after[:2])[:2]
            attempt = said if opening == said[:2] else said[start:]
            content = set(said[start:]) - trimlib.FUNCTION_WORDS
            if content and len(opening) == 2 and opening == attempt[:2]:
                shared = self._same(attempt, after)
                left = len(self._tokens(shared)) + len(attempt) + 2
                for n, i in enumerate(after, 1):
                    tokens = trimlib.tokens(self.words[i]["w"], self.lang)
                    content.difference_update(tokens[:left])
                    if not content:
                        return self._of(shared if len(shared) >= n else after[:n])
                    left -= len(tokens)
                    if left <= 0 or edges.SENTENCE_END.search(self.words[i]["w"]):
                        break
        starts = range(len(said)) if t.get("moved") == "connector" else range(1)
        for skip in starts:
            for k in range(min(NEAR_WORDS, len(after))):
                if run := self._same(said[skip:], after[k:]):
                    if start and not set(self._tokens(run)) - trimlib.OPENERS - trimlib.FUNCTION_WORDS:
                        # Within a sentence the repeated opening itself can be the restart ("and I was").
                        if k or skip or len(run) <= start or edges.SENTENCE_END.search(self.words[b]["w"]):
                            continue
                    return self._of(run)
        if t["reason"] == "repeat":  # the second copy went: the first one stayed
            before = self._playing(a - 1, -1, len(cut))[::-1]
            if before and [x for i in before for x in trimlib.tokens(self.words[i]["w"], self.lang)] == said:
                return self._of(before)
        piece = trimlib.norm(self.words[b]["w"])  # a word broken off, and where it is said whole
        for n, i in enumerate(after[: NEAR_WORDS + 2]):
            whole = trimlib.norm(self.words[i]["w"])
            if len(piece) > 1 and whole.startswith(piece) and whole != piece:
                return self._of(after[: n + 1])
        return None

    def _content(self, s: dict) -> list[int]:
        """The words of a sentence without the fillers before it."""
        row = list(range(int(s["w0"]), min(int(s["w1"]) + 1, len(self.words))))
        while row and trimlib.is_filler(self.words[row[0]]["w"], self.lang):
            row = row[1:]
        return row

    def _tokens(self, row: list[int]) -> list[str]:
        return [x for i in row for x in trimlib.tokens(self.words[i]["w"], self.lang)]

    def _heard(self, sid: int) -> tuple[list[int], list[str]]:
        """The words of a sentence that play, and what they say."""
        if sid not in self._read:
            row = [i for i in self._content(self.sentences[sid]) if self._out(i) is not None]
            self._read[sid] = row, self._tokens(row)
        return self._read[sid]

    def _anywhere(self, said: set[str]) -> list[int]:
        """The sentences that share the most of ``said``, from the whole recording (another take of a script line)."""
        if self._where is None:
            self._where = {}
            for sid in self.ids:
                for word in set(self._heard(sid)[1]):
                    self._where.setdefault(word, []).append(sid)
        often = max(20, len(self.ids) // 10)  # a word this common says nothing about which line it is
        hits = Counter(sid for word in said for sid in self._where.get(word, ()) if len(self._where[word]) <= often)
        return [sid for sid, _ in hits.most_common(20)]

    def sentence(self, s: dict, why: list[str]) -> dict | None:
        if not _AGAIN & set(why) or "w0" not in s:
            return None
        said = self._tokens(self._content(s))
        if len(said) < 2:
            return None
        n = self.at[int(s["id"])]
        near = self.ids[n + 1 : n + 1 + NEAR_SENTENCES]
        if "other_take" in why:
            near = list(dict.fromkeys([*near, *self._anywhere(set(said))]))
        best: tuple[float, list[int]] = (0.0, [])
        for sid in near:
            if sid == int(s["id"]):
                continue
            row, says = self._heard(sid)
            share = len(set(said) & set(says)) / len(set(said))
            if share < SAME_SHARE:
                continue
            k, n_ = _longest(said, says)  # only words that are said in both are named
            if n_ < min(3, len(said)) or (set(says[k : k + n_]) <= trimlib.FUNCTION_WORDS and n_ < len(said)):
                continue
            if (alike := share + n_ / len(said)) > best[0]:
                at = [i for i in row for _ in trimlib.tokens(self.words[i]["w"], self.lang)]  # each token's word
                best = (alike, list(dict.fromkeys(at[k : k + n_])))
        return self._of(best[1])


GAP_S = 0.02  # pieces closer than this in the recording are one stretch


def gaps(
    p: dict, pieces: list[Piece], engine: str, damaged: list[tuple[float, float]], board: bool, by: Collection[str] = ()
) -> list[dict]:
    """Every stretch of the recording between two parts of the edit, before the first and after the last, with why it is
    not in the video: what was cut in it, and where nothing is said in it the wait itself. ``by``: the edits an agent made."""
    out = []
    end = {"main": float(p["source_duration"])}
    inside = [(e["src0"], e["src1"], e) for e in p["removed"]]
    inside += [(e["cut0"], e["cut1"], e) for e in p["trims"] if e["action"] == "cut"]
    inside.sort(key=lambda x: x[0] + x[1])
    mids = [(a + b) / 2 for a, b, _ in inside]
    said = sorted(
        ((w["src0"] + w["src1"]) / 2, w["out"], w.get("entry", ""))
        for c in p["cuts"]
        for w in c.get("words") or []
        if w.get("out")
    )
    for rush in dict.fromkeys(x.rush for x in pieces):
        row = sorted((x for x in pieces if x.rush == rush and not x.copy), key=lambda x: x.src0)
        if not row:
            continue
        edges = [(0.0, row[0].src0, row[0].out0), *((a.src1, b.src0, a.out1) for a, b in zip(row, row[1:]))]
        edges.append((row[-1].src1, end.get(rush, 0.0), row[-1].out1))
        for a, b, at in edges:
            if b - a < GAP_S:
                continue
            lo, hi = bisect.bisect_left(mids, a - 1e-6), bisect.bisect_right(mids, b + 1e-6)
            here = [e for _, _, e in inside[lo:hi] if e.get("rush", "main") == rush]
            codes = [r for e in here for r in e["_codes"]]
            stays = next((e["stays"] for e in here if e.get("stays")), None)
            if rush == "main":
                lost = said[bisect.bisect_left(said, (a, "", "")) : bisect.bisect_right(said, (b, "~", ""))]
                codes += ["agent" if f"cut_words/{ref}" in by else "hand" for _, o, ref in lost if o == "hand"]
                if any(o == "left" for *_, o, _ in lost) and (board or not codes):
                    codes.append("storyboard" if board else "unknown")
            if not codes:
                codes = [{"highlights": "not_chosen", "silence": "quiet", "auto-editor": "quiet"}.get(engine, "pause")]
                whole = [(ms(x), ms(y)) for x, y in damaged]
                bad = (b - a) - sum(y - x for x, y in cut_spans.minus([(ms(a), ms(b))], whole)) / 1000 if rush == "main" else 0.0
                if bad > GAP_S:  # over most of it that is the reason; else the reason of the rest is said too
                    codes = ["damaged"] if bad >= (b - a) / 2 else ["damaged", *codes]
            says = here[0]["says"] if len(here) == 1 and codes == here[0]["_codes"] else why_cut.cut(codes)
            row_ = {"rush": rush, "src0": _r(a), "src1": _r(b), "out0": _r(at), "says": says, "of": [e["id"] for e in here]}
            out.append(row_ | ({"stays": stays} if stays else {}))
    return sorted(out, key=lambda e: (e["out0"], e["src0"]))


def picture_reason(raw: dict, engine: str | None) -> str | None:
    """Why a piece without words is in the edit, in plain words: the reason the cut wrote on it; None when it has none."""
    if why := str(raw.get("reason") or ""):
        return why[0].upper() + why[1:]
    return "There is sound here" if engine in ("silence", "auto-editor") else None


def pack(
    edl: dict,
    *,
    words: list[dict] | None = None,
    sentences: list[dict] | None = None,
    cues: list[dict] | None = None,
    placement: list[dict] | None = None,
    graphics: list[dict] | None = None,
    overlays: list[dict] | None = None,
    plan: list[dict] | None = None,
    flags: dict | None = None,
    edits_cut: set[int] | None = None,
    cut_out: list[str] | None = None,
    shortened: set[int] | None = None,
    scanned: set[int] | None = None,
    board: dict[int, str] | None = None,
    stale: set[str] | None = None,
    sound: list[dict] | None = None,
    trims: list[dict] | None = None,
    moves: list[dict] | None = None,
    broll: list[dict] | None = None,
    cards: list[dict] | None = None,
    master: dict | None = None,
    layout: list[dict] | None = None,
    plan_source: str | None = None,
    model_flags: dict | None = None,
    hand: list[dict] | None = None,
    tight: list[int] | None = None,
    joins: list[dict] | None = None,
    made_by: dict[str, str] | None = None,
    damaged: list[tuple[float, float]] | None = None,
    lang: str = "en",
) -> dict:
    """The review pack of one edit (pure: no file access). ``master``: ``master.json`` (what the render joined in front of
    the edit; every time in the pack is edit time, ``master_offset_s`` is what a player adds).

    ``cues``: caption cues in output time (``captions.json`` ``cues``, with source words ``w0``/``w1``, or
    ``caption_cues``); ``placement``: the placed boxes, one per cue; ``graphics``: ``graphics.json`` cues;
    ``overlays``: the registered overlays of other stages (each with ``owner``); ``plan``: ``plan.json`` chapters
    (``plan_source``: its ``source``; ``llm`` marks the chapters ``chosen_by: "model"``);
    ``flags``: ``flags.json`` (sid -> flags; ``model_flags``: its ``model``, the flags a model added, which mark a removed
    sentence ``chosen_by: "model"`` when one of its reasons is among them); ``trims``: ``trims.json`` items (word-level trims); ``edits_cut``: sentence ids ``edits.json`` cuts,
    ``cut_out``: the stretches it leaves out (``cut_spans``);
    ``hand``: what became of the words a person took out (``trims.json`` ``hand``); ``tight``: the ones that run into a neighbour (``tight_words``);
    ``made_by``: who made each edit of the history that is in force (its entry -> ``origin``); ``damaged``: the stretches of the
    recording with a damaged picture; ``lang``: the language that is spoken;
    ``shortened``: the sentences ``selection.json`` left out to keep the video short; ``scanned``: the ones the
    privacy scan dropped; ``board``: ``board_reasons`` of an approved storyboard, which decided instead of the flags; ``stale``: the sections whose source file is older than the EDL (``captions``, ``graphics``, ``overlays:<owner>``)."""
    from .stages.cut import CUT_FLAGS, CUT_REPAIR, WORD_CUT, plan_sentence  # noqa: PLC0415

    fps = output_fps(edl)
    pieces = from_dicts(edl["pieces"], fps)
    an = Anchors(pieces, fps, words)
    S = {int(s["id"]): s for s in sentences or []}
    W = {int(w.get("i", k)): w for k, w in enumerate(words or [])}
    stale = set(stale or ())
    # Surface timed cut decisions in the draft without copying unrelated export or chapter warnings.
    warnings = [w for w in edl.get("warnings") or [] if w.startswith((CUT_REPAIR, WORD_CUT, "short release ", "kept trim "))]
    flags = {int(k): list(v) for k, v in (flags or {}).items()}
    by_model = {int(k): set(v) for k, v in (model_flags or {}).items()}

    def entry(key: list, rev_props: object, anchor: str, **fields: object) -> dict:
        return {"key": key, "rev": rev_of(rev_props), "anchor": anchor, **fields}

    def off_unless_kept(sid: int) -> list[str]:
        """Why a sentence of the edit would go once ``edits.json`` ``keep`` lets go of it."""
        if board is not None:
            return ["storyboard"] if board.get(sid) == "storyboard" else []
        return sorted(set(flags.get(sid, [])) & CUT_FLAGS)

    cuts = []
    sid_of = {i: sid for sid, s in S.items() if "w0" in s for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    gone = set(edl.get("trimmed_words") or [])
    said = (
        word_cuts.listed(heard_pieces(edl["pieces"]), sid_of.get, words, gone, trims or [], hand or [], set(tight or []))
        if words and sid_of
        else []
    )
    for n, (p, raw) in enumerate(zip(pieces, edl["pieces"])):
        sids = [int(x) for x in raw.get("sids") or []]
        e = entry(
            [p.rush, ms(p.src0), ms(p.src1), *(["cold_open"] if p.copy else [])],
            [sids, [[s, _r(S[s]["t0"]), _r(S[s]["t1"])] for s in sids if s in S]],
            "take",
            rush=p.rush,
            src0=_r(p.src0),
            src1=_r(p.src1),
            out0=_r(p.out0),
            out1=_r(p.out1),
            f0=p.f0,
            f1=p.f1,
            frames=p.frames,
            sids=sids,
            stale=False,
            **({"cold_open": True} if p.copy else {}),
        )
        if not sids and (reason := picture_reason(raw, edl.get("engine"))):
            e["reason"] = reason
        if S and sids:
            e["text"] = " ".join(str(S[s].get("text", "")) for s in sids if s in S)
            # each sentence's take time: where a dragged edge must pass to keep or drop it (feedback ``edges``)
            # (a split sentence lists its whole time: the rule clips it to the piece); ``reasons``: the cut flags that
            # drop it when edits.json keep does not hold it (a drag back then only lets go of the keep)
            e["sentences"] = [
                {"sid": s, "src0": _r(S[s]["t0"]), "src1": _r(S[s]["t1"])}
                | ({"reasons": why} if (why := off_unless_kept(s)) else {})
                for s in sids
                if s in S
            ]
        if said and said[n]:
            e["words"] = said[n]
        cuts.append(e)

    # removed: every sentence not in the kept list (the words engine keeps all but the cut ones; the silence and
    # auto-editor engines keep a sentence only when it lies wholly inside a piece), with why it is out
    by = {k for k, who in (made_by or {}).items() if who in ("agent", "model")}
    stayed = Stayed(words, {k: s for k, s in S.items() if "w0" in s}, pieces, gone, lang, trims) if words else None
    kept = {int(x) for x in edl.get("kept_sentences") or []}
    out_sids = sorted(set(S) - kept) if "kept_sentences" in edl else sorted(int(x) for x in edl.get("cut_sentences") or [])
    removed = []
    scanned = set(edl.get("scan_dropped") or []) | (scanned or set())
    noted = noted_reasons(edl.get("warnings") or [])
    for sid in out_sids:
        s = S.get(sid)
        if s is None:
            continue
        why = sorted(set(flags.get(sid, [])) & CUT_FLAGS) if board is None else []
        if sid in (edits_cut or set()):
            why.append("edits.json")
        if not why and (said := (edl.get("cut_reasons") or {}).get(str(sid))):
            why = [said]
        if not why or sid in scanned:
            if board is not None and sid not in scanned:
                why = [board.get(sid, "unknown")]
            else:
                why = [why_removed(s, edl, pieces, noted, shortened or set(), scanned)]
        codes = ["agent" if r == "edits.json" and f"cut/{sid}" in by else r for r in why]
        removed.append(
            entry(
                [ms(float(s["t0"])), ms(float(s["t1"]))],
                [str(s.get("text", "")), why],
                "take",
                sid=sid,
                src0=_r(s["t0"]),
                src1=_r(s["t1"]),
                text="a private sentence" if "scan" in why else str(s.get("text", "")),
                reasons=why,
                says=why_cut.cut(codes, len(str(s.get("text", "")).split())),
                _codes=codes,
                **({"stays": found} if stayed and (found := stayed.sentence(s, why)) else {}),
                stale=False,
                **({"chosen_by": "model"} if by_model.get(sid, set()) & set(why) else {}),
            )
        )
    # and the stretches without words a person left out, or the cut itself although something loud happens there
    silent = [(*cut_spans.parse(x), "edits.json") for x in cut_out or []]
    silent += [("main", ms(x["src0"]), ms(x["src1"]), str(x["why"])) for x in edl.get("left_out") or []]
    for rush, a, b, reason in silent:
        t0, t1 = a / 1000, b / 1000
        if any(p.rush == rush and p.src0 <= (t0 + t1) / 2 < p.src1 for p in pieces):
            continue  # asked for since the cut ran: it is still in this edit
        code = "agent" if f"cut_spans/{cut_spans.name(rush, a, b)}" in by else reason
        removed.append(
            entry(
                [rush, a, b],
                [[reason]],
                "take",
                rush=rush,
                src0=_r(t0),
                src1=_r(t1),
                text="",
                reasons=[reason],
                says=why_cut.cut([code]),
                _codes=[code],
                stale=False,
            )
        )
    removed.sort(key=lambda e: (e["src0"], e.get("sid", -1)))

    # trims: every word-level trim candidate (rushes.trims). The key is the removed words' take-time span, the same
    # anchor trims.json writes (trim:<rush>:<ms0>-<ms1>); the rev changes when it is vetoed or its cut points move.
    trim_entries = []
    for t in trims or []:
        cut = t.get("action") == "cut"
        whose = [h for h in hand or [] if h["w0"] <= int(t["w0"]) <= h["w1"]] if t.get("why") == "hand" and "w0" in t else []
        code = "agent" if any(f"cut_words/{h['ref']}" in by for h in whose) else t.get("why") or str(t["reason"])
        trim_entries.append(
            entry(
                [str(t["rush"]), ms(float(t["t0"])), ms(float(t["t1"]))],
                [
                    t.get("action"),
                    None if cut else t.get("why"),
                    ms(float(t["cut0"])) if cut else None,
                    ms(float(t["cut1"])) if cut else None,
                ],
                "take",
                rush=str(t["rush"]),
                reason=str(t["reason"]),
                text=" ".join(str(w) for w in t.get("words") or []),
                action=str(t.get("action")),
                why=t.get("why"),
                says=why_cut.trim(t | {"why": code}) if cut else why_cut.trim(t),
                _codes=[code],
                **({"stays": found} if stayed and (found := stayed.trim(t)) else {}),
                src0=_r(t["t0"]),
                src1=_r(t["t1"]),
                cut0=_r(t["cut0"]) if cut else None,
                cut1=_r(t["cut1"]) if cut else None,
                ref=str(t.get("anchor", "")),
                stale=False,
                _ord=[_r(t["t0"]), str(t["reason"])],
            )
        )
    trim_entries.sort(key=lambda e: (e["src0"], e["src1"]))

    chapters = []
    for c in edl.get("chapters") or []:
        psid = plan_sentence(c, plan or [], kept) if plan else c.get("id")
        s = S.get(int(psid)) if psid is not None else None
        if s is not None:
            t = float(s["t0"])
            key, src, anchor = [ms(t)], _r(t), "take"
        elif psid is not None:
            key, src, anchor = ["sid", int(psid)], None, "sentence"
        else:
            key, src, anchor = ["out", ms(float(c["t"])), str(c["title"])], None, "out"
        chapters.append(
            entry(
                key,
                [str(c["title"]), c.get("id")],
                anchor,
                t=_r(c["t"]),
                title=str(c["title"]),
                sid=c.get("id"),
                plan_sid=psid,
                src=src,
                stale=False,
                _ord=[_r(c["t"]), c.get("id")],
                **({"chosen_by": "model"} if plan_source == "llm" else {}),
            )
        )
    chapters.sort(key=lambda e: e["t"])

    cues = list(cues or [])
    placed = list(placement or [])
    if placed and len(placed) != len(cues):
        warnings.append(f"caption placement has {len(placed)} boxes for {len(cues)} cues: placement left out")
        placed = []
    captions = []
    for i, c in enumerate(cues):
        w0 = W.get(int(c["w0"])) if c.get("w0") is not None else None
        if w0 is not None:
            t = float(w0["t0"])
            at: int | None = ms(t)
        else:
            snapped = an.at_out(float(c["t0"]))
            at = snapped[1] if snapped else None
        pl = {k: placed[i][k] for k in ("baseline", "style", "box") if k in placed[i]} if placed else None
        key = [at] if at is not None else ["out", ms(float(c["t0"]))]
        reason = str(c.get("reason") or "")
        e = entry(
            key,
            [" ".join(str(c["text"]).split()), c.get("w1"), pl] + ([reason] if reason else []),
            "take" if at is not None else "out",
            t0=_r(c["t0"]),
            t1=_r(c["t1"]),
            src=at / 1000 if at is not None else None,
            text=str(c["text"]),
            **({"reason": reason} if reason else {}),
            stale="captions" in stale,
            _ord=[_r(c["t0"]), c.get("w0"), i],
        )
        if pl is not None:
            e["placement"] = pl
        captions.append(e)
    captions.sort(key=lambda e: e["t0"])

    gfx = []
    for g in graphics or []:
        kind = norm_kind(g["kind"])
        a = g.get("anchor") or {}
        anchor = "take"
        if a.get("end"):
            key, src, anchor = [kind, "end"], None, "end"
        elif "sid" in a and int(a["sid"]) in S:
            t = float(S[int(a["sid"])]["t0"])
            key, src = [kind, ms(t), *([int(a["k"])] if "k" in a else [])], _r(t)
        elif "sid" in a:
            key, src, anchor = [kind, "sid", int(a["sid"]), *([int(a["k"])] if "k" in a else [])], None, "sentence"
        elif "t" in a:
            m = an.snap_ms(float(a["t"]))
            key, src = [kind, m], m / 1000
        else:
            at = an.at_graphic(int(g["f0"]))
            key, src = ([kind, at[1]], at[1] / 1000) if at else ([kind, "out", int(g["f0"])], None)
            anchor = "take" if at else "out"
        box = g.get("box")
        gfx.append(
            entry(
                key,
                [
                    str(g.get("template", "")),
                    g.get("params") or {},
                    _box(box),
                    int(g["f0"]),
                    _r(g["out0"]),
                    int(g["f1"]) - int(g["f0"]),
                    str(g.get("reason") or ""),
                ],
                anchor=anchor,
                kind=kind,
                template=str(g.get("template", "")),
                params=g.get("params") or {},
                reason=str(g.get("reason") or ""),
                out0=_r(g["out0"]),
                out1=_r(g["out1"]),
                f0=int(g["f0"]),
                f1=int(g["f1"]),
                src=src,
                box=box,
                ref=str(g.get("id", "")),
                clip=g.get("clip"),
                stale="graphics" in stale,
                _ord=[int(g["f0"]), str(g.get("id", ""))],
            )
        )
    gfx.sort(key=lambda e: (e["f0"], e["kind"], e["key"] and canon(e["key"])))

    ovs = []
    for o in overlays or []:
        f0, f1 = round(float(o["out0"]) * fps), round(float(o["out1"]) * fps)
        a0, a1 = an.at_frame(f0), an.at_frame(f1, end=True)
        box = o.get("box")
        kind, owner = norm_kind(o.get("kind", "overlay")), str(o.get("owner", ""))
        key = [owner, kind, a0[0], a0[1]] if a0 else [owner, kind, "out", f0]
        decision = {k: o[k] for k in ("corner", "reason", "params") if k in o}
        ovs.append(
            entry(
                key,
                [list(a1) if a1 else ["out", f1], _box(box), _box(o.get("content")), decision],
                "take" if a0 else "out",
                kind=kind,
                owner=owner,
                out0=_r(o["out0"]),
                out1=_r(o["out1"]),
                src0=a0[1] / 1000 if a0 else None,
                src1=a1[1] / 1000 if a1 else None,
                **({"box": box} if box else {}),
                ref=str(o.get("id", "")),
                stale=f"overlays:{owner}" in stale,
                _ord=[_r(o["out0"]), str(o.get("id", ""))],
                **decision,
            )
        )
    ovs.sort(key=lambda e: (e["out0"], e["owner"], canon(e["key"])))

    out = {
        "cuts": cuts,
        "removed": removed,
        "trims": trim_entries,
        "chapters": chapters,
        "captions": captions,
        "graphics": gfx,
        "overlays": ovs,
    }
    if intro := edl.get("intro"):
        key = list(intro.get("key") or ["requested", "after_hook"])
        out["intro"] = [
            entry(
                key,
                [intro["place"], intro["frames"], intro["reason"]],
                "take" if intro.get("at_take") is not None else "out",
                place=str(intro["place"]),
                requested=str(intro.get("requested", "after_hook")),
                src=intro.get("at_take"),
                out0=intro.get("at", 0.0),
                hook_sid=intro.get("hook_sid"),
                duration=float(intro["duration"]),
                reason=str(intro["reason"]),
                stale=False,
            )
        ]
    if cold := edl.get("cold_open"):
        out["cold_open"] = [
            entry(
                list(cold["key"]),
                [cold["sids"], cold["reason"]],
                "take",
                sids=[int(i) for i in cold["sids"]],
                source=str(cold["source"]),
                reason=str(cold["reason"]),
                text=str(cold["text"]),
                out0=0.0,
                out1=_r(cold["end"]),
                stale=False,
            )
        ]
    if joins:  # J-cuts, L-cuts and voices that lead a picture (cut.split_edits): ids as the steps gave them
        out["joins"] = [
            entry(
                list(j["key"]),
                [j["kind"], j["frames"]],
                "take",
                kind=str(j["kind"]),
                frames=int(j["frames"]),
                out0=_r(j["out"]),
                reason=str(j["reason"]),
                stale=str(j["owner"]) in stale,
                _ord=[_r(j["out"])],
            )
            for j in sorted(joins, key=lambda j: j["out"])
        ]
    if moves:  # camera moves (work/moves.json): the same ids the moves stage gave them
        mv = []
        for m in moves:
            src = m.get("src0")
            key = m.get("key") or [m["kind"], m.get("rush", "main"), ms(float(src)) if src is not None else None]
            e = entry(
                key,
                [m["scale0"], m["scale1"], m["ease"], int(m["f1"]) - int(m["f0"]), m["centre"]],
                "take" if src is not None else "out",
                kind=str(m["kind"]),
                out0=_r(m["out0"]),
                out1=_r(m["out1"]),
                src=_r(src) if src is not None else None,
                scale0=float(m["scale0"]),
                scale1=float(m["scale1"]),
                ease=str(m["ease"]),
                reason=str(m.get("reason", "")),
                ref=str(m.get("id", "")),
                stale="moves" in stale,
                _ord=[int(m["f0"])],
            )
            if m.get("centre"):  # the framing, so the studio can draw and drag the crop
                e["centre"] = [[_r(c[0]), _r(c[1])] for c in m["centre"]]
            mv.append(e)
        mv.sort(key=lambda e: e["out0"])
        out["moves"] = mv
    if sound:  # the soundscape (work/audio.json sound.decisions, work/sfx.json events): ids as the stages gave them
        snd = []
        for d in sound:
            kind = str(d["kind"])
            key = list(d["key"])
            e = entry(
                key,
                [d.get("choice"), d.get("t0"), d.get("t1"), *([d["track"]["start"]] if d.get("track") else [])],
                "take" if kind == "sfx" and "out" not in key else ("out" if kind == "sfx" else "section"),
                kind=kind,
                choice=str(d.get("choice") or "none"),
                out0=None if d.get("t0") is None else _r(d["t0"]),
                out1=None if d.get("t1") is None else _r(d["t1"]),
                reason=str(d.get("reason") or ""),
                ref=str(d.get("ref") or ""),
                stale=f"sound:{'sfx' if kind == 'sfx' else 'beds'}" in stale,
                _ord=[d.get("t0") or 0.0, kind],
                **({"candidates": [str(c) for c in d["candidates"]]} if d.get("candidates") else {}),
                **({"track": d["track"]} if d.get("track") else {}),
            )
            snd.append(e)
        snd.sort(key=lambda e: (e["out0"] or 0.0, e["kind"]))
        out["sound"] = snd
    if broll:  # B-roll spans (work/broll.json): the same ids the broll stage gave them
        bl = []
        for b in broll:
            e = entry(
                list(b["key"]),
                # rev: everything a person can change; the window (which part of the clip shows) and its speed too
                [
                    int(b["f1"]) - int(b["f0"]),
                    b["layout"],
                    b["playback"],
                    b["overrun"],
                    int(b.get("clip_f0") or 0),
                    float(b.get("speed") or 1.0),
                ],
                "take",
                kind=str(b["insert"]),
                insert=str(b["insert"]),
                phrase=str(b.get("phrase", "")),
                layout=str(b["layout"]),
                out0=_r(b["out0"]),
                out1=_r(b["out1"]),
                src=_r(b["src"]),
                reason=str(b.get("reason", "")),
                ref=str(b.get("id", "")),
                stale="broll" in stale,
                _ord=[int(b["f0"])],
            )
            bl.append(e)
        bl.sort(key=lambda e: e["out0"])
        out["broll"] = bl
    if cards:
        from .cards import safe_card_data  # noqa: PLC0415

        cs = []
        for raw_card in cards:
            c = safe_card_data(raw_card)
            cs.append(
                entry(
                    list(c["key"]),
                    [int(c["f1"]) - int(c["f0"]), c["url"], c["phrase"]],
                    "take",
                    url=str(c["url"]),
                    phrase=str(c["phrase"]),
                    out0=_r(c["out0"]),
                    out1=_r(c["out1"]),
                    src=_r(c["src"]),
                    reason=str(c.get("reason", "")),
                    ref=str(c.get("id", "")),
                    stale="cards" in stale,
                    _ord=[int(c["f0"])],
                )
            )
        cs.sort(key=lambda e: e["out0"])
        out["cards"] = cs
    if layout:  # face beats (work/layout.json): the same ids the layout stage gave them
        ly = []
        for a in layout:
            e = entry(
                list(a["key"]),
                [int(a["f1"]) - int(a["f0"]), a.get("sids") or []],
                "take",
                kind="face",
                out0=_r(a["out0"]),
                out1=_r(a["out1"]),
                src=_r(a["src"]),
                text=str(a.get("text", "")),
                reason=str(a.get("reason", "")),
                cues=[str(c) for c in a.get("cues") or []],
                ref=str(a.get("id", "")),
                stale="layout" in stale,
                _ord=[int(a["f0"])],
            )
            ly.append(e)
        ly.sort(key=lambda e: e["out0"])
        out["layout"] = ly
    for name, entries in out.items():
        if name == "cards":
            assign_ids(entries, lambda e: "card")
        elif name == "broll":
            assign_ids(entries, lambda e: "broll")
        elif name == "layout":
            assign_ids(entries, lambda e: "layout")
        elif name == "moves":
            assign_ids(entries, lambda e: "cover" if e["kind"] in ("cut-cover", "dissolve") else "move")
        elif name == "sound":
            # Only the stage saw all the candidates that share an anchor.
            for e in entries:
                if e["kind"] == "sfx" and e["ref"].startswith("sfx:"):
                    e["id"] = e["ref"]
            assign_ids([e for e in entries if "id" not in e], lambda e: e["kind"])
        elif name in PREFIX:
            assign_ids(entries, lambda e, p=PREFIX[name]: p)
        else:
            base = "graphic" if name == "graphics" else "overlay"
            assign_ids(entries, lambda e, b=base: f"{b}:{e['kind']}")
        for k, e in enumerate(entries, 1):
            e["n"] = k
    return {
        "id_scheme": ID_SCHEME,
        "out_fps": fps,
        "runtime": _r(edl.get("runtime") or (pieces[-1].out1 if pieces else 0.0)),
        **({"master_offset_s": off} if (off := master_offset_s(edl, master)) else {}),
        "source_duration": _r(edl.get("source_duration") or 0.0),
        "counts": {k: len(v) for k, v in out.items()},
        **{k: [_order(e) for e in v] for k, v in out.items()},
        "gaps": gaps(
            {**out, "source_duration": edl.get("source_duration") or 0.0},
            pieces,
            str(edl.get("engine", "words")),
            damaged or [],
            board is not None,
            by,
        ),
        "warnings": warnings,
    }


def _box(b: dict | None) -> list[float] | None:
    return [round(float(b.get(k, 0.0)), 4) for k in ("x", "y", "w", "h")] if b else None


_FIRST = ("id", "rev", "n", "anchor", "key")


def _order(e: dict) -> dict:
    return {**{k: e[k] for k in _FIRST}, **{k: v for k, v in e.items() if k not in _FIRST and not k.startswith("_")}}


# ------------------------------------------------------------------------------------------------ files
def _opt(work: Path, name: str, artifact: str, inputs: list[str], missing: list[str], why: str):  # noqa: ANN202
    p = work / f"{name}.json"
    if not p.exists():
        missing.append(f"work/{name}.json ({why})")
        return None
    inputs.append(f"work/{name}.json")
    return read_artifact(p, artifact)


def _track(fitted: dict) -> dict:
    """Where in its track the music of one's own starts and ends, for the studio (``audio.bedfit.fit``)."""
    ending = fitted.get("ending") or {}
    return {
        "length": fitted["used_s"],
        "start": fitted["start_s"],
        "end": fitted.get("end_s"),
        "own_ending": bool(ending) and "skipped" not in ending,
        **({"ending_film": ending["film_s"]} if "film_s" in ending else {}),
        **({"why_not": ending["skipped"]} if "skipped" in ending else {}),
        "wave": fitted["wave"],
        "steps": fitted["steps"],
    }


def _sound(work: Path, inputs: list[str], runtime: float) -> list[dict]:
    """The soundscape's decisions: music sections and the ambience (work/audio.json), each placed SFX (work/sfx.json)."""
    out: list[dict] = []
    if (work / "audio.json").exists():
        audio = read_artifact(work / "audio.json", "audio")
        generated = (audio.get("generated_music") or {}).get("generated")
        # The simple chain records its explicit bed only in the list of completed steps.
        bed = (audio.get("stages") or {}).get("music") or {}
        if generated or bed or any(str(step).startswith("music bed ") for step in audio.get("steps", [])):
            out.append(
                {
                    "kind": "music",
                    "key": ["music", "full"],
                    "t0": 0.0,
                    "t1": runtime,
                    "choice": "generated" if generated else bed.get("file") or "explicit",
                    "reason": "audio.music_generate" if generated else "audio.music",
                    **({"track": _track(fitted)} if (fitted := audio.get("music_bed")) and "wave" in fitted else {}),
                }
            )
        for d in (audio.get("sound") or {}).get("decisions") or []:
            cands = [c["id"] if isinstance(c, dict) else c for c in d.get("candidates") or []]
            out.append(
                {
                    "kind": d["kind"],
                    "key": d["key"],
                    "choice": d.get("chosen"),
                    "t0": d.get("t0"),
                    "t1": d.get("t1"),
                    "reason": d.get("reason"),
                    "ref": d.get("id"),
                    "candidates": cands,
                }  # fmt: skip
            )
        if out:
            inputs.append("work/audio.json")
    if (work / "sfx.json").exists():
        evs = read_artifact(work / "sfx.json", "sfx").get("events") or []
        for e in evs:
            reason = f"{e['asset']} on the {e['kind']} ({e.get('reason') or e.get('ref') or 'event'})"
            out.append(
                {"kind": "sfx", "key": e["key"], "choice": e["asset"], "t0": e["t"], "t1": None, "reason": reason, "ref": e["id"]}
            )
        if evs:
            inputs.append("work/sfx.json")
    return out


def _state(run: Path) -> dict:
    try:
        st = jload(run / "state.json")
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


DEFAULT_PRODUCER = {"work/captions.json": "captions", "work/words_out.json": "captions", "work/graphics.json": "graphics"}


def stale_against_edl(run: Path, rel: str, state: dict) -> tuple[bool, str, str]:
    """Is ``rel`` (a stage output) older than the current ``work/edl.json``? Returns (stale, producing stage, how).

    1. ``inputs``: the producing stage recorded the fingerprint of ``work/edl.json`` it last ran on
       (``state.json`` ``stages.<stage>.inputs``); stale when that differs from the fingerprint now (the same
       ``run_file_fp`` the cache key uses). A forced re-run of the cut that rewrites an identical EDL under the same
       key leaves its consumers fresh, as their cache does.
    2. ``mtime``: runs from before stages recorded their inputs: the file is older than edl.json."""
    from .pipeline import run_file_fp  # noqa: PLC0415

    files = state.get("files") or {}
    rec = files.get(rel) if isinstance(files.get(rel), dict) else {}
    stage = str(rec.get("stage") or DEFAULT_PRODUCER.get(rel) or Path(rel).stem)
    edl = run / "work" / "edl.json"
    got = ((state.get("stages") or {}).get(stage) or {}).get("inputs")
    if isinstance(got, dict) and "work/edl.json" in got:
        return got["work/edl.json"] != run_file_fp(run, files, edl, stage), stage, "inputs"
    p = run / rel
    return p.exists() and p.stat().st_mtime_ns < edl.stat().st_mtime_ns, stage, "mtime"


def draft_findings(findings: list[dict], captions: list[dict]) -> list[dict]:
    """The draft review's findings for the pack; one that corrects a caption carries the change to propose, with the id
    and revision of the current cue."""
    result = []
    for f in findings:
        item = {k: f[k] for k in ("time", "kind", "reason")}
        if f["kind"] == "caption" and f.get("replacement"):
            matches = [c for c in captions if c["t0"] <= f["time"] < c["t1"] and not c.get("stale")]
            if len(matches) == 1:
                cue = matches[0]
                item["decision"] = {"id": cue["id"], "rev": cue["rev"], "action": "change", "text": f["replacement"]}
        result.append(item)
    return result


def made_by(take: Path) -> dict[str, str]:
    """Who made each edit that is in force, by its entry in the history (``cut/12`` -> ``agent``)."""
    from . import edit_history, edit_log  # noqa: PLC0415

    if not (Path(take) / edit_log.LOG).is_file():
        return {}
    try:
        rows = edit_log._update(Path(take), read_only=True)[1]["operations"]
    except RushesError:  # a damaged history is said where it is shown; the review does not stop for it
        return {}
    off = edit_history._undone(rows)
    return {c["entry"]: r["by"] for r in rows if r["op"] not in off for c in r.get("set", []) if "to" in c}


def spoken_language(work: Path) -> str:
    """The language of the transcript; English where no step wrote one down, as the profile's own default."""
    p = work / "transcribe.json"
    return str(read_artifact(p, "transcribe").get("language") or "en") if p.exists() else "en"


def damaged_spans(work: Path) -> list[tuple[float, float]]:
    """The stretches with a damaged picture, in any camera (``work/analysis.json``), in Take time."""
    from . import damage  # noqa: PLC0415

    p = work / "analysis.json"
    rushes = (read_artifact(p, "analysis").get("rushes") or {}) if p.exists() else {}
    return [span for rush in rushes.values() for span in damage.take_spans(rush) if span[1] - span[0] > damage.HOLD_S + 1e-6]


def between(p: dict, before: dict, after: dict, offset: float = 0.0) -> str:
    """Why the edit jumps from one part to the next: what lies between them in the recording. Of two parts that do not follow
    each other there, what comes after the first and what comes before the second."""
    near = lambda x, y: abs(float(x) - float(y)) < GAP_S  # noqa: E731
    rush = [e.get("rush") or "main" for e in (before, after)]
    ends = [g for g in p["gaps"] if g["rush"] == rush[0] and near(g["src0"], before["src1"])]
    starts = [g for g in p["gaps"] if g["rush"] == rush[1] and near(g["src1"], after["src0"])]
    found = [g for g in ends if g in starts] or [*ends, *starts]
    return " / ".join(dict.fromkeys(why_cut.line(g, offset) for g in found))


def split_joins(edl: dict, broll: dict | None, layout: dict | None) -> list[dict]:
    """Every join ``cut.split_edits`` split, from the steps that did it: ``{key, kind, frames, out, reason, owner}``."""
    rows = [{**j, "owner": "cuts"} for j in edl.get("joins") or [] if j["kind"] != "straight"]
    fps = output_fps(edl)
    leads = [(s[k], "broll") for s in (broll or {}).get("spans") or [] for k in ("voice", "voice_out") if s.get(k)]
    leads += [(s, "layout") for s in (layout or {}).get("switches") or []]
    for v, owner in leads:
        if "key" in v:
            row = {"key": v["key"], "kind": "J", "frames": abs(int(v["lead"])), "out": int(v["f"]) / fps, "reason": v["reason"]}
            rows.append({**row, "owner": owner})
    return rows


def build(
    run: Path,
    dest: Path | None = None,
    *,
    take: Path | None = None,
    max_chars: int = 32,
    lines: int = 1,
    live: Callable[[str], bool] | None = None,
    draft: bool = False,
    cuts_only: bool = False,
) -> dict:
    """Read a run folder's work files, write ``<dest>/review.json`` and ``<dest>/review.md`` (``dest`` defaults to
    ``<run>/work/draft``) and return the pack with ``path`` and ``summary``. ``take`` is the take folder (its
    ``edits.json`` names sentences a person cut); ``max_chars``/``lines`` rebuild caption cues for runs whose
    captions.json has no cue list; ``live(owner)`` filters overlay files the way the render does. Needs
    ``work/edl.json``; everything else is optional and listed under ``missing`` when absent. Use draft decisions for
    an explicit draft or when the last completed draft is newer than the edit and master. ``cuts_only``: what was cut and why
    (``cuts``, ``removed``, ``trims``, ``gaps``); nothing else is read and nothing is written."""
    run = Path(run)
    work = run / "work"
    edl_path = work / "edl.json"
    if not edl_path.exists():
        raise RushesError(
            "usage",
            f"no edit to review: {edl_path} not found",
            fix="run the pipeline up to the cut first: rushes run <take> --to cut (or rushes draft <take>)",
            file=str(edl_path),
        )
    # Shared stages (including the cut) run in the parent. Picture stages run in the draft subtree.
    subtree = work / DRAFT_DIR
    draft_work = subtree / "work"
    record = subtree / "draft.json"
    if record.is_file() and record.stat().st_mtime_ns >= edl_path.stat().st_mtime_ns:
        master = run / "out" / "master.json"
        draft = draft or not master.exists() or record.stat().st_mtime_ns >= master.stat().st_mtime_ns

    draft_inputs: set[str] = set()

    def decision_file(name: str) -> Path:
        if draft and (draft_work / name).is_file():
            draft_inputs.add(f"work/{name}")
            return draft_work / name
        return work / name

    def optional(name: str) -> dict | None:
        path = decision_file(f"{name}.json")
        if cuts_only:
            return None
        return read_artifact(path, name) if path.exists() else None

    inputs, missing, warnings = ["work/edl.json"], [], []
    edl = read_artifact(edl_path, "edl")
    words = _opt(work, "words", "words", inputs, missing, "caption and graphic anchors fall back to snapped times")
    sentences = _opt(work, "sentences", "sentences", inputs, missing, "no sentence text or removed sentences")
    plan = _opt(work, "plan", "plan", inputs, missing, "chapters are anchored on their first kept sentence")
    flags = _opt(work, "flags", "flags", inputs, missing, "removed sentences carry no retake reasons")
    cap = gfx = None
    if not cuts_only:
        cap = _opt(decision_file("captions.json").parent, "captions", "captions", inputs, missing, "no caption cues or placement")
        gfx = _opt(decision_file("graphics.json").parent, "graphics", "graphics", inputs, missing, "no graphics")
    sound = [] if cuts_only else _sound(work, inputs, edl["runtime"])
    trims = None  # optional and quiet when absent: runs cut before word-level trims existed have none to list
    if (work / "trims.json").exists():
        trims = read_artifact(work / "trims.json", "trims")
        inputs.append("work/trims.json")
    mvs = optional("moves")
    if mvs and mvs.get("dissolves"):  # the quiet cut covers by dissolve are listed (and vetoable) beside the moves
        flat = {"scale0": 1.0, "scale1": 1.0, "ease": "hold", "centre": [[0.5, 0.5], [0.5, 0.5]]}
        mvs = {**mvs, "moves": [*(mvs.get("moves") or []), *({**flat, **d} for d in mvs["dissolves"])]}
    if mvs and mvs.get("moves"):
        inputs.append("work/moves.json")
    brs = optional("broll")
    if brs and brs.get("spans"):
        inputs.append("work/broll.json")
    cards_doc = optional("cards")
    if cards_doc and cards_doc.get("cards"):
        inputs.append("work/cards.json")
    lay = optional("layout")
    if lay and lay.get("appearances"):
        inputs.append("work/layout.json")
    shortened, scanned = set(), set()  # sentences the cut left out for the length, and the ones the scan dropped
    for name, field, into in (("selection", "drop_sentences", shortened), ("scan", "dropped_sentences", scanned)):
        if (work / f"{name}.json").exists():
            into.update(int(x) for x in read_artifact(work / f"{name}.json", name).get(field) or [])
            inputs.append(f"work/{name}.json")
    board = board_reasons(work, sentences or [])
    if board is not None:
        inputs += [f"work/{n}/cut.json" for n in ("pins", "followed") if (work / n / "cut.json").exists()]
    edits_cut: set[int] = set()
    cut_out: list[str] = []
    if take is not None and (Path(take) / "edits.json").exists():
        ed = read_artifact(Path(take) / "edits.json", "edits")
        edits_cut, cut_out = {int(x) for x in ed.get("cut") or []}, list(ed.get("cut_spans") or [])
        inputs.append("<take>/edits.json")

    state = _state(run)
    draft_state = _state(subtree) if draft else {}
    stale: set[str] = set()

    def check(rel: str, section: str, what: str) -> None:
        if rel in draft_inputs:
            if (draft_work / "edl.json").exists():
                old, stage, how = stale_against_edl(subtree, rel, draft_state)
            else:
                old, stage, how = (subtree / rel).stat().st_mtime_ns < edl_path.stat().st_mtime_ns, Path(rel).stem, "mtime"
        else:
            old, stage, how = stale_against_edl(run, rel, state)
        if old:
            stale.add(section)
            why = "ran on an older work/edl.json" if how == "inputs" else "is older than work/edl.json"
            warnings.append(
                f"{rel} ({stage} stage) {why}: its {what} are marked stale; refresh them with "
                f"`rushes run <take> --profile <profile> --force --only {stage}`"
            )

    cues = (cap or {}).get("cues")
    cap_src = "work/captions.json"
    if cap is not None and cues is None:
        wp = decision_file("words_out.json")
        if wp.exists():
            cuts = [float(p["out1"]) for p in edl["pieces"][:-1]]
            cues = caption_cues(read_artifact(wp, "words_out"), max_chars, lines, cuts)
            inputs.append("work/words_out.json")
            cap_src = "work/words_out.json"
            warnings.append(
                "captions.json has no cue list (written by an older rushes): cues rebuilt from words_out.json with "
                f"captions.max_chars={max_chars}, lines={lines} and today's caption reading rules (the older run may "
                "have grouped and timed them differently); ids anchor on snapped times; re-run captions for exact cues"
            )
    if cues:
        check(cap_src, "captions", "captions")
    if gfx and gfx.get("cues"):
        check("work/graphics.json", "graphics", "graphics")
    if mvs and mvs.get("moves"):
        check("work/moves.json", "moves", "camera moves")
    if sound:
        if any(d["kind"] != "sfx" for d in sound):
            check("work/audio.json", "sound:beds", "music and ambience choices")
        if any(d["kind"] == "sfx" for d in sound):
            check("work/sfx.json", "sound:sfx", "sound effects")
    if brs and brs.get("spans"):
        check("work/broll.json", "broll", "B-roll spans")
    if cards_doc and cards_doc.get("cards"):
        check("work/cards.json", "cards", "source cards")
    if lay and lay.get("appearances"):
        check("work/layout.json", "layout", "face beats")
    placement = ((cap or {}).get("placement") or {}).get("cues") or None
    ovs = []
    odir = work / "overlays"
    overlays = {} if cuts_only else {f.name: f for f in odir.glob("*.json")}
    if draft and not cuts_only:
        overlays.update({f.name: f for f in (draft_work / "overlays").glob("*.json")})
    for _, f in sorted(overlays.items()):
        if f.stem in ("graphics", "broll", "cards", "layout", "captions") or (live is not None and not live(f.stem)):
            continue  # these stages are listed from their own artifacts, with their own ids
        rel = f"work/overlays/{f.name}"
        if f.parent.parent == draft_work:
            draft_inputs.add(rel)
        inputs.append(rel)
        got = [dict(o, owner=o.get("owner") or f.stem) for o in read_artifact(f, "overlays").get("overlays") or []]
        if got:
            check(rel, f"overlays:{f.stem}", f"{f.stem} overlays")
        ovs += got
    p = pack(
        edl,
        words=words,
        sentences=sentences,
        cues=cues,
        placement=placement if cues else None,
        graphics=(gfx or {}).get("cues") if gfx else None,
        overlays=ovs,
        plan=(plan or {}).get("chapters") if plan else None,
        plan_source=(plan or {}).get("source") if plan else None,
        flags=flags,
        model_flags=jload(work / "flags.json").get("model") if flags is not None else None,
        edits_cut=edits_cut,
        cut_out=cut_out,
        shortened=shortened,
        scanned=scanned,
        board=board,
        stale=stale,
        sound=sound or None,
        trims=(trims or {}).get("items") if trims else None,
        hand=(trims or {}).get("hand"),
        tight=(trims or {}).get("tight_words"),
        moves=(mvs or {}).get("moves") or None,
        broll=(brs or {}).get("spans") or None,
        cards=(cards_doc or {}).get("cards") or None,
        master=jload(run / "out" / "master.json") if (run / "out" / "master.json").exists() else None,
        layout=(lay or {}).get("appearances") or None,
        joins=split_joins(edl, brs, lay) or None,
        made_by=made_by(take) if take is not None else None,
        damaged=damaged_spans(work),
        lang=spoken_language(work),
    )
    if cuts_only:
        return p
    if draft and record.is_file() and record.stat().st_mtime_ns >= edl_path.stat().st_mtime_ns:
        if findings := jload(record).get("findings"):
            p["findings"] = draft_findings(findings, p["captions"])
            warnings.extend(f"{f['time']:.3f} s — {f['reason']}" for f in p["findings"])
    # QA measures the finished edit. A draft can have different picture events even with the same cuts.
    qa_path = run / "out/qa.json"
    if not draft and qa_path.exists() and not stale_against_edl(run, "out/qa.json", state)[0]:
        info = read_artifact(qa_path, "qa").get("info") or {}
        if spans := (info.get("static_stretch") or {}).get("stretches"):
            inputs.append("out/qa.json")
            warnings.extend(f"No picture change from {s['t0']:.3f}–{s['t1']:.3f} s ({s['s']:g} s)" for s in spans)
    sj = run / "out" / "shorts.json"
    if sj.exists():  # derived from a passed master: listed when the shorts stage ran
        p["shorts"] = shorts_entries(read_artifact(sj, "shorts"))
        inputs.append("out/shorts.json")
        if any(e.get("legacy") for e in p["shorts"]):
            warnings.append("out/shorts.json was written by an older rushes (no review ids): re-run the shorts stage")
        for e in read_artifact(sj, "shorts"):
            if e.get("mezzanine_fallback"):
                warnings.append(
                    f"short {e.get('id') or e.get('file')}: built from the source, not the mezzanine ({e['mezzanine_fallback']})"
                )
    dest = Path(dest) if dest else work / DRAFT_DIR
    inputs = [f"work/{DRAFT_DIR}/{rel}" if rel in draft_inputs else rel for rel in inputs]
    videos = sorted((work / DRAFT_DIR).glob("*.mp4")) if (work / DRAFT_DIR).is_dir() else []
    review_md = run / "out" / "review" / "review.md"
    p["warnings"] = warnings + p["warnings"]
    p["inputs"] = inputs
    p["missing"] = missing
    p["links"] = {
        "draft": videos[0].relative_to(run).as_posix() if videos else None,
        "review": review_md.relative_to(run).as_posix() if review_md.exists() else None,
    }
    if take is not None:  # the steering thread (#40): what was said so far, and how to say more
        tp = Path(take) / "thread.json"  # rushes.thread's file, read here: that module would key every stage on the CLI
        msgs = (read_artifact(tp, "thread")["messages"] if tp.is_file() else [])[-THREAD_SHOWN:]
        p["thread"] = {
            "messages": [{k: m[k] for k in ("id", "from", "text", "status") if k in m} for m in msgs],
            "say": 'rushes thread say <take> --text "<the change in plain words>" [--at <output s> | --id <decision id>]',
        }
    dest.mkdir(parents=True, exist_ok=True)
    write_artifact(dest / "review.json", "review_pack", p)
    (dest / "review.md").write_text(markdown(p), encoding="utf-8")
    return {**p, "path": str(dest / "review.json"), "summary": str(dest / "review.md")}


def shorts_entries(items: list[dict]) -> list[dict]:
    """Review entries for the Shorts (``short:<h>``, with each crop hold's ``crop:<h>``) from ``out/shorts.json``."""
    out = []
    for k, it in enumerate(items, 1):
        f = Path(str(it.get("file", "")))
        e = {
            "n": k,
            "id": it.get("id") or f"short:legacy-{k}",
            "rev": it.get("rev") or "",
            "key": it.get("key") or [],
            "anchor": "take",
            "from": it.get("from"),
            "to": it.get("to"),
            "out0": _r(float(it["t0"])),
            "out1": _r(float(it["t1"])),
            "fit": it.get("fit", "blur"),
            "file": f"out/{f.name}",  # the Shorts live in the run's out/ (never an absolute path: the pack moves)
            "text": it.get("text", ""),
        }
        if not it.get("id"):
            e["legacy"] = True
        crop = it.get("crop") or {}
        if crop:
            e["crop"] = [{k2: g.get(k2) for k2 in ("id", "out0", "x", "face", "reason")} for g in crop.get("groups") or []]
            e["moves"] = [{k2: m.get(k2) for k2 in ("kind", "f0", "f1", "reason")} for m in crop.get("moves") or []]
        out.append(e)
    return out


# ------------------------------------------------------------------------------------------------ summary
THREAD_SHOWN = 20  # the newest thread messages listed in the pack


def _tc(t: float) -> str:
    m, s = divmod(max(0.0, float(t)), 60)
    return f"{int(m)}:{s:06.3f}"


def _cell(s: object, n: int = 70) -> str:
    t = str(s).replace("\n", " / ").replace("|", "\\|")
    return t if len(t) <= n else t[: n - 1] + "…"


def _idc(e: dict) -> str:
    return f"`{e['id']}`" + (" (stale)" if e.get("stale") else "")


def markdown(p: dict) -> str:
    """``review.md``: the decisions as tables, ids first, for a person or an agent reading the draft."""
    c = p["counts"]
    L = [
        "# Review pack",
        "",
        f"Runtime {_tc(p['runtime'])} at {p['out_fps']:g} fps. Decision ids ({p['id_scheme']}) name a decision and stay "
        "the same across re-runs while its anchor does; refer to them in feedback. `n` is only a position.",
        "",
        " · ".join(f"{k}: {v}" for k, v in c.items()),
        "",
    ]
    if p.get("links", {}).get("draft"):
        L += [f"Draft: `{p['links']['draft']}`", ""]
    if p.get("links", {}).get("review"):
        L += [f"Filmstrips at each cut and the gate table: `{p['links']['review']}` (`rushes review`)", ""]
    for w in p.get("warnings") or []:
        L.append(f"> warning: {w}")
    for m in p.get("missing") or []:
        L.append(f"> missing: {m}")
    if p.get("warnings") or p.get("missing"):
        L.append("")

    def table(title: str, head: list[str], rows: list[list]) -> None:
        if not rows:
            return
        L.extend([f"## {title}", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)])
        L.extend("| " + " | ".join(_cell(x, 200 if h == "why" else 70) for h, x in zip(head, r)) + " |" for r in rows)
        L.append("")

    table(
        "Cuts (kept pieces)",
        ["n", "id", "output", "source", "text"],
        [
            [
                e["n"],
                _idc(e),
                f"{_tc(e['out0'])}-{_tc(e['out1'])}",
                f"{e['rush']} {_tc(e['src0'])}-{_tc(e['src1'])}",
                e.get("text", ""),
            ]
            for e in p["cuts"]
        ],
    )
    table(
        "Left out between the parts, and why",
        ["output", "source", "why"],
        [[_tc(e["out0"]), f"{e['rush']} {_tc(e['src0'])}-{_tc(e['src1'])}", why_cut.line(e)] for e in p.get("gaps") or []],
    )
    table(
        "Removed sentences",
        ["n", "id", "source", "why", "text"],
        [
            [
                e["n"],
                _idc(e),
                f"{_tc(e['src0'])}-{_tc(e['src1'])}",
                why_cut.line(e),
                e["text"],
            ]
            for e in p["removed"]
        ],
    )
    table(
        "Word-level trims (fillers, repeats, false starts)",
        ["n", "id", "source", "why", "words"],
        [
            [
                e["n"],
                _idc(e),
                f"{_tc(e['src0'])}-{_tc(e['src1'])}",
                why_cut.line(e),
                e["text"],
            ]
            for e in p["trims"]
        ],
    )
    table(
        "Joins where the sound leads or trails the picture (cut.split_edits)",
        ["n", "id", "output", "kind", "frames", "why"],
        [
            [e["n"], _idc(e), _tc(e["out0"]), {"J": "sound first", "L": "picture first"}[e["kind"]], e["frames"], e["reason"]]
            for e in p.get("joins") or []
        ],
    )
    table("Chapters", ["n", "id", "output", "title"], [[e["n"], _idc(e), _tc(e["t"]), e["title"]] for e in p["chapters"]])
    table(
        "Graphics",
        ["n", "id", "output", "template", "text", "reason"],
        [
            [
                e["n"],
                _idc(e),
                f"{_tc(e['out0'])}-{_tc(e['out1'])}",
                e["template"],
                " / ".join(str(v) for v in e["params"].values()),
                e["reason"],
            ]
            for e in p["graphics"]
        ],
    )
    table(
        "Overlays",
        ["n", "id", "output", "owner", "placement", "why"],
        [
            [
                e["n"],
                _idc(e),
                f"{_tc(e['out0'])}-{_tc(e['out1'])}",
                e["owner"],
                e.get("corner") or ", ".join(f"{e['box'].get(k, 0):.2f}" for k in "xywh"),
                e.get("reason", ""),
            ]
            for e in p["overlays"]
        ],
    )
    table(
        "Shorts",
        ["n", "id", "output", "fit", "crop holds", "text"],
        [
            [e["n"], _idc(e), f"{_tc(e['out0'])}-{_tc(e['out1'])}", e["fit"], len(e.get("crop") or []), e["text"]]
            for e in p.get("shorts") or []
        ],
    )
    table(
        "Short crop holds",
        ["short", "id", "from (output)", "crop x", "why"],
        [
            [e["n"], f"`{g['id']}`", _tc(g["out0"]), g["x"], g["reason"]]
            for e in p.get("shorts") or []
            for g in e.get("crop") or []
        ],
    )
    table(
        "Camera moves",
        ["n", "id", "output", "move", "why"],
        [
            [
                e["n"],
                _idc(e),
                f"{_tc(e['out0'])}-{_tc(e['out1'])}",
                f"{e['kind']} {e['scale0']:.2f}-{e['scale1']:.2f}x",
                e["reason"],
            ]
            for e in p.get("moves") or []
        ],
    )
    table(
        "Sound",
        ["n", "id", "output", "choice", "why"],
        [
            [e["n"], _idc(e), "-" if e["out0"] is None else _tc(e["out0"]), f"{e['kind']}: {e['choice']}", e["reason"]]
            for e in p.get("sound") or []
        ],
    )
    table(
        "B-roll",
        ["n", "id", "output", "insert", "why"],
        [
            [e["n"], _idc(e), f"{_tc(e['out0'])}-{_tc(e['out1'])}", f"{e['insert']} ({e['layout']})", e["reason"]]
            for e in p.get("broll") or []
        ],
    )
    table(
        "Source cards",
        ["n", "id", "output", "source", "why"],
        [
            [e["n"], _idc(e), f"{_tc(e['out0'])}-{_tc(e['out1'])}", f"{e['phrase']} / {e['url']}", e["reason"]]
            for e in p.get("cards") or []
        ],
    )
    table(
        "Face beats",
        ["n", "id", "output", "why"],
        [[e["n"], _idc(e), f"{_tc(e['out0'])}-{_tc(e['out1'])}", e["reason"]] for e in p.get("layout") or []],
    )
    if any(e.get("reason") for e in p["captions"]):
        table(
            "Captions",
            ["n", "id", "output", "why", "text"],
            [[e["n"], _idc(e), f"{_tc(e['t0'])}-{_tc(e['t1'])}", e.get("reason", ""), e["text"]] for e in p["captions"]],
        )
    else:
        table(
            "Captions",
            ["n", "id", "output", "text"],
            [[e["n"], _idc(e), f"{_tc(e['t0'])}-{_tc(e['t1'])}", e["text"]] for e in p["captions"]],
        )
    if p.get("thread"):
        L += ["## Steer", "", f"Say a change in plain words: `{p['thread']['say']}`. It is applied as feedback and"]
        L += ["recorded in the take's thread.json; the run after it re-renders from the earliest stage it touches.", ""]
        L += [f"- {m['id']} {m['from']}: {_cell(m['text'], 200)}" for m in p["thread"]["messages"]]
    return "\n".join(L).rstrip() + "\n"
