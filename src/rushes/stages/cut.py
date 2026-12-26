"""cut: build and validate the edit decision list (EDL).

Engines:
  words        kept sentences -> pieces cut on word boundaries with breath/beat padding (needs a transcript)
  silence      ffmpeg silencedetect on the master audio (no transcript needed)
  auto-editor  auto-editor's audio analysis, read back from its v3 timeline export
  highlights   the best cut.target_s seconds by picture activity, sound and speech (rushes.highlights; no transcript
               needed, whole sentences kept)
  none         keep everything

The words validator requires whole sentences and word boundaries. Other engines may keep part of a sentence,
so the scan covers every sentence overlapping a final piece.

Invariants:
- Give a whole opening word room at the recording boundary. Test: tests/test_edges.py::test_recording_head_has_room_for_finished_bus
- Play chosen scripted takes in script order. Test: tests/test_script_takes.py::test_cut_plays_the_five_chosen_takes_in_script_order
- Persist verified word ends on the edit for output mapping. Test: tests/test_holds.py::test_overshot_word_survives_output_mapping
- Both pass-through and silence cuts exclude scan-prohibited sentences. Test: tests/test_declared_reads.py::test_a_non_word_engine_never_keeps_a_scan_drop
- No piece shows a damaged source frame: long damage leaves the edit, a held picture covers the rest. Test: tests/test_damage.py::test_no_damaged_frame_is_on_screen
- Repair tight releases without silently clipping words. Test: tests/test_dialogue_joins.py::test_tight_cuts_keep_whole_words_or_explain_the_repair
- List a cut sentence's words that a lead or tail still holds, so no caption writes them. Test: tests/test_tail_fillers.py::test_a_filler_with_no_room_before_it_is_heard_but_not_written
- A tightened pause keeps no more than its limit, whatever the rolls add up to. Test: tests/test_pause_limit.py::test_no_setting_leaves_a_pause_the_validator_refuses
- Stretches a person left out or put in change that part of the edit only. Test: tests/test_pieces_without_words.py::test_the_cut_takes_out_and_puts_in_only_what_was_asked
- A loud moment without words stays in an edit by words, in its place, and says so. Test: tests/test_loud_moments.py::test_a_loud_moment_stays_and_quiet_waits_are_closed
- Sentences made up over a loud moment do not play, so the same of it plays with and without a storyboard.
  Test: tests/test_one_speech_rule.py::test_approval_keeps_the_loud_part_without_the_hint
- An approval with no spoken part keeps only the sound. Test: tests/test_one_speech_rule.py::test_approval_of_only_the_sound_keeps_the_hint_out
- What a person takes out is not heard, also where the detector missed it and something loud goes on under it.
  Test: tests/test_loud_moments.py::test_a_sentence_a_person_takes_out_is_not_heard
- A "no" to words nobody may have said changes nothing beside them.
  Test: tests/test_loud_moments.py::test_a_no_leaves_the_launch_and_everything_else_as_it_was
- Neither that "no" nor the scan's own drop takes another sentence along, but for a lone "uh" or "so" (named in a warning). Test: tests/test_compared_with_main.py::test_no_sentence_that_played_before_is_missing
- A "no" to the first or the last line leaves the finished sentence beside it whole.
  Test: tests/test_a_no_takes_one_line.py::test_no_finished_sentence_goes_with_the_first_or_the_last_line
- No chapter is named after a sentence that does not play. Test: tests/test_titles_that_play.py::test_a_chapter_is_named_after_what_plays_of_it
- A "no" to every line does not leave an empty edit. Test: tests/test_loud_moments.py::test_no_to_every_line_of_a_clip_that_is_loud_all_over_keeps_its_sound
- A vote leaves approved action in place. Test: tests/test_one_speech_rule.py::test_rejecting_the_last_approved_line_keeps_both_action_parts
- The picture stays visible while the action continues. Test: tests/test_one_speech_rule.py::test_the_picture_does_not_fade_during_action_under_the_last_line
- Privacy and damage win over a loud moment. Test: tests/test_loud_moments.py::test_nothing_next_to_a_private_sentence_comes_in
- Reject a piece that keeps only part of a required sentence. Test: tests/test_cut.py::test_validator_rejects_partial_sentence
"""

from __future__ import annotations

import importlib
import math
import re
from bisect import bisect_right
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from .. import (
    cold_open,
    damage,
    decisions,
    highlights,
    loud_moments,
    pauses,
    privacy,
    selector,
    single_words,
    split_edits,
    sync_probe,
    word_over_scene,
)
from .. import cut_spans as spanlib
from .. import edges as edgelib
from .. import holds as holdslib
from .. import on_beat as onbeat
from .. import trims as trimlib
from .. import word_cuts as wordlib
from ..artifacts import read_artifact, write_artifact
from ..audio import beats as beatlib
from ..audio import soundrun
from ..contract import RushesError
from ..decision_id import decision_key, ms
from ..endscreen import MAX_S as END_SCREEN_MAX_S
from ..endscreen import MIN_S as END_SCREEN_MIN_S
from ..ffpipe import Pipe
from ..intro import after_cold_open, place_intro
from ..lint import chapters as lint_chapters
from ..media import black_runs, conformed_frame_count, probe, video_stream
from ..phrases import chapter_title, only_in_what_is_out
from ..pipeline import Ctx, StageFailed, stage
from ..same_sound import Sound
from ..storyboard import pins
from ..storyboard.follow_cut import HAND, NEAR_S, Board
from ..templates import load_spec
from ..templates import resolve as resolve_template
from ..timeline import (
    frame_pieces,
    from_dicts,
    heard_pieces,
    master_offset_s,
    planned_bumpers,
    runs,
    to_output,
    video_offset_s,
    words_in_pieces,
)
from ..util import jload, jsave, log, mmss, run, stderr_of, which
from ..voice_activity import NOBODY, Voice, beside, made_up, speech_spans, voice_envelope, voice_of
from ..voice_activity import near as with_a_voice

CUT_REPAIR = "Cut repair: "
WORD_CUT = "word taken out: "
LITTLE_LEFT = 0.25  # of the sound: with less left after a "no" to every line, the sound under those lines stays
PAUSE_SLACK = 0.05  # s over the limit nobody hears: such a pause is not cut, and not reported when it stays
PAUSE_NOTE = 0.15  # s over the limit that is a note in the review; a longer leftover is a silence the cut missed
CUT_FLAGS = {"retake", "other_take", "filler", "editor", "fragment", "false_start", "tangent", "aside_to_editor", "scan"}


def build_pieces(words: list[dict], kept_sids: set[int], sents: list[dict], E: dict) -> list[dict]:
    """Kept words -> pieces [{src0, src1, sids}]. Pauses above max_pause are tightened; cut speech is never re-included.
    After a key point (``E["key_sids"]``, see ``rushes.edges.KeyPoints``) a pause up to ``E["key_pause"]`` stays whole, and
    a longer one is tightened to ``E["key_post"]`` of quiet instead of ``post_roll``.
    A tightened pause never keeps more than its limit: rolls that add up to more share it in proportion (#901)."""
    sent_of = {}
    for s in sents:
        for i in range(s["w0"], s["w1"] + 1):
            sent_of[i] = s["id"]
    kw = [w for w in words if sent_of.get(w["i"]) in kept_sids]
    cutw = sorted((w["t0"], w["t1"], w["i"]) for w in words if sent_of.get(w["i"]) not in kept_sids)
    by_hand = E.get("by_hand") or set()  # a word a person took out is not heard under a kept one's edge either
    pre, post, maxp = E["pre_roll"], E["post_roll"], E["max_pause"]
    keys = E.get("key_sids") or set()
    key_max, key_post = max(maxp, E.get("key_pause", maxp)), max(post, E.get("key_post", post))

    def lo_bound(t: float) -> float:
        b = 0.0
        for a, z, i in cutw:
            if z <= t or (a < t and i in by_hand):
                b = max(b, z + 0.03)
        return min(b, t)  # the 30 ms margin from cut speech never cuts into the kept word itself

    def hi_bound(t: float) -> float:
        for a, z, i in cutw:
            if a >= t or (z > t and i in by_hand):
                return max(a - 0.03, t)
        return 1e12

    pieces: list[dict] = []
    cur: dict | None = None
    for w in kw:
        sid = sent_of[w["i"]]
        if cur is None:
            cur = {"src0": max(0.0, w["t0"] - pre, lo_bound(w["t0"])), "sids": [sid], "last": w}
            continue
        p = cur["last"]
        contiguous = w["i"] == p["i"] + 1
        gap = w["t0"] - p["t1"]
        key = sent_of[p["i"]] in keys and sid != sent_of[p["i"]]  # the pause after a key point's last word
        most, tail, lead = key_max if key else maxp, key_post if key else post, pre
        wide = contiguous and tail + lead > most  # the rolls alone would keep more than the limit
        if wide:
            tail, lead = most * tail / (tail + lead), most * lead / (tail + lead)
        if contiguous and gap <= most + (PAUSE_SLACK + 1e-9 if wide else 0.0):
            cur["last"] = w
            if sid != cur["sids"][-1]:
                cur["sids"].append(sid)
            continue
        cur["src1"] = min(p["t1"] + tail, hi_bound(p["t1"]), (w["t0"] - 0.05) if contiguous else 1e12)
        pieces.append(cur)
        cur = {"src0": max(w["t0"] - lead, lo_bound(w["t0"]), cur["src1"] if contiguous else 0.0), "sids": [sid], "last": w}
    if cur:
        cur["src1"] = min(cur["last"]["t1"] + post, hi_bound(cur["last"]["t1"]))
        pieces.append(cur)
    for p in pieces:
        p.pop("last", None)
    return pieces


def silence_pieces(wav: Path, duration: float, E: dict, db: float) -> list[dict]:
    e = stderr_of(
        ["ffmpeg", "-hide_banner", "-i", wav, "-af", f"silencedetect=noise={db}dB:d={E['max_pause']}", "-f", "null", "-"]
    )
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", e)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", e)]
    if len(ends) < len(starts):
        ends.append(duration)
    speech, t = [], 0.0
    for a, b in zip(starts, ends):
        if a > t:
            speech.append((t, a))
        t = b
    if t < duration:
        speech.append((t, duration))
    out: list[dict] = []
    for a, b in speech:
        a, b = max(0.0, a - E["pre_roll"]), min(duration, b + E["post_roll"])
        if out and a <= out[-1]["src1"]:
            out[-1]["src1"] = b
        else:
            out.append({"src0": a, "src1": b, "sids": []})
    return out


LOOK_RUN = 256  # small frames held at once


