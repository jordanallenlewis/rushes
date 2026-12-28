"""The storyboard as plain data to read, and one call that changes it: ``rushes storyboard view`` and ``edit``.

The page draws the storyboard and sends finished edits; a program or a person at a terminal says what should change in
words: "end part 3 at 'the wall'", "show low-water.mp4 on part 2". ``change`` turns such a list into one edit of the
same kind and hands it to the function the page uses (``serve.storyboard.edit``), so both have one set of checks. All of
a call is one entry in the history: one undo takes it back.

A change in free words ("tell it more calmly") is not one of ``CHANGES``: it needs a model (#1034). It belongs here, as
one more ``do`` that ends in the same edit.

Invariants:
- A call that holds one wrong change changes nothing. Test: tests/test_storyboard_steer.py::test_one_wrong_change_changes_nothing
- One undo takes a whole call back. Test: tests/test_storyboard_steer.py::test_one_undo_takes_the_whole_call_back
- Bringing a part back restores just that part. Test: tests/test_storyboard_steer.py::test_bring_back_undoes_only_the_cut_of_that_part
- Words shown large are changed here as on the page. Test: tests/test_storyboard_steer.py::test_large_words_are_rewritten_moved_and_taken_away
- Every setting a storyboard is made from is in ``STYLE_KEYS``. Test: tests/test_storyboard_steer.py::test_every_setting_the_storyboard_reads_is_compared
"""

from __future__ import annotations

import importlib
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import clip_time, cut_spans, edit_log, origin
from ..artifacts import read_artifact
from ..broll import INSERT_DEFAULTS, norm, phrase_tokens
from ..contract import RushesError
from . import approve, edits, in_time, offers, pages, pins, run_on, strategy
from .board import speech_spans, spell

ABOUT_ONE_PART = (
    "leave_out", "bring_back", "move", "start_at", "end_at", "whole", "camera", "picture", "no_picture", "proposed_picture",
    "large_words", "numbers", "no_numbers", "page",
)  # fmt: skip
CHANGES = (
    *ABOUT_ONE_PART,
    "take_offer",
    "leave_offer",
    "title",
    "brief",
    "music",
    "place",
    "answer",
    "decide_rest",
    "use_newest",
)
NUMBERS = (
    "bars",
    "record",
    "averages",
    "lines",
    "map",
    "globe",
)  # the kinds of `rushes.scenes.numbers`, which this module loads only when it draws one
MUSIC = ("none", "calm", "warm", "upbeat", "focus")
CHANGES_MOST = 40
NEAR_S = 0.15  # a change belongs to the large words that start this close to it (``changeBlock`` in ui/src/lib/boardType.ts)
PICTURE_MIN_S = 0.5
WORDS_MOST = 2000

# What a storyboard is made from in a style. Another value makes the storyboard on disk an old one.
STYLE_KEYS = (
    "audio.music", "broll.enabled", "broll.inserts", "broll.library", "cut.false_starts", "cut.filler_words",
    "cut.fillers", "cut.loud_max_s", "cut.loud_moments", "cut.max_pause", "cut.repeats", "cut.selector", "cut.selector_target_s", "cut.shot_max_s", "cut.target_s",
    "cut.pre_roll", "cut.post_roll", "cut.tail", "ingest.audio_track",
    "description", "graphics.callouts", "graphics.end_card", "graphics.title_card", "moves.enabled", "plan.chapter_every",
    "retakes.editor_phrases", "retakes.enabled", "retakes.filler_words", "retakes.min_shared_words", "sound.music",
    "sound.music_mood", "sound.music_where", "style.notes", "transcribe.language", "transcribe.sentence_gap",
    "transitions.style",
)  # fmt: skip

SCHEMA: dict[str, Any] = {
    "type": "array",
    "minItems": 1,
    "maxItems": CHANGES_MOST,
    "description": "The changes, all or none, in order; one undo takes the whole call back.",
    "items": {
        "type": "object",
        "required": ["do"],
        "additionalProperties": False,
        "properties": {
            "do": {
                "enum": list(CHANGES),
                "description": "leave_out, bring_back, whole (undo a shortening), proposed_picture (back to Rushes' own) and "
                "no_picture (what was filmed) need `part`. move: `part` and `after`, `before` or `to` first|last. start_at, "
                "end_at: `part` and `word`, a word or phrase said in the part it then starts or ends with. camera: `part` and "
                "`to` push-in|still|auto. large_words (only in a style that shows spoken words large; `large_words` of a part "
                "lists them): `part`, `word` they contain, and what changes: `text` to retype them, `size` 0.4 to 2, `x` and `y` "
                "of their middle 0 to 1, `later` in seconds, or `to` off (captions instead)|auto (as proposed). "
                "picture: `part` and `file`, optional `word` it starts on, `from`, `seconds`; it takes "
                "the place of every picture there, with `also` true it is added, with `which` it changes that one of the "
                "part's pictures (1 is the first; then `file` can be left out); `speaker` false hides the speaker while it "
                "shows. no_picture with `which` removes that one. "
                "page (a web page as the picture, moved to the place and the line you name): `part` and `address`, `page` (an id from "
                "rushes storyboard page) or `file` (a screenshot of your own in the project), optional `line` (its words, marked), "
                "`area`, `look`, and `word`, `seconds`, `also`, `which` as for picture. take_offer, leave_offer: `offer`, an id from `offers`; `part` for one without a part. title, "
                "brief (what the video is for): `text`. music: `to` none|calm|warm|upbeat|focus|auto. place (its own sound): "
                "`to` up|down|auto. numbers (a chart or a map drawn from a table over the part; the only way to add one): `part` and `data`, "
                "or `file` and `text`. "
                "no_numbers takes it away. answer: `question` and `option`, or `text` where own words are taken; option you_decide "
                "leaves it to Rushes. decide_rest: every open question to Rushes. use_newest: the newest storyboard.",
            },
            "part": {
                "type": ["string", "integer"],
                "description": "The part's number or id, as `view` shows it before this call.",
            },
            "after": {"type": ["string", "integer"]},
            "before": {"type": ["string", "integer"]},
            "to": {"type": "string", "maxLength": 40},
            "word": {"type": "string", "minLength": 1, "maxLength": 200},
            "file": {"type": "string", "minLength": 1, "maxLength": 255, "description": "A name from `pictures`."},
            "until": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "numbers: the last word it is shown on (default: to the end of the part); `word` is the first.",
            },
            "data": {
                "type": "object",
                "description": "numbers: {kind, file, title, source, and as needed x, y, from, to, note, unit, decimals, decimal, letters, start, marks}. "
                f"kind: {', '.join(NUMBERS)}. file: a name from `tables`. title: the one idea. source: who measured it. y: the column (lines: up to four). map, globe: also lat, lon, name, stay, trail; globe: reach. marks: "
                "[{x, label, word}], a row by its x and the word it is pointed out on. start: {word}, when the numbers begin. groups (averages): two of {from, to, label, word}. decimal: '.' or ',', only when a table's column says `asks` (1,234 can be two numbers); letters: one of the table's `letters`, when a name can be read in two ways: ask the person, never guess. Values come from the file, never from you. "
                "Full description: docs/stages/data-pictures.md.",
            },
            "which": {"type": "integer", "minimum": 1, "description": "The number of a picture in its part."},
            "also": {"type": "boolean", "description": "Keep the pictures that are there."},
            "address": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "Of a public web page."},
            "page": {"type": "string", "pattern": "^[0-9a-f]{16}$"},
            "line": {"type": "string", "minLength": 1, "maxLength": 400, "description": "Words of one line of the page."},
            "area": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 4,
                "maxItems": 4,
                "description": "x, y, width, height of the part of the page to show, in the pixels its lines are given in.",
            },
            "look": {"enum": ["dark", "light"]},
            "speaker": {"type": "boolean", "description": "Whether the speaker stays over the picture (default: the style's)."},
            "offer": {"type": "string", "minLength": 1, "maxLength": 40},
            "from": {
                "type": "number",
                "minimum": 0,
                "description": "Second of the clip to start at (default: the part that fits the words, else 0).",
            },
            "seconds": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "How long it shows (default: to the end of the part).",
            },
            "size": {"type": "number", "minimum": 0.4, "maximum": 2},
            "x": {"type": "number", "minimum": 0, "maximum": 1},
            "y": {"type": "number", "minimum": 0, "maximum": 1},
            "later": {"type": "number", "minimum": -5, "maximum": 5},
            "question": {"type": "string", "maxLength": 200},
            "option": {"type": "string", "maxLength": 200},
            "text": {"type": "string", "maxLength": WORDS_MOST},
        },
    },
}


def _no(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix + ". Nothing was changed.")


# ------------------------------------------------------------------------------------------ the style it was made with
def style_of(ctx: Any) -> dict[str, Any]:
    """What the storyboard is made from, kept with it: the settings and the clips of the style's own folder."""
    from ..stages.ingest import library_videos  # noqa: PLC0415

    return {"style": {k: ctx.p(k) for k in STYLE_KEYS}, "clips": [p.name for p in library_videos(ctx)]}


def style_changes(doc: dict, ctx: Any) -> list[str]:
    """What is different in the style since the storyboard was made, in words; nothing for one from before this was kept."""
    from ..util import jsonable  # noqa: PLC0415

    was, now = doc["made"], style_of(ctx)
    if "style" not in was:
        return []
    out = [k for k in STYLE_KEYS if k in was["style"] and was["style"][k] != jsonable(now["style"][k])]
    new = [n for n in now["clips"] if n not in was.get("clips", [])]
    gone = [n for n in was.get("clips", []) if n not in now["clips"]]
    return out + [f"new clip {n}" for n in new] + [f"clip {n} is gone" for n in gone]


# --------------------------------------------------------------------------------------------------- the board as it is
def _left_out(run: Path, entries: dict, files: set[str]) -> tuple[dict, dict]:
    """Speech and silent stretches cut in Review, on each recording's clock."""
    doc = edit_log.document(entries)
    cut = set(doc.get("cut", [])) - set(doc.get("keep", []))
    silent = {}
    for span in doc.get("cut_spans", []):
        rush, a, b = cut_spans.parse(span)
        if rush == "main":
            silent[f"cut_spans/{span}"] = (a / 1000, b / 1000)
    work = run / "work"
    if not cut and not silent:
        return {}, {}
    if (work / "ingest.json").is_file():
        offsets = pins.places(read_artifact(work / "ingest.json", "ingest"))
    else:
        offsets = dict.fromkeys(files, 0.0) if len(files) == 1 else {}
    sents = read_artifact(work / "sentences.json", "sentences") if cut and (work / "sentences.json").is_file() else []

    def local(spans: dict) -> dict:
        return {name: {k: (a - offset, b - offset) for k, (a, b) in spans.items()} for name, offset in offsets.items()}

    return local({f"cut/{s['id']}": (s["t0"], s["t1"]) for s in sents if s["id"] in cut}), local(silent)


class Playback:
    """The parts the edit plays, shared by the page, questions and chat."""

    def __init__(self, take: Path, run: Path, prof: Any, doc: dict, said: dict, files: dict, entries: dict):
        self.take, self.run, self.prof, self.entries = take, run, prof, entries
        self.doc, self.said, self.files = doc, said, files
        self.beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
        self.cuts = _left_out(run, entries, {b["at"]["file"] for b in self.beats.values()})
        self.now = edits.resolve(doc, said, entries, play=self)

    def restore(self, key: str) -> list[dict]:
        """Take back only cuts confined to this part. The board rounds sentence times to hundredths."""
        rows = self.now["parts"]
        row = next(r for r in rows if r["id"] == key)
        removed = row.get("removed", {})
        for entry, (a, b) in removed.items():
            shared = any(entry in other.get("removed", {}) for other in rows if other is not row)
            tolerance = 0.02 if entry.startswith("cut/") else edits.EPS
            if shared or a < row["t0"] - tolerance or b > row["t1"] + tolerance:
                raise RushesError("usage", "I left this cut alone because it also covers material outside the part.")
        return [{"entry": entry, "drop": True} for entry in removed]

    def __call__(self, rows: list[dict]) -> None:
        """Show the edit over the approved plan. Never rewrite what somebody signed."""
        gone, silent = self.cuts
        spelling = {s["heard"]: s["write"] for s in self.doc.get("spelling", [])}
        last = True
        for r in reversed(rows):  # only the last surviving part gets the closing pause
            key = r["id"]
            b = self.beats[key]
            name, said = b["at"]["file"], self.said.get(key)
            if said and (words := approve.said_in(r, said, b["heard"]["trims"])):
                out = gone.get(name, {})
                kept = [w for w in words if not any(a <= (w[1] + w[2]) / 2 < z for a, z in out.values())]
                if not kept:
                    r["removed"] = {e: (a, z) for e, (a, z) in out.items() if any(a <= (w[1] + w[2]) / 2 < z for w in words)}
                    r["keep"] = False
                if not r["keep"]:
                    continue
                if kept != words:
                    r.update(cut=True, t0=kept[0][1], t1=kept[-1][2])
                r["text"] = spell(" ".join(w[0] for w in kept), spelling)
                times = [(a, b) for _, a, b in said["words"]]
                chosen = {tuple(w) for w in kept}
                idx = [i for i, w in enumerate(said["words"]) if tuple(w) in chosen]
                duration = self.files.get(name, {}).get("duration")
                r["spans"] = speech_spans(times, idx, self.prof or {}, last, duration, said["before"], said["after"])
                r["quiet"] = [edits.r3(times[idx[0]][0] - r["spans"][0][0]), edits.r3(r["spans"][-1][1] - times[idx[-1]][1])]
            elif silent.get(name):
                spans = [(a, b) for a, b in cut_spans.minus(r["spans"], silent[name].values()) if b - a >= cut_spans.SHORTEST_S]
                if not spans:
                    r["removed"] = {e: (a, z) for e, (a, z) in silent[name].items() if a < r["t1"] and z > r["t0"]}
                    r["keep"] = False
                    continue
                if spans != [(a, b) for a, b in r["spans"]]:
                    r.update(cut=True, t0=spans[0][0], t1=spans[-1][1], spans=spans)
            r["s"] = edits.r3(sum(b - a for a, b in r["spans"]))
            if r["keep"]:
                last = False

    def master_seconds(self) -> float | None:
        """Use the measured duration only for a finished video made with these edits and this approval."""
        from .. import agent_rights, kept  # noqa: PLC0415
        from ..pipeline import Ctx  # noqa: PLC0415

        # by its name: it reaches the draft and the command line, which no step's result depends on (cache.fingerprint_modules)
        project_desk = importlib.import_module("rushes.project_desk")

        if not (self.run / "out/master.mp4").is_file():
            return None
        ctx = Ctx(take=self.take, outdir=self.run, profile=self.prof, apply_take_profile=False)
        last, approved = kept.last(ctx), approve.load(self.run)
        if not last or not approved or last[1].get("qa") != [approve.said_rev(approved)]:
            return None
        if edit_log._entries(last[0]) != edit_log.file_part(self.entries) and not project_desk._put_back(ctx):
            return None
        return agent_rights.recorded(self.run, "out/master.json").get("runtime")