def highlight_look(ctx: Ctx, duration: float) -> dict[str, np.ndarray] | None:
    """``highlights.look`` over one small RGB frame per score step of the take, read a run at a time so an hour never
    sits in memory; None (said in the log) when the picture cannot be read: the shots are then chosen by the score
    alone."""
    if not ctx.w("ingest.json").exists():
        return None
    ing = jload(ctx.w("ingest.json"))
    src = str(ing["main"])
    offset = video_offset_s(ing, "main")
    w, h = highlights.LOOK_SIZE
    vf = f"setpts=PTS-STARTPTS-({offset})/TB,fps={1 / highlights.STEP:g}:start_time=0,scale={w}:{h}:flags=area,format=rgb24"
    size = w * h * 3
    pipe = Pipe(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", src, "-map", "0:v:0", "-an", "-t", f"{duration:.3f}", "-vf", vf]
        + ["-f", "rawvideo", "-"],
        stdout=True,
    )
    assert pipe.stdout is not None
    runs = iter(partial(pipe.stdout.read, LOOK_RUN * size), b"")
    try:
        whole = (r[: len(r) // size * size] for r in runs)
        seen = highlights.look(np.frombuffer(r, np.uint8).reshape(-1, h, w, 3) for r in whole)
    except BaseException:
        pipe.abort()
        raise
    code, err = pipe.finish()
    if code != 0 or not len(seen["view"]):
        log(f"WARNING: cut (highlights): no small frames of {Path(src).name}; views may repeat: {err[-200:]}")
        return None
    return seen


def clip_joins(ing: dict) -> list[float]:
    """Where one recording ends and the next starts in a take joined from several (``ingest.clips``), in Take time."""
    off = video_offset_s(ing, "main")
    return [float(c["t0"]) - off for c in (ing.get("clips") or [])[1:]]


@dataclass
class HighlightChoice:
    """What the highlights engine knows about a take, read once: ``shots`` chooses, as often as it is asked."""

    duration: float
    fps: float
    signals: dict[str, np.ndarray]
    score: np.ndarray
    weights: dict[str, float]
    picture: dict[str, np.ndarray] | None
    scenes: list[float]
    joins: list[float]
    sentences: list[dict]
    include: list[list[float]]
    blocked: list[tuple[float, float]]
    target_s: float
    shot_s: tuple[float, float]

    def shots(
        self, target_s: float | None = None, shot_s: tuple[float, float] | None = None, include=(), blocked=()
    ) -> list[dict]:  # noqa: ANN001
        lo, hi = shot_s or self.shot_s
        return highlights.choose(
            self.duration,
            self.score,
            target_s=target_s or self.target_s,
            shot_min_s=lo,
            shot_max_s=hi,
            scenes=self.scenes,
            sentences=self.sentences,
            include=[*self.include, *include],
            picture=self.picture,
            joins=self.joins,
            blocked=[*self.blocked, *blocked],
            fps=self.fps,
        )

    def reasons(self, pieces: list[dict], named: list[list[float]] | None = None) -> list[str]:
        """Why each piece is in the edit (``highlights.reasons``); ``named``: moments kept by hand besides the profile's."""
        return highlights.reasons(
            pieces,
            self.signals,
            duration=self.duration,
            target_s=self.target_s,
            shot_s=self.shot_s,
            include=[*self.include, *(named or [])],
            picture=self.picture,
        )


def highlight_choice(ctx: Ctx, ing: dict, sents: list[dict], blocked: list[tuple[float, float]]) -> HighlightChoice:
    """The highlights engine's signals: the picture's activity (work/analysis.json), the sound (work/voice.wav) and the
    speech. ``blocked``: stretches no shot may touch."""
    duration, fps = float(ing["duration"]), float(ing["fps"])
    main: dict = {}
    if ctx.w("analysis.json").exists():
        try:
            main = (jload(ctx.w("analysis.json")).get("rushes") or {}).get("main") or {}
        except Exception:  # noqa: BLE001 - without the picture signal the sound and the speech still choose
            main = {}
    env = trimlib.envelope_file(ctx.w("voice.wav"), edgelib.HOP) if ctx.w("voice.wav").exists() else None
    target = float(ctx.p("cut.target_s", 60.0))
    lo, hi = float(ctx.p("cut.shot_min_s", 2.0)), float(ctx.p("cut.shot_max_s", 6.0))
    seen = highlight_look(ctx, duration) if duration > target + lo else None  # else the take is kept whole
    sig = highlights.signals(
        duration, activity=main.get("activity") or [], envelope=env, hop=edgelib.HOP, sentences=sents, look=seen
    )
    score, used = highlights.scores(sig)
    return HighlightChoice(
        duration=duration,
        fps=fps,
        signals=sig,
        score=score,
        weights=used,
        picture=seen,
        scenes=[float(x["t"]) for x in main.get("scenes") or []],
        joins=clip_joins(ing),
        sentences=sents,
        include=[[float(a), float(b)] for a, b in ctx.p("cut.include", []) or []],
        blocked=blocked,
        target_s=target,
        shot_s=(lo, hi),
    )


def highlight_pieces(ctx: Ctx, choice: HighlightChoice) -> list[dict]:
    """The highlights engine (``rushes.highlights``): ``cut.target_s`` seconds of the best shots, never splitting a
    sentence and never running from one joined recording into the next. Writes work/highlights.json."""
    pieces, target, duration = choice.shots(), choice.target_s, choice.duration
    pieces = [p | {"reason": why} for p, why in zip(pieces, choice.reasons(pieces))]
    jsave(
        ctx.w("highlights.json"),
        {"target_s": target, "shot_s": list(choice.shot_s), "weights": choice.weights, "shots": pieces}
        | {"source_s": round(duration, 3), "variety": choice.picture is not None},
    )
    log(
        f"cut (highlights): {len(pieces)} shots, {sum(p['src1'] - p['src0'] for p in pieces):.1f}s of {duration:.1f}s "
        f"(target {target:g}s; signals {', '.join(f'{k} {v:.2f}' for k, v in choice.weights.items()) or 'none: the take start'})"
    )
    return [{k: p[k] for k in ("src0", "src1", "sids")} for p in pieces]


BY_HAND = "you put it in or changed its length"


WORD_S = 0.5  # a sound that goes on longer than this is no single word
NEAR_PRIVATE_S = 1.0  # a loud stretch this close to a sentence with something private may still belong to it


def sound_spans(wav: Path, duration: float, get: Callable) -> list[tuple[float, float]]:
    """Keep the cut by sound where stretches longer than a word add up to a second, also under doubtful words."""
    settings = {k: float(get(f"cut.{k}", v)) for k, v in (("pre_roll", 0.35), ("post_roll", 0.45), ("max_pause", 0.9))}
    db = float(get("cut.silence_db", -35))
    level = trimlib.envelope_file(wav, edgelib.HOP)
    out = []
    for p in silence_pieces(wav, duration, settings, db):
        a, b = p["src0"], p["src1"]
        loud = level[round(a / edgelib.HOP) : round(b / edgelib.HOP)] >= db
        turns = np.flatnonzero(np.diff(loud, prepend=False, append=False))
        lasts = (turns[1::2] - turns[::2]) * edgelib.HOP
        if lasts[lasts >= WORD_S].sum() >= loud_moments.LEAST_S:  # a crowd or an engine dips now and then, words stop sooner
            out.append((a, b))
    return out


def lines_over_noise(
    words: list[dict], sents: list[dict], voice: Voice, moments: list[loud_moments.Moment], lang: str, get: Callable
) -> tuple[set[int], dict[int, str], set[int]]:
    """The recogniser's hint, lines to ask about and lines that would bring black footage back."""
    out, doubted = made_up(words, sents, voice.words, [m.span for m in moments], lang)
    out |= voice.nobody & voice.hint
    doubted |= {sid: NOBODY for sid in sorted(voice.nobody - out - doubted.keys())}
    dark = loud_moments.over_black(sents, doubted, moments, voice.words, get) if get("cut.loud_moments", True) else set()
    return out, doubted, dark


def add_loud_moments(
    pieces: list[dict],
    voice: tuple[np.ndarray, int],
    words: list[dict],
    kept_word: Callable[[dict], bool],
    private: list[tuple[float, float]],
    avoid: list[tuple[float, float]],
    fps: float,
    moments: list[loud_moments.Moment],
    around: list[dict] | None = None,
    gone: Sequence[tuple[float, float]] = (),
) -> tuple[list[dict], list[dict], list[str]]:
    """``pieces`` with the loud moments between the words (``rushes.loud_moments``) as pieces of their own, what of them
    was left out (``edl.json`` ``left_out``), and notices. A gap of less than ``loud_moments.LEAD_S`` to the piece next to
    one is closed, so no blink of quiet is jumped over. ``around``: every word that may be real, also one the detector
    missed (default ``words``): a moment between two that are cut goes with them. ``gone``: where words are that do not play
    (``gone_spans``); the detector may have missed them, so ``words`` does not name them all."""
    y, rate = voice
    around = words if around is None else around
    mid = lambda w: (w["t0"] + w["t1"]) / 2  # noqa: E731
    out, rows, notes = list(pieces), [], []
    lo_f, hi_f = lambda t: math.floor(t * fps + 1e-6), lambda t: math.ceil(t * fps - 1e-6)  # noqa: E731
    shut = [(lo_f(a), hi_f(b)) for a, b in avoid] + [(lo_f(w["t0"]), hi_f(w["t1"])) for w in words]
    shut += [(lo_f(a), hi_f(b)) for a, b in gone]
    last = math.floor(len(y) / rate * fps)
    near = round(loud_moments.LEAD_S * fps)
    for (a, b), _, (start, end), rest in moments:
        if any(near_private((a, b), p) for p in private):
            notes.append(f"left out something loud at {mmss(a)}: it is next to a sentence with something private in it")
            continue
        before, after = (
            max((w for w in around if mid(w) < a), key=mid, default=None),
            min((w for w in around if mid(w) > b), key=mid, default=None),
        )
        if words and not any(w is not None and kept_word(w) for w in (before, after)):
            rows.append({"src0": round(a, 3), "src1": round(b, 3), "why": loud_moments.AROUND_OUT})
            continue
        # a piece may end inside a frame, at its last word; a stored time is up to ``SRC_ROUND`` beside its frame
        taken = sorted((lo_f(p["src0"] + SRC_ROUND), hi_f(p["src1"] - SRC_ROUND)) for p in out)
        for f0, f1 in spanlib.minus([(lo_f(start), min(last, hi_f(end)))], [*taken, *shut]):
            ends, starts = (
                max((t for _, t in taken if t <= f0), default=None),
                min((s for s, _ in taken if s >= f1), default=None),
            )
            if ends is not None and f0 - ends < near and spanlib.minus([(ends, f0)], shut) == [(ends, f0)]:
                f0 = ends
            if starts is not None and starts - f1 < near and spanlib.minus([(f1, starts)], shut) == [(f1, starts)]:
                f1 = starts
            t0, t1 = round(f0 / fps, 4), round(f1 / fps, 4)
            if f1 - f0 < near:
                spanlib.join_short(out, t0, t1)
            else:
                new = {"src0": t0, "src1": t1, "sids": [], "loud": True}
                spanlib.insert(out, new | {"reason": loud_moments.WHY}, fps)
        rows += [{"src0": round(r0, 3), "src1": round(r1, 3), "why": why} for r0, r1, why in rest]
    return out, rows, notes


def seconds(pieces: list[dict]) -> float:
    return sum(p["src1"] - p["src0"] for p in pieces)


def gone_spans(
    sents: list[dict], words: list[dict], gone: Callable[[int], bool], pad: float = loud_moments.CLEAR_S
) -> list[tuple[float, float]]:
    """Where the words are that do not play (``gone``: by index): a sentence that is out goes with the waits in it, and the
    edges of a word are the voice's, as in ``loud_moments``. So what is taken out never comes back as something loud."""
    out = []
    for s in sents:
        for a, b in Board.runs({i for i in range(s["w0"], s["w1"] + 1) if gone(i)}):
            t0, t1 = min(w["t0"] for w in words[a : b + 1]), max(w["t1"] for w in words[a : b + 1])
            out.append((max(0.0, t0 - pad), t1 + pad))
    return out


def near_private(loud: tuple[float, float], private: tuple[float, float]) -> bool:
    return private[0] < loud[1] + NEAR_PRIVATE_S and loud[0] - NEAR_PRIVATE_S < private[1]


def is_loud(piece: dict, loud: list[tuple[float, float]]) -> bool:
    """Whether more than half of a piece without words lies in a loud moment."""
    a, b = piece["src0"], piece["src1"]
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in loud) > (b - a) / 2


def black_picture(ctx: Ctx, ing: dict, a: float, b: float) -> list[tuple[float, float]]:
    """The stretches of ``a``..``b`` (Take time) in which the main picture is black."""
    off = video_offset_s(ing, "main")
    return [(x - off, y - off) for x, y in black_runs(ing["main"], a + off, b + off)]


def say_loud(ctx: Ctx, pieces: list[dict], rows: list[dict], edits: dict) -> tuple[list[dict], list[str]]:
    """What the finished cut still leaves out of the loud moments, and the notices for both, in plain words."""
    notes = []
    for p in pieces:
        if p.get("loud"):
            s = p["src1"] - p["src0"]
            notes.append(f"Kept {s:.0f} s without words at {mmss(p['src0'])}: {p['reason']}")
            chosen = [p["src0"], p["src1"]]
            ctx.events.decided("loud moment", notes[-1], chosen=chosen, rejected=["close it like a wait"], confidence=1.0)
    ms_of = lambda a, b: (round(a * 1000), round(b * 1000))  # noqa: E731
    shown = [ms_of(p["src0"], p["src1"]) for p in pieces]
    shown += [ms_of(a, b) for a, b in spanlib.seconds(edits, "cut_spans")]  # listed as left out by hand already
    left = []
    for r in rows:
        for a, b in spanlib.minus([ms_of(r["src0"], r["src1"])], shown):
            if (b - a) / 1000 >= loud_moments.LEAST_S:
                left.append({"src0": a / 1000, "src1": b / 1000, "why": r["why"]})
                notes.append(f"Left out {(b - a) / 1000:.0f} s without words at {mmss(a / 1000)}: {r['why']}")
    return left, notes


def not_speech(wav: Path, words: list[dict], sents: list[dict], lang: str) -> tuple[set[int], dict[int, str]]:
    """``(made up, doubted)`` as in an edit by words with its loud moments, for one without them."""
    import soundfile as sf  # noqa: PLC0415

    y, rate = sf.read(wav, dtype="float32", always_2d=True)
    heard, nobody, hint = voice_of(wav, words, sents, with_a_voice(words, speech_spans(wav)), lang)
    loud = [span for span, _ in loud_moments.find(y.mean(axis=1), rate, heard)]
    out, doubted = made_up(words, sents, heard, loud, lang)
    out |= set() if heard else hint
    return out, {i: why for i, why in ({i: NOBODY for i in sorted(nobody)} | doubted).items() if i not in out}


def own_transcript(ctx: Ctx) -> bool:
    """Whether the words come from a file the person brought: no recogniser made anything up in it."""
    p = ctx.w("transcribe.json")
    return p.exists() and read_artifact(p, "transcribe").get("engine") == "sidecar"


def say_unsure(ctx: Ctx, sents: list[dict], unsure: list[dict]) -> None:
    """The sentences that play although perhaps nobody says them, as decisions a person can turn down in Review."""
    by_id = {s["id"]: s for s in sents}
    for u in unsure:
        s = by_id[u["sid"]]
        did = decision_key("unsure", [ms(float(s["t0"])), ms(float(s["t1"]))])
        ctx.events.decided("words that may be made up", u["why"], chosen="keep them", decision_id=did,
                           rejected=["leave them out"], confidence=0.4)  # fmt: skip


def say_why(
    ctx: Ctx, choice: HighlightChoice, pieces: list[dict], named: list[list[float]], hand: list[list[float]] = ()
) -> None:
    """Put the reason for every shot of the finished highlights edit on its piece, in work/decisions.json and the events.
    ``hand``: the stretches a person put in in Review (``edits.json`` ``keep_spans``)."""
    shots = []
    for p, why in zip(pieces, choice.reasons(pieces, named)):
        if any(a < p["src1"] and p["src0"] < b for a, b in hand):
            why = BY_HAND
        p["reason"] = why
        shots.append({"t": round(p["out0"], 3), "src0": round(p["src0"], 3), "src1": round(p["src1"], 3), "reason": why})
    first, last = min(p["src0"] for p in pieces), max(p["src1"] for p in pieces)
    why = f"{len(pieces)} shots between {mmss(first)} and {mmss(last)} of a recording of {mmss(choice.duration)}"
    did = decision_key("shots", ["highlights"])
    decisions.record(ctx.work, {"id": did, "stage": "cut", "kind": "shots", "reason": why, "shots": shots})
    ctx.events.decided("the shots of the edit", why, chosen=f"{len(pieces)} shots", decision_id=did)
    log(f"cut (highlights): {why}; " + "; ".join(f"{mmss(s['src0'])} {s['reason']}" for s in shots))


NO_BEAT_CUTS = "The cuts are not on the beat of the music: "
MAX_BEAT_TRIES = 6  # times the engine is asked for more seconds when shots that fit no whole beats leave the edit short


def _no_beat_cuts(ctx: Ctx):  # noqa: ANN202
    """Records why the cuts are not on the beat, and says so."""

    def no(doc: dict, reason: str) -> tuple[None, str]:
        note = NO_BEAT_CUTS + reason
        write_artifact(ctx.w(soundrun.MUSIC_FILE), "music", {"on_beat": False} | doc | {"notice": note})
        return None, note

    return no


@dataclass
class BeatGrid:
    """The beats of the music an edit gets, counted from its first frame."""

    doc: dict  # work/music.json so far
    times: np.ndarray
    down: np.ndarray
    period: float
    asset: str
    say: tuple[str, str]  # which track and how fast; where it starts


def beat_grid(ctx: Ctx, target_s: float, out_words: list, fits) -> tuple[BeatGrid | None, dict, str]:  # noqa: ANN001
    """``(grid, {}, "")``, or ``(None, what is known, why there is none)``. ``fits(beats)``: why these beats are no use."""
    music, why = soundrun.edit_music(ctx, target_s, out_words)
    if music is None:
        return None, {}, why and why + "."
    meta, name = music.asset.meta, music.asset.path.name
    beats = beatlib.track(music.y, soundrun.SR, music.asset.bpm, float(meta["beat0"]) if "beat0" in meta else None)
    doc: dict = {
        "on_beat": False,
        "asset": music.asset.record(),
        "bed": "sound.music" if music.pick else "audio.music",
        "cycle_s": round(music.cycle_s, 6),
    }
    if music.pick:
        doc["pick"] = music.pick
    if beats is not None:
        doc["beat"] = {"bpm": beats.bpm, "confidence": beats.confidence, "from": beats.source} | beats.facts

    if beats is None or not beats.reliable:
        return None, doc, f"{name} has no steady beat to cut on. Choose a track with a clear beat, or set cut.on_beat = off."
    doc["beat"]["drift"] = beats.drift()
    if why := fits(beats):
        return None, doc, why
    asked = float(soundrun.settings(ctx, "cut")[1].get("music_start", -1.0))
    if asked >= 0:
        start, start_why = beatlib.nearest(beats.times, asked % music.cycle_s), "the beat nearest to sound.music_start"
    else:
        start, start_why = beatlib.energetic_start(music.y, soundrun.SR, beats, target_s)
    times, down = beatlib.on_lane(beats, music.cycle_s, start, target_s + 4 * onbeat.BAR * beats.period)
    doc |= {"start_s": round(start, 6), "start_reason": start_why}
    say = f"{name} ({beats.bpm:g} bpm)", f"the music starts at {mmss(start)}, {start_why}"
    return BeatGrid(doc, times, down, beats.period, music.asset.id, say), {}, ""


def beat_cuts(
    ctx: Ctx, choice: HighlightChoice, pieces: list[dict], words: list[dict], keep: list[list[float]], out_fps: float
) -> tuple[list[dict] | None, str]:
    """The highlights edit with every cut on a beat of its music (``cut.on_beat``, ``rushes.on_beat``), whole output
    frames, or None and the notice why not ("" when nobody needs telling). The music is chosen here, by the audio
    stage's own rule, and recorded with its start and its beats in work/music.json, which the audio stage plays from.
    ``pieces``: the edit as it would be without; ``keep``: sentences edits.json keeps, as moments."""
    mode = str(ctx.p("cut.on_beat", "off"))
    f = ctx.w(soundrun.MUSIC_FILE)
    f.unlink(missing_ok=True)  # a rebuilt cut never leaves an older plan to the audio stage
    if mode == "off":
        return None, ""

    def inside(w: dict) -> bool:
        return any(p["src0"] < float(w["t1"]) and float(w["t0"]) < p["src1"] for p in pieces)

    no = _no_beat_cuts(ctx)
    heard = [w for w in words if inside(w)]
    if heard and mode == "auto":  # the words set the rhythm of an edit with speech
        return None, ""
    if heard and ctx.p("render.intro") and ctx.p("intro.place", "after_hook") == "after_hook":
        return no({}, "an intro clip is placed after the opening words and moves them (intro.place).")
    out_words = [
        (t0, t1) for t0, t1, _ in words_in_pieces(words, frame_pieces([(p["src0"], p["src1"]) for p in pieces], out_fps))
    ]
    lo, hi = choice.shot_s

    def fits(beats) -> str:  # noqa: ANN001
        if onbeat.whole_beats(beats.period, lo, hi, out_fps):
            return ""
        return (
            f"no whole number of beats at {beats.bpm:g} bpm lasts between cut.shot_min_s ({lo:g} s) and cut.shot_max_s "
            f"({hi:g} s). Allow a wider range."
        )

    grid, doc, why = beat_grid(ctx, choice.target_s, out_words, fits)
    if grid is None:
        return no(doc, why) if why else (None, "")
    doc, times, down = grid.doc, grid.times, grid.down
    limits = onbeat.whole_beats(grid.period, lo, hi, out_fps)
    blocked = [] if heard else [(float(w["t0"]), float(w["t1"])) for w in words]  # an edit without speech stays one
    if choice.picture is not None:
        blocked += highlights.steps_between(choice.picture["fade"])
    named = [*choice.include, *keep]
    spans = highlights.scene_spans(choice.duration, choice.scenes, choice.joins, out_fps)
    best: onbeat.Fit | None = None
    ask, bar = choice.target_s, onbeat.BAR * grid.period
    worth = highlights.worth_showing(choice.score, choice.picture)  # a longer shot does not grow into a spoiled picture
    for _ in range(MAX_BEAT_TRIES):
        shots = choice.shots(ask, limits, include=keep, blocked=blocked)
        for s in shots:
            for a, b in named:
                x, y = max(a, s["src0"]), min(b, s["src1"])
                if y > x:
                    m = s.get("must", (x, y))
                    s["must"] = (min(m[0], x), max(m[1], y))
        got = onbeat.fit(
            shots,
            worth,
            times,
            down,
            fps=out_fps,
            target_s=choice.target_s,
            shot_min_s=lo,
            shot_max_s=hi,
            spans=spans,
            sentences=highlights.sentence_parts(choice.sentences, choice.joins),
            blocked=[*choice.blocked, *blocked],
        )
        if got is not None and (
            best is None or abs(_end(got, times) - choice.target_s) < abs(_end(best, times) - choice.target_s)
        ):
            best = got
        short = choice.target_s - (_end(got, times) if got is not None else 0.0)
        if got is not None and short <= bar:
            break
        ask += max(short, limits[0]) if got is not None else limits[0]
    if best is None:
        return no(doc, "the chosen moments leave no room for shots of whole beats. Allow a wider range of shot lengths.")
    shut = [*choice.blocked, *blocked]
    if any(min(p["src1"], b) - max(p["src0"], a) > 1e-3 for p in best.pieces for a, b in shut):  # never, by construction
        return no(doc, "a shot of whole beats would show a part that has to stay out.")
    cuts = onbeat.say(best, times, down, out_fps)
    n = best.at[-1] + 1
    doc |= {
        "on_beat": True,
        "fps": out_fps,
        "beats": [round(float(t), 5) for t in times[:n]],
        "bars": [i for i in range(n) if down[i]],
        "cuts": cuts,
    }
    if abs(_end(best, times) - choice.target_s) > bar:
        doc["notice"] = (
            f"The edit is {_end(best, times):.1f} s, not {choice.target_s:g} s: the recording has no more good moments with "
            "room for whole beats."
        )
    write_artifact(f, "music", doc)
    inner = cuts[:-1]
    bars = sum(c["bar"] for c in inner)
    why = f"{len(inner)} cuts on the beat of {grid.say[0]}, {bars} of them on a bar; {grid.say[1]}"
    did = decision_key("beat", ["cuts", grid.asset])
    decisions.record(ctx.work, {"id": did, "stage": "cut", "kind": "beat", "reason": why, "cuts": cuts})
    ctx.events.decided("cuts on the beat", why, chosen="on the beat", decision_id=did, rejected=["cuts at any time"])
    log(f"cut (highlights): {why}; " + "; ".join(c["say"] for c in cuts))
    return best.pieces, doc.get("notice", "")


def off_the_beat(ctx: Ctx) -> str:
    """After a change by hand to an edit laid on its music: the cuts no longer promise the beat (the ``cuts_on_beat``
    check and the audio stage read work/music.json). The notice, or "" when the edit was not on the beat."""
    f = ctx.w(soundrun.MUSIC_FILE)
    doc = read_artifact(f, "music") if f.exists() else {}
    if not doc.get("on_beat"):
        return ""
    note = NO_BEAT_CUTS + "you left out or put in a part by hand."
    write_artifact(f, "music", {k: v for k, v in doc.items() if k != "cuts"} | {"on_beat": False, "notice": note})
    return note


def board_beats(
    ctx: Ctx, board: Board, pieces: list[dict], words: list[dict], avoid: list[tuple[float, float]], ends: list[float],
    fps: float, duration: float,
) -> str:  # fmt: skip
    """The approved storyboard and the beat together (``on_beat.nudge``): moments and order stay, only the edges of the
    stretches without words move to a beat, by no more than ``storyboard_match`` allows. Edits ``pieces``; returns a notice."""
    ctx.w(soundrun.MUSIC_FILE).unlink(missing_ok=True)
    if not _beat_wanted(ctx):
        return ""
    spoken = [any(p["src0"] < w["t1"] and w["t0"] < p["src1"] for w in words if w["i"] in board.kept_words) for p in pieces]
    if all(spoken) or (any(spoken) and str(ctx.p("cut.on_beat")) == "auto"):  # the words set the rhythm
        return ""
    no = _no_beat_cuts(ctx)
    if any(spoken) and ctx.p("render.intro") and ctx.p("intro.place", "after_hook") == "after_hook":
        return no({}, "an intro clip is placed after the opening words and moves them (intro.place).")[1]
    total = sum(p["src1"] - p["src0"] for p in pieces)
    said = [w for w in words if w["i"] in board.kept_words]
    placed = [(t0, t1) for t0, t1, _ in words_in_pieces(said, frame_pieces([(p["src0"], p["src1"]) for p in pieces], fps))]
    grid, doc, why = beat_grid(ctx, total, placed, lambda _beats: "")
    if grid is None:
        return no(doc, why)[1] if why else ""
    of = board.silent_part(pieces)
    shut = sorted([*avoid, *((float(w["t0"]), float(w["t1"])) for w in words)])
    laid = onbeat.nudge(
        [(p["src0"], p["src1"]) for p in pieces], [None if s or p.get("reason") == BY_HAND else k for p, s, k in zip(pieces, spoken, of)], grid.times, grid.down,
        fps=fps, reach_s=NEAR_S, blocked=shut, ends=[0.0, *ends, duration],
    )  # fmt: skip
    for p, (a, b) in zip(pieces, laid.spans):
        p["src0"], p["src1"] = a, b
    fit = onbeat.Fit([], laid.at, laid.frames, 0)
    cuts = onbeat.say(fit, grid.times, grid.down, fps)
    if not cuts:
        return no(grid.doc, "the approved parts are not near enough to a beat.")[1]
    if laid.kept:  # words, or a beat further away than an approved edge may move
        n = len(laid.kept)
        note = f"{n} of {len(pieces)} cuts stay where you approved them, off the beat of the music: the beat was too far away."
        grid.doc |= {"as_approved": laid.kept, "notice": note}
    at = range(laid.last + 1)
    grid.doc |= {
        "on_beat": True,
        "fps": fps,
        "beats": [round(float(grid.times[i]), 5) for i in at],
        "bars": [i for i in at if grid.down[i]],
        "cuts": cuts,
    }
    write_artifact(ctx.w(soundrun.MUSIC_FILE), "music", grid.doc)
    why = f"{len(cuts)} cuts of the approved storyboard moved to the beat of {grid.say[0]}; {grid.say[1]}"
    did = decision_key("beat", ["cuts", grid.asset])
    decisions.record(ctx.work, {"id": did, "stage": "cut", "kind": "beat", "reason": why, "cuts": cuts})
    ctx.events.decided("cuts on the beat", why, chosen="on the beat", decision_id=did, rejected=["cuts at any time"])
    log(f"cut (storyboard): {why}; " + "; ".join(c["say"] for c in cuts))
    return grid.doc.get("notice", "")


def _end(fit: onbeat.Fit, times: np.ndarray) -> float:
    return float(times[fit.at[-1]])


def auto_editor_pieces(src: Path, ctx: Ctx, E: dict, db: float) -> list[dict]:
    if not which("auto-editor"):
        raise StageFailed(
            'cut engine auto-editor: install it (pip install "rushes[cut]")',
            kind="missing_tool",
            fix='pip install "rushes[cut]"',
            detail="The selected cutting tool is missing.",
        )
    thr = round(10 ** (db / 20), 4)
    v3 = ctx.w("auto-editor.v3")
    run(
        [
            "auto-editor",
            src,
            "--edit",
            f"audio:threshold={thr}",
            "--margin",
            f"{E['pre_roll']}s,{E['post_roll']}s",
            "--export",
            "v3",
            "-o",
            v3,
            "--no-open",
        ],
        capture_output=True,
    )
    d = jload(v3)
    num, den = (int(x) for x in str(d.get("timebase", "30/1")).split("/"))
    tb = num / den
    track = (d.get("a") or d.get("v") or [[]])[0]
    return [{"src0": c["offset"] / tb, "src1": (c["offset"] + c["dur"]) / tb, "sids": []} for c in track]


def snap(pieces: list[dict], fps: float, duration: float) -> None:
    """Frame-accurate boundaries: start rounds down, end rounds up, so snapping never eats a word. Where that makes two
    pieces overlap (a cut sentence ends where the next starts), the earlier piece gives way: its end moves back to the
    later start, never the later start forward into its first word."""
    for i, p in enumerate(pieces):
        p["src0"] = round(max(0.0, math.floor(p["src0"] * fps + 1e-6) / fps), 4)  # as stored: the piece before may end here
        p["src1"] = min(duration, math.ceil(p["src1"] * fps - 1e-6) / fps)
        if i and p["src0"] < pieces[i - 1]["src1"]:
            prev = pieces[i - 1]
            if p["src0"] - prev["src0"] >= 0.12:
                prev["src1"] = p["src0"]
            else:
                p["src0"] = prev["src1"]
        p["src0"], p["src1"] = round(p["src0"], 4), round(p["src1"], 4)


SRC_ROUND = 0.00005  # piece times are stored rounded to 0.1 ms


def _sound_start(env: np.ndarray, w: dict, after: float, thr: float) -> float:
    """Where discarded word ``w``'s sound starts. An aligned filler only knows the gap it sits in (``gap_t0``/``gap_t1``,
    its letters' times are not its sound): there it is the first voiced frame after the first quiet one from ``after``
    (the kept word's release), so a gap starting at the kept word's end does not leave the release no room. The gap
    start when nothing in it is quiet."""
    t0 = trimlib.sound_span(w)[0]
    if "gap_t1" not in w:
        return t0
    t1 = float(w["gap_t1"])
    i0, i1 = max(0, math.ceil(max(after, t0) / edgelib.HOP)), min(len(env), math.floor(t1 / edgelib.HOP) + 1)
    quiet = np.flatnonzero(env[i0:i1] <= thr)
    if not len(quiet):
        return t0
    return max(t0, _voice_after(env, (i0 + int(quiet[0])) * edgelib.HOP, t1, thr))


def _voice_after(env: np.ndarray, t: float, until: float, thr: float) -> float:
    """The first voiced 10 ms frame (over ``thr``) from quiet time ``t`` up to ``until``; ``t`` when none is."""
    i0, i1 = max(0, math.ceil(t / edgelib.HOP)), min(len(env), math.floor(until / edgelib.HOP) + 1)
    hot = np.flatnonzero(env[i0:i1] > thr)
    return round((i0 + int(hot[0])) * edgelib.HOP, 4) if len(hot) else t


def protect_joins(
    pieces: list[dict],
    words: list[dict],
    kept: set[int],
    sent_of: dict[int, int],
    removed: set[int],
    protected: set[int],
    env: np.ndarray,
    fps: float,
    gap: float,
    scenes: list[float] | None = None,
    notes: list[dict] | None = None,
    releases: dict[int, float] | None = None,
    aside: Collection[int] = (),
) -> None:
    """Choose quiet source frames after the release. Never borrow time from discarded speech. ``aside``: words nobody said or
    a person took out; where the time of one runs into the kept word before it, the kept word is still played whole.

    The breath between two sentences (``gap``) is a preference: where discarded speech or a scene cut leaves less room
    before the next phrase, the breath shrinks to what fits and a note goes to ``notes`` (#358); QA judges the join.

    Look for a quiet frame with the full release first, moving the next start within its lead-in if necessary.
    Restore a local word trim when its measured boundary would eat the release (#420). For a scene or discarded
    sentence, search the shorter post-roll for quiet, then use the latest complete ending. Losing padding costs less
    than clipping a consonant or replaying a rejected take. If speech actually overlaps, leave the conflict for
    build_edl to resolve by dropping a whole phrase and rebuilding. Never restore a discarded sentence.
    ``releases`` (index of a removal's first word -> time): where a word-level trim measured that the kept word before it
    has already sunk into the background (``rushes.trims.refine``); there the floor is that instant when it is sooner.
    Where there is room, a tail ends before the letters of a discarded filler as well as before its measured sound, and a
    lead starts after that sound (#894); a release or an onset is never shortened for it.
    Each fallback, and a release shorter than the one measured, leaves a note (``kind: "release"``)."""
    floor = edgelib.speech_relative_floor(env)

    def audible(w: dict) -> bool:
        return sent_of.get(w["i"]) in kept and w["i"] not in removed

    def level(frame: int) -> float:
        k = round(frame / fps / edgelib.HOP)
        return float(np.max(env[max(0, k - 1) : k + 2], initial=-180))

    def untrim(group: list[dict], last: dict, t: float) -> None:
        indices = [w["i"] for w in group]
        removed.difference_update(indices)
        if notes is not None:
            notes.append(
                {
                    "kind": "untrim",
                    "word": last["w"],
                    "t": round(t, 2),
                    "untrimmed": indices,
                    "kept": " ".join(w["w"] for w in group),
                }
            )

    for p, q in zip(pieces, pieces[1:]):
        left = [w for w in words if p["src0"] <= w["t0"] < p["src1"] and audible(w)]
        right = next((w for w in words if q["src0"] - 0.03 <= w["t0"] < q["src1"] and audible(w)), None)
        if not left or not right:
            continue
        # Only a dangling suffix at a discontinuity, never "so" introducing its own continuing phrase.
        i = len(left)
        while i and trimlib.norm(left[i - 1]["w"]) in {"uh", "um", "er", "and", "so"}:
            i -= 1
        suffix = left[i:]
        if (
            suffix
            and (right["i"] != left[-1]["i"] + 1 or sent_of[right["i"]] != sent_of[left[-1]["i"]])
            and any(trimlib.norm(w["w"]) in {"uh", "um", "er", "so"} for w in suffix)
            and not (len(suffix) == 1 and trimlib.norm(suffix[0]["w"]) == "so" and edgelib.SENTENCE_END.search(suffix[0]["w"]))
            and not any(w["i"] in protected for w in suffix)
        ):
            on = suffix[0]["t0"]
            if i and on - left[i - 1]["t1"] < trimlib.TAIL + 1 / fps:
                # The aligner can butt a hesitation onto the kept word ("direction." 36.40-36.80, "Uh," 36.80-37.46)
                # while the audio has a pause inside the hesitation's own span: its sound starts after that quiet.
                v = trimlib.valley(env, edgelib.HOP, left[i - 1]["t1"] + trimlib.TAIL, suffix[0]["t1"], floor + edgelib.VOICED_DB)
                if v is not None:
                    on = _voice_after(env, v, suffix[0]["t1"], floor + edgelib.VOICED_DB)
            if not i or on - left[i - 1]["t1"] < trimlib.TAIL + 1 / fps:
                # Continuous speech: keeping the hesitation is safer than cutting into the preceding word.
                untrim(suffix, left[i - 1] if i else suffix[0], suffix[0]["t0"])
            else:
                removed.update(w["i"] for w in suffix)
                left = left[:i]
                # The suffix's sound can start well before its aligned letter onset (an unwritten "uh" run into "and"):
                # the piece ends before that sound, at the quiet frame between it and the kept word, never inside it.
                if (v := trimlib.valley(env, edgelib.HOP, left[-1]["t1"], on, floor + edgelib.VOICED_DB)) is not None:
                    on = min(on, edgelib.onset_back(env, on, floor, lo=v))
                p["src1"] = math.floor(on * fps) / fps
        last = left[-1]
        # A hard picture cut inside the last word whose voice has already ended there: the recogniser's word end
        # overshoots the cut, and the piece ends on it so the next shot never shows (#400).
        cut = edgelib.overshoot_cut(scenes or [], last, env, floor)
        end, start = (last["t1"] if cut is None else cut), right["t0"]
        between = words[last["i"] + 1 : right["i"]]
        breath = gap if sent_of[last["i"]] != sent_of[right["i"]] else 0.0
        if cut is not None:
            p["src1"] = round(cut, 4)
        else:
            # Keep a separate ceiling for the next start. Its own lead-in can move, discarded sound cannot.
            ceiling = start
            if between and between[0]["i"] in removed:
                # An earlier trim already measured where the removed word starts; its sound span can be the whole
                # surrounding gap (gap_t0), which would leave no room for the kept word's release.
                ceiling = p["src1"] + SRC_ROUND
                limit = min(q["src0"], ceiling)
            elif between:
                ceiling = _sound_start(env, between[0], end + trimlib.TAIL, floor + edgelib.VOICED_DB)
                if between[0]["i"] in aside:  # its time runs into the kept word before it: that word stays whole
                    ceiling = max(ceiling, end)
                limit = min(q["src0"], ceiling - 0.005)
            else:
                limit = q["src0"]
            scene = edgelib.next_scene(scenes or [], end)
            if scene is not None:
                limit = min(limit, scene)
                ceiling = min(ceiling, scene)
            # Preserve the requested post-roll where possible, with up to 80 ms to find a quieter frame.
            post = trimlib.TAIL
            if between and between[0]["i"] in removed and (over := (releases or {}).get(between[0]["i"])) is not None:
                post = min(post, over - end)
            release = max(end + post, edgelib.voice_end(env, end, floor, hi=limit, max_fwd=0.16))
            # Prefer the full post-roll, including the decay when it fits.
            floor_f = math.ceil((end + post) * fps - 1e-6)
            want_f = math.ceil(release * fps - 1e-6)
            # Piece times are stored to 0.1 ms: a bound on frame k may read up to 50 us below it, not a frame less (#420).
            available = math.floor(limit * fps + SRC_ROUND * fps + 1e-6)
            kind = "release"
            tight = False
            if available < floor_f:
                # Bounds other than the next piece's own start: the discarded word's measured trim or sound, a scene cut.
                onset_f = math.floor(min(start - trimlib.HEAD, ceiling) * fps + 1e-6)
                if q["src0"] - SRC_ROUND <= limit and floor_f <= onset_f:
                    # 1. The next piece starts later, never into its first word's onset.
                    q["src0"] = round(min(want_f, onset_f) / fps, 4)
                    limit = q["src0"]
                    kind = "start"
                elif (
                    between
                    and scene is None
                    and all(w["i"] in removed and sent_of.get(w["i"]) in kept for w in between)
                    and q["src0"] >= (end + post) - SRC_ROUND
                ):
                    # 2. Keep the removed words in between: the join runs on through them to the next piece's start.
                    untrim(between, last, end)
                    p["src1"] = q["src0"]
                    continue
                else:
                    # Give up the safety margin only when the word itself needs it. Between frames the
                    # exact word boundary is preferable to snapping into either speaker.
                    lo = math.ceil(end * fps - 1e-6)
                    tight = True
                    if lo <= available:
                        best = min(range(available, lo - 1, -1), key=level)
                        p["src1"] = round(best / fps, 4)
                    else:
                        p["src1"] = min(end, ceiling, q["src0"])
            cut_short = tight
            if not tight:
                need = max(release, end + breath - (start - q["src0"]))
                hi = math.floor(min(limit, max(p["src1"], need) + 0.08) * fps + SRC_ROUND * fps + 1e-6)
                if between and between[0]["i"] not in removed:
                    # A discarded filler's letters can come before its measured sound (``ceiling``): end before both.
                    hi = min(hi, max(want_f, math.floor(between[0]["t0"] * fps + 1e-6)))
                # The post-roll is required; the decay past it is preferred but may not run into a measured bound.
                lo = max(floor_f, min(want_f, hi))
                first = min(hi, max(lo, math.ceil(max(need, p["src1"] - 0.03) * fps - 1e-6)))
                p["src1"] = round(min(range(first, hi + 1), key=level) / fps, 4)
                # A join that runs on in the source (the next piece starts where this one ends) loses no release.
                # Nor does one a word-level trim measured (``releases``) that only the frame grid shortens.
                cut_short = hi < want_f and q["src0"] - p["src1"] > 0.5 / fps
                cut_short = cut_short and not (post < trimlib.TAIL and release - p["src1"] < 1 / fps)
            if notes is not None and (kind == "start" or cut_short):
                notes.append(
                    {
                        "kind": kind,
                        "word": last["w"],
                        "t": round(end, 2),
                        "release_s": round(p["src1"] - end, 3),
                        "wanted_s": round(release - end, 3),
                    }
                )
        if between and between[-1]["i"] not in removed:
            onset = edgelib.onset_back(env, start, floor, lo=q["src0"])
            clear = edgelib.after_filler(env, q["src0"], onset, between[-1], floor, fps)
            if q["src0"] < clear <= min(onset, start - trimlib.HEAD):
                q["src0"] = round(clear, 4)
        if start - q["src0"] + p["src1"] - end < breath - 0.0001:
            if between and between[-1]["i"] in removed:
                # As for the release above: the trim measured where the removed word ends (the piece start it chose);
                # its sound span can be the whole surrounding gap, which would leave no room for any breath.
                earliest = min(q["src0"], trimlib.sound_span(between[-1])[1] + 0.005)
            else:
                earliest = trimlib.sound_span(between[-1])[1] + 0.005 if between else p["src1"]
            earliest = max([earliest] + [s for s in scenes or [] if s <= start])
            target = math.floor((start - breath + p["src1"] - end) * fps + 1e-6) / fps
            if target < earliest - 0.0001:
                # Never into the discarded sound or across a scene cut: the breath shrinks to what fits.
                target = min(q["src0"], math.ceil(earliest * fps - 1e-6) / fps)
                if notes is not None:
                    notes.append(
                        {
                            "word": last["w"],
                            "t": round(end, 2),
                            "breath_s": round(start - target + p["src1"] - end, 3),
                            "wanted_s": breath,
                        }
                    )
            q["src0"] = round(target, 4)


def tighten_joins(
    pieces: list[dict],
    words: list[dict],
    kept: set[int],
    sent_of: dict[int, int],
    removed: set[int],
    env: np.ndarray,
    fps: float,
    E: dict,
) -> None:
    """Hold every join to the pause the cut allows anywhere else (``cut.max_pause``, after a key point ``cut.key_pause``).

    ``build_pieces`` tightens the pauses it can see, but a word dropped later (a stranded "and" before a cut) leaves the
    pause that stood before it at the end of the piece, and the edit then fails QA's ``pauses``. A join over the limit
    goes back to the post-roll after its last word and the pre-roll before its next one, in place. The last word keeps
    its measured release, and a join within the limit is not touched."""
    floor = edgelib.speech_relative_floor(env)
    keys = E.get("key_sids") or set()
    heard = [w for w in words if sent_of.get(w["i"]) in kept and w["i"] not in removed]
    for p, q in zip(pieces, pieces[1:]):
        last = next((w for w in reversed(heard) if p["src0"] <= w["t0"] < p["src1"]), None)
        first = next((w for w in heard if q["src0"] - 0.03 <= w["t0"] < q["src1"]), None)
        if last is None or first is None or first["i"] <= last["i"]:
            continue
        key = sent_of[last["i"]] in keys and sent_of[first["i"]] != sent_of[last["i"]]
        most = max(E["max_pause"], E.get("key_pause", 0.0)) if key else E["max_pause"]
        if (p["src1"] - last["t1"]) + (first["t0"] - q["src0"]) <= most + 1e-6:
            continue
        post = max(E["post_roll"], E.get("key_post", 0.0)) if key else E["post_roll"]
        release = edgelib.voice_end(env, last["t1"], floor, hi=p["src1"], max_fwd=0.16)
        pre = max(E["pre_roll"], trimlib.HEAD)
        post = max(post, trimlib.TAIL, release - last["t1"])
        end = math.ceil((last["t1"] + post) * fps - 1e-6) / fps
        start = math.floor((first["t0"] - pre) * fps + 1e-6) / fps
        if end - last["t1"] + first["t0"] - start > most:
            # Split the pause proportionally. Reserve the release and the lead-in,
            # then use the actual frame-aligned end to bound the remaining pre-roll.
            earliest = math.ceil(max(last["t1"] + trimlib.TAIL, release) * fps - 1e-6) / fps
            latest = math.floor((first["t0"] - trimlib.HEAD) * fps + 1e-6) / fps
            budget = min(most * post / (post + pre), most - (first["t0"] - latest))
            end = max(earliest, math.floor((last["t1"] + budget) * fps + 1e-6) / fps)
            remaining = most - (end - last["t1"])
            start = min(latest, math.ceil((first["t0"] - remaining) * fps - 1e-6) / fps)
        p["src1"] = round(min(p["src1"], end), 4)
        q["src0"] = round(max(q["src0"], start), 4)


def drop_slivers(
    pieces: list[dict], words: list[dict], fps: float, duration: float, forbidden: list[tuple[float, float]] | None = None
) -> list[dict]:
    """Drop sub-120 ms pause remnants; keep ones holding a whole word and grow them into safe adjacent gaps."""
    forbidden = forbidden or []
    out = [
        p
        for p in pieces
        if p["src1"] - p["src0"] >= 0.12 - 1e-6 or any(p["src0"] <= w["t0"] and w["t1"] <= p["src1"] for w in words)
    ]
    for k, p in enumerate(out):
        short = 0.12 - (p["src1"] - p["src0"])
        if short <= 1e-6:  # float noise: 0.12 s at 25/50 fps can read 0.11999999999999988
            continue
        lo = out[k - 1]["src1"] if k else 0.0
        hi = out[k + 1]["src0"] if k + 1 < len(out) else duration
        for a, b in forbidden:
            if b <= p["src0"]:
                lo = max(lo, b)
            elif a < p["src0"] < b:
                lo = p["src0"]
            if a >= p["src1"]:
                hi = min(hi, a)
            elif a < p["src1"] < b:
                hi = p["src1"]
        need = math.ceil(short * fps - 1e-6)
        left_avail = max(0, math.floor((p["src0"] - lo) * fps + 1e-6))
        right_avail = max(0, math.floor((hi - p["src1"]) * fps + 1e-6))
        left = min(left_avail, need // 2)
        right = min(right_avail, need - left)
        left += min(left_avail - left, need - left - right)
        right += min(right_avail - right, need - left - right)
        p["src0"] = round(p["src0"] - left / fps, 4)
        p["src1"] = round(p["src1"] + right / fps, 4)
    return out


def merge_small(
    pieces: list[dict], E: dict, forbidden: list[tuple[float, float]] | None = None, joins: list[float] | None = None
) -> list[dict]:
    """Join abutting pieces; grow pieces shorter than min_piece into the free space around them (never into cut speech).
    ``joins``: where two recordings meet; pieces on either side of one stay two."""
    forbidden = (forbidden or []) + [(j, j) for j in joins or []]

    out: list[dict] = []
    for p in pieces:
        apart = out and any(out[-1]["src1"] - 0.02 <= j <= p["src0"] + 0.02 for j in joins or [])
        if out and not apart and p["src0"] - out[-1]["src1"] <= 0.02:
            out[-1]["src1"] = max(out[-1]["src1"], p["src1"])
            out[-1]["sids"] += [s for s in p["sids"] if s not in out[-1]["sids"]]
        else:
            out.append(dict(p, sids=list(p["sids"])))
    for k, p in enumerate(out):
        short = E["min_piece"] - (p["src1"] - p["src0"])
        if short <= 1e-6:  # float noise: 0.12 s at 25/50 fps can read 0.11999999999999988
            continue
        hi = out[k + 1]["src0"] if k + 1 < len(out) else p["src1"] + short
        lo = out[k - 1]["src1"] if k > 0 else 0.0
        hi = min([hi] + [x for x, _y in forbidden if x >= p["src1"]])
        lo = max([lo] + [y for _x, y in forbidden if y <= p["src0"]])
        if p["src1"] - p["src0"] >= edgelib.SHORTEST_S:  # cut speech whose times overlap its edge: it is not heard further either
            hi = p["src1"] if any(x < p["src1"] < y for x, y in forbidden) else hi
            lo = p["src0"] if any(x < p["src0"] < y for x, y in forbidden) else lo
        grow = min(short / 2, max(0.0, hi - p["src1"]))
        p["src1"] += grow
        p["src0"] = max(lo, p["src0"] - (short - grow))
    return out


def timeline(pieces: list[dict], fps: float = 30.0, rush: str = "main") -> float:
    """Place the pieces on the output (timeline.frame_pieces): adds rush, out0, out1 and output-rate frames f0, f1."""
    for p, q in zip(pieces, frame_pieces([(p["src0"], p["src1"]) for p in pieces], fps, rush)):
        p.update(rush=q.rush, out0=q.out0, out1=q.out1, f0=q.f0, f1=q.f1)
    return pieces[-1]["out1"] if pieces else 0.0


def place(pieces: list[dict], fps: float, rush: str = "main") -> list[dict]:
    """``timeline`` without zero-frame pieces: a piece that rounds to no output frame is dropped and the rest re-placed
    (dropping one shifts the later ones, so repeat until none is empty). Frame counts still sum to the runtime."""
    while True:
        timeline(pieces, fps, rush)
        keep = [p for p in pieces if p["f1"] > p["f0"]]
        if len(keep) == len(pieces):
            return pieces
        pieces = keep


def voiced_words(pieces: list[dict], words: list[dict], scenes: list[float], env, floor: float, frame: float) -> list[dict]:  # noqa: ANN001
    """``words`` with the end of a piece's last word moved to the piece's end where that end is a hard picture cut the
    word's voice has already stopped at (``edges.overshoot_cut``): the recogniser's end overshoots the cut, nothing of
    the word is lost. Record the corrected ends on the pieces for downstream word mapping."""
    out = list(words)
    for p in pieces:
        end = float(p["src1"])
        for k, w in enumerate(words):
            if w["t0"] < end < w["t1"]:
                cut = edgelib.overshoot_cut(scenes, w, env, floor)
                if cut is not None and abs(end - cut) <= frame + 1e-6:
                    out[k] = {**w, "t1": end}
                    # The original span survives filtering and sidecars without word indices.
                    p.setdefault("word_ends", []).append([w["t0"], w["t1"], end])
    return out


PRIVATE_WORD = "(private)"


class Quotes:
    """What a warning, a log line or an event may repeat of what is said: nothing of a sentence with something private in
    it. The cut runs before the scan does, so the sentences are looked at here, by the scan's own rules."""

    def __init__(self, ctx: Ctx, sents: list[dict], prohibit: set[int], words: list[dict] | None = None) -> None:
        self.words = words or []
        self.hits: set[int] | None = None
        self.ctx, self.prohibit = ctx, prohibit
        self.sents = sents
        self.by_id = {s["id"]: s for s in sents}
        self.of_word = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}

    def all_private(self) -> set[int]:
        if self.hits is None:
            from .scan import private_sentences  # noqa: PLC0415

            self.hits = private_sentences(self.ctx, self.sents) | (self.prohibit & self.by_id.keys())
        return self.hits

    def private(self, sid: int | None) -> bool:
        return sid is not None and sid in self.all_private()

    def phrase(self, text: str) -> bool:
        """Whether ``text`` is private by itself, or said in a private sentence."""
        from .scan import private_sentences  # noqa: PLC0415

        ids = cold_open.find_phrase(text, self.words, self.sents, set(self.by_id)) or []
        return any(self.private(i) for i in ids) or bool(private_sentences(self.ctx, [{"id": 0, "text": text}]))

    def sentence(self, sid: int, last: int | None = None) -> str:
        """The sentence in quotation marks (``last``: only so many letters at its end)."""
        text = str(self.by_id[sid]["text"])
        return "something private" if self.private(sid) else repr(text if last is None else text[-last:])

    def word(self, w: dict) -> str:
        return "(private)" if self.private(self.of_word.get(w["i"])) else f"'{w['w']}'"

    def shown(self, words: list[dict]) -> list[dict]:
        """``words`` as a message may name them."""
        return [w | {"w": PRIVATE_WORD} if self.private(self.of_word.get(w["i"])) else w for w in words]

    def near(self, text: str, t: float) -> str:
        """The word ``text`` that ends at about ``t`` seconds."""
        i = min((w for w in self.words if w["w"] == text), key=lambda w: abs(w["t1"] - t), default={"i": None})["i"]
        return "(private)" if i is None or self.private(self.of_word.get(i)) else f"'{text}'"

    def at(self, i: int, text: str) -> str:
        """``text`` that was said at word ``i``."""
        return "(private)" if self.private(self.of_word.get(i)) else f"'{text}'"


def plain_word(w: dict) -> str:
    return f"'{w['w']}'"


def validate(
    pieces: list[dict],
    words: list[dict],
    kept_sids: set[int],
    sents: list[dict],
    E: dict,
    removed: set[int] | None = None,
    trim_spans: list[tuple[float, float]] | None = None,
    *,
    details: list[str] | None = None,
    by_hand: set[int] | None = None,
    say: Callable[[dict], str] = plain_word,
) -> tuple[list[str], list[str]]:
    """``removed``: indices of words a word-level trim takes out of a kept sentence: none may lie half or more inside
    the pieces, beyond ``rushes.trims.removed_slack`` (two frames, at most a quarter of the word). ``by_hand``: the ones a
    person took out: their cut is placed by the sound (``rushes.word_cuts``), so their written times say nothing. ``say``: a word as a
    message may quote it (``Quotes.word``)."""
    removed = removed or set()
    rej, warn = [], []
    if details is None:
        details = []
    source = sorted(pieces, key=lambda p: p["src0"])
    for a, b in zip(source, source[1:]):
        if b["src0"] < a["src1"] - 2 * SRC_ROUND - 1e-6:  # two stored times: each off by its rounding at most
            rej.append(f"pieces overlap at {b['src0']:.2f}s")
            details.append(f"Two clips overlap at {mmss(b['src0'])}.")
    short = next((p for p in pieces if p["src1"] - p["src0"] < 0.12 - 1e-6), None)
    if short:
        rej.append("stutter: a piece shorter than 120 ms")
        details.append(f"A clip at {mmss(short['src0'])} is too short to play smoothly.")
    for i in sorted(removed - (by_hand or set())):
        w = words[i]
        t0, t1 = trimlib.sound_span(w)
        d = t1 - t0
        inside = sum(max(0.0, min(p["src1"], t1) - max(p["src0"], t0)) for p in pieces)
        if d > 0 and inside - trimlib.removed_slack(d) >= 0.5 * d:
            rej.append(f"removed word {say(w)} at {w['t0']:.2f}s is at least half inside the pieces")
            details.append(f"Part of the word {say(w)} at {mmss(w['t0'])} would still be audible.")
            break
    S = {s["id"]: s for s in sents}
    tol = max(0.01, float(E.get("frame", 0.0)))  # a frame snap may move an edge by up to one frame
    for sid in kept_sids:
        s = S[sid]
        for w in words[s["w0"] : s["w1"] + 1]:
            if w["i"] in removed:
                continue
            if not any(p["src0"] - tol <= w["t0"] and w["t1"] <= p["src1"] + tol for p in pieces):
                rej.append(f"sentence {sid} is only partly kept (word {say(w)} at {w['t0']:.2f}s)")
                details.append(f"The cut would leave out part of a phrase at {mmss(w['t0'])}.")
                break
    split_word = None
    for p in pieces:
        for b in (p["src0"], p["src1"]):
            for w in words:
                if (
                    w["i"] not in removed
                    and w["t0"] + 0.03 < b < w["t1"] - 0.03
                    and any(s["w0"] <= w["i"] <= s["w1"] for s in sents if s["id"] in kept_sids)
                ):
                    rej.append(f"boundary {b:.2f}s falls inside kept word {say(w)}")
                    if split_word is None:
                        word = w["w"]
                        stop = "" if word.endswith((".", "?", "!")) else "."
                        split_word = f"A cut at {mmss(b)} would land inside the word {say(w)}{stop}"
                    break
    if split_word:
        details.insert(0, split_word)
    keys, sid_of = E.get("key_sids") or set(), {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}

    def allowed(w1: dict, w2: dict) -> float:  # a key point's closing pause may be longer (cut.key_pause)
        key = sid_of.get(w1["i"]) in keys and sid_of.get(w2["i"]) != sid_of.get(w1["i"])
        return max(E["max_pause"], E.get("key_pause", 0.0)) if key else E["max_pause"]

    inside = [
        (w1["t1"], w2["t0"] - w1["t1"], w2["t0"] - w1["t1"] - allowed(w1, w2))
        for p in pieces
        for w1, w2 in zip(words, words[1:])
        if p.get("sids", True)  # a stretch without words is in the edit for its own reason
        and p["src0"] <= w1["t1"]
        and w2["t0"] <= p["src1"]
        and w2["t0"] - w1["t1"] > allowed(w1, w2) + PAUSE_SLACK + 1e-9
    ]
    for long, out in ((False, warn), (True, rej)):  # a little over the limit is a note, a silence the cut missed fails
        if some := [(t, gap) for t, gap, over in inside if (over > PAUSE_NOTE + 1e-9) is long]:
            places = ", ".join(f"{gap:.2f}s at {mmss(t)}" for t, gap in some[:5])
            out.append(f"{len(some)} pauses above {E['max_pause']}s left inside pieces: {places}")
            if long:
                details.append(f"A pause at {mmss(some[0][0])} is longer than the selected limit.")
    runtime = sum(p["src1"] - p["src0"] for p in pieces)
    cpm = (len(pieces) - 1 - trim_joins(pieces, trim_spans)) / max(runtime / 60, 1e-6)  # trim joins: their own count
    if runtime > 60 and cpm > E["max_cuts_per_min"]:
        warn.append(f"{cpm:.1f} cuts per minute (profile cut.max_cuts_per_min = {E['max_cuts_per_min']})")
    return rej, warn


def reject_fix(reason: str) -> str:
    """What helps against the validator's ``reason``."""
    if "pauses above" in reason:
        return "a long silence stayed in the edit: check the transcript at that place, or raise cut.max_pause"
    if "sentence" in reason or "boundary" in reason:
        return "a word is only partly inside the edit: check edits.json keep/cut for that sentence, or raise cut.pre_roll"
    if "removed word" in reason:
        return "keep that word with edits.json keep_trims, or cut its sentence with edits.json cut"
    return "check edits.json keep/cut for the sentences at that place"


def stray_words(pieces: list[dict], words: list[dict], kept: set[int], sent_of: dict[int, int]) -> set[int]:
    """Indices of the words of cut sentences that the pieces still hold by the captions' own rule
    (``timeline.words_in_pieces``): the lead or tail kept around the sentence next to them reaches over them."""
    cut = [w for w in words if sent_of.get(w["i"]) not in kept]
    return {w["i"] for ps in runs(from_dicts(pieces)) for w in cut if words_in_pieces([w], ps)}


def trim_joins(pieces: list[dict], spans: list[tuple[float, float]] | None) -> int:
    """Joins a word-level trim made: consecutive pieces whose gap overlaps a trim's removal (``cut0``-``cut1``).
    Reported on their own (trims.json ``joins``), not in the ``max_cuts_per_min`` warning, which is about cuts
    between sentences."""
    if not spans:
        return 0
    return sum(any(max(a["src1"], c0) < min(b["src0"], c1) for c0, c1 in spans) for a, b in zip(pieces, pieces[1:]))


def out_time(pieces: list[dict], t: float) -> float | None:
    return to_output(from_dicts(pieces), t)


def chapters_out(
    plan: dict, pieces: list[dict], sents: list[dict], kept: set[int], total: float, ctx: Ctx,
    private: Collection[int] = (), named: bool = True, said: Callable[[dict, bool], str] = lambda s, _plays: str(s["text"]),
) -> tuple[list[dict], list[str]]:  # fmt: skip
    """The chapters of the edit, or what is wrong with them. A title is not told when one of the ``private`` sentences is in
    its chapter: it may be made of it. ``named``: a person chose the titles (but for the ones marked ``planned``); one of the plan's that is made of a sentence
    that does not play gives way to a phrase of the chapter that does (``plan_id`` then says which chapter of the plan it is).
    ``said(sentence, True)``: its words that play, ``False``: the ones that do not."""
    S = {s["id"]: s for s in sents}
    gap, pre = float(ctx.p("plan.chapter_min_gap", 10)), float(ctx.p("cut.pre_roll", 0.25))
    body = [p for p in pieces if not p.get("cold_open")]
    start = float(body[0]["out0"]) if body and len(body) < len(pieces) else 0.0  # chapter 1 starts after a cold open
    chs: list[dict] = []
    planned: list[int] = []  # the sentence the plan opens each of them on, also one that is out
    ours: list[bool] = []  # whose title the plan chose
    for c in plan.get("chapters", []):
        title = " ".join(str(c["title"]).split())
        if chs and title.casefold() == chs[-1]["title"].casefold():
            continue  # one continuing topic is one chapter, even when the plan repeated its label on another shot
        sid = c["id"]
        while sid in S and sid not in kept:
            sid += 1
        if sid not in S:
            continue
        t = out_time(pieces, c.get("at", S[sid]["t0"]))
        if t is not None:
            t = max(0.0, t - pre)
        else:  # a word trim removed the chapter opener, but its sentence continues
            t = next((p["out0"] for p in body if S[sid]["t0"] < p["src0"] < S[sid]["t1"]), None)
        if t is None:
            continue
        t = round(start, 2) if not chs else round(t, 2)
        if chs and t - chs[-1]["t"] < gap:
            continue
        chs.append({"t": t, "title": title, "id": sid})
        planned.append(int(c["id"]))
        ours.append(not named or bool(c.get("planned")))
    if chs and total - chs[-1]["t"] < gap and len(chs) > 1:
        chs.pop()
    if any(ours):
        text = {s["id"]: said(s, True) for s in sents if s["id"] in kept}
        gone = [t for s in sents if (t := said(s, False) if s["id"] in kept else str(s["text"]))]
        out_of_it = lambda title: only_in_what_is_out(title, text.values(), gone)  # noqa: E731
        for k, c in enumerate(chs):
            if ours[k] and out_of_it(c["title"]):
                after = chs[k + 1]["id"] if k + 1 < len(chs) else math.inf
                # all of that chapter is out and this is where the next one starts: that one's title, if it has a good one
                there = [p for p in plan["chapters"] if planned[k] < int(p["id"]) <= c["id"] and not out_of_it(str(p["title"]))]
                title = " ".join(str(there[-1]["title"]).split()) if there else ""
                title = title or chapter_title([t for i, t in text.items() if c["id"] <= i < after], k + 1)
                planned[k] = int(there[-1]["id"]) if there else planned[k]
                chs[k] = c | {"title": title, "plan_id": planned[k]}
        for k in range(1, len(chs)):
            if ours[k] and "plan_id" in chs[k] and chs[k]["title"].casefold() == chs[k - 1]["title"].casefold():
                chs[k]["title"] = f"Part {k + 1}"  # dropping it could leave too few, and then none is published
    t0 = chs[0]["t"] if chs else 0.0  # the rules count from the first chapter (timeline.master_chapters publishes 0:00)

    def told(k: int) -> str:
        after = min((x for x in planned if x > planned[k]), default=math.inf)
        return "(private)" if any(planned[k] <= i < after for i in private) else chs[k]["title"]

    probs = lint_chapters(
        [{"title": told(k), "t": round(c["t"] - t0, 2)} for k, c in enumerate(chs)],
        total - t0,
        int(ctx.p("plan.min_chapters", 3)),
        gap,
    )
    if probs:
        return [], probs
    return chs, []


def plan_sentence(ch: dict, plan: list[dict], kept: set[int]) -> int | None:
    """The plan's sentence behind an EDL chapter (the inverse of ``chapters_out``'s walk, which moves a planned
    sentence forward past cut sentences to the first kept one): the latest planned sentence with the same title at or
    before the chapter's sentence whose sentences in between were all cut; the chapter's own sentence without a
    match. The review pack and the graphics stage anchor chapters on it."""
    sid, title = ch.get("id"), str(ch.get("title"))
    if sid is None:
        return None
    if "plan_id" in ch:
        return int(ch["plan_id"])
    best = None
    for c in plan:
        p = int(c["id"])
        if str(c.get("title")) == title and p <= int(sid) and all(s not in kept for s in range(p, int(sid))):
            best = p if best is None else max(best, p)
    return best if best is not None else int(sid)


def write_cmx_edl(
    pieces: list[dict], fps: float, reel: str, path: Path, intro: dict | None = None, intro_file: str = "", offset: float = 0.0
) -> None:
    """``offset``: seconds the master carries before the edit (``timeline.master_offset_s``): record times start there. A
    piece beside a split join has one event for its picture and one for its sound."""

    def tc(t: float) -> str:
        f = int(round(t * fps))
        r = int(round(fps))
        return f"{f // (3600 * r):02d}:{f // (60 * r) % 60:02d}:{f // r % 60:02d}:{f % r:02d}"

    lines = ["TITLE: rushes edit", "FCM: NON-DROP FRAME", ""]
    events = []
    for p, h in zip(pieces, heard_pieces(pieces)):
        split = any(abs(p[k] - h[k]) > 1e-9 for k in ("src0", "src1"))
        events += [(float(p["out0"]), p, reel, "V   "), (float(h["out0"]), h, reel, "AA  ")] if split else [
            (float(p["out0"]), p, reel, "AA/V")
        ]  # fmt: skip
    if intro and intro.get("place") == "after_hook":
        a, b = float(intro["at"]), float(intro["at"]) + float(intro["duration"])
        events.append((a, {"src0": 0, "src1": intro["duration"], "out0": a, "out1": b}, Path(intro_file).name, "AA/V"))
    for i, (_at, p, clip_name, track) in enumerate(sorted(events, key=lambda x: x[0]), 1):
        lines.append(
            f"{i:03d}  AX       {track}  C        {tc(p['src0'])} {tc(p['src1'])} {tc(p['out0'] + offset)} {tc(p['out1'] + offset)}"
        )
        lines.append(f"* FROM CLIP NAME: {clip_name}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_otio(
    pieces: list[dict], fps: float, src: str, path: Path, intro: dict | None = None, intro_file: str = "", offset: float = 0.0
) -> bool:
    try:
        import opentimelineio as otio  # noqa: PLC0415
    except ImportError:
        return False
    tl = otio.schema.Timeline(name="rushes edit")
    tr = otio.schema.Track(name="V1")
    tl.tracks.append(tr)
    if offset > 0:  # the held lead-in picture: a gap, so the timeline matches the master
        tr.append(
            otio.schema.Gap(
                source_range=otio.opentime.TimeRange(
                    otio.opentime.RationalTime(0, fps), otio.opentime.RationalTime(offset * fps, fps)
                )
            )
        )
    intro_at = int(intro["at_frame"]) if intro and intro.get("place") == "after_hook" else None
    added_intro = False
    for p in pieces:
        if intro_at is not None and not added_intro and int(p["f0"]) >= intro_at + int(intro["frames"]):
            tr.append(
                otio.schema.Clip(
                    name=Path(intro_file).name,
                    media_reference=otio.schema.ExternalReference(target_url=intro_file),
                    source_range=otio.opentime.TimeRange(
                        otio.opentime.RationalTime(0, fps), otio.opentime.RationalTime(intro["frames"], fps)
                    ),
                )
            )
            added_intro = True
        rng = otio.opentime.TimeRange(
            otio.opentime.RationalTime(p["src0"] * fps, fps), otio.opentime.RationalTime((p["src1"] - p["src0"]) * fps, fps)
        )
        tr.append(
            otio.schema.Clip(name=Path(src).name, media_reference=otio.schema.ExternalReference(target_url=src), source_range=rng)
        )
    if intro_at is not None and not added_intro:
        tr.append(
            otio.schema.Clip(
                name=Path(intro_file).name,
                media_reference=otio.schema.ExternalReference(target_url=intro_file),
                source_range=otio.opentime.TimeRange(
                    otio.opentime.RationalTime(0, fps), otio.opentime.RationalTime(intro["frames"], fps)
                ),
            )
        )
    heard = heard_pieces(pieces)
    if heard is not pieces:  # a split join: the sound has a track of its own, as it is heard
        sound = otio.schema.Track(name="A1", kind=otio.schema.TrackKind.Audio)
        tl.tracks.append(sound)
        at = 0.0
        for p in heard:
            start = float(p["out0"]) + offset
            if (start - at) * fps > 0.5:
                sound.append(
                    otio.schema.Gap(
                        source_range=otio.opentime.TimeRange(
                            otio.opentime.RationalTime(0, fps), otio.opentime.RationalTime((start - at) * fps, fps)
                        )
                    )
                )
            rng = otio.opentime.TimeRange(
                otio.opentime.RationalTime(p["src0"] * fps, fps),
                otio.opentime.RationalTime((p["src1"] - p["src0"]) * fps, fps),
            )
            sound.append(
                otio.schema.Clip(
                    name=Path(src).name, media_reference=otio.schema.ExternalReference(target_url=src), source_range=rng
                )
            )
            at = float(p["out1"]) + offset
    otio.adapters.write_to_file(tl, str(path))
    return True


TRIM_KEYS = (("filler", "fillers"), ("repeat", "repeats"), ("false_start", "false_starts"))


def pf5_notice(profile) -> None:  # noqa: ANN001 - rushes.profiles.Profile
    """One log line when ``cut.fillers`` / ``cut.false_starts`` / ``cut.repeats`` = remove comes from a built-in profile
    and no layer of the user's set it: v0.3 (repeats: v0.4) turned them on in talking-head, short-vertical and
    screen-tutorial (PF5), and nobody should be surprised."""
    from ..profiles import BUILTIN  # noqa: PLC0415

    on = []
    for key in ("cut.fillers", "cut.false_starts", "cut.repeats"):
        src = str(profile.source.get(key, ""))
        if profile.get(key) == "remove" and src.endswith(".toml") and Path(src).resolve().parent == BUILTIN.resolve():
            on.append((key, Path(src).stem))
    if on:
        what = ", ".join(k.split(".")[1].replace("_", " ") for k, _ in on)
        keys = ", ".join(f'{k} = "keep"' for k, _ in on)
        log(f"cut: the built-in {on[0][1]} profile now removes {what} inside sentences; set {keys} to opt out")


def unaligned_notice(ctx: Ctx, tr: dict) -> None:
    """Trims the profile removes stay in because the word times are not aligned: one log line and one ``notice``
    event per run (findings #34/#37: never a silent skip), unless transcribe already said so this run. The hint names
    only what is missing: transcribe.json ``align`` records it (problem, fix, ``rerun``: the next run after the fix
    re-transcribes and aligns, ``level``, ``missing`` model ids: the event's ``models``). A transcript without the record predates it: the advice then follows
    transcribe.align and the language, and `rushes doctor` names what the install lacks."""
    if trimlib.UNALIGNED_TOLD in ctx.model_notices:
        return
    rec = tr.get("align") or {}
    lang = str(ctx.p("transcribe.language", "en")).split("-")[0].lower()
    current = rec
    if rec and not all(k in rec for k in ("problem", "fix", "rerun", "level")):
        # Schema /1 predates the complete align record. Its advice describes the old run, not today's language,
        # setting or install, so derive it again; keep its old model id below as event metadata for compatibility.
        # Notice-only compatibility lookup: keep the optional aligner tree out of cut's stage code fingerprint.
        align = importlib.import_module("rushes.align")
        note = align.language_note(lang)
        if note:
            current = {"problem": note[0], "fix": note[1], "rerun": False, "level": "notice"}
        elif str(ctx.p("transcribe.align", "auto")) == "none":
            blocked = align.readiness()
            fix = 'set transcribe.align = "auto"' + (f" and {blocked[1]}" if blocked else "")
            current = {"problem": "transcribe.align = none", "fix": fix, "rerun": True, "level": "warning"}
        elif (blocked := align.readiness()) is not None:
            current = {"problem": blocked[0], "fix": blocked[1], "rerun": True, "level": "warning"}
        else:
            current = {}
    level = str(current.get("level") or "warning")
    if current.get("fix"):
        problem = str(current.get("problem") or "")
        fix = str(current["fix"]) + (", then run the take again (transcribe re-runs and aligns)" if current.get("rerun") else "")
    elif lang not in trimlib.ALIGN_LANGS:  # first: no setting or install aligns this language
        level, problem = "notice", f"no word aligner for language {lang!r}"
        fix = 'set cut.fillers = "keep" (and cut.repeats, cut.false_starts) to drop this note'
    elif str(ctx.p("transcribe.align", "auto")) == "none":
        problem = "transcribe.align = none"
        fix = 'set transcribe.align = "auto" (rushes doctor shows whether alignment can run here)'
    else:
        problem = "this transcript was made without alignment"
        fix = "rushes doctor names what filler cuts need here; then rushes run <take> --from transcribe"
    ctx.model_notices.add(trimlib.UNALIGNED_TOLD)
    msg = (
        "cut: filler, repeat and false-start cuts stay in: word times are not aligned, and without alignment the "
        f"recogniser leaves most fillers out (timing {tr.get('timing') or 'asr'}"
    )
    msg += f"; {problem})" if problem else ")"
    log(f"{'WARNING' if level == 'warning' else 'note'}: {msg}; {fix}")
    missing = rec.get("missing") or ([rec["model"]] if rec.get("model") else [])
    ctx.events.notice(level, msg, fix=fix, models=[str(m) for m in missing] or None)


def word_trims(
    ctx: Ctx,
    words: list[dict],
    sent_of: dict[int, int],
    kept: set[int],
    ed: dict,
    E: dict,
    approved: set[int] | None = None,
    back: set[int] | frozenset[int] = frozenset(),
) -> tuple[list[dict], set[int], str, list[str]]:
    """Fillers, repeats and false starts inside kept sentences (``rushes.trims``) -> (candidates, indices of the words
    the active ones remove, word timing, edits.json ``keep_trims`` entries that name no trim). Every candidate is listed; only the kinds the profile removes, not vetoed in
    edits.json ``keep_trims``, on aligned (or sidecar) word times, are cut. ``approved``: words the approved storyboard
    plays; none of them is removed, and a broken-off start it does not show goes also when the profile keeps those.
    ``back``: words of sentences a person brought back, of which the storyboard says nothing."""
    kinds = {k for k, key in TRIM_KEYS if ctx.p(f"cut.{key}", "keep") == "remove"}
    pf5_notice(ctx.profile)
    tr = read_artifact(ctx.w("transcribe.json"), "transcribe") if ctx.w("transcribe.json").exists() else {}
    timing = str(tr.get("timing") or ("sidecar" if tr.get("engine") == "sidecar" else "asr"))
    if not words:
        return [], set(), timing, []
    found = trimlib.detect(
        words,
        str(ctx.p("transcribe.language", "en")),
        extra_fillers=list(ctx.p("cut.filler_words") or []),
        include_lists=True,
        max_fs_words=int(ctx.p("cut.max_false_start_words", 5)),
        max_restart_words=int(ctx.p("cut.max_restart_words", 8)),
        sent_of=sent_of,
        unsure=approved is not None,
    )
    found = [t for t in found if all(sent_of.get(k) in kept for k in range(t["w0"], t["w1"] + 1))]
    if approved is not None:
        trimlib.heard_by_both(found, words, approved)
        found = trimlib.unseen(found, words, approved | back, str(ctx.p("transcribe.language", "en")), ctx.p("cut.filler_words"))
    previous = []
    if ctx.w("trims.json").exists():  # the last run's trims: resolves vetoes whose words moved since (annotate)
        try:
            previous = read_artifact(ctx.w("trims.json"), "trims").get("items") or []
        except Exception:  # noqa: BLE001 - a hint only; an unreadable old file just resolves nothing
            previous = []
    refs = [str(x) for x in ed.get("keep_trims", [])]
    unmatched = trimlib.annotate(found, "main", keep=refs, kinds=kinds, previous=previous)
    nots = trimlib.lost_negations(
        words, {t["w1"] for t in found}, str(ctx.p("transcribe.language", "en")), ctx.p("cut.filler_words") or []
    )
    for t in found if approved is not None else []:
        shown = not approved.isdisjoint(range(t["w0"], t["w1"] + 1))
        if t["action"] == "cut" and shown:
            t["action"], t["why"] = "keep", "approved"
        elif t.get("broken") and t["why"] == "profile" and not shown and t["w1"] not in back and t["w1"] not in nots:
            t["action"], t["why"] = "cut", None
    if kinds and timing not in ("aligned", "sidecar"):
        # also when nothing was found: an unaligned recogniser gets no verbatim prompt and drops most fillers, so "no
        # trims" there means "not looked for", never "none in the take" (#75)
        unaligned_notice(ctx, {**tr, "timing": timing})
    if not any(t["action"] == "cut" for t in found):
        return found, set(), timing, unmatched
    env = None
    if timing == "aligned":  # per word: a trim is cut only when its words and both neighbours aligned
        for t in found:
            near = range(max(0, t["w0"] - 1), min(len(words), t["w1"] + 2))
            off = [k for k in near if not words[k].get("aligned", True)]
            if t["action"] != "cut" or not off:
                continue
            # a lone filler between two placed words, standing free in the quiet: its sound says where it is
            if t["reason"] == "filler" and off == [t["w0"]] == [t["w1"]] and 0 < t["w0"] < len(words) - 1:
                env = trimlib.envelope_file(ctx.w("voice.wav"), 0.01) if env is None else env
                before, after = trimlib.sound_span(words[t["w0"] - 1])[1], trimlib.sound_span(words[t["w1"] + 1])[0]
                if (sound := trimlib.filler_island(env, 0.01, before, after)) is not None:
                    t["sound"] = sound
                    continue
            t["action"], t["why"] = "keep", "unaligned"
    if timing not in ("aligned", "sidecar"):  # told above
        for t in found:
            if t["action"] == "cut":
                t["action"], t["why"] = "keep", "unaligned"
        return found, set(), timing, unmatched
    env = trimlib.envelope_file(ctx.w("voice.wav"), 0.01) if env is None else env
    trimlib.refine(
        found,
        words,
        env,
        0.01,
        min_gap=float(ctx.p("cut.min_gap", 0.2)),
        max_pause=E["max_pause"],
        handle=float(ctx.p("audio.crossfade_ms", 10)) / 2000 if ctx.p("audio.joins", "crossfade") == "crossfade" else 0,
        min_trim=float(ctx.p("cut.min_trim", 0.12)),
        protect_release=True,
        fps=float(read_artifact(ctx.w("ingest.json"), "ingest")["fps"]),
    )
    removed = {k for t in found if t["action"] == "cut" for k in range(t["w0"], t["w1"] + 1)}
    return found, removed, timing, unmatched


def words_out_by_hand(ctx: Ctx, ed: dict, words: list[dict]) -> tuple[dict[str, list[int]], list[str]]:
    """The words ``edits.json`` ``cut_words`` names (entry -> word indices), and the entries that name none."""
    refs = ed.get(wordlib.FIELD) or []
    previous = []
    if refs and ctx.w("trims.json").exists():
        try:
            previous = read_artifact(ctx.w("trims.json"), "trims").get("hand") or []
        except Exception:  # noqa: BLE001 - a hint only: the entry's own times still say where the word is
            previous = []
    return wordlib.resolve(refs, words, previous)


def take_words_out(
    pieces: list[dict], words: list[dict], out: set[int], playing: set[int], voice: tuple | None, env: Any, ing: dict, eng: str
) -> tuple[list[dict], list[dict]]:
    """``pieces`` without the words ``out`` (``rushes.word_cuts.take_out``), cut by the sound where there is one."""
    if voice is None or env is None:
        where = partial(wordlib.by_times, words)
    else:
        floor, loud = wordlib.levels(env)

        def where(w0: int, w1: int) -> dict | None:
            return wordlib.place(*voice, words, w0, w1, floor, loud, float(ing["fps"]))

    if eng != "words":
        playing = {w["i"] for w in words if any(p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"] for p in pieces)}
    return wordlib.take_out(pieces, words, out, playing, where, float(ing["fps"]), float(ing["duration"]), eng == "words")


def hand_rows(by_word: dict[str, list[int]], taken: list[dict], words: list[dict]) -> list[dict]:
    """What became of every ``cut_words`` entry, for ``work/trims.json``."""
    rows = []
    for ref, ks in by_word.items():
        row = {"ref": ref, "words": [str(words[k]["w"]) for k in ks], "t0": words[ks[0]]["t0"], "t1": words[ks[-1]]["t1"]}
        row |= {"w0": ks[0], "w1": ks[-1]}
        if got := next((d for d in taken if ks[0] in d["out"]), None):
            row |= {k: round(got[k], 4) if k != "join" else got[k] for k in ("cut0", "cut1", "join") if k in got}
        rows.append(row)
    return rows


def aligned_share(words: list[dict]) -> float | None:
    """Share of the words alignment placed (``aligned: true``), or None when alignment did not run."""
    flags = [w["aligned"] for w in words if "aligned" in w]
    return round(sum(flags) / len(flags), 4) if flags else None


def write_trims(
    ctx: Ctx,
    found: list[dict],
    timing: str,
    joins: int = 0,
    unmatched: list[str] | None = None,
    share: float | None = None,
    hand: list[dict] | None = None,
    no_word: list[str] | None = None,
    tight: list[int] | None = None,
) -> None:
    keys = (
        "anchor",
        "id",
        "rush",
        "reason",
        "w0",
        "w1",
        "t0",
        "t1",
        "words",
        "action",
        "why",
        "vetoed_by",
        "cut0",
        "cut1",
        "moved",
    )
    items = [{k: t[k] for k in keys if k in t} for t in found]
    spans = sorted({(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"})
    doc = {
        "timing": timing,
        "kinds": [k for k, key in TRIM_KEYS if ctx.p(f"cut.{key}", "keep") == "remove"],
        "removed_s": round(sum(b - a for a, b in spans), 3),
        "joins": joins,
        "items": items,
    }
    if unmatched:
        doc["unmatched_vetoes"] = list(unmatched)
    if share is not None:
        doc["aligned_share"] = share
    if hand:
        doc["hand"] = hand
    if no_word:
        doc["unmatched_words"] = no_word
    if tight:
        doc["tight_words"] = tight
    write_artifact(ctx.w("trims.json"), "trims", doc)


def scene_starts(ctx: Ctx) -> list[float]:
    """Where the analyze stage found hard picture cuts in the main rush (a scene starts there), in source time."""
    p = ctx.w("analysis.json")
    if not p.exists():
        return []
    try:
        main = (jload(p).get("rushes") or {}).get("main") or {}
        return sorted(float(x["t"]) for x in main.get("scenes") or [])
    except Exception:  # noqa: BLE001 - scene starts are a safeguard, never a reason to stop the cut
        return []


def edge_face_samples(ctx: Ctx) -> list[dict]:
    """Face/eye samples for the main picture, when analyze has them."""
    p = ctx.w("analysis.json")
    if not p.exists():
        return []
    try:
        main = (jload(p).get("rushes") or {}).get("main") or {}
        return list(main.get("faces") or [])
    except Exception:  # noqa: BLE001 - the edge still has its deterministic fade fallback
        return []


def damaged_rushes(ctx: Ctx) -> dict[str, dict]:
    """The rushes of ``work/analysis.json`` that hold damaged frames (``rushes.damage``), by role."""
    p = ctx.w("analysis.json")
    rushes = (jload(p).get("rushes") or {}) if p.exists() else {}
    return {role: rush for role, rush in rushes.items() if rush.get("damaged")}


def damage_to_avoid(ctx: Ctx, ing: dict, fps: float) -> list[tuple[float, float]]:
    """Damage too long for a held picture, in any camera, as Take time on the cut's frame grid (rounded outwards)."""
    out = []
    for role, rush in damaged_rushes(ctx).items():
        lag = video_offset_s(ing, role) * fps
        long = [s for s in rush["damaged"] if s["t1"] - s["t0"] > damage.HOLD_S + 1e-6]
        for a, b in damage.frame_ranges({"damaged": long}, fps):
            out.append((max(0.0, math.floor(a - lag + 1e-6) / fps), math.ceil(b - lag - 1e-6) / fps))
    return sorted(out)


def speech_on(spans: list[tuple[float, float]], words: list[dict], fps: float) -> list[dict]:
    """The words that cannot be kept whole, with the room a cut needs around them, without showing ``spans``."""
    after, before = trimlib.TAIL + 2 / fps, 0.1
    return [w for w in words if damage.hits(spans, w["t0"] - before, w["t1"] + after)]


def hold_foreign_shots(ctx: Ctx, pieces: list[dict], out_fps: float, offset: float = 0.0) -> list[dict]:
    """Kept speech that runs on over another shot (a transition, a card) or over damaged frames: hold the presenter's
    picture over it (``rushes.holds``), and log each hold in ``work/decisions.json`` and the event stream."""
    p = ctx.w("analysis.json")
    if not p.exists():
        return []
    try:
        main = (jload(p).get("rushes") or {}).get("main") or {}
        scenes = [float(x["t"]) for x in main.get("scenes") or []]
        faces, activity = list(main.get("faces") or []), list(main.get("activity") or [])
        damaged = damage.frame_ranges(main, out_fps)
    except Exception:  # noqa: BLE001 - holds are a safeguard, never a reason to stop the cut
        return []
    held = holdslib.mark_holds(pieces, out_fps, scenes, faces, activity, damaged, offset)
    for h in held:
        q = pieces[h["piece"]]
        where = ", ".join(f"{a:.2f}-{b:.2f}s" for a, b in h["spans"])
        why = (
            f"speech runs on over a picture the edit cannot show ({' and '.join(h['reasons'])}) at {where}: "
            f"held the last good picture for {h['frames']} frames"
        )
        did = decision_key("hold", [ms(float(q["src0"])), ms(float(q["src1"])), h["hold"]])
        decisions.record(
            ctx.work,
            {"id": did, "stage": "cut", "kind": "hold", "reason": why, "src0": q["src0"], "src1": q["src1"], **h},
        )
        ctx.events.decided("picture hold", why, chosen=h["hold"], decision_id=did, rejected=["show the source picture"])
    return held


def sight_of(ctx: Ctx, ing: dict) -> split_edits.Sight:
    """What analyze saw of the speaker in every camera, and the mouth on request: measured in the
    recording (``sync_probe.mouth_open``), or read from face samples that carry ``mouth_open``."""
    p = ctx.w("analysis.json")
    rushes = (jload(p).get("rushes") or {}) if p.exists() else {}
    roles = [r for r in ("main", "cam") if ing.get(r)]
    tracks = {r: (x.get("faces") if (x := rushes.get(r) or {}).get("face_engine") or x.get("faces") else None) for r in roles}

    def mouth(t0: float, t1: float) -> float | None:
        widest = None
        for role, track in tracks.items():
            if not split_edits.Sight([track]).face(t0, t1):
                continue
            own = [s for s in track or [] if s.get("mouth_open") is not None]
            if own:
                near = [float(s["mouth_open"]) for s in own if t0 - 0.1 <= float(s["t"]) <= t1 + 0.1]
                got = max(near) if near else None
            else:
                got = sync_probe.mouth_open(Path(str(ing[role])), t0 + video_offset_s(ing, role), t1 - t0)
            if got is None:
                return None
            widest = got if widest is None else max(widest, got)
        return widest

    return split_edits.Sight(list(tracks.values()), mouth)


def redact_boxes(ctx: Ctx) -> list[dict]:
    """The boxes a person drew over something private (edits.json ``redact``): no picture is made longer over one."""
    return [b for b in ctx.edits().get("redact") or [] if b.get("t0") is not None and b.get("t1") is not None]


def taken_out_by_hand(
    ed: dict, sents: list[dict], words: list[dict], out: set[int], at: list[tuple[float, float]], fps: float
) -> list[tuple[float, float]]:
    """Every stretch of the recording a person took out, in whole frames of it: sentences (``cut``, less those ``keep``
    brings back), stretches (``cut_spans``) and words (``out``: their indices; ``at``: where the cut really took them out)."""
    gone = {int(x) for x in ed.get("cut") or []} - {int(x) for x in ed.get("keep") or []}
    spans = [(float(s["t0"]), float(s["t1"])) for s in sents if int(s["id"]) in gone]
    spans += [*at, *spanlib.seconds(ed, "cut_spans"), *((float(w["t0"]), float(w["t1"])) for w in words if w["i"] in out)]
    return [(math.floor(a * fps + 1e-6) / fps, math.ceil(b * fps - 1e-6) / fps) for a, b in spans]


def says_word_lost(warning: str, held: dict) -> bool:
    """Whether a warning says that a word loses its end which it now keeps (``held``: a row of ``word_over_scene.mend``). The
    same word can end another sentence and really lose something there, so the time has to be this word's."""
    word = re.escape(held["word"] if held["word"] == PRIVATE_WORD else f"'{held['word']}'")
    at = re.match(rf"short release the release of {word} at ([\d.]+)s ", warning) or re.match(
        rf"{re.escape(CUT_REPAIR)}ended {word} at the scene cut at [\d.]+s before its aligned end at ([\d.]+)s ", warning
    )
    t0, t1 = held["said"]
    return at is not None and t0 <= float(at[1]) <= t1 + word_over_scene.MOST_S


def intro_clip_frames(file: str, out_fps: float) -> int:
    """How many frames the intro clip of ``render.intro`` takes in the video."""
    ip = Path(file).expanduser()
    if not ip.exists():
        raise StageFailed(
            f"intro clip not found: {ip}",
            fix="fix render.intro or set it to an empty string",
            detail="Check that the selected intro clip is in the project folder.",
        )
    if video_stream(probe(ip)) is None:
        raise StageFailed(f"intro clip has no video stream: {ip}", detail="Choose an intro clip with playable video.")
    frames = conformed_frame_count(ip, out_fps)
    if frames <= 0:
        raise StageFailed(
            f"intro clip has no video frames after conforming to {out_fps:g} fps: {ip}",
            detail="Choose an intro clip with playable video.",
        )
    return frames


def before_intro(ctx: Ctx, words: list, sents: list, pieces: list, out_fps: float, salience: object, env: object) -> list[int]:
    """The piece an intro clip will be put behind (``intro.place = after_hook``), so that its last word gets its end first."""
    if not pieces or not ctx.p("render.intro") or ctx.p("intro.place", "after_hook") != "after_hook":
        return []
    _, intro = place_intro(words, sents, pieces, out_fps, 1, requested="after_hook", salience=salience, energy=env)
    return [k for k, p in enumerate(pieces) if intro and int(p["f1"]) == intro.get("at_frame")]


def lift_cold_open(
    ctx: Ctx,
    pieces: list[dict],
    words: list[dict],
    sents: list[dict],
    kept: set[int],
    removed: set[int],
    spans: list[tuple[float, float]],
    E: dict,
    by_id: object,
    *,
    env: np.ndarray,
    floor: float,
    duration: float,
    fps: float,
    out_fps: float,
    scenes: list[float],
    board: Board | None = None,
    keep_out: list[tuple[float, float]] | None = None,
    sound: Sound | None = None,
    quotes: Quotes | None = None,
) -> tuple[list[dict], dict | None, dict, str | None]:
    """``(pieces, EDL cold_open, edge facts of the new head, warning)``: the chosen line (``rushes.cold_open``) copied in
    front of the edit. The copies are the body's own pieces, clipped to the line, with fresh outer edges
    (``edges.fit_edges``) that stay out of the speech around it. Anything the validator refuses leaves the edit as it
    was and says so. ``board``: the approved storyboard says which line opens the video, or that none does."""
    if board is not None:
        return _open_with_board(
            ctx, pieces, words, removed, spans, E, by_id, board,
            env=env, floor=floor, duration=duration, fps=fps, out_fps=out_fps, scenes=scenes, keep_out=keep_out,
            sound=sound, quotes=quotes,
        )  # fmt: skip
    heard = {
        int(s["id"]): ws
        for s in sents
        if s["id"] in kept and (ws := [w for w in words[s["w0"] : s["w1"] + 1] if w["i"] not in removed])
    }
    at = {i: t for i, ws in heard.items() if (t := out_time(pieces, ws[0]["t0"])) is not None}
    length = {i: (out_time(pieces, heard[i][-1]["t1"]) or t) - t for i, t in at.items()}
    salience = jload(ctx.w("salience.json")) if ctx.w("salience.json").exists() else None
    max_s = float(ctx.p("cut.cold_open_max_s", 12.0))
    total = float(pieces[-1]["out1"])
    ids, why, source = cold_open.choose(
        str(ctx.p("cut.cold_open", "off")), by_id, words, sents, kept, at, total, length, salience, max_s
    )
    if ids is None:
        if source == "phrase" and quotes is not None and quotes.phrase(str(ctx.p("cut.cold_open"))):
            why = why.replace(str(ctx.p("cut.cold_open")), "(private)")
        if source == "auto":
            ctx.events.decided("cold open", why, chosen="off", rejected=["auto"], confidence=1.0)
        return pieces, None, {}, f"no cold open: {why}" if why else None
    own = {w["i"] for i in ids for w in heard[i]}
    return _copy_in_front(
        ctx, pieces, words, sents, ids, own, removed, spans, E, why, source,
        env=env, floor=floor, duration=duration, fps=fps, out_fps=out_fps, scenes=scenes, keep_out=keep_out,
        sound=sound, quotes=quotes,
    )  # fmt: skip


def _open_with_board(
    ctx: Ctx,
    pieces: list[dict],
    words: list[dict],
    removed: set[int],
    spans: list,
    E: dict,
    by_id: object,
    board: Board,
    **k: Any,
) -> tuple[list[dict], dict | None, dict, str | None]:
    """The approved opening line, or the one chosen in Review since; the profile's own choice is not asked."""
    own, why, source = set(board.front["words"]) if board.front else set(), "the approved storyboard opens with it", "storyboard"
    if by_id == "off":
        return pieces, None, {}, "you turned the opening line off in Review" if own else None
    if by_id is not None:
        own, why, source = {i for i, s in board.of_word.items() if str(s) == str(by_id)}, "chosen in Review", "edits"
    own = (own & board.kept_words) - removed
    if not own:
        return pieces, None, {}, "no cold open: its words are not in the edit" if board.front or by_id is not None else None
    rows = []
    for r in board.rows:
        for a, b in board.runs(own & set(range(r["w0"], r["w1"] + 1))):
            text = " ".join(w["w"] for w in words[a : b + 1])
            rows.append(r | {"w0": a, "w1": b, "t0": words[a]["t0"], "t1": words[b]["t1"], "text": text, "id": len(rows)})
    out, cold, head, note = _copy_in_front(
        ctx, pieces, words, rows, [r["id"] for r in rows], own, removed, spans, E, why, source, board=board, **k
    )
    if cold is not None:
        cold["words"] = [[r["w0"], r["w1"]] for r in rows]
        cold["sids"] = list(dict.fromkeys(board.of_word[r["w0"]] for r in rows))
    return out, cold, head, note


def _copy_in_front(
    ctx: Ctx, pieces: list[dict], words: list[dict], sents: list[dict], ids: list[int], own: set[int], removed: set[int],
    spans: list[tuple[float, float]], E: dict, why: str, source: str, *, env: np.ndarray, floor: float, duration: float,
    fps: float, out_fps: float, scenes: list[float], board: Board | None = None,
    keep_out: list[tuple[float, float]] | None = None, sound: Sound | None = None,
    quotes: Quotes | None = None,
) -> tuple[list[dict], dict | None, dict, str | None]:  # fmt: skip
    """``lift_cold_open`` for the chosen words ``own``, the sentences (or rows) ``ids``."""
    first, last = words[min(own)], words[max(own)]
    copies = [
        dict(
            p, src0=max(p["src0"], first["t0"]), src1=min(p["src1"], last["t1"]), sids=[s for s in p["sids"] if s in ids or board]
        )
        for p in pieces
        if p["src0"] < last["t1"] and p["src1"] > first["t0"]
    ]
    forbidden = [(w["t0"], w["t1"]) for w in words if w["i"] not in own] + spans
    head = edgelib.fit_edges(
        copies, words, set(ids), sents, env, floor, duration=duration, scene_starts=scenes,
        lead_in=max(float(ctx.p("cut.lead_in", 0.0)), float(ctx.p("qa.min_lead_s", edgelib.MIN_START_LEAD))), tail=0.0,
        post_roll=E["post_roll"], forbidden=forbidden, min_lead_s=float(ctx.p("qa.min_lead_s", edgelib.MIN_START_LEAD)),
        face_samples=edge_face_samples(ctx), by_hand=E.get("by_hand") or (), fps=fps,
    )  # fmt: skip
    snap(copies, fps, duration)
    for c in copies:
        c.pop("over", None)
        c.pop("word_ends", None)
    word_over_scene.mend(
        copies, quotes.shown(words) if quotes else words, lambda w: w["i"] in own, env, floor, scenes, fps, out_fps, duration, keep_out or [], final=False,
        sound=sound,
    )  # fmt: skip
    for c in copies:
        c["cold_open"] = True
        if board is not None:
            c["sids"] = list(ids)
    rej, _ = validate(copies, words, set(ids), sents, E, removed, spans, say=quotes.word if quotes else plain_word)
    if rej:
        return pieces, None, {}, f"no cold open: sentence {ids[0]} has no clean cut around it ({rej[0]})"
    out = place(copies + [dict(p) for p in pieces], out_fps)
    cold = cold_open.record(ids, why, source, sents, [p for p in out if p.get("cold_open")], out_fps)
    text = cold["text"]
    if quotes is not None and any(quotes.private(quotes.of_word.get(i)) for i in own):
        text, why = "something private", "the reason is not written here: it may quote the line"
    decisions.record(ctx.work, {"id": cold["id"], "stage": "cut", "kind": "cold_open", "reason": why, "sids": ids, "text": text})
    ctx.events.decided("cold open", why, chosen=text, decision_id=cold["id"], rejected=["open on the first line"], confidence=1.0)
    keys = ("onset", "scene_start", "first_word_t0", "inpoint_clean", "inpoint_reason", "needs_fade_in")
    return out, cold, {k: head[k] for k in keys if k in head}, None


PARTLY_KEPT = re.compile(r"sentence (\d+) is only partly kept")


def check_missing_speech(
    gaps: list[dict], pieces: list[dict], words: list[dict], seen: Sequence[tuple[float, float]] = ()
) -> None:
    """Stop only when the word cut itself discards substantial untranscribed speech between retained words
    or at a retained edge. A deliberate sentence removal can also cross a flagged gap. ``seen``: stretches without words in
    the storyboard somebody approved; what they left out of them they left out knowingly."""
    for gap in gaps:
        a, b = gap["t0"], gap["t1"]
        # Even counting every retained second as speech, at least three voiced seconds would disappear.
        known = [*((p["src0"], p["src1"]) for p in pieces), *seen]
        retained = b - a - sum(y - x for x, y in spanlib.minus([(a, b)], known))
        if gap["speech_s"] - retained < 3:
            continue
        before = next((w for w in reversed(words) if w["t1"] <= a), None)
        after = next((w for w in words if w["t0"] >= b), None)
        if any(w and out_time(pieces, (w["t0"] + w["t1"]) / 2) is None for w in (before, after)):
            continue
        raise StageFailed(
            f"The cut would remove speech missing from the transcript at {a:.2f}–{b:.2f} seconds.",
            fix="Check this section and supply a corrected transcript.json or try a different transcription model.",
        )


def script_selection(plan: dict, sents: list[dict], words: list[dict], keep: set[int]) -> tuple[list[dict], dict[int, int]]:
    """Limit a shared sentence to its chosen half. A sentence keep restores both halves."""
    order = {}
    for row in plan["lines"]:
        if row["chosen"] is None:
            continue
        a = row["attempts"][row["chosen"]]
        if "w0" in a:
            order.update(dict.fromkeys(range(a["w0"], a["w1"] + 1), row["line"]))
    out = []
    for s in sents:
        lo, hi = s["w0"], s["w1"]
        chosen = [i for i in range(lo, hi + 1) if i in order]
        if chosen and s["id"] not in keep and (chosen[0] != lo or chosen[-1] != hi):
            a, b = chosen[0], chosen[-1]
            s = s | {
                "w0": a,
                "w1": b,
                "t0": words[a]["t0"],
                "t1": words[b]["t1"],
                "text": " ".join(w["w"] for w in words[a : b + 1]),
            }
        out.append(s)
    return out, order


def assemble_script(
    pieces: list[dict], heard: list[dict], sent_of: dict[int, int], order: dict[int, int], fps: float
) -> list[dict]:
    """Split continuous speech between lines, then permute scripted runs in place around off-script speech."""
    runs = []
    for piece in pieces:
        groups = []
        for w in heard:
            if not piece["src0"] <= (w["t0"] + w["t1"]) / 2 < piece["src1"]:
                continue
            line = order.get(w["i"])
            if not groups or groups[-1][0] != line:
                groups.append((line, []))
            groups[-1][1].append(w)
        start = piece["src0"]
        if not groups:
            runs.append((None, [piece]))
        for i, (line, ws) in enumerate(groups):
            end = piece["src1"]
            if i + 1 < len(groups):
                mid = (ws[-1]["t1"] + groups[i + 1][1][0]["t0"]) / 2
                end = round(round(mid * fps) / fps, 4)
            ids = list(dict.fromkeys(sent_of[w["i"]] for w in ws))
            part = piece | {"src0": start, "src1": end, "sids": ids}
            if not runs or runs[-1][0] != line or line is None:
                runs.append((line, [part]))
            else:
                runs[-1][1].append(part)
            start = end
    scripted = iter(sorted((r for r in runs if r[0] is not None), key=lambda r: r[0]))
    return [p for line, parts in runs for p in (parts if line is None else next(scripted)[1])]


def _word_conflicts(
    pieces: list[dict],
    words: list[dict],
    kept: set[int],
    sent_of: dict[int, int],
    removed: set[int],
    frame: float,
    say: Callable[[dict], str] = plain_word,
) -> list[tuple[int, str]]:
    """Find short clips and missing word edges independently of the validator's tolerance.
    A piece starts on a frame, so a word may lose less than one ``frame`` at its start: that is no conflict and no note.
    A larger loss needs a Review note. On rejection only the implicated phrases can be dropped."""
    source = sorted(pieces, key=lambda p: p["src0"])
    starts = [p["src0"] for p in source]
    conflicts = []
    for w in words:
        sid = sent_of.get(w["i"])
        if sid is None or sid not in kept or w["i"] in removed:
            continue
        k = bisect_right(starts, w["t0"] + SRC_ROUND) - 1
        if (k < 0 or source[k]["src1"] <= w["t0"]) and k + 1 < len(source) and source[k + 1]["src0"] - w["t0"] < frame:
            k += 1  # the word's first partial frame falls before its piece
        if k < 0 or source[k]["src1"] <= w["t0"]:
            reason = f"cut into the start of {say(w)} at {w['t0']:.2f}s"
        elif source[k]["src1"] + SRC_ROUND < w["t1"]:
            reason = f"cut before the end of {say(w)} at {w['t1']:.2f}s"
        elif source[k]["src1"] - source[k]["src0"] < 0.12 - 1e-6:
            reason = f"{say(w)} at {w['t0']:.2f}s would play for less than 120 ms"
        else:
            continue
        conflicts.append((sid, reason))
    return conflicts


def build_edl(
    ctx: Ctx,
    extra_cut: set[int] | None = None,
    _degraded: tuple[str, ...] = (),
    _selector: bool = True,
    prohibit: set[int] | None = None,
    extra_why: dict[str, set[int]] | None = None,
    _skip_votes: set[int] | None = None,
) -> dict:
    """The EDL. An approved storyboard (``work/pins/cut.json``) decides what plays and in which order; without one the
    flags, the edits, the selection and the script do. ``prohibit``: the scan's dropped sentences (default: the ones persisted in work/scan.json); they are
    applied after every keep and after the selector, so neither edits.json nor a selection can bring them back
    (``rushes.privacy``)."""
    privacy.remove_exports(ctx)  # invalidate the previous timeline even if the rebuild fails
    persisted = prohibit is None
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    words = read_artifact(ctx.w("words.json"), "words")
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    doc = read_artifact(ctx.w("flags.json"), "flags", unwrap=False) if ctx.w("flags.json").exists() else {}
    flags = {int(k): v for k, v in doc.get("flags", doc).items()}
    script = doc.get("script")
    plan = read_artifact(ctx.w("plan.json"), "plan") if ctx.w("plan.json").exists() else {"chapters": []}
    E: dict = {k: float(ctx.p(f"cut.{k}")) for k in ("max_pause", "pre_roll", "post_roll", "min_piece", "max_cuts_per_min")}
    eng = ctx.p("cut.engine", "words")
    if eng == "words" and not words:
        log("cut: no transcript; using the silence engine")
        eng = "silence"
    ed = ctx.edits()
    prohibit = privacy.scan_drops(ctx, sents) if prohibit is None else set(prohibit)
    keep_ids = {int(x) for x in ed.get("keep", [])} - prohibit  # a keep never reaches a prohibited sentence
    choice: HighlightChoice | None = None
    # Words made up over an engine or a crowd would hide the loud moment they lie on, and are nothing anybody said.
    lang = str(ctx.p("transcribe.language", "en"))
    hear_loud = eng == "words" and ctx.w("voice.wav").exists() and bool(ctx.p("cut.loud_moments", True))
    detected = Voice([], set(), set())
    nobody: set[int] = set()  # words to leave out even when their sound plays
    if hear_loud:
        heard_words = with_a_voice(words, speech_spans(ctx.w("voice.wav")))
        if own_transcript(ctx):
            detected = Voice(heard_words or words, set(), set())
        else:
            detected = voice_of(ctx.w("voice.wav"), words, sents, heard_words, lang)
            if detected.hint and detected.nobody == detected.hint and not pins.asks(ctx, "cut"):
                log(
                    "cut: every word is the hint the speech recogniser was given, and no voice is heard; using the silence engine"
                )
                eng, hear_loud, nobody = "silence", False, detected.hint - keep_ids
    env, floor, frag, key_sids = None, edgelib.FLOOR_MIN, {"start": None, "end": None}, set()
    if eng == "words" and ctx.w("voice.wav").exists():
        env = voice_envelope(ctx.w("voice.wav"))
        floor = edgelib.speech_relative_floor(env)
        frag = edgelib.edge_fragments(words, sents, env, ing["duration"], floor)
        key_sids = edgelib.key_points(plan).key_sentences(sents, words, env, floor)
    E["key_sids"], E["key_pause"], E["key_post"] = (
        key_sids,
        float(ctx.p("cut.key_pause", E["max_pause"])),
        float(ctx.p("cut.key_post", E["post_roll"])),
    )
    falls = None
    voice = None
    if eng == "words" and ctx.w("voice.wav").exists():
        import soundfile as sf  # noqa: PLC0415

        y, rate = sf.read(ctx.w("voice.wav"), dtype="float32", always_2d=False)
        y = y if y.ndim == 1 else y.mean(axis=1)

        voice = (y, rate)

        def falls(w: dict) -> bool | None:
            return edgelib.pitch_falls(y, rate, w["t0"], w["t1"])

    # where it is loud without words, whoever chose the parts: the sound fades there, and none of it is a wait or room tone
    moments = []
    if hear_loud and voice is not None:
        sound = sound_spans(ctx.w("voice.wav"), ing["duration"], ctx.p) if detected.nobody else None
        moments = loud_moments.moments(
            *voice, detected.words, float(ctx.p("cut.loud_max_s", 8.0)), lambda a, b: black_picture(ctx, ing, a, b), sound=sound
        )
    loud_at = [m.span for m in moments]
    unsaid: set[int] = set()
    doubted: dict[int, str] = {}
    on_black: set[int] = set()
    if hear_loud and not own_transcript(ctx):
        unsaid, doubted, on_black = lines_over_noise(words, sents, detected, moments, lang, ctx.p)
        unsaid |= on_black
    ask = doubted
    if (
        words
        and not hear_loud
        and not nobody
        and ctx.w("voice.wav").exists()
        and not own_transcript(ctx)
        and not pins.asks(ctx, "cut")
    ):
        # another engine, or loud moments switched off: the transcript has the same words, and they are judged all the same
        no_words, asked = not_speech(ctx.w("voice.wav"), words, sents, lang)
        if eng == "words":
            unsaid, doubted = no_words, asked
        else:
            nobody = no_words - keep_ids
        ask = asked
    quotes = Quotes(ctx, sents, prohibit, words)
    by_word, no_word = words_out_by_hand(ctx, ed, words)
    asked_out = {k for ks in by_word.values() for k in ks}
    said_out = {s["id"]: s["text"] for s in sents if set(range(s["w0"], s["w1"] + 1)) <= asked_out} if asked_out else {}
    by_person = {int(x) for x in ed.get("cut", [])} - keep_ids - (_skip_votes or set())
    # "no, nobody said this": like made-up words the cut takes out itself, it leaves everything beside it as it was
    turned_down = doubted.keys() & (by_person | said_out.keys())
    hand_words = asked_out | {i for s in sents if s["id"] in by_person for i in range(s["w0"], s["w1"] + 1)}
    E["by_hand"] = hand_words
    by_noise = {s["id"] for s in sents if s["id"] in turned_down and beside(s["t0"], s["t1"], loud_at)}
    # in a take in which nobody is heard a line far from anything loud is only a line they cut: what it leaves over goes too
    nobody_said = unsaid | by_noise | {sid for sid in turned_down if doubted[sid] != NOBODY}

    english = str(ctx.p("transcribe.language", "en")).split("-")[0] == "en"

    sids = {s["id"] for s in sents}
    avoid = damage_to_avoid(ctx, ing, float(ing["fps"]))
    on_damage = {s["id"] for s in sents if speech_on(avoid, words[s["w0"] : s["w1"] + 1], float(ing["fps"]))} if avoid else set()

    left_over: dict[int, str] = {}
    asked_ending: int | None = None  # the finished sentence the edit ends on because they took out what came after it

    def decide(selected: set[int]) -> tuple[set[int], list[str]]:
        """The cut sentences and edge warnings, with the selector's drops ``selected`` applied before user keeps."""
        nonlocal asked_ending
        warn_edges: list[str] = []
        cut = {k for k, v in flags.items() if CUT_FLAGS & set(v)} | {int(x) for x in ed.get("cut", [])}
        cut |= set(extra_cut or ()) | selected
        for side, sid in frag.items():
            if sid is None or sid in (cut | prohibit) - keep_ids:  # it is out for another reason already
                continue
            if side == "start":  # indeterminate: never dropped; edges_clean fails until keep says the first word is whole
                warn_edges.append(
                    f"the voice already sounds at the first frame of the recording: sentence {sid} ({quotes.sentence(sid)}) may "
                    f"begin mid-word; if it is whole, say so with edits.json keep: [{sid}]"
                )
            elif sid in keep_ids:
                warn_edges.append(
                    f"kept sentence {sid} ({quotes.sentence(sid)}) although the recording cuts it off at its end (edits.json keep)"
                )
            else:
                warn_edges.append(
                    f"dropped sentence {sid} ({quotes.sentence(sid)}): the recording cuts it off at its end with the voice still "
                    f"sounding; keep it with edits.json keep: [{sid}]"
                )
                cut.add(sid)
        for sid in sorted(on_damage - keep_ids - cut - prohibit):
            warn_edges.append(
                f"dropped sentence {sid} ({quotes.sentence(sid)}): the source picture under it is damaged; "
                f"keep it over a still picture with edits.json keep: [{sid}]"
            )
        cut |= on_damage
        for sid in sorted(on_black - keep_ids - cut - prohibit):
            warn_edges.append(f"Left out sentence {sid} because it would bring back black video and no voice can be heard.")
        for sid in sorted(unsaid - on_black - keep_ids - cut - prohibit):
            warn_edges.append(
                f"dropped sentence {sid} (no_voice): {quotes.sentence(sid)} is the hint the speech recogniser was given, over "
                f"something loud with no voice in it; keep it with edits.json keep: [{sid}]"
            )
        spoken_out = cut | (said_out.keys() - keep_ids)
        cut |= unsaid
        if eng == "words":  # never end mid-sentence when a complete sentence is in reach

            def open_end(gone: set[int]) -> set[int]:
                return set(
                    edgelib.incomplete_ending(
                        sents,
                        words,
                        within=float(ctx.p("cut.end_complete_within_s", 0)),
                        keep=keep_ids,
                        cut=gone,
                        end_t=ing["duration"],
                        falls=falls,
                        pause=(lambda w: edgelib.pause_follows(env, w["t1"], floor)) if env is not None else None,
                    )
                )

            # Neither the scan's drops nor made-up words move the ending: looked for as if they played. A "no, nobody said
            # this" takes no sentence along either: one goes only when it goes with that line in the edit and without it.
            unfinished = open_end(spoken_out)
            if turned_down:
                unfinished &= open_end(spoken_out - turned_down)
            # a sentence with made-up words after it was no ending: the noise came over it
            noise = max((k for k, s in enumerate(sents) if s["id"] in unsaid - keep_ids), default=-1)
            trimmed = [s["id"] for s in sents[noise + 1 :] if s["id"] in unfinished.difference(turned_down, prohibit or ())]
            # A line they took out may run straight on from the finished one before it: that one is the ending they asked for.
            out = cut - keep_ids | set(prohibit or ())
            last = next((k for k in range(len(sents) - 1, -1, -1) if sents[k]["id"] not in out | said_out.keys()), None)
            asked_ending = None
            if (
                trimmed
                and last is not None
                and any(s["id"] in by_person | said_out.keys() for s in sents[last + 1 :])
                and edgelib.full_stop(words[sents[last]["w1"]]["w"])
            ):
                asked_ending, trimmed = sents[last]["id"], []
            if trimmed:
                ending = quotes.sentence(trimmed[-1], last=40)
                warn_edges.append(
                    "ending trimmed to the last complete sentence: the source ends mid-sentence "
                    f"(dropped sentence{'s' if len(trimmed) > 1 else ''} {', '.join(map(str, trimmed))}, ending {ending}); "
                    f"keep {'them' if len(trimmed) > 1 else 'it'} with edits.json keep: [{', '.join(map(str, trimmed))}]"
                )
                cut.update(trimmed)
        if env is not None:
            drop, review = edgelib.silent_sentences(words, sents, env, floor)
            for sid in drop:  # no sound at all under words nothing aligned: the recogniser made them up (flag no_voice)
                if sid not in keep_ids and sid not in cut and sid not in prohibit:
                    cut.add(sid)
                    warn_edges.append(
                        f"dropped sentence {sid} (no_voice): no sound under it and no word aligned; keep it with edits.json keep: [{sid}]"
                    )
            for sid in review:  # only quiet next to the floor: may be real quiet speech the aligner missed; never dropped
                if sid in (cut | prohibit) - keep_ids or sid in doubted:  # it does not play, or is listed below
                    continue
                warn_edges.append(
                    f"review sentence {sid}: no word aligned and its voice is very quiet (kept; cut it with edits.json cut if it is not speech)"
                )
        if eng == "words" and english:
            for j, s in enumerate(sents):
                adjacent = sents[max(0, j - 1) : j] + sents[j + 1 : j + 2]
                if not any(other["id"] in cut - nobody_said for other in adjacent):  # made-up words leave nothing over
                    continue
                tokens = {trimlib.norm(w["w"]) for w in words[s["w0"] : s["w1"] + 1]}
                if tokens and tokens <= {"uh", "um", "er", "and", "so"} and tokens != {"and"}:
                    if s["id"] not in cut | keep_ids | (prohibit or set()) and any(
                        other["id"] in turned_down for other in adjacent
                    ):
                        warn_edges.append(
                            f"dropped sentence {s['id']} ({quotes.sentence(s['id'])}): it is left over from a removed "
                            f"sentence; keep it with edits.json keep: [{s['id']}]"
                        )
                    cut.add(s["id"])
        cut -= keep_ids
        cut |= prohibit & sids  # privacy drops after every keep, so the selector already sees them gone (INV-49)
        left_over.clear()
        if eng == "words":
            lang = str(ctx.p("transcribe.language", "en"))
            alone = lambda gone: single_words.reasons(words, sents, gone, keep_ids, E, lang, script=bool(script))  # noqa: E731
            left_over.update(alone(cut - (nobody_said - prohibit)))
            if nobody_said & cut and left_over:  # and only while something else plays
                still = alone(cut)
                for sid in left_over.keys() - still.keys():
                    del left_over[sid]
            warn_edges += [
                single_words.note(s["id"], quotes.sentence(s["id"]), left_over[s["id"]]) for s in sents if s["id"] in left_over
            ]
            cut |= left_over.keys()
        return cut, warn_edges

    board = None
    if asked := pins.asks(ctx, "cut"):
        on = lambda ws: bool(speech_on(avoid, ws, float(ing["fps"])))  # noqa: E731
        board = Board(asked, words, sents, keep=keep_ids, cut=by_person, private=prohibit, damaged=on)
        eng = "words" if board.rows else "none"
        for why, rows in (extra_why or {}).items():
            board.drop(rows, why)
        E["key_sids"] = key_sids = board.rows_of(key_sids)
    cut, warn_edges = decide(set()) if board is None else (set(extra_cut or ()), [])
    use_selector = _selector and board is None and selector.enabled(ctx, eng)
    if use_selector:
        cut, warn_edges = selector.apply(ctx, sents, cut, warn_edges, decide, keep_ids)
    else:
        ctx.w("selection.json").unlink(missing_ok=True)  # only a selection the cut applied is on disk
    cut |= prohibit & sids  # and after the selector: a selection never brings one back
    every = sents
    if board is not None:  # from here on a row is what a sentence is without a storyboard
        sents, keep_ids = board.rows, {r["id"] for r in board.rows if board.real[r["id"]] in keep_ids}
    kept = {s["id"] for s in sents if s["id"] not in cut}
    order = {} if board is None else board.order
    if board is None and script and eng == "words":
        sents, order = script_selection(script, sents, words, keep_ids | cut)
    if asked_out and eng == "words":  # the ends of the video are made around words that play
        playing_rows = [s for s in sents if s["id"] in kept]
        fresh = {
            s["id"]: s for s in wordlib.off_the_rows(playing_rows, lambda s: (order.get(s["w0"], 0), s["w0"]), asked_out, words)
        }
        ended_by_hand = bool(fresh) and any(s["w1"] != fresh[s["id"]]["w1"] for s in playing_rows if s["id"] in fresh)
        at_the_ends = {i for s in playing_rows if s["id"] in fresh for i in range(s["w0"], s["w1"] + 1)}
        at_the_ends -= {i for s in fresh.values() for i in range(s["w0"], s["w1"] + 1)}
        kept &= fresh.keys()
        sents = [fresh.get(s["id"], s) for s in sents]
        if board is None:
            cut |= said_out.keys() - prohibit
        else:
            board.gone |= dict.fromkeys(asked_out & board.kept_words, HAND)
            board.rows = sents
    else:
        ended_by_hand, at_the_ends = False, set()
    excluded = prohibit if board is not None or eng == "words" else prohibit | by_person
    drops = [(float(s["t0"]), float(s["t1"])) for s in every if s["id"] in excluded]
    not_said = unsaid | turned_down
    if eng == "words" and board is None and not_said and sids <= cut:
        warn_edges.append("no sentence is left in the edit, so it is cut by its sound (silence engine)")
        eng, env, key_sids, nobody = "silence", None, set(), unsaid - by_person
        E["key_sids"] = key_sids
        drops = gone_spans(every, words, lambda i: quotes.of_word.get(i) not in nobody or i in asked_out)
    on_frames = lambda spans: [
        (math.floor(a * ing["fps"]) / ing["fps"], math.ceil(b * ing["fps"]) / ing["fps"]) for a, b in spans
    ]  # noqa: E731
    frame_drops = on_frames(drops)
    joins = clip_joins(ing) if eng == "highlights" else []
    db = float(ctx.p("cut.silence_db", -35))
    sent_of = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
    # Keep the original spans for captions and output mapping. Only the recording itself can cap
    # a transcript timestamp here, never an arbitrary edit boundary.
    original_ends = {}
    if eng == "words":
        for k, w in enumerate(words):
            if sent_of.get(w["i"]) in kept and w["t0"] < ing["duration"] < w["t1"]:
                original_ends[k] = w["t1"]
                words[k] = {**w, "t1": ing["duration"]}
                warn_edges.append(
                    f"{CUT_REPAIR}limited {quotes.word(w)} from {w['t1']:.2f}s to the recording end at {ing['duration']:.2f}s"
                )
    found, removed, timing, unmatched = (
        word_trims(ctx, words, sent_of, kept, ed, E, board and board.sure, board.back if board else set())
        if eng == "words"
        else ([], set(), "none", [])
    )
    if eng == "words" and removed:
        pieces, removed = trimlib.apply(
            words, kept, sents, E, found, ing["duration"], unmatched=unmatched, lang=str(ctx.p("transcribe.language", "en"))
        )
    elif eng == "words":
        pieces = build_pieces(words, kept, sents, E)
    elif board is not None:  # nobody speaks in it: the approved stretches are placed below
        pieces = []
    elif eng == "silence":
        pieces = silence_pieces(ctx.w("voice.wav"), ing["duration"], E, db)
        if detected.nobody and on_black:
            visible = {m.span: m.kept for m in moments}
            for p in pieces:
                span = (p["src0"], p["src1"])
                p["src0"], p["src1"] = visible.get(span, span)
        held: list[tuple[float, float]] = []
        never = [*avoid, *((a, b) for a, b in spanlib.seconds(ed, "cut_spans"))]  # damage, and what they left out for itself
        emptied = False
        if not_said:  # as in an edit by words, nothing loud beside a private sentence plays
            shy = [(float(s["t0"]), float(s["t1"])) for s in every if s["id"] in prohibit]
            held = [(p["src0"], p["src1"]) for p in pieces if any(near_private((p["src0"], p["src1"]), d) for d in shy)]
            pieces = [p for p in pieces if (p["src0"], p["src1"]) not in held]
            warn_edges += [
                f"left out something loud at {mmss(a)}: it is next to a sentence with something private in it" for a, _ in held
            ]
            if held and not pieces:  # the quiet around it is all that may play
                pieces = privacy.without_spans([{"src0": 0.0, "src1": ing["duration"], "sids": []}], held)
            if not prohibit and seconds(privacy.without_spans(pieces, [*drops, *never])) < loud_moments.LEAST_S:
                pieces, emptied = [], bool(pieces)  # the lines that are out hold all the sound there is
        if not pieces and not held:  # a quiet take with no words: everything reads as silence; keep it rather than end empty
            pieces = [{"src0": 0.0, "src1": ing["duration"], "sids": [s["id"] for s in sents]}]
            if not emptied:
                warn_edges.append(
                    f"silence engine: nothing in the take is louder than cut.silence_db ({db:g} dB), so the whole take is "
                    'kept; lower cut.silence_db, or set cut.engine = "highlights" to choose the best moments'
                )
        # They said that nobody said these lines, and with the sound under them next to nothing is left: the lines go, the
        # sound stays. Never under a line with something private in it.
        sound_only = not_said & (by_person | said_out.keys())
        sound_only -= quotes.all_private() if sound_only else set()
        could_play = privacy.without_spans(pieces, never)
        if sound_only and seconds(privacy.without_spans(could_play, drops)) < LITTLE_LEFT * seconds(could_play):
            nobody |= sound_only
            asked_out -= {i for i in asked_out if quotes.of_word.get(i) in sound_only}
            drops = gone_spans(every, words, lambda i: quotes.of_word.get(i) not in nobody or i in asked_out)
            frame_drops = on_frames(drops)
            warn_edges.append(
                f"hardly anything would be left without the sentences you took out ({', '.join(map(str, sorted(sound_only)))}): "
                "their words are gone, and the sound under them stays"
            )
        elif emptied:  # one or the other: that sound is out, or it stays
            warn_edges.append("the sentences that are out hold all the sound there is, so the rest of the recording is kept")
    elif eng == "highlights":
        gone = [(float(s["t0"]), float(s["t1"])) for s in sents if s["id"] in on_damage - keep_ids]
        choice = highlight_choice(ctx, ing, sents, sorted([*frame_drops, *avoid, *gone]))
        pieces = highlight_pieces(ctx, choice)
    elif eng == "auto-editor":
        pieces = auto_editor_pieces(ctx.w("voice.wav"), ctx, E, db)
    else:
        pieces = [{"src0": 0.0, "src1": ing["duration"], "sids": [s["id"] for s in sents]}]
    if eng != "words":
        # Union explicit keeps with the engine's selection before subtracting forbidden spans.
        pieces.extend(dict(src0=s["t0"], src1=s["t1"], sids=[s["id"]]) for s in sents if s["id"] in keep_ids)
        pieces = privacy.without_spans(pieces, drops)
        pieces.sort(key=lambda p: p["src0"])
    if avoid:
        # damage under a sentence edits.json keeps stays in its piece (a held picture covers it); the rest is cut out, with
        # the whole sentence where an engine without the word filter ran through it
        asked = [w for s in sents if s["id"] in keep_ids for w in words[s["w0"] : s["w1"] + 1]]
        avoid = [a for a in avoid if not speech_on([a], asked, float(ing["fps"]))]
        gone = [] if eng == "words" else [(float(s["t0"]), float(s["t1"])) for s in sents if s["id"] in on_damage - keep_ids]
        pieces = privacy.without_spans(pieces, sorted(avoid + gone))
        if eng == "words":
            heard = [w for w in words if sent_of.get(w["i"]) in kept and w["i"] not in removed]
            pieces = [p for p in pieces if any(p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"] for w in heard)]
    if unmatched:
        log(
            f"cut: {len(unmatched)} edits.json keep_trims entries name no trim (listed in trims.json unmatched_vetoes): "
            + ", ".join(unmatched[:8])
        )
    forbidden = [(w["t0"], w["t1"]) for w in words if sent_of.get(w["i"]) not in kept] if eng == "words" else []
    if eng != "words":  # piece growth (min_piece, slivers) never reaches back into a scan drop
        forbidden += drops
    forbidden += [(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"]
    edge_info: dict = {}
    heal = jload(ctx.w("qa-heal.json")) if ctx.w("qa-heal.json").exists() else {}
    edge_heal = heal.get("edges") or {}
    min_lead = max(float(ctx.p("qa.min_lead_s", edgelib.MIN_START_LEAD)), float(edge_heal.get("min_lead_s", 0)))
    min_tail = max(float(ctx.p("qa.min_tail_s", 0.3)), float(edge_heal.get("min_tail_s", 0)))
    lead_in = max(float(ctx.p("cut.lead_in", 0.0)), min_lead)
    tail_beat = max(float(ctx.p("cut.tail", 0.0)), min_tail)
    scenes = scene_starts(ctx) if eng == "words" and env is not None else []
    scenes = sorted(scenes + [t for a in avoid for t in a])  # no piece grows over damage, as over a picture cut
    reorder = board.moved if board is not None else bool(script and order and not script["in_order"])

    def fit_edges(blocked: list[tuple[float, float]]) -> dict:
        return edgelib.fit_edges(
            pieces, words, kept, sents, env, floor, duration=ing["duration"], scene_starts=scenes,
            lead_in=lead_in, tail=tail_beat, post_roll=E["post_roll"], forbidden=blocked,
            min_lead_s=min_lead, face_samples=edge_face_samples(ctx), voice=voice, fps=ing["fps"],
            by_hand=hand_words,
        )  # fmt: skip

    if eng == "words" and env is not None and pieces and not reorder:
        edge_info = fit_edges(forbidden)
    forbidden += avoid
    if joins:  # a sentence edits.json keeps may run over a join
        pieces = highlights.split_at_joins(pieces, joins, float(ing["fps"]))
    if eng == "highlights":  # what is left of a named moment between two exclusions may be a flash
        floor_s = min(highlights.SHORT_SHOT_S, float(ctx.p("cut.shot_min_s", 2.0))) - 1e-6
        asked_s = [(float(s["t0"]), float(s["t1"])) for s in sents if s["id"] in keep_ids]
        long = [p for p in pieces if p["src1"] - p["src0"] >= floor_s or any(a < p["src1"] and p["src0"] < b for a, b in asked_s)]
        pieces = long or pieces
    pieces = merge_small(pieces, E, forbidden, joins)
    snap(pieces, ing["fps"], ing["duration"])
    pieces = privacy.without_spans(pieces, frame_drops)
    kept_words = [w for w in words if sent_of.get(w["i"]) in kept and w["i"] not in removed]
    pieces = drop_slivers(pieces, kept_words, ing["fps"], ing["duration"], forbidden)
    if eng == "words" and env is not None and len(pieces) > 1:
        protected = {i for i, sid in sent_of.items() if not english or sid in keep_ids}
        protected.update(i for t in found if t.get("why") == "veto" for i in range(t["w0"], t["w1"] + 1))
        gap = min(0.15, float(ctx.p("cut.min_gap", 0.2)))
        short_breaths: list[dict] = []
        over = {t["w0"]: t["release"] for t in found if t["action"] == "cut" and "release" in t}
        aside = {i for i, sid in quotes.of_word.items() if sid in nobody_said}
        plays_now = [w for w in words if sent_of.get(w["i"]) in kept and w["i"] not in removed]
        for k, n in zip(plays_now, plays_now[1:]):  # and a short line cut by hand that the room around two kept words covers
            if max(n["t0"] - E["pre_roll"], words[n["i"] - 1]["t1"] + 0.03) <= k["t1"] + E["post_roll"] + 0.02:
                aside |= hand_words & set(range(k["i"] + 1, n["i"]))
        aside -= {i for i in aside if quotes.of_word.get(i) in prohibit}  # nothing of a private line is heard for that
        protect_joins(pieces, words, kept, sent_of, removed, protected, env, ing["fps"], gap, scenes, short_breaths, over, aside)
        tighten_joins(pieces, words, kept, sent_of, removed, env, ing["fps"], E)
        playing = {i for i, sid in sent_of.items() if sid in kept and i not in removed}
        single_words.hold_min_piece(pieces, words, playing, env, ing["fps"], E["min_piece"], scenes)
        for b in short_breaths:
            kind = b.get("kind", "breath")
            said = quotes.near(b["word"], b["t"])
            if kind == "breath":
                what, chosen = "short breath", b["breath_s"]
                why = (
                    f"after {said} at {b['t']:.2f}s only {b['breath_s']:.2f}s of the {b['wanted_s']:.2f}s breath "
                    "fits before the next phrase (discarded speech or a scene cut fills the rest); kept the adjacent phrase"
                )
            elif kind == "untrim":
                back = "(private)" if any(quotes.at(i, "") == "(private)" for i in b["untrimmed"]) else f"'{b['kept']}'"
                what, chosen = "kept trim", back.strip("'")
                why = (
                    f"the release of {said} at {b['t']:.2f}s has no room before the removed {back}: "
                    "kept those words so the ending stays whole"
                )
                for t in found:
                    if t["action"] == "cut" and any(t["w0"] <= k <= t["w1"] for k in b["untrimmed"]):
                        t["action"], t["why"] = "keep", "tight"
            elif b["release_s"] < 0:
                what, chosen = "overlapping speech", b["release_s"]
                why = f"cut {-chosen:.3f}s before the aligned end of {said} at {b['t']:.2f}s"
            else:
                what, chosen = "short release", b["release_s"]
                why = f"the release of {said} at {b['t']:.2f}s keeps {b['release_s']:.2f}s of {b['wanted_s']:.2f}s"
                why += (
                    "; the next piece starts later to make room for the word's ending"
                    if kind == "start"
                    else " (discarded speech or a scene cut follows)"
                )
            warn_edges.append(f"{what} {why}")
            ctx.events.decided(what, why, chosen=chosen, rejected=["fail the cut"], confidence=1.0)
    out_fps = float(ctx.p("render.fps", 0) or 0) or float(ing["fps"])  # frame indices at the output rate
    if choice is not None and pieces:
        kept_moments = [[float(s["t0"]), float(s["t1"])] for s in sents if s["id"] in keep_ids]
        laid, note = beat_cuts(ctx, choice, pieces, words, kept_moments, out_fps)
        if laid is not None:
            pieces = [dict(p, sids=[]) for p in laid]
        if note:
            warn_edges.append(note)
    by_hand = any(ed.get(k) for k in spanlib.FIELDS)
    if board is not None or eng == "words":
        pass  # below, once every part is in its place
    elif by_hand:  # what a person left out or put in, last: nothing else in the edit moves
        changed = spanlib.apply(pieces, ed, float(ing["fps"]), float(ing["duration"]))
        changed = privacy.without_spans(changed, sorted([*frame_drops, *avoid]))
        if joins:
            changed = highlights.split_at_joins(changed, joins, float(ing["fps"]))
        if [(p["src0"], p["src1"]) for p in changed] != [(p["src0"], p["src1"]) for p in pieces]:
            pieces = changed
            if note := off_the_beat(ctx):
                warn_edges.append(note)
    E["frame"] = 1.0 / max(float(ing["fps"]), out_fps)
    if reorder and pieces:
        pieces = assemble_script(pieces, kept_words, sent_of, order, ing["fps"])
        if env is not None:
            # The new head and tail cannot grow into another selected take.
            bounds = [(p["src0"], p["src1"]) for p in pieces]
            edge_info = fit_edges(forbidden + bounds)
            snap(sorted(pieces, key=lambda p: p["src0"]), ing["fps"], ing["duration"])
            pieces = privacy.without_spans(pieces, frame_drops)
    loud_out: list[dict] = []

    # no part put in plays a wait in a sentence that is out, or a word that has no length
    speech = [*words, *({"i": -1, "t0": a, "t1": b} for a, b in gone_spans(every, words, lambda i: i in hand_words, pad=0.0))]

    def does_not_play(i: int) -> bool:
        """Whether word ``i`` is out for any reason but that it is the hint over a loud moment, which plays without it."""
        if i in asked_out or i in removed:
            return True
        return sent_of.get(i) not in kept and quotes.of_word.get(i) not in unsaid - by_person

    def stood_there(w: dict) -> bool:
        """Whether a word holds the loud moment beside it: it plays, or did until a person said that nobody said it."""
        return sent_of.get(w["i"]) in kept or quotes.of_word.get(w["i"]) in turned_down

    if board is None and eng == "words" and pieces:
        fps = float(ing["fps"])
        if hear_loud and voice is not None:
            pieces, loud_out, notes = add_loud_moments(
                pieces, voice, detected.words, stood_there, frame_drops, avoid, fps, moments,
                around=[w for s in every if s["id"] not in unsaid for w in words[s["w0"] : s["w1"] + 1]],
                gone=gone_spans(every, words, does_not_play),
            )  # fmt: skip
            warn_edges += notes
        if by_hand:
            pieces, notes, _ = spanlib.beside_words(pieces, speech, ed, fps, [*frame_drops, *avoid], BY_HAND)
            for p in pieces:
                p["src1"] = min(p["src1"], float(ing["duration"]))
            warn_edges += notes
    if board is not None and board.silent:
        ends = [p["src0"] for p in pieces[:1] + pieces[-1:]]
        shy = [m for m in loud_at if any(near_private(m, d) for d in frame_drops)]
        hand_out = gone_spans(every, words, lambda i: i in hand_words)
        pieces = board.with_silent(pieces, words, [*frame_drops, *avoid, *shy, *hand_out], privacy.without_spans)
        snap(sorted(pieces, key=lambda p: p["src0"]), ing["fps"], ing["duration"])
        if ends != [p["src0"] for p in pieces[:1] + pieces[-1:]]:
            edge_info = {}  # the video starts or ends on a picture without a voice: there is no first or last word to frame
    if board is not None and by_hand:  # what a person did in Review comes before the storyboard
        ends = [p["src0"] for p in pieces[:1] + pieces[-1:]]
        pieces, note = board.by_hand(pieces, speech, ed, float(ing["fps"]), [*frame_drops, *avoid], BY_HAND)
        for p in pieces:
            p["src1"] = min(p["src1"], float(ing["duration"]))
        if note:
            warn_edges.append(note)
        if ends != [p["src0"] for p in pieces[:1] + pieces[-1:]]:
            edge_info = {}
    if board is not None and board.silent:
        board.taken = [*board.taken, *map(list, hand_out)]  # so its part says who left it out
    taken: list[dict] = []
    if asked_out and pieces:  # a word a person took out comes before everything the cut decided, so it goes last
        were = {(p["src0"], p["src1"]) for p in pieces}
        pieces, taken = take_words_out(
            pieces,
            words,
            asked_out - at_the_ends,
            {i for i, sid in sent_of.items() if sid in kept and i not in removed},
            voice,
            env,
            ing,
            eng,
        )
        removed |= asked_out
        touched = {k for k, p in enumerate(pieces) if (p["src0"], p["src1"]) not in were}
        if eng == "words" and env is not None:
            playing = {i for i, sid in sent_of.items() if sid in kept and i not in removed}
            single_words.hold_min_piece(pieces, words, playing, env, ing["fps"], E["min_piece"], scenes, only=touched)
        warn_edges += [
            WORD_CUT + said
            for d in taken
            if (said := wordlib.note(d, {k: words[k] | {"w": quotes.at(k, words[k]["w"]).strip("'")} for k in d["out"]}))
        ]
    lang, own = str(ctx.p("transcribe.language", "en")), list(ctx.p("cut.filler_words") or [])
    in_quotes = lambda text: text if text == "(private)" else f'"{text[1:-1]}"'  # noqa: E731
    lost = [
        (words[k]["t0"], quotes.at(k, words[k]["w"].strip(",.…")))
        for k in trimlib.lost_negations(words, removed - asked_out, lang, own)
    ]
    warn_edges += [
        f"{WORD_CUT}{in_quotes(said)} at {t:.2f}s was taken for a broken-off word; without it the sentence "
        "can say the opposite. Listen there; edits.json keep_trims keeps it (work/trims.json lists the anchor)"
        for t, said in sorted(lost)
    ]
    if no_word:
        warn_edges.append(f"{WORD_CUT}no word is found at {', '.join(no_word)} (edits.json cut_words): take it out again")
    hand_spans = [(d["cut0"], d["cut1"]) for d in taken if "cut0" in d]
    if board is not None:
        for p in pieces:
            if not p.get("sids") and is_loud(p, loud_at):
                p["loud"] = True
        pieces = place(pieces, out_fps)
        shots = [*scene_starts(ctx), *clip_joins(ing)]
        if note := board_beats(ctx, board, pieces, words, [*frame_drops, *avoid], shots, out_fps, float(ing["duration"])):
            warn_edges.append(note)
    pieces = place(pieces, out_fps)  # no piece with zero output frames
    ends = {
        "env": env, "floor": floor, "scenes": scene_starts(ctx), "fps": float(ing["fps"]), "out_fps": out_fps,
        "duration": float(ing["duration"]), "keep_out": [*frame_drops, *hand_spans, *spanlib.seconds(ed, "cut_spans")],
        "sound": (lambda a, b: (voice[0][max(0, int(a * voice[1])) : int(b * voice[1])], voice[1])) if voice else None,
    }  # fmt: skip
    heard_now = {i for i, sid in sent_of.items() if sid in kept and i not in removed}  # ``kept`` changes its meaning below
    plays = lambda w: w["i"] in heard_now  # noqa: E731
    salience = jload(ctx.w("salience.json")) if ctx.w("salience.json").exists() else None
    held_ends = []
    if eng == "words" and env is not None:
        behind = before_intro(ctx, words, sents, pieces, out_fps, salience, env)
        held_ends = word_over_scene.mend(pieces, quotes.shown(words), plays, **ends, final=False, apart=behind)
    if held_ends:
        if edge_info and held_ends[-1]["piece"] == len(pieces) - 1:  # the tail beat starts where the last word is heard to end
            heard_end = held_ends[-1]["t"] + held_ends[-1]["over_s"]
            edge_info |= {"last_word_t1": max(float(edge_info["last_word_t1"]), round(heard_end, 3)), "scene_follows": True}
        pieces = place(pieces, out_fps)
    if not pieces:
        if persisted and prohibit:
            # An empty EDL cannot be published. Reconcile stale drops here so scan can run on a valid edit.
            from .scan import transcript_hits  # noqa: PLC0415

            cutting = ctx.p("scan.enabled", True) and ctx.p("scan.on_hit", "fail") == "cut"
            current = set(transcript_hits(ctx, sents)) if cutting else set()
            if current != prohibit:
                return build_edl(ctx, extra_cut, _degraded, _selector, current, extra_why)
        if board is not None and (votes := turned_down & by_person):
            note = "Kept the approved edit because removing those words would leave nothing to play."
            return build_edl(ctx, extra_cut, (*_degraded, note), _selector, prohibit, extra_why, votes)
        if eng == "words" and board is None and not_said and not sids <= (extra_cut or set()):
            # all that is left are hesitations, which the cut takes out: nothing said plays
            return build_edl(ctx, set(sids), _degraded, _selector, prohibit, extra_why)
        raise StageFailed(
            "the edit is empty (everything was cut or shorter than one frame); check edits.json, [retakes] and the transcript",
            detail="The current cuts leave no video to play. Keep a longer section.",
        )
    total = pieces[-1]["out1"]
    details: list[str] = []
    if eng == "words":
        spans = [(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"] + hand_spans
        near_cuts = wordlib.heard(words, taken)
        heard = voiced_words(pieces, near_cuts, scenes, env, floor, E["frame"]) if env is not None else near_cuts
        for w, now in zip(words, near_cuts, strict=True):
            if now["t1"] < w["t1"]:
                for p in pieces:
                    if p["src0"] <= w["t0"] < p["src1"]:
                        p.setdefault("word_ends", []).append([w["t0"], w["t1"], now["t1"]])
        for k, original in original_ends.items():
            for p in pieces:
                if p["src0"] <= words[k]["t0"] < p["src1"]:
                    p.setdefault("word_ends", []).append([words[k]["t0"], original, heard[k]["t1"]])
        rej, warn = validate(pieces, heard, kept, sents, E, removed, spans, details=details, by_hand=asked_out, say=quotes.word)
        conflicts = _word_conflicts(pieces, heard, kept, sent_of, removed, E["frame"], quotes.word)
        if not rej:
            warn.extend(CUT_REPAIR + reason for _, reason in conflicts)
            # A verified scene correction changes the visible transcript boundary too.
            for w, actual in zip(words, heard, strict=True):
                if actual["t1"] < near_cuts[w["i"]]["t1"] and sent_of.get(w["i"]) in kept and w["i"] not in removed:
                    warn.append(
                        f"{CUT_REPAIR}ended {quotes.word(w)} at the scene cut at {actual['t1']:.3f}s "
                        f"before its aligned end at {w['t1']:.2f}s because the voice had stopped"
                    )
        elif not use_selector:
            # Each retry removes at least one whole sentence and preserves explicit keeps and scan drops.
            gone = {sid: f"{CUT_REPAIR}dropped sentence {sid}: {reason}" for sid, reason in conflicts if sid not in keep_ids}
            # a lone "uh" beside a line that is out stays, but not when the cut fails on its trim or in the middle of it
            with_words = {sent_of[i] for i in sent_of.keys() - removed}
            at = [t for p in pieces for t in (p["src0"], p["src1"])]
            halved = {sent_of.get(w["i"]) for w in words if any(w["t0"] + 0.03 < t < w["t1"] - 0.03 for t in at)}
            only_uh = {s["id"] for s in sents if all(trimlib.is_filler(w["w"], lang) for w in words[s["w0"] : s["w1"] + 1])}
            gone |= {
                sid: f"{CUT_REPAIR}dropped sentence {sid}: there is no clean cut around its only word"
                for sid in ((kept - with_words) | (kept & halved & only_uh)) - keep_ids
            }
            if not_said and board is None and not kept & with_words and not sids <= (extra_cut or set()):
                return build_edl(ctx, set(sids), _degraded, _selector, prohibit, extra_why)  # nothing said plays
            if gone and kept - gone.keys():
                said = "there is no clean cut around the words"
                extra_why = {**(extra_why or {}), said: (extra_why or {}).get(said, set()) | gone.keys()}
                return build_edl(
                    ctx, (extra_cut or set()) | gone.keys(), (*_degraded, *gone.values()), _selector, prohibit, extra_why
                )
        if ctx.w("transcribe.json").exists():
            record = read_artifact(ctx.w("transcribe.json"), "transcribe")
            seen = pins.shown_without_words(ctx, pins.places(ing)) if board is not None else []
            check_missing_speech(record.get("speech_gaps", []), pieces, words, seen)
    else:
        rej, warn = [], []
        for p in pieces:
            p["sids"] = [s["id"] for s in sents if s["t0"] < p["src1"] and s["t1"] > p["src0"] and s["id"] not in nobody]
        kept = {sid for p in pieces for sid in p["sids"]}
        cut = sids - kept
    cold = None
    note = None
    if eng == "words" and env is not None and not rej:
        cut_spans = [(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"] + hand_spans
        pieces, cold, head, note = lift_cold_open(
            ctx, pieces, wordlib.heard(words, taken), sents, kept, removed, cut_spans, E, ed.get("cold_open"),
            env=env, floor=floor, duration=ing["duration"], fps=ing["fps"], out_fps=out_fps, scenes=scenes, board=board,
            keep_out=ends["keep_out"], sound=ends["sound"], quotes=quotes,
        )  # fmt: skip
        edge_info.update(head if edge_info else {})
        total = pieces[-1]["out1"]
        if note:
            warn_edges.append(note)
    edge_info = edgelib.edge_report(pieces, edge_info, ing["duration"]) if edge_info else {}
    if edge_info:
        last_kept = max(kept) if kept else None
        if (frag["end"] is not None and frag["end"] in keep_ids) or (last_kept is not None and last_kept in keep_ids):
            edge_info["override"] = True  # the user confirmed the ending (edits.json keep, or feedback restoring a trimmed one)
        if ended_by_hand or (last_kept is not None and (last_kept == asked_ending or any(x > last_kept for x in turned_down))):
            edge_info["override"] = True  # they took out the last word themselves
        edge_info["start_open"] = frag["start"] is not None and cold is None  # a cold open starts later in the take
        edge_info["start_keep"] = edge_info["start_open"] and frag["start"] in keep_ids
        if board is not None:  # the first and the last word were approved
            edge_info |= {"override": True, "start_keep": edge_info["start_open"]}
        elif eng == "words":  # a stretch without words may open or end the video, by its sound or because a person says so
            edge_info["start_free"] = not pieces[0].get("sids")
            edge_info["end_free"] = not pieces[-1].get("sids")
            if edge_info["end_free"]:
                k = max(i for i, p in enumerate(pieces) if p.get("sids"))
                edge_info["tail_s"] = round(total - pieces[k]["out1"] + pieces[k]["src1"] - edge_info["last_word_t1"], 3)
            if any(b > edge_info["last_word_t1"] and pieces[-1]["src1"] <= a + 0.1 for a, b in spanlib.seconds(ed, "cut_spans")):
                edge_info["override"] = True  # they took out what came after the last word: it ends there because they said so
    # one whose words the cut took out (a lone "uh") does not play: nothing to ask about
    heard_sids = {sent_of.get(i) for i in sent_of.keys() - removed} & (kept - keep_ids)
    unsure = [{"sid": sid, "why": why} for sid, why in ask.items() if board is None and sid in heard_sids]
    if unsure:
        say_unsure(ctx, sents, unsure)
        warn_edges += [
            f"review sentence{'s' if len(ids) > 1 else ''} {', '.join(map(str, ids))}: {why} (kept; if nobody says it, "
            f"cut it with edits.json cut: [{', '.join(map(str, ids))}])"
            for why in dict.fromkeys(ask.values())
            if (ids := [u["sid"] for u in unsure if u["why"] == why])
        ]
    loud_out, notes = say_loud(ctx, pieces, loud_out, ed)
    warn += warn_edges + notes + list(_degraded)
    if board is not None and eng == "words":  # back from rows to the sentences they are of
        for p in pieces:
            p["sids"] = list(dict.fromkeys(board.real.get(x, x) for x in p["sids"]))
        kept = {board.real[x] for x in kept}
        cut = sids - kept
    restricted = privacy.restricted(ctx, prohibit) if ctx.p("render.export_timeline", True) else None
    if restricted:
        warn.append(f"no editable-timeline export: the project is restricted ({restricted}); {privacy.EXPORT_FIX}")
    if edge_info and edge_info["lead_s"] < lead_in - 0.05:
        warn.append(
            f"lead-in beat {edge_info['lead_s']:.2f}s, under cut.lead_in {lead_in}s: the source has no room before the first word"
        )
    if edge_info and edge_info["tail_s"] < tail_beat - 0.05:
        warn.append(f"tail beat {edge_info['tail_s']:.2f}s, under cut.tail {tail_beat}s: the source ends or speech follows")
    intro = None
    intro_file = str(ctx.p("render.intro") or "")
    if ctx.p("intro.place", "after_hook") == "after_hook" and intro_file:
        intro_frames = intro_clip_frames(intro_file, out_fps)
        if cold is not None:
            pieces, intro = after_cold_open(pieces, cold, out_fps, intro_frames)
        else:
            pieces, intro = place_intro(
                words, sents, pieces, out_fps, intro_frames, requested="after_hook", salience=salience, energy=env
            )
        total = max(p["out1"] for p in pieces)
        ctx.events.decided(
            "intro placement",
            intro["reason"],
            chosen=intro["place"],
            decision_id=intro.get("id"),
            rejected=["start"] if intro["place"] == "after_hook" else ["after_hook"],
            confidence=1.0,
        )
    if board is not None and board.chapters:
        plan = {**plan, "chapters": board.chapter_rows(words)}
    silent_words = removed | asked_out

    def told(s: dict, plays: bool) -> str:
        return " ".join(w["w"] for w in words[s["w0"] : s["w1"] + 1] if (w["i"] in silent_words) is not plays)

    by_hand_named = plan.get("source") == "edits.json" or bool(board is not None and board.chapters)
    chs, ch_probs = (
        chapters_out(plan, pieces, every, kept, total, ctx, quotes.all_private(), by_hand_named, told)
        if plan.get("chapters")
        else ([], [])
    )
    if ch_probs:
        warn.append("chapters dropped: " + "; ".join(ch_probs))
    if eng == "words" and env is not None:
        held_ends += word_over_scene.mend(pieces, quotes.shown(words), plays, **ends, final=True)
        warn = [w for w in warn if not any(says_word_lost(w, e) for e in held_ends)]
        for e in held_ends:
            warn.append(f"{CUT_REPAIR}{e['why']}")
            did = decision_key("split", ["word", ms(e["t"])])
            decisions.record(ctx.work, {"id": did, "stage": "cut", "kind": "word_end", "reason": e["why"], **e})
            ctx.events.decided("word end", e["why"], chosen=e["how"], decision_id=did, rejected=["end on the scene cut"])
    split_rows: list[dict] = []
    split_mode = str(ctx.p("cut.split_edits", "off"))
    if split_mode != "off" and eng == "words" and env is not None:
        private = [*frame_drops, *avoid, *((float(b["t0"]), float(b["t1"])) for b in redact_boxes(ctx))]
        # what the approved storyboard leaves out, a person left out too
        away = asked_out if board is None else {w["i"] for w in words} - heard_now
        private += taken_out_by_hand(ed, every, words, away, hand_spans, float(ing["fps"]))
        starts = {int(c["id"]) for c in chs if c.get("id") is not None}
        split_rows = split_edits.plan(
            pieces, words, plays, every, env, floor, out_fps, split_mode, sight_of(ctx, ing), duration=float(ing["duration"]),
            scenes=scenes, blocked=private, chapters=starts, straight=set(ctx.p("cut.straight_joins") or ()),
        )  # fmt: skip
        for row in split_rows:
            if "id" in row:
                decisions.record(ctx.work, {**row, "stage": "cut", "kind": "split", "join": row["kind"]})
                ctx.events.decided(f"join at {row['out']:.2f} s", row["reason"], chosen=row["kind"], decision_id=row["id"],
                                   rejected=[x for x in ("J", "L", "straight") if x != row["kind"]])  # fmt: skip
        if (
            split_rows
            and all(r["kind"] == "straight" for r in split_rows)
            and any("nobody can tell" in r["reason"] for r in split_rows)
        ):
            lacks = sync_probe.no_mouth() or "it does not show clearly beside the cuts"
            warn.append(f"cut.split_edits: every join stays straight, because nobody could look at the speaker's mouth: {lacks}")
    hold_foreign_shots(ctx, pieces, out_fps, video_offset_s(ing, "main"))
    for p in pieces:
        p.pop("over", None)
    if choice is not None:
        say_why(
            ctx,
            choice,
            pieces,
            [[float(s["t0"]), float(s["t1"])] for s in sents if s["id"] in keep_ids],
            spanlib.seconds(ed, "keep_spans"),
        )
    flashes = [a for a, b in damage.take_spans(damaged_rushes(ctx).get("cam")) if b - a <= damage.HOLD_S + 1e-6]
    if flashes := [t for t in flashes if any(p["src0"] <= t < p["src1"] for p in pieces)]:
        warn.append(
            f"the camera file has damaged frames the edit may show at {', '.join(f'{t:.2f}s' for t in flashes)}; "
            "cut the sentence there or cover it with B-roll"
        )
    edl = {
        "schema": "rushes.edl/2",
        "engine": eng,
        "fps": ing["fps"],
        "out_fps": out_fps,
        "source": ing["main"],
        "pieces": pieces,
        "runtime": total,
        "source_duration": ing["duration"],
        "cut_sentences": sorted(cut),
        "kept_sentences": sorted(kept),
        "chapters": chs,
        "topic": plan.get("topic", ""),
        "reject": rej,
        "warnings": warn,
    }
    if split_rows:
        edl["joins"] = split_rows
    if edge_info:
        fade = float(ctx.p("cut.edge_fade", 0.0))
        hands_off = not bool(ctx.p("review.signoff", False))
        allow_pad = bool(ctx.p("cut.lead_pad", True)) or hands_off
        edl["edges"] = edge_info
        edl["lead_s"], edl["tail_s"] = edge_info["lead_s"], edge_info["tail_s"]
        # The finished voice needs a quiet head even when the requested beat is shorter.
        # At the recording boundary there is no earlier sound to recover. Extend only the held picture.
        if allow_pad and pieces[0]["src0"] == 0 and not edge_info.get("start_open"):
            lead_in = max(lead_in, edgelib.BUS_HEAD_S, edge_info["lead_s"] + edge_heal.get("head_pad_s", 0.0))
        short_lead, short_tail = edge_info["lead_s"] < lead_in - 1e-6, edge_info["tail_s"] < tail_beat - 1e-6
        pad = math.ceil((lead_in - edge_info["lead_s"]) * out_fps - 1e-6) / out_fps if short_lead and allow_pad else 0.0
        prefix_intro = (
            intro_file if intro is None or intro.get("place") != "after_hook" else None
        )  # an after-hook sting is in the timeline
        intro_s, outro_s = planned_bumpers(prefix_intro, ctx.p("render.outro"), out_fps)
        pad = 0.0 if intro_s else pad  # the render joins the user's intro instead of holding a picture
        edl["lead_pad_s"] = round(pad, 4)  # the render holds the first picture this long in front of the edit
        edl["master_offset_s"] = round(intro_s or pad, 4)  # everything the master carries in front of the edit
        clean_fade = max(3.0 / out_fps, min(0.12, fade or 0.12)) if edge_info.get("needs_fade_in") else 0.0
        edl["fade_in_s"] = clean_fade or (fade if fade and short_lead and not pad else 0.0)
        tail_pad = (
            math.ceil((tail_beat - edge_info["tail_s"]) * out_fps - 1e-6) / out_fps
            if allow_pad
            and (
                edge_info["tail_s"] < min_tail
                or ((edge_info.get("voice_follows") or edge_info.get("scene_follows")) and short_tail)
            )
            else 0.0
        )
        card_s = end_card_hold(ctx, None if board is None else board.end_card)
        if card_s:
            # the end card starts after the last word's tail beat and holds at least hold.min. Its hold is reserved
            # even when cut.lead_pad is off on a signed-off edit: that turns off holding the picture to stretch the
            # edit's own beats, not the time a configured card needs (without it graphics would pull the card back
            # over the speech to fit hold.min)
            beat, said_s = (0.0, 0.0) if edge_info.get("end_free") else (tail_beat, edge_info["tail_s"])  # after a loud moment
            short = beat + card_s - said_s
            tail_pad = max(tail_pad, math.ceil(short * out_fps - 1e-6) / out_fps if short > 1e-6 else 0.0)
        if card_s:
            edl["end_card_at"] = round(total - said_s + beat, 4)  # output time the end card may start
        edl["tail_pad_s"] = round(tail_pad, 4)  # the render holds the last picture this long after the edit
        # a picture that goes black while the loud thing still goes on looks like a fault: the sound alone fades there
        ends_loud, stops = bool(pieces[-1].get("loud")), float(pieces[-1]["src1"])
        goes_on = any(x < stops < y for x, y in loud_at)
        fades = fade and (short_tail or ends_loud) and not (tail_pad or goes_on)  # a tail pad holds the picture
        edl["fade_out_s"] = fade if fades else 0.0
        edl["master_tail_s"] = round(outro_s + tail_pad, 4)  # everything the master carries after the edit
    else:
        prefix_intro = (
            intro_file if intro is None or intro.get("place") != "after_hook" else None
        )  # an after-hook sting is in the timeline
        intro_s, outro_s = planned_bumpers(prefix_intro, ctx.p("render.outro"), out_fps)
        if intro_s or outro_s:
            edl["master_offset_s"], edl["master_tail_s"] = intro_s, outro_s
        if eng == "highlights" and (fade := float(ctx.p("cut.edge_fade", 0.0))):
            edl["fade_in_s"] = edl["fade_out_s"] = fade  # shots start and end mid-action: fade up from and down to black
    if intro is not None:
        edl["intro"] = intro
    if cold is not None:
        edl["cold_open"] = cold
    if scan_dropped := sorted(prohibit & {s["id"] for s in sents}):
        edl["scan_dropped"] = scan_dropped  # the scan rebuilds when its drops differ from these
    left_out = set(removed)  # word-level trims (work/trims.json) ...
    left_out |= {i for s in every if s["id"] in nobody for i in range(s["w0"], s["w1"] + 1)}  # no caption shows them
    if edge_info and pieces:
        out = kept if board is None else {r["id"] for r in sents if r["id"] not in (extra_cut or ())}
        after = [w for w in words if sent_of.get(w["i"]) not in out]  # ... and cut words timed inside the silent tail
        left_out |= edgelib.silent_words(pieces[-1], edge_info, after, env, floor)
    if board is not None:  # words of a kept sentence the storyboard leaves out
        left_out |= {i for i, sid in board.of_word.items() if (not board.rows or sid in kept) and i not in board.kept_words}
    whole_parts = [(float(s["t0"]), float(s["t1"])) for s in sents if s["id"] in keep_ids] if eng != "words" else []
    if board is not None:  # stretches without words that the approved storyboard plays
        whole_parts += [(float(a), float(b)) for _, part in board.silent for a, b in part["spans"]]
    whole_parts += spanlib.seconds(ed, "keep_spans")  # and the ones put in in Review
    E["lead_in"] = lead_in
    loud = [(p["src0"], p["src1"]) for p in pieces if p.get("loud")]
    plan_rows = pauses.planned(
        ctx, pieces, words, sents, left_out, E, eng, asked=whole_parts, loud=loud, sting=pauses.sting_span(edl)
    )
    if plan_rows:
        edl["pauses"] = plan_rows  # what the last check measures the finished video against
    if said := {
        str(sid): why
        for sid, why in (
            dict.fromkeys(nobody - prohibit, "no_voice")
            | dict.fromkeys(on_black - prohibit, loud_moments.BLACK)
            | dict.fromkeys(said_out, wordlib.WORDS_GONE)
            | left_over
        ).items()
        if sid in cut
    }:
        edl["cut_reasons"] = said
    if loud_out:
        edl["left_out"] = loud_out
    if unsure:
        edl["unsure"] = unsure
    if private := sorted(quotes.all_private()):
        edl["private"] = private
    if left_out:
        edl["trimmed_words"] = sorted(left_out)  # captions leave these words out
    clean = ctx.p("captions.clean_repeats", False)
    protected = {i for i, sid in sent_of.items() if sid in keep_ids}
    dropped = trimlib.caption_only(found, words, clean_repeats=clean, protected=protected, lang=lang)
    veto = {k for t in found if t.get("why") == "veto" for k in range(t["w0"], t["w1"] + 1)}  # a person keeps these
    nots = trimlib.lost_negations(words, set(range(len(words))), lang, own)  # a "not-" that is heard is written, ...
    veto |= nots | {k for t in found if t["w1"] in nots for k in range(t["w0"], t["w1"] + 1)}  # ... with what led into it
    if clean:
        half = trimlib.broken_words(words, lang, own, guess=True) - protected - veto
        dropped |= half - (board.sure if board is not None else set())  # what the storyboard shows is written
    if board is not None:  # a broken-off word the storyboard leaves out is in no caption, also where no clean cut was possible
        half = trimlib.broken_words(words, lang, own, unsure=True) - protected - veto
        dropped |= (half & board.kept_words) - board.sure
    dropped.difference_update(removed)
    if dropped:
        edl["caption_dropped_words"] = sorted(dropped)
    whole = sent_of if board is None else board.of_word  # ``kept`` names sentences again, not the storyboard's rows
    if eng == "words" and (stray := stray_words(pieces, words, kept, whole) - left_out):
        edl["stray_words"] = sorted(stray)  # heard at the edge of a piece, never written
    write_artifact(ctx.w("edl.json"), "edl", edl)
    if board is not None:
        board.record(ctx, words, edl, removed, note, quotes.all_private())
    else:
        pins.record(ctx, "cut", [])
    for t in found:  # what the cut left in and a person took out is out
        got = next((d for d in taken if "cut0" in d and set(range(t["w0"], t["w1"] + 1)) <= set(d["out"])), None)
        if got and t["action"] == "keep":
            t |= {"action": "cut", "why": None, "cut0": got["cut0"], "cut1": got["cut1"]}
    joins = trim_joins(pieces, [(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"] + hand_spans)
    share = aligned_share(words)
    playing = [i for i, sid in sent_of.items() if sid in kept and i not in removed]
    tight = wordlib.run_together(env, edgelib.HOP, words, playing) if env is not None else []
    hand = hand_rows(by_word, taken, words)
    write_trims(ctx, found, timing, joins, unmatched, share, hand=hand, no_word=no_word, tight=tight)
    for t in found:
        if t["action"] == "cut" and "explanation" in t:
            shown = [quotes.at(k, words[k]["w"]).strip("'") for k in range(t["w0"], t["w1"] + 1)]
            ctx.events.decided("word trim", t["explanation"], chosen=shown, decision_id=t["id"])
    log(
        f"cut ({eng}): {len(pieces)} pieces, {ing['duration']:.1f}s -> {total:.1f}s, {len(cut)} sentences cut, "
        f"{len(chs)} chapters"
        + (f", {sum(t['action'] == 'cut' for t in found)} of {len(found)} word-level trims cut ({joins} joins)" if found else "")
        + (f", {share:.0%} of words aligned" if share is not None else "")
        + (f"; warnings: {warn}" if warn else "")
    )
    bad = {int(x) for r_ in rej for x in PARTLY_KEPT.findall(r_)}
    if bad and eng == "words" and env is not None and len(_degraded) < 5:
        # a sentence the validator cannot keep whole goes only when there is no sound under it (verified missing audio);
        # the cut is retried until nothing new fails. A sentence edits.json keeps, or with sound, fails the run.
        gone = edgelib.absolutely_silent(sents, bad - keep_ids, env)
        if gone:
            log(f"cut: sentences {sorted(gone)} have no sound under them and are only partly kept; dropping them")
            return build_edl(
                ctx,
                (extra_cut or set()) | gone,
                (*_degraded, f"dropped sentences {sorted(gone)}: no sound under them (only partly kept)"),
                _selector,
                prohibit,
                {**(extra_why or {}), "there is no sound under the words": gone},
            )
    if rej and use_selector:  # INV-49: the selector never fails a cut; the baseline is restored and the reason kept
        log("cut: the earned-value selection does not validate; restoring the baseline cut: " + "; ".join(rej[:3]))
        return build_edl(
            ctx, extra_cut, (*_degraded, "earned-value selection rejected by the validator: baseline kept"), False, prohibit
        )
    if rej:
        raise StageFailed(
            "EDL rejected by the validator:\n  " + "\n  ".join(rej),
            title="Rushes could not finish the cut",
            detail=details[0] if details else "",
            reportable=True,
            fix=reject_fix(rej[0]),
        )
    if ctx.p("render.export_timeline", True) and not restricted:  # only a validated, unrestricted EDL is exported
        off = master_offset_s(edl)
        if not write_otio(pieces, out_fps, ing["main"], ctx.o("timeline.otio"), intro, intro_file, off):
            write_cmx_edl(pieces, out_fps, Path(ing["main"]).name, ctx.o("timeline.edl"), intro, intro_file, off)
    return edl


def _beat_wanted(ctx: Ctx) -> bool:
    """Whether the cut chooses the music: only then does a changed track make a new cut."""
    return ctx.p("cut.engine", "words") == "highlights" and ctx.p("cut.on_beat", "off") != "off"


def music_unread(ctx: Ctx | None, key: str) -> bool:
    """Whether ``key`` is a setting of the music that this take's cut does not use, as in most takes (``ctx`` None)."""
    music = any(key == p or key.startswith(p + ".") for p in soundrun.MUSIC_READS)
    return music and (ctx is None or not _beat_wanted(ctx))


def _cut_key_values(ctx: Ctx, values: dict) -> dict:
    """The music's keys count only when the cuts are laid on it (``music_unread``). ``render.export_timeline = "layered"`` is the render's (it writes the layered timeline after the master); the
    cut exports its own timeline either way, so layered keys the cut as true does."""
    values = soundrun.mood_key({k: v for k, v in values.items() if not music_unread(ctx, k)})
    split = values.get("cut.split_edits", "off") != "off"
    if not split:  # ids that change nothing then
        values = {k: v for k, v in values.items() if k not in ("cut.split_edits", "cut.straight_joins")}
    else:  # with the means to look at a mouth more joins may be split
        values = {**values, "mouth": sync_probe.no_mouth() is None}
    if values.get("render.export_timeline") == "layered":
        return {**values, "render.export_timeline": True}
    return values


def _cut_inputs(ctx: Ctx) -> list[Path]:
    files = [
        ctx.w(f)
        for f in (
            "ingest.json",
            "words.json",
            "sentences.json",
            "flags.json",
            "plan.json",
            "analysis.json",
            "transcribe.json",
            "voice.wav",
            "qa-heal.json",
        )
    ]
    files += [ctx.w("salience.json"), ctx.take / "edits.json"]
    if _beat_wanted(ctx):
        files += soundrun.library_files(ctx, ("music",), "cut")
    if ctx.p("intro.place", "after_hook") == "after_hook" and ctx.p("render.intro"):
        files.append(Path(str(ctx.p("render.intro"))).expanduser())
    elif ctx.p("render.intro"):  # joined in front: its length is the master offset
        files.append(Path(str(ctx.p("render.intro"))).expanduser())
    if ctx.p("render.outro"):
        files.append(Path(str(ctx.p("render.outro"))).expanduser())
    return files


def end_card_hold(ctx: Ctx, approved: bool | None = None) -> float:
    """Seconds a configured end card (``graphics.end_card``) needs after the speech: its template's ``hold.min``, or a
    YouTube end screen's ``hold`` (5-20 s, ``graphics.end_screen``); 0 when graphics are off or neither is configured. The cut keeps that much master after the last word's tail beat.
    ``approved``: whether the approved storyboard ends on a card (None: there is none, the profile decides)."""
    if not ctx.p("graphics.enabled", False) and not approved:
        return 0.0
    es = ctx.p("graphics.end_screen") or {}
    if str(es.get("layout") or "none") != "none":  # a YouTube end screen (#273) takes the end card's place: its hold
        return min(END_SCREEN_MAX_S, max(END_SCREEN_MIN_S, float(es.get("hold") or 12.0)))
    ec = ctx.p("graphics.end_card") or {}
    if not (ec.get("template") and ec.get("title")) and not approved or approved is False:
        return 0.0
    try:
        spec = load_spec(resolve_template(str(ec.get("template") or f"end-card/{ctx.p('graphics.style', 'clean') or 'clean'}")))
    except RushesError:
        return 0.0  # the graphics stage reports the bad template
    return max(0.0, float((spec.get("hold") or {}).get("min", 1.0)))


@stage(
    "cut",
    edits=("cut", "keep", "keep_trims", "cut_words", "cut_spans", "keep_spans", "cold_open", "redact?"),
    version=14,
    reads=[
        "cut",
        "scan.enabled",
        "scan.on_hit",
        "scan.words",
        "scan.pii",
        "scan.secrets",
        "captions.clean_repeats",
        "audio.joins",
        "audio.crossfade_ms",
        "plan.chapter_min_gap",
        "plan.min_chapters",
        "intro.place",
        "render.intro",
        "render.outro",
        "render.export_timeline",
        "render.fps",
        "qa.min_lead_s",
        "qa.min_tail_s",
        "graphics.enabled",
        "graphics.end_card",
        "graphics.end_screen",
        "review.signoff",
        "transcribe.language",
        *soundrun.MUSIC_READS,
    ],
    inputs=_cut_inputs,
    outputs=["work/edl.json", "work/trims.json"],
    needs=[
        *(f"work/{n}.json" for n in ("ingest", "analysis", "words", "sentences", "flags", "plan", "transcribe", "salience")),
        "work/voice.wav",
        "work/qa-heal.json",
    ],
    tool="ffmpeg",
    writes=[
        "work/followed/cut.json",
        "work/auto-editor.v3",
        "work/selection.json",
        "work/highlights.json",
        "work/music.json",
        "work/decisions.json",
        "out/timeline.edl",
        "out/timeline.otio",
    ],
    key_values=_cut_key_values,
)
def cut(ctx: Ctx) -> None:
    """Build the EDL (word-boundary, silence or auto-editor engine), validate it, place chapters, export an editable timeline."""
    build_edl(ctx)