class Table:
    """One storyboard with its edits: what ``view`` prints and what the words of a change mean on it."""

    def __init__(self, take: Path, run: Path, prof: Any, *, read_only: bool = False, newest: bool = False):
        from ..serve.storyboard import Boards  # noqa: PLC0415 - the page and this read one board the same way

        self.take, self.run, self.prof, self.boards = Path(take), Path(run), prof, Boards()
        self.history = {"start": {}, "operations": []}
        if (self.take / edit_log.LOG).exists() or (self.take / "edits.json").exists():
            if read_only:
                self.history["start"] = edit_log.snapshot(self.take)
            else:
                self.history = edit_log.load(self.take)
        self.start = len(self.history["operations"])
        self.boards.recall(self.take, self.run, prof)
        self.looked = self.boards.files(self.take, prof.name)
        self.read(read_only=read_only, newest=newest)
        self.blocks: dict[str, list[dict]] | None = {k: v["type"] for k, v in self.said.items() if "type" in v} or None
        # parts keep these numbers for a whole call, also after an earlier change of it moved them
        self.numbers = {str(r["n"]): r["id"] for r in self.rows if r["keep"]}

    @property
    def entries(self) -> dict[str, Any]:
        return self.state["entries"]

    def read(self, *, read_only: bool = False, newest: bool = False) -> None:
        self.state = edit_log.add_up(**self.history)
        entries = self.entries
        if newest:
            entries = {k: v for k, v in entries.items() if k != f"storyboard/{self.prof.name}"}
        got = self.boards.board(self.run, self.prof.name, entries, read_only=read_only, take=self.take)
        if got is None:
            where = f"{self.take} --profile {self.prof.name}"
            raise RushesError("usage", "There is no storyboard here yet.", fix=f"rushes storyboard make {where}")
        self.doc, self.rev, self.newest = got
        self.files = self.boards.recorded(self.take, self.looked, self.doc)
        self.said = self.boards.said(self.take, self.doc, self.rev, self.files)
        self.large()
        self.play = Playback(self.take, self.run, self.prof, self.doc, self.said, self.files, self.entries)
        self.beats, self.rows = self.play.beats, self.play.now["parts"]
        self.unclean = [edits.edge_text(n, self.said) for n in self.play.now.get("edges", [])]
        self.tabled: dict[str, list[dict]] = {}  # part -> its pictures of numbers, once they were looked at

    def look_at_numbers(self) -> list[dict]:
        """Draw what the parts show of numbers, to know what is wrong with it; the scenes as the storyboard plays them."""
        why: dict[str, str] = {}
        if not any("data" in (v.get("scene") or {}) for k, v in self.entries.items() if k.startswith("scenes/")):
            return []
        from ..serve.storyboard import _captions_on, _first  # noqa: PLC0415
        from . import numbers  # noqa: PLC0415
        from .drawn import scenes_of  # noqa: PLC0415

        captions = _captions_on(self.prof.name, [], self.prof)
        got = scenes_of(
            self.doc, self.said, self.entries, self.prof, _first(self.doc, self.files), captions, take=self.take, why=why
        )
        self.tabled = numbers.view(self.doc, self.entries, why, self.take)
        return [s for s in got if "entry" in s]

    def large(self, make: bool = False) -> None:
        """The words shown large, where the style has them: those placed last, or with ``make`` placed now."""
        from ..stages.spokentype import is_on  # noqa: PLC0415
        from . import large_type  # noqa: PLC0415

        if not is_on(self.prof):
            return
        if make:
            self.said = large_type.placed(self.take, self.run, self.prof, self.doc, self.rev, self.entries, self.said)
        else:
            state = large_type.state_of(self.doc, self.said, self.entries, self.files)[0]
            self.said = large_type.attach(self.said, large_type.kept(self.run, state))

    def pictures(self) -> list[dict]:
        """Every file that can be laid over a part: the take's own and the clips of the style's folder."""
        return self.boards.pictures(self.take, self.run, self.prof, self.files)

    def offers(self) -> list[dict]:
        """The pictures it could show and does not."""
        return offers.find(self.doc, self.entries, self.said, self.prof, self.pictures())

    def pages(self) -> list[dict]:
        """The pages it could show where they are named."""
        return pages.suggest(self.doc, self.entries, self.said, self.prof, self.take)

    # -- the words of a change
    def part(self, value: Any) -> dict:
        """The row of a part named by its number or its id."""
        text = str(value).strip()
        row = next((r for r in self.rows if r["id"] == self.numbers.get(text, text)), None)
        if row is None:
            names = f"the parts in the video are 1 to {len(self.numbers)}; one that was left out is named by its id"
            raise _no(f"There is no part {text!r}.", names)
        return row

    def phrase(self, row: dict, phrase: str) -> tuple[list, list]:
        """The first and the last word of ``phrase`` in the part, each ``[text, t0, t1]``."""
        trims = self.beats[row["id"]]["heard"]["trims"]
        words = [w for w in self.said[row["id"]]["words"] if not any(a <= (w[1] + w[2]) / 2 <= b for a, b in trims)]
        words = [w for w in words if norm(w[0])]
        want, have = phrase_tokens(phrase), [norm(w[0]) for w in words]
        found = [k for k in range(len(have) - len(want) + 1) if have[k : k + len(want)] == want] if want else []
        if len(found) == 1:
            return words[found[0]], words[found[0] + len(want) - 1]
        heard = " ".join(w[0] for w in words)
        if not found:
            raise _no(f"{phrase!r} is not said in this part.", f"use words from it: {strategy.clip(heard, 300)}")
        raise _no(f"{phrase!r} is said {len(found)} times in this part.", "name it with the words next to it")

    def picture_start(self, row: dict, word: str) -> dict:
        first, _ = self.phrase(row, word)
        if not row["t0"] - edits.EPS <= first[1] < row["t1"]:
            raise _no(f"{word!r} was cut off this part.", "choose a word that is still in it")
        return {"word": first[0].strip(".,;:!?"), "t": first[1]}


def _laid(b: dict, row: dict, clips: dict[str, dict], speaker: bool) -> list[dict]:
    """The pictures over a part as the video will show them: where each lands, how long, which part of the clip, and what
    does not fit. ``speaker``: the speaker can stay over them."""
    from .bind import _shown  # noqa: PLC0415 - the same pictures the build is asked for

    shown, out = _shown({"seen": b.get("seen") or {"kind": "speaker"}}), []
    starts = [in_time.played(row["spans"], s["start"]["t"]) if s.get("start") else 0.0 for s in shown]
    for k, (s, at) in enumerate(zip(shown, starts)):
        room = max(0.0, min([row["s"], *starts[k + 1 : k + 2]]) - at)
        wanted = min(float(s.get("hold") or row["s"]), room)
        known = clips.get(s["file"]) or {}
        clip = known.get("seconds") if s["kind"] == "clip" and known.get("kind") == "clip" else None
        left = None if clip is None else max(0.0, clip - float(s.get("from") or 0.0))
        start, end = run_on.window(s.get("from") or 0.0, wanted, 0.0, clip if clip is not None else float("inf"))
        plays = max(0.0, end - (start or 0.0))
        pic = {
            "file": s["file"], "kind": s["kind"], "from": start, "at": edits.r3(row["from"] + at),
            "seconds": edits.r3(plays), "word": (s.get("start") or {}).get("word", ""), "clip_seconds": clip,
        }  # fmt: skip
        if clip is not None:
            pic["to"] = edits.r3(end)
            if run := in_time.fit_of(s, known).get("run"):
                pic["run"] = run
        if speaker:
            pic["speaker"] = _layout(s, known) == "screen+cam"
        if "on" in row and k == len(shown) - 1:
            pic["on"] = True
        if plays < PICTURE_MIN_S:
            pic["note"] = "there is no time to show it: it starts too late in the part or in the clip"
        elif left is not None and left < wanted - 0.05:
            pic["note"] = f"the clip ends {wanted - left:.1f} s before the moment you chose"
        elif left is not None and left > plays + 0.5:
            pic["note"] = f"{left - plays:.1f} s of the clip after that do not show"
        out.append(pic)
    return out


def _layout(pic: dict, clip: dict) -> str:
    """Whether the speaker stays over a picture: as decided on the storyboard, else as the profile has it for this picture."""
    return pic.get("layout") or in_time.fit_of(pic, clip).get("layout") or str(INSERT_DEFAULTS["layout"])


def _part(t: Table, row: dict, text: str, clips: dict[str, dict], speaker: bool) -> dict:
    from .board import seen_text  # noqa: PLC0415

    b = t.beats[row["id"]]
    seen = b.get("seen") or {"kind": "speaker"}
    out: dict[str, Any] = {
        "id": row["id"], "n": row["n"], "title": b.get("title") or "", "text": text, "why": b.get("why") or "",
        "at": row["from"] if row["keep"] else None, "seconds": row["s"],
        "source": {"file": b["at"]["file"], "from": row["t0"], "to": row["t1"]},
    }  # fmt: skip
    if row["keep"]:
        out |= {"shows": seen_text(seen), "pictures": _laid(b, row, clips, speaker), "join": row["join"]}
        if seen["kind"] == "missing":
            out["shot_needed"] = seen["say"]
        if cards := [{"kind": c["kind"], "text": c["text"]} for c in b.get("cards") or []]:
            out["cards"] = cards
        if shown := t.tabled.get(row["id"]):
            out["numbers"] = [{k: r[k] for k in ("data", "problem")} for r in shown]
        if camera := row.get("camera") or (b.get("camera") or {}).get("kind"):
            out["camera"] = camera
        if large := t.said[row["id"]].get("type"):
            out["large_words"] = [
                {"text": g["text"], "at": edits.r3(row["from"] + in_time.played(row["spans"], g["t"])), "seconds": g["dur"], "place": g["place"],
                 **({"changed": True} if g.get("edit") else {})}
                for g in large
            ]  # fmt: skip
    if row["cut"]:
        out["shortened"] = True
    return out


def _no_flash(pics: list[dict], clips: dict[str, dict]) -> None:
    """The pictures as the build shows them: the speaker never flashes up between two of them."""
    length = {n: float(c["seconds"]) for n, c in clips.items() if c["kind"] == "clip" and c["seconds"]}
    shown = [p for p in pics if p["seconds"] >= PICTURE_MIN_S]
    rows = [{**p, "still": p["kind"] == "still", "end": p["at"] + p["seconds"]} for p in shown]
    for pic, was, now in zip(shown, [dict(r) for r in rows], run_on.close(rows, length)):
        if abs(was["at"] - now["at"]) > edits.EPS or abs(was["end"] - now["end"]) > edits.EPS:
            pic |= {"at": edits.r3(now["at"]), "seconds": edits.r3(now["end"] - now["at"])}
            if pic.get("on"):  # the next part takes the clip over from where it is said to end
                pic["note"] = "It goes on in the next part."
                continue
            if "to" in pic:
                pic["from"] = edits.r3(now["from"])
                pic["to"] = edits.r3(now["to"])
            pic["note"] = "It runs up to the picture next to it so the speaker does not flash between them."
    for pic in pics:
        pic.pop("on", None)
        if run := pic.pop("run", None):
            fps = clips[pic["file"]].get("fps")
            pic["years"] = clip_time.frame_years(run, pic["clip_seconds"], pic["from"], pic["to"], fps)


def _question(r: dict) -> dict:
    options = [{k: o[k] for k in ("id", "label", "why", "now", "recommended", "seconds")} for o in r["options"]]
    own = {"title": "your own title", "brief": "your own words"}.get(r["free"])
    return {"id": r["id"], "ask": r["ask"], "about": r["depends"], "options": options, **({"text": own} if own else {})}


def view(take: Path, run: Path, prof: Any) -> dict:
    """The storyboard as it stands: its parts in order, what each shows and why, what waits for an answer, where the
    approval is, and what to know before the slow steps start."""
    from ..pipeline import Ctx  # noqa: PLC0415
    from ..serve.storyboard import speaker_over  # noqa: PLC0415
    from . import numbers  # noqa: PLC0415

    t = Table(take, run, prof)
    t.large(make=True)
    pictures = t.pictures()
    clips = {p["file"]: dict(p) for p in pictures}
    for name, clip in clips.items():
        info = t.files.get(name, {})
        clip["fps"] = info.get("source_fps", info.get("fps"))
    speaker = speaker_over(t.run, t.prof)
    ctx = Ctx(take=t.take, outdir=t.run / "work" / "storyboard", profile=t.prof)
    t.look_at_numbers()
    parts = [_part(t, r, r.get("text", t.beats[r["id"]]["heard"]["text"]), clips, speaker) for r in t.rows]
    plan, everything = strategy.view(t.doc, t.said, t.history, t.prof, play=t.play), approve.whole(t.doc, t.entries)
    state = approve.state(t.run, t.doc, t.entries, t.said, ctx=ctx)
    _no_flash([pic for p in parts for pic in p.get("pictures", [])], clips)
    used: dict[str, list[int]] = {}
    for p in parts:
        for s in p.get("pictures", []):
            used.setdefault(s["file"], []).append(p["n"])
    notices = []
    if changed := style_changes(t.doc, ctx):
        notices.append(
            f"The style changed since this storyboard was made: {', '.join(changed[:8])}"
            + (f" and {len(changed) - 8} more" if len(changed) > 8 else "")
            + ". The video follows the storyboard. Take what it offers, or make it again."
        )
    if t.newest != t.rev:
        notices.append("There is a newer storyboard; your changes are on this one. Change it with use_newest.")
    offered = t.offers()
    if of_style := [o["file"] for o in offered if o["of"] == "style"]:
        what = "A picture of the style is" if len(of_style) == 1 else f"{len(of_style)} pictures of the style are"
        notices.append(f"{what} not in this storyboard: {', '.join(of_style[:12])}.")
    if unused := [p["file"] for p in pictures if p["of"] == "the style" and p["file"] not in used]:
        notices.append(f"No part shows these clips of the style: {', '.join(unused[:12])}.")
    notices += t.unclean
    notices += [f"This change does not fit the storyboard any more: {say}" for say in plan["unfit"]]
    notices += [
        f"The numbers on part {p['n']} are not shown: {r['problem']}."
        for p in parts
        for r in p.get("numbers", [])
        if r["problem"]
    ]
    notices += t.doc["problems"]
    note = str(t.doc["made"].get("note") or "")
    master = t.play.master_seconds() if state["state"] == "approved" else None
    return {
        "title": everything["title"], "point": t.doc["point"], "seconds": master or t.play.now["seconds"],
        "estimated": master is None,
        "brief": t.entries.get("brief", ""), "music": everything["music"], "sound": everything.get("sound", {}),
        "made": {"by": t.doc["made"]["by"], **({"note": note} if note else {})},
        "parts": [p for p in parts if p["n"] is not None],
        "left_out": [p for p in parts if p["n"] is None],
        "pictures": [{**{k: v for k, v in p.items() if k not in ("fit", "fits", "looked")}, "parts": used.get(p["file"], [])} for p in pictures],
        "tables": numbers.tables(t.take),
        "offers": [{k: v for k, v in o.items() if k != "set"} | {"fits": bool(o["set"]) or o["part"] is None} for o in offered]
        + [pages.as_offer(o) for o in t.pages()],
        "questions": [_question(r) for r in plan["decisions"] if r["state"] == "open"],
        "decided": [
            {k: r[k] for k in ("id", "about", "chosen", "why", "by")} for r in plan["decisions"] if r["state"] != "open"
        ],
        "approval": {k: state[k] for k in ("state", "seen", "at", "by", "changes")},
        "notices": notices,
    }  # fmt: skip


def _tables_in_words(tables: list[dict]) -> list[str]:
    """What was read in each table, to look at before anything is drawn from it."""
    out: list[str] = []
    for t in tables:
        if t.get("problem"):
            out.append(f"  #  {t['problem']}")
            continue
        out.append(f"  #  {t['file']}, {t['rows']} rows")
        for c in t["columns"]:
            unit = f" {c['unit']}" if c.get("unit") else ""
            out.append(f"       {c['name']}: " + (f"{c['least']:.12g} to {c['most']:.12g}{unit}" if "least" in c else c["kind"]))
            if a := c.get("asks"):
                out.append(
                    f'       ? line {a["line"]} says "{a["text"]}": is {a["cell"]} {a["point"]} (decimal ".") or {a["comma"]} (decimal ",")'
                )
            if c.get("problem"):
                out.append(f"       ! {c['problem']}")
        if t.get("letters"):
            out.append("       ? a name can read " + " or ".join(f'{w} (letters "{k}")' for k, w in t["letters"].items()))
    return [""] + out if out else []


def _which_part(s: dict) -> str:
    """ ", second 16.0 to 20.0 of the clip, 1994 to 2023, without the speaker" """
    out = f", second {s['from']:.1f} to {s['to']:.1f} of the clip" if "to" in s else ""
    out += ", {} to {}".format(*s["years"]) if "years" in s else ""
    return out + (", without the speaker" if s.get("speaker") is False else "")


def text_of(d: dict) -> str:
    """``view`` for a terminal."""
    from .board import clock_text  # noqa: PLC0415

    lines = [d["title"] or "Untitled", f"{clock_text(d['seconds'])}, {len(d['parts'])} parts, {d['approval']['state']}", ""]
    for p in d["parts"]:
        lines.append(f"{p['n']:>3}  {clock_text(p['at'])}  {p['seconds']:.1f} s  {p['title'] or strategy.clip(p['text'], 60)}")
        lines += [
            f"       {s['file']} at {clock_text(s['at'])} for {s['seconds']:.1f} s{_which_part(s)}"
            + (f" ({s['note']})" if s.get("note") else "")
            for s in p["pictures"]
        ]
        lines += [f"       {r['data']['kind']} from {r['data']['file']}: {r['data']['title']}" for r in p.get("numbers", [])]
    lines += [f"  -  {p['id']}  left out: {strategy.clip(p['text'] or p['title'], 60)}" for p in d["left_out"]]
    lines += _tables_in_words(d.get("tables") or [])
    lines += [""] + [f"? {q['id']}: {q['ask']}" for q in d["questions"]] + [f"! {n}" for n in d["notices"]]
    return "\n".join([*lines, f"version {d['approval']['seen']}"])


# --------------------------------------------------------------------------------------------------------- changing it
def _place(t: Table, key: str, to: int) -> dict[str, float]:
    """The ranks that put a part at place ``to`` of the parts that play (``place`` in ui/src/lib/storyboard.ts)."""
    rest = [r for r in t.rows if r["keep"] and r["id"] != key]
    a, b = (rest[to - 1]["rank"] if to else None), (rest[to]["rank"] if to < len(rest) else None)
    if a is None:
        return {key: (b or 0) - 1}
    if b is None:
        return {key: a + 1}
    mid = (a + b) / 2
    if a < mid < b:
        return {key: mid}
    ids = [r["id"] for r in rest]
    return {k: float(i) for i, k in enumerate([*ids[:to], key, *ids[to:]], 1)}


def _need(c: dict, *names: str) -> None:
    if missing := [n for n in names if n not in c]:
        raise _no(f"{c['do']} needs {' and '.join(missing)}.", "see `rushes storyboard edit --help`")


def _one_of(c: dict, choices: tuple[str, ...]) -> str:
    _need(c, "to")
    if c["to"] not in choices:
        raise _no(f"{c['do']} to {c['to']!r} is not possible.", f"use one of {', '.join(choices)}")
    return c["to"]


def _set(t: Table, entry: str, to: Any) -> list[dict]:
    """The change of one entry; ``None`` takes it away where it is there."""
    if to is not None:
        return [{"entry": entry, "to": to}]
    return [{"entry": entry, "drop": True}] if entry in t.entries else []


def _move(t: Table, c: dict, row: dict) -> list[dict]:
    if sum(k in c for k in ("after", "before", "to")) != 1:
        raise _no("move needs one of after, before or to.", 'for example {"do": "move", "part": 5, "after": 2}')
    if not row["keep"]:
        raise _no("This part is left out.", "bring it back first")
    ids = [r["id"] for r in t.rows if r["keep"] and r["id"] != row["id"]]
    if "to" in c:
        to = 0 if _one_of(c, ("first", "last")) == "first" else len(ids)
    else:
        near = t.part(c["after"] if "after" in c else c["before"])
        if near["id"] not in ids:
            raise _no("A part can only be moved next to another part of the video.", "name another part")
        to = ids.index(near["id"]) + ("after" in c)
    return [{"entry": f"order/{k}", "to": {"rank": r}} for k, r in _place(t, row["id"], to).items()]


def _which(t: Table, c: dict, row: dict) -> tuple[list[dict], int]:
    """The pictures of the part, and the place of the one that is meant."""
    there = offers.pictures(t.beats[row["id"]])
    if not c["which"] <= len(there):
        many = f"has {len(there)} picture{'s' if len(there) != 1 else ''}" if there else "shows no picture"
        raise _no(f"Part {row['n'] or row['id']} {many}.", "count the `pictures` of the part in `rushes storyboard view`")
    return there, c["which"] - 1


def _picture(t: Table, c: dict, row: dict) -> list[dict]:
    if "which" in c and c.get("also"):
        raise _no("A picture is changed or added, not both.", "give which or also")
    asked = c
    old: dict[str, Any] = {}
    there, k = _which(t, c, row) if "which" in c else (offers.pictures(t.beats[row["id"]]) if c.get("also") else [], None)
    marks, free = t.said[row["id"]].get("times") or [], False
    if k is None:
        _need(c, "file")
    else:  # what is not said stays as it is
        free = in_time.is_free(row, there, k, next((p for p in t.pictures() if p["file"] == there[k]["file"]), None), marks)
        old = there.pop(k)
        same = c.get("file", old["file"]) == old["file"]
        c = {"file": old["file"], **({"from": old["from"], "seconds": old["hold"]} if same else {}), **c}
    clip = next((p for p in t.pictures() if p["file"] == c["file"]), None)
    if clip is None:
        raise _no(f"There is no picture {c['file']!r} here.", "use a name from `pictures` in `rushes storyboard view`")
    seen: dict[str, Any] = {"kind": clip["kind"], "file": clip["file"], "from": 0.0}
    if clip.get("shows"):
        seen["shows"] = clip["shows"]
    left = row["s"]
    if "start" in c:  # the place is known: an offer has it (``_offer``)
        seen["start"] = c["start"]
    elif "word" in c:
        seen["start"] = t.picture_start(row, c["word"])
    elif k is not None and old.get("start"):
        seen["start"] = old["start"]
    if old.get("insert") and old["file"] == clip["file"]:
        seen["insert"] = old["insert"]
    elif not old or old["file"] != clip["file"]:
        at = seen["start"]["t"] if "start" in seen else row["t0"]
        seen |= in_time.meant_insert(clip, t.said[row["id"]]["words"], at)
    if old.get("runs_on") and old["file"] == clip["file"] and "start" not in seen and "from" not in asked:
        seen["runs_on"] = True
    if "start" in seen:
        left -= in_time.played(row["spans"], seen["start"]["t"])
    if clip["kind"] == "clip":
        seen["from"] = float(c.get("from", 0.0))
        secs = min(left, clip["seconds"], float(c.get("seconds", left)))
        if "from" not in asked and (not old or old["file"] != clip["file"] or free):
            new = {**seen, "hold": secs}
            row_ = sorted([*there, new], key=lambda s: in_time.begins(row, s))
            fits = in_time.fits(
                row, row_, row_.index(new), clip, marks
            )  # nobody chose the part by hand: the one the words ask for
            seen["from"] = seen["from"] if fits is None else fits
        left = min(left, clip["seconds"] - seen["from"])
    if c.get("shows"):
        seen["shows"] = c["shows"]
    seen["hold"] = edits.r3(min(left, float(c.get("seconds", left))))
    if "speaker" in asked:
        seen["layout"] = "screen+cam" if asked["speaker"] else "screen"
    elif old.get("layout") and old["file"] == clip["file"]:
        seen["layout"] = old["layout"]
    if seen["hold"] < PICTURE_MIN_S:
        raise _no("There is no time to show this picture.", "start it on an earlier word or earlier in the clip")
    return _set(t, f"beats/{row['id']}/seen", offers.laid([*there, seen]))


def _page(t: Table, c: dict, row: dict) -> tuple[list[dict], str]:
    """A page as the picture: opened and cut first, so a page that cannot be shown changes nothing."""
    if not row["keep"]:
        raise _no("This part is left out.", "bring it back first")
    if "which" in c:
        _which(t, c, row)
    got = pages.shot(t.take, t.prof, c)
    picture = {k: c[k] for k in ("part", "word", "start", "seconds", "which", "also") if k in c}
    name = strategy.clip(got["title"] or got["address"], 40)
    shows = pages.shows(got)
    return _picture(
        t, {**picture, "do": "page", "file": got["file"], "shows": shows}, row
    ), f"Shows the page “{name}”{pages.remarks(got)}"


def _follow(t: Table, c: dict, rows: list[dict]) -> list[dict]:
    """``rows`` of one change and, where it shortens a part or changes the pictures of one, what that asks of the clips
    there (``in_time.follow``). A second of the clip that is named in the change itself stands."""
    entries = {k: v for k, v in t.entries.items() if k not in {x["entry"] for x in rows}}
    entries |= {x["entry"]: x["to"] for x in rows if "to" in x}
    fixed = None
    if c["do"] == "picture" and "from" in c:
        before = offers.pictures(t.beats[rows[0]["entry"].split("/")[1]])
        now = rows[0]["to"]["seen"]
        changed = [
            s
            for s in ({**now, "more": None}, *now.get("more", []))
            if {k: v for k, v in s.items() if v is not None} not in before
        ]
        fixed = next(((s["file"], (s.get("start") or {}).get("t")) for s in changed), None)
    doc, said = t.doc, t.said
    if c["do"] == "use_newest":  # its parts show other pictures
        doc, rev, _ = t.boards.board(t.run, t.prof.name, entries)
        said = t.boards.said(t.take, doc, rev, t.looked)
    more = in_time.follow(doc, t.entries, entries, said, lambda: {p["file"]: p for p in t.pictures()}, fixed)
    new = {x["entry"] for x in more}
    return [*(x for x in rows if x["entry"] not in new), *more]


def _offer(t: Table, c: dict) -> tuple[list[dict], str]:
    _need(c, "offer")
    if page := next((o for o in t.pages() if o["id"] == c["offer"]), None):
        if c["do"] == "leave_offer":
            return _set(t, f"offers/{page['id']}", {"left": True}), f"Left the page “{strategy.clip(page['name'], 40)}” out"
        more = {k: c[k] for k in ("line", "area", "look") if k in c}
        start = {
            "word": page["word"].split()[0].strip(".,;:!?"),
            "t": page["t"],
        }  # its name may be said twice in the part: here is where it was found
        ask = {**more, "do": "page", "address": page["address"], "start": start, "seconds": page["seconds"], "also": True}
        return _page(t, ask, t.part(page["part"]))
    o = next((o for o in t.offers() if o["id"] == c["offer"]), None)
    if o is None:
        raise _no(f"There is no offer {c['offer']!r}.", "use an id from `offers` in `rushes storyboard view`")
    name = strategy.clip(o["file"], 40)
    if c["do"] == "leave_offer":
        return _set(t, f"offers/{o['id']}", {"left": True}), f"Left “{name}” out"
    if o["set"]:
        return o["set"], f"Shows “{name}”"
    if o["part"] is not None:
        raise _no("There is no time to show this picture.", "end the part later, or show it on another part")
    _need(c, "part")
    row = t.part(c["part"])
    return _picture(t, {**c, "file": o["file"], "also": True}, row), f"Shows “{name}”"


def _numbers(t: Table, c: dict, row: dict) -> list[dict]:
    """The numbers a part shows, instead of the ones it showed."""
    got = plan_numbers(t, c, row)
    return [*({"entry": e, "drop": True} for e in got["drop"]), {"entry": got["entry"], "to": got["row"]}]


def plan_numbers(t: Table, c: dict, row: dict) -> dict:
    """``{entry, row, drop, scene, by, why}``: what showing numbers on a part would write (``drop``: the entries it takes the
    place of), and the scene as it would play. ``c`` has a finished ``data``, or a request in words (``text``) for a ``file``.
    Drawn once, so that what cannot be shown is refused here and never written. The page's preview is the same call."""
    from . import numbers  # noqa: PLC0415 - it loads the drawing

    if ("data" in c) == ("text" in c):
        raise _no("numbers needs data or text.", "send the document, or say in words what to show")
    beat = t.beats[row["id"]]
    words = [w for w in t.said[row["id"]]["words"] if not edits.taken_out(w[1], w[2], beat["heard"]["trims"])]
    words = [w for w in words if row["t0"] - edits.EPS <= w[1] and w[2] <= row["t1"] + edits.EPS]
    first = t.phrase(row, c["word"])[0][1] if "word" in c else -math.inf
    last = t.phrase(row, c["until"])[1][1] if "until" in c else math.inf
    if (was := t.entries.get(c.get("entry", ""))) and not {"word", "until"} & set(c):  # changed: it keeps its words
        first, last = was["t"] - edits.EPS, was.get("until", math.inf) + edits.EPS
    words = [w for w in words if first <= w[1] <= last]
    file, tries = beat["at"]["file"], []
    if "data" in c:
        data = {**c["data"]}
        for k in ("marks", "groups"):  # a moment is named by its word; its time is looked up here
            if isinstance(data.get(k), list):
                data[k] = [_moment(t, row, m) for m in data[k]]
        if "start" in data:
            data["start"] = _moment(t, row, data["start"])
        tries.append((data, {"by": origin.who(), "why": ""}))
    else:
        from ..disclosure import bound  # noqa: PLC0415
        from ..pipeline import Ctx  # noqa: PLC0415

        ctx = Ctx(take=t.take, outdir=t.run / "work" / "storyboard", profile=t.prof)
        cfg = None if origin.who() == origin.AGENT else {**ctx.profile.section("llm"), "job": "ideas"}
        told = {k: c[k] for k in ("decimal", "letters") if c.get(k)}
        with bound(ctx):
            tries = numbers.asked(t.take, c["text"], c.get("file"), words, cfg, told)
    for n, (data, who) in enumerate(tries):
        try:
            entry, value = numbers.compose(t.take, file, words, data)
            drop = [e for e, _ in numbers.of_part(t.entries, beat) if e != entry]
            scene = None
            if row["keep"]:
                from ..serve.storyboard import _captions_on, _first  # noqa: PLC0415

                entries = {k: v for k, v in t.entries.items() if k not in drop} | {entry: value}
                captions = _captions_on(t.prof.name, [], t.prof)
                scene = numbers.drawn(t.take, t.doc, t.said, entries, entry, t.prof, _first(t.doc, t.files), captions)
            return {"entry": entry, "row": value, "drop": drop, "scene": scene, **who}
        except RushesError:
            if n == len(tries) - 1:  # a model's document that cannot be drawn gives way to the rules' one
                raise
    raise AssertionError("there is always one to try")


def _moment(t: Table, row: dict, m: Any) -> Any:
    if not isinstance(m, dict) or "t" in m or not isinstance(m.get("word"), str):
        return m
    word = t.phrase(row, m["word"])[0]
    return {**m, "word": word[0].strip(".,;:!?"), "t": word[1]}


def _large(t: Table, c: dict, row: dict) -> list[dict]:
    """A change to the words shown large that hold ``word``, on top of the changes they have (``changeBlock`` of the page).
    Words that are not large yet become it."""
    from ..stages.spokentype import is_on  # noqa: PLC0415
    from .large_type import EDIT, edits_of  # noqa: PLC0415

    if not is_on(t.prof):
        raise _no("This style shows no words large.", "a person turns them on in the style (graphics.type.where)")
    _need(c, "word")
    first, _ = t.phrase(row, c["word"])
    if t.blocks is None:  # as they stood before this call: an earlier change of it may have moved them
        t.large(make=True)
        t.blocks = {k: v["type"] for k, v in t.said.items() if "type" in v}
    blocks = t.blocks.get(row["id"], [])
    block = next((b for b in blocks if b["t"] - NEAR_S <= first[1] <= b["t1"] + NEAR_S), {"t": first[1], "n": 4})
    old = next((e for e in edits_of(t.entries, row["id"]) if abs(e["t"] - block["t"]) <= NEAR_S), None)
    entry = f"beats/{row['id']}/{EDIT}{round((old or block)['t'] * 1000)}"
    change: dict[str, Any] = {k: c[k] for k in ("text", "size") if k in c}
    if "text" in change and not change["text"].strip():
        raise _no("The large words need a text.", "take them away with `to` off")
    if ("x" in c) != ("y" in c):
        raise _no("A place needs both x and y.", "give the middle of the words, for example x 0.3 and y 0.5")
    if "x" in c:
        change["place"] = [c["x"], c["y"]]
    if "later" in c:
        change["shift"] = c["later"]
    if "to" in c:
        if change:
            raise _no("`to` goes alone.", "send two changes")
        if _one_of(c, ("off", "auto")) == "auto":
            return _set(t, entry, None)
        change = {"off": True}
    if not change:
        raise _no("Say what changes about the large words.", "give text, size, x and y, later, or to")
    kept = {k: v for k, v in (old or {}).items() if k not in ("t", "off", *(("lines", "big") if "text" in change else ()))}
    return _set(t, entry, {"type": {"words": min(12, block["n"]), **kept, **change}})


def _answer(t: Table, c: dict) -> list[dict]:
    """An option as the page sends it, or the person's own words where the question takes them."""
    _need(c, "question")
    rows = strategy.decisions(t.doc, t.said, t.history, t.prof, play=t.play)
    d = next((r for r in rows if r["id"] == c["question"]), None)
    if d is None:
        raise _no(f"There is no question {c['question']!r}.", f"the questions are {', '.join(r['id'] for r in rows)}")
    if ("option" in c) == ("text" in c):
        raise _no("An answer is an option or a text.", "give one of them")
    if "option" in c:
        if c["option"] == "you_decide" and d["options"]:
            return strategy.handed(d)
        pick = next((o for o in d["options"] if c["option"] in (o["id"], o["label"])), None)
        if pick is None:
            raise _no(
                f"{c['option']!r} is not an answer to this.", f"use {', '.join(o['id'] for o in d['options'])} or you_decide"
            )
        return pick["set"]
    text = " ".join(c["text"].split())
    if not text or d["free"] not in ("title", "brief"):
        raise _no(
            "This question takes no words of your own.", "choose an option, or make the change itself: move, leave_out, end_at"
        )
    entry, own = d["free"], f"strategy/{d['id']}"
    to = text if entry == "title" or d["id"] == "point" else "\n".join(x for x in (d["brief"], f"{d['ask']} {text}") if x)
    rest = [x for x in d["clear"] if x["entry"] not in (entry, own)]
    return [
        *rest, {"entry": entry, "to": to},
        {"entry": own, "to": {"choice": "own", "by": origin.PERSON, "words": text, "entries": [entry]}},
    ]  # fmt: skip


def _changes(t: Table, c: dict) -> tuple[list[dict], str]:
    """What one change sets, and how the history calls it."""
    do = c["do"]
    if do in ABOUT_ONE_PART:
        _need(c, "part")
        row = t.part(c["part"])
        key, name = row["id"], strategy.clip(t.beats[row["id"]].get("title") or t.beats[row["id"]]["heard"]["text"], 40)
        if do in ("leave_out", "bring_back"):
            keep = do == "bring_back"
            changes = _set(t, f"beats/{key}/keep", {"keep": keep})
            if keep:
                changes += t.play.restore(key)
            return changes, f"{'Brought back' if keep else 'Left out'} “{name}”"
        if do == "move":
            return _move(t, c, row), f"Moved “{name}”"
        if do == "page":
            return _page(t, c, row)
        if do == "whole":
            both = [x for side in ("start", "end") for x in _set(t, f"beats/{key}/{side}", None)]
            return both, f"All of “{name}” again"
        if do in ("start_at", "end_at"):
            _need(c, "word")
            first, last = t.phrase(row, c["word"])
            side, to = ("start", {"t0": first[1]}) if do == "start_at" else ("end", {"t1": last[2]})
            return _set(t, f"beats/{key}/{side}", to), f"“{name}” {side}s with “{strategy.clip(c['word'], 30)}”"
        if do == "camera":
            to = _one_of(c, ("push-in", "still", "auto"))
            return _set(t, f"beats/{key}/camera", None if to == "auto" else {"camera": to}), f"The camera in “{name}”: {to}"
        if do == "large_words":
            return _large(
                t, c, row
            ), f"The large words in “{name}”: {strategy.clip(c.get('text') or c.get('to') or c.get('word', ''), 40)}"
        if do == "picture":
            return _picture(t, c, row), f"“{name}” shows {strategy.clip(c.get('file') or 'the picture another way', 40)}"
        if do == "numbers":
            return _numbers(t, c, row), f"“{name}” shows numbers"
        if do == "no_numbers":
            from . import numbers  # noqa: PLC0415

            return [x for e, _ in numbers.of_part(t.entries, t.beats[key]) for x in _set(t, e, None)], f"No numbers on “{name}”"
        if do == "no_picture" and "which" in c:
            there, k = _which(t, c, row)
            gone = there.pop(k)
            return _set(t, f"beats/{key}/seen", offers.laid(there)), f"“{name}” without {strategy.clip(gone['file'], 40)}"
        to = {"seen": {"kind": "filmed"}} if do == "no_picture" else None
        return _set(t, f"beats/{key}/seen", to), f"“{name}” shows " + ("what was filmed" if to else "the proposed picture")
    if do in ("take_offer", "leave_offer"):
        return _offer(t, c)
    if do in ("title", "brief"):
        _need(c, "text")
        text = c["text"].strip()
        return _set(t, do, text or None), f"The title: {strategy.clip(text, 60)}" if do == "title" else "What the video is for"
    if do in ("music", "place"):
        to = _one_of(c, (*MUSIC, "auto") if do == "music" else ("up", "down", "auto"))
        now = {k: v for k, v in (t.entries.get("sound") or {}).items() if k != do} | ({} if to == "auto" else {do: to})
        return _set(t, "sound", now or None), f"{'Music' if do == 'music' else 'The sound of the place'}: {to}"
    if do == "answer":
        return _answer(t, c), f"Answered {strategy.clip(c['question'], 40)}"
    if do == "decide_rest":
        return strategy.rest(t.doc, t.said, t.history, t.prof, play=t.play), "Left the open questions to Rushes"
    pin = f"storyboard/{t.prof.name}"
    if t.newest == (t.entries.get(pin) or {}).get("rev", t.rev):
        raise _no("This is the newest storyboard.", "make it again for a newer one")
    return _set(t, pin, {"rev": t.newest}), "Went on with the newest storyboard"


def change(take: Path, run: Path, prof: Any, given: Any) -> dict:
    """Carry out a list of changes (``SCHEMA``) as one edit: ``{changed, say, questions, seen, make_again}``."""
    import jsonschema  # noqa: PLC0415

    from ..serve.storyboard import SAY_MOST, edit  # noqa: PLC0415

    try:
        jsonschema.validate(given, SCHEMA)
    except jsonschema.ValidationError as e:
        where = "/".join(str(p) for p in e.absolute_path) or "the list"
        raise _no(
            f"{where}: {strategy.clip(e.message, 200)}", 'a list of changes such as [{"do": "leave_out", "part": 3}]'
        ) from None
    # Switching alone needs no part numbers or words from the previous board.
    t = Table(take, run, prof, newest=len(given) == 1 and given[0]["do"] == "use_newest")
    by, rev, wanted, said = origin.who(), t.rev, {}, []
    for c in given:
        rows, say = _changes(t, c)
        if not rows:
            continue
        rows = _follow(t, c, rows)
        for x in rows:
            if x["entry"].startswith("strategy/") and (x.get("to") or {}).get("by") == origin.PERSON:
                x = {**x, "to": {**x["to"], "by": by}}  # noqa: PLW2901 - an answer says who gave it
            wanted[x["entry"]] = x
        said.append(say)
        step = {"schema": edit_log.SCHEMA, "op": f"step-{len(said)}", "by": by, "at": "2026-01-01T00:00:00Z", "set": rows}
        t.history = {**t.history, "operations": [*t.history["operations"], step]}
        t.read()
    before = edit_log.add_up(t.history["start"], t.history["operations"][: t.start])["entries"]
    final = [x for x in wanted.values() if "to" in x or x["entry"] in before]
    if all(edit_log.AUTOMATIC.fullmatch(x["entry"]) for x in final):  # also none at all
        raise _no("The storyboard is like this already.", "look at it with `rushes storyboard view`")
    pin, rows = f"storyboard/{prof.name}", []
    # as on the page: the first change notes which version it was made on; what the video is for asks for a new one
    purpose = all(x["entry"] == "brief" or x["entry"].startswith("strategy/") for x in final)
    if not purpose and pin not in before and pin not in wanted:
        rows.append({"op": uuid4().hex, "set": [{"entry": pin, "to": {"rev": rev}}]})
    rows.append({"op": uuid4().hex, "say": strategy.clip("; ".join(said), SAY_MOST - 1), "set": final})
    with origin.acting(by):
        edit(t.boards, t.take, t.run, prof.name, {"operations": rows, "seen": t.start}, profile=prof)
    now = Table(take, run, prof)
    plan = strategy.view(now.doc, now.said, now.history, prof, play=now.play)
    return {
        "changed": said,
        "seconds": now.play.now["seconds"],
        "parts": len([r for r in now.rows if r["keep"]]),
        "questions": [_question(r) for r in plan["decisions"] if r["state"] == "open"],
        "seen": approve.state(now.run, now.doc, now.entries, now.said)["seen"],
        "make_again": "brief" in wanted and plan["again"],  # the new purpose only counts in a storyboard made with it
    }
