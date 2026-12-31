"""Timeline: the kept pieces of a take placed on the output, frame-exact (ADR 0006).

Time model (v0.2): every piece plays at 1:1 speed. ``src0``/``src1`` are take (source) seconds, ``out0``/``out1`` are
output seconds, and ``f0``/``f1`` are frame indices at the **output** frame rate: ``f0 = round(out0 * fps)``,
``f1 = round(out1 * fps)``. Consecutive speech pieces normally share their boundary. An after-hook intro is the one
deliberate gap: its conformed frame count separates the pieces around the hook, and the EDL records that insertion.
Stored output frames are authoritative, so separately rendered parts never drift against the voice.

A cold open (``rushes.cold_open``) copies a line from the body to the head: its pieces carry ``copy``, and the same
take time then plays twice. Take time maps to the body (``to_output``), and the copies are a run of their own, before the
body, wherever words are placed (``runs``).

A word belongs to the output when at least ``min_share`` (default half) of its duration lies inside kept pieces; its
output times are clipped to the piece(s) it lands in. A word that spans a cut between two kept pieces maps to one
contiguous output interval, because the pieces are adjacent on the output.

**Sound beside the picture.** ``src0``/``src1`` and ``f0``/``f1`` are the picture's. At a join the sound may change some
frames before the picture (a J-cut) or after it (an L-cut, or a word that sounds on): the piece after the join carries
``split`` with ``s``, the seconds the sound changes later than the picture (negative: earlier). Inside a piece picture and
sound stay together, and no length changes. ``heard`` gives a piece as it is heard, ``heard_pieces`` the same for the
EDL's rows; words and take times are placed by them (``words_in_pieces``, ``to_output``).

Invariants:
- Exclude an inserted intro from room tone. Test: tests/test_film_sound.py::test_intro_and_loud_sound_are_not_room_tone
- An edit without ``split`` is heard exactly where it is seen. Test: tests/test_word_over_scene.py::test_without_an_offset_nothing_changes
- The sound of a join moves whole samples, so no length changes. Test: tests/test_word_over_scene.py::test_the_sound_runs_on_under_the_next_picture
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path

from .native.exact import frame_pieces as _blood_frame_pieces
from .native.exact import pick
from .native.exact import to_output as _blood_to_output
from .native.exact import to_take as _blood_to_take
from .native.exact import words_in_pieces as _blood_words_in_pieces

_EPS = 1e-6  # tolerance at piece edges, in seconds (far below one frame)
_NDIGITS = 6  # output times are stored to the microsecond, so JSON round-trips them exactly
MIN_CHAPTER_S = 10.0  # the shortest chapter YouTube takes
TAIL_CLONE = 2  # baseline rounding guard past a rush's last conformed frame


@dataclass(frozen=True)
class Piece:
    rush: str
    src0: float
    src1: float
    out0: float
    out1: float
    f0: int
    f1: int
    hold: tuple[tuple[int, int], ...] = ()  # [k0, k1) frame offsets shown as a still (``rushes.holds``)
    word_ends: tuple[tuple[float, float, float], ...] = ()  # (original start, original end, corrected end) in take time
    copy: bool = False  # a cold open's copy of a line that also plays in the body
    sound0: float = 0.0  # its sound starts this much later than its picture (s; negative: earlier)
    sound1: float = 0.0  # and ends this much later
    cam_hold: tuple[tuple[int, int], ...] = ()  # the same as ``hold``, for the picture of a separate camera file

    @property
    def frames(self) -> int:
        return self.f1 - self.f0

    def held(self, role: str) -> tuple[tuple[int, int], ...]:
        """The stretches of the piece shown as a still in the picture of the rush ``role`` ("main", "cam")."""
        return self.cam_hold if role == "cam" else self.hold


def heard(p: Piece) -> Piece:
    """The piece as it is heard: the same piece unless a join beside it is split."""
    if not p.sound0 and not p.sound1:
        return p
    a, b = p.sound0, p.sound1
    return replace(p, src0=p.src0 + a, out0=p.out0 + a, src1=p.src1 + b, out1=p.out1 + b, sound0=0.0, sound1=0.0)


def sound_shift(frames: int, fps: float) -> float:
    """``frames`` of the output as seconds that are a whole number of samples at 48 kHz."""
    return round(frames * 48000 / fps) / 48000


def _shift(p: dict) -> float:
    return float((p.get("split") or {}).get("s") or 0.0)


def heard_pieces(pieces: list[dict]) -> list[dict]:
    """The EDL's rows as they are heard: their times moved to where the sound changes. The same list without a split."""
    if not any(p.get("split") for p in pieces):
        return pieces
    out = []
    for p, q in zip(pieces, [*pieces[1:], {}]):
        a, b = _shift(p), _shift(q)
        row = {k: v for k, v in p.items() if k != "split"}
        row |= {"src0": float(p["src0"]) + a, "src1": float(p["src1"]) + b}
        if "out0" in p:
            row |= {"out0": float(p["out0"]) + a, "out1": float(p["out1"]) + b}
        out.append(row)
    return out


def heard_in(pieces: list[Piece], k: int) -> list[tuple[float, float]]:
    """The take times heard while the picture of piece ``k`` shows, in order: its own, and at a split join the end of the
    piece before it or the start of the one after it."""
    p, out = pieces[k], []
    if p.sound0 > 0 and k:
        out.append((pieces[k - 1].src1, pieces[k - 1].src1 + p.sound0))
    out.append((p.src0 + max(0.0, p.sound0), p.src1 + min(0.0, p.sound1)))
    if p.sound1 < 0 and k + 1 < len(pieces):
        out.append((pieces[k + 1].src0 + p.sound1, pieces[k + 1].src0))
    return out


def frame_pieces(spans: list[tuple[float, float]], fps: float, rush: str = "main") -> list[Piece]:
    """Kept source spans (in order) -> pieces placed back to back on the output with frame indices at ``fps``."""
    return pick("frame_pieces", lambda: _framed(spans, fps, rush), lambda: _frame_pieces_python(spans, fps, rush))


def _framed(spans: list[tuple[float, float]], fps: float, rush: str) -> list[Piece] | None:
    if (got := _blood_frame_pieces(spans, fps)) is None:
        return None
    ends, f = got
    starts = [0.0, *ends]
    return [Piece(rush, a, b, starts[i], ends[i], f[2 * i], f[2 * i + 1]) for i, (a, b) in enumerate(spans)]


def _frame_pieces_python(spans: list[tuple[float, float]], fps: float, rush: str) -> list[Piece]:
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    pieces: list[Piece] = []
    t = 0.0
    for a, b in spans:
        if b <= a:
            raise ValueError(f"empty or reversed span ({a}, {b})")
        out1 = round(t + (b - a), _NDIGITS)
        pieces.append(Piece(rush, a, b, t, out1, round(t * fps), round(out1 * fps)))
        t = out1
    return pieces


def loud_spans(edl: dict) -> list[tuple[float, float]]:
    """Sounds to exclude from room tone, in edit time, including an intro inserted between words."""
    spans = [(float(p["out0"]), float(p["out1"])) for p in heard_pieces(edl.get("pieces") or []) if p.get("loud")]
    if intro := intro_frame_range(edl):
        fps = output_fps(edl)
        spans.append((intro[0] / fps, intro[1] / fps))
    return spans


def runs(pieces: list[Piece]) -> list[list[Piece]]:
    """Source-ordered runs in playback order. Start fresh after a cold open or a jump back in the script."""
    out: list[list[Piece]] = [[]]
    for p in pieces:
        if out[-1]:
            prev = out[-1][-1]
            if p.copy != prev.copy or p.src0 < prev.src0:
                out.append([])
        out[-1].append(p)
    return out


def to_output(pieces: list[Piece], t_take: float) -> float | None:
    """Take time -> output time in the body; None when the instant was cut. At a source instant shared by two pieces,
    the first."""
    return pick("to_output", lambda: _blood_to_output(pieces, t_take), lambda: (_to_output_python(pieces, t_take),))[0]


def _to_output_python(pieces: list[Piece], t_take: float) -> float | None:
    for p in map(heard, pieces):
        if p.copy:
            continue
        if p.src0 - _EPS <= t_take <= p.src1 + _EPS:
            return min(p.out1, max(p.out0, p.out0 + (t_take - p.src0)))
    return None


def to_take(pieces: list[Piece], t_out: float) -> float | None:
    """Output time -> take time; None outside the output. At a cut instant, the next piece (its first frame shows)."""
    return pick("to_take", lambda: _blood_to_take(pieces, t_out), lambda: (_to_take_python(pieces, t_out),))[0]


def _to_take_python(pieces: list[Piece], t_out: float) -> float | None:
    for i, p in enumerate(pieces):
        last = i == len(pieces) - 1
        if p.out0 - _EPS <= t_out and (t_out < p.out1 or (last and t_out <= p.out1 + _EPS)):
            return min(p.src1, max(p.src0, p.src0 + (t_out - p.out0)))
    return None


def edited_words(source: list[dict], pieces: list[dict], trimmed: set[int] | frozenset[int]) -> list[list]:
    """Place the transcript in playback order, leaving out words removed by index even inside a kept piece."""
    words = [w for k, w in enumerate(source) if int(w.get("i", k)) not in trimmed]
    return words_in_pieces(words, from_dicts(pieces))


def words_in_pieces(words: list[dict], pieces: list[Piece], min_share: float = 0.5) -> list[list]:
    """Words ``{w, t0, t1}`` in take time -> ``[[t0_out, t1_out, w]]`` for every word at least ``min_share`` inside.

    Output times are clipped to the kept part of the word. A zero-length word is kept when its instant is kept. A word
    of a cold open comes twice: in the copy, then in the body (``runs``).
    """
    return pick(
        "words_in_pieces",
        lambda: _blood_words_in_pieces(words, pieces, min_share),
        lambda: _words_in_pieces_python(words, pieces, min_share),
    )


def _words_in_pieces_python(words: list[dict], pieces: list[Piece], min_share: float) -> list[list]:
    pieces = [heard(p) for p in pieces]
    ends = {(a, b): end for p in pieces for a, b, end in p.word_ends}
    out: list[list] = []
    if len(split := runs(pieces)) > 1:
        return [w for run in split for w in _words_in_pieces_python(words, [replace(p, copy=False) for p in run], min_share)]
    for w in words:
        a, b = float(w["t0"]), float(w["t1"])
        b = ends.get((a, b), b)
        if b <= a:
            o = _to_output_python(pieces, a)
            if o is not None:
                out.append([round(o, _NDIGITS), round(o, _NDIGITS), w["w"]])
            continue
        hits = [(p, max(a, p.src0), min(b, p.src1)) for p in pieces if min(b, p.src1) > max(a, p.src0)]
        inside = sum(z - y for _p, y, z in hits)
        if not hits or inside + 1e-9 < min_share * (b - a):
            continue
        (p0, y0, _z0), (p1, _y1, z1) = hits[0], hits[-1]
        t0 = max(p0.out0, p0.out0 + (y0 - p0.src0))
        t1 = min(p1.out1, p1.out0 + (z1 - p1.src0))
        out.append([round(t0, _NDIGITS), round(t1, _NDIGITS), w["w"]])
    return out


def heard_words(words: list[dict], pieces: list[dict], trimmed: set[int] | frozenset[int] = frozenset()) -> list[list]:
    """The words that can be heard in the edit, in output time: no possible recogniser insertions (``unheard``) and none
    that a word-level trim removed."""
    kept = [w for k, w in enumerate(words) if not w.get("unheard") and int(w.get("i", k)) not in trimmed]
    return words_in_pieces(kept, from_dicts(pieces))


def screen_indices(decisions: list[dict], pieces: list[Piece]) -> list[int] | None:
    """Reuse a screen plan only when it covers the current EDL in piece order."""
    if len(decisions) != len(pieces):
        return None
    for i, (d, p) in enumerate(zip(decisions, pieces)):
        if (d.get("piece"), d.get("f0"), d.get("f1")) != (i, p.f0, p.f1):
            return None
        # Older plans only recorded output frames.
        if (d.get("src0", p.src0), d.get("src1", p.src1)) != (p.src0, p.src1):
            return None
    return [i for i, d in enumerate(decisions) if d["source"] == "screen"]


def output_fps(edl: dict, ing: dict | None = None) -> float:
    """The output frame rate of an edit: the EDL's ``out_fps`` (``render.fps`` or the source rate, set by cut), else
    its source ``fps`` (older EDLs), else the ingest rate, else 30. Every stage reads the rate through here."""
    return float(edl.get("out_fps") or edl.get("fps") or (ing or {}).get("fps") or 30.0)


def master_offset_s(edl: dict, master: dict | None = None) -> float:
    """Seconds the master carries in front of the edit: the one frame-exact edit-to-master offset every external track
    adds (SRT/VTT, published chapters, runtime, CMX/OTIO exports). Today the held lead-in picture (``edl.json``
    ``lead_pad_s``) or an intro clip joined in front; an after-hook sting is part of the edit's own timeline (its
    ``runtime`` and every cue time already include it), so it adds nothing here, and a rendered ``master.json`` (``intro_frames``, what was actually joined) wins over the plan."""
    fps = output_fps(edl)
    if master is not None and "intro_frames" in master:
        return round(int(master["intro_frames"]) / fps, 6)
    return round(round(float(edl.get("master_offset_s", edl.get("lead_pad_s") or 0.0)) * fps) / fps, 6)


def planned_bumpers(intro: str | None, outro: str | None, fps: float) -> tuple[float, float]:
    """``(intro_s, outro_s)``: how long the configured ``render.intro`` / ``render.outro`` clips will make the master at
    ``fps`` (conformed frame count), so the exports made before the render are already in master time. ``intro`` is
    only what is joined IN FRONT of the edit: pass ``None`` for an after-hook sting, which sits inside the edit's own
    timeline (``edl.json`` ``intro``, already in ``runtime`` and every cue time). A clip that is missing counts 0 here
    (the render stops with its own error)."""
    from pathlib import Path

    from .media import conformed_frame_count

    out = []
    for v in (intro, outro):
        p = Path(v).expanduser() if v else None
        out.append(round(conformed_frame_count(p, fps) / fps, 4) if p is not None and p.exists() else 0.0)
    return out[0], out[1]


def master_tail_s(edl: dict, master: dict | None = None) -> float:
    """Seconds the master carries after the edit (an outro): what was joined, else what the cut planned."""
    fps = output_fps(edl)
    if master is not None and "bumper_frames" in master and "intro_frames" in master:
        after = int(master["bumper_frames"]) - int(master["intro_frames"]) - int(master.get("timeline_intro_frames") or 0)
        return round(after / fps, 6)  # an after-hook sting is inside the edit's timeline, not after it
    return round(float(edl.get("master_tail_s") or 0.0), 6)


def master_chapters(edl: dict, master: dict | None = None) -> list[dict]:
    """The EDL's chapters in master time (each ``t`` plus ``master_offset_s``). After a cold open chapter 1 starts at the
    join, but a published list must start at 0:00: the opening is its own chapter when it is long enough
    (``MIN_CHAPTER_S``), else it belongs to chapter 1."""
    off = master_offset_s(edl, master)
    chs = [{**c, "t": round(float(c["t"]) + off, 3)} for c in edl.get("chapters", [])]
    if chs and edl.get("cold_open") and float(edl["chapters"][0]["t"]) > 0:
        if float(edl["chapters"][0]["t"]) >= MIN_CHAPTER_S:
            return [{"t": round(off, 3), "title": "Intro"}, *chs]
        chs[0]["t"] = round(off, 3)
    return chs


def master_runtime(edl: dict, master: dict | None = None) -> float:
    """The edit's runtime plus what the master carries in front of it (and after it: an outro)."""
    return round(float(edl["runtime"]) + master_offset_s(edl, master) + master_tail_s(edl, master), 3)


def intro_frame_range(edl: dict) -> tuple[int, int] | None:
    """The after-hook sting's output frame range, reading its duration only from the EDL placement decision."""
    intro = edl.get("intro") or {}
    if intro.get("place") != "after_hook":
        return None
    a = int(intro["at_frame"])
    return a, a + int(intro["frames"])


# Older EDLs named the main rush "primary"; pieces now carry the ingest role ("main", "cam").
RUSH_ALIASES = {"primary": "main"}


def from_dicts(pieces: list[dict], fps: float = 30.0) -> list[Piece]:
    """EDL piece dicts -> Pieces. v0.1 EDLs lack ``rush``/``f0``/``f1``; those are derived from the output times.
    ``rush`` is the ingest role of the piece's rush; the old name ``primary`` reads as ``main``."""
    return [
        Piece(
            RUSH_ALIASES.get(str(p.get("rush", "main")), str(p.get("rush", "main"))),
            float(p["src0"]),
            float(p["src1"]),
            float(p["out0"]),
            float(p["out1"]),
            int(p["f0"]) if "f0" in p else round(float(p["out0"]) * fps),
            int(p["f1"]) if "f1" in p else round(float(p["out1"]) * fps),
            tuple((int(a), int(b)) for a, b in p.get("hold") or ()),
            tuple((float(a), float(b), float(end)) for a, b, end in p.get("word_ends") or ()),
            bool(p.get("cold_open")),
            _shift(p),
            _shift(q),
            tuple((int(a), int(b)) for a, b in p.get("cam_hold") or ()),
        )
        for p, q in zip(pieces, [*pieces[1:], {}])
    ]


def video_delay_ms(ingest: dict, role: str) -> float:
    """The picture-only delay recorded for ``role``; zero for older ingest artifacts and unmeasured rushes."""
    rec = (ingest.get("video_delays") or {}).get(role) or {}
    return float(rec.get("video_delay_ms") or 0.0)


def video_tail_clone_frames(ingest: dict, role: str, fps: float) -> int:
    """Last-frame clones every picture consumer allows for ``role`` at ``fps``.

    Positive picture delay reads later source frames, including past a recording's nominal end. Keep the baseline
    rounding guard in addition to the whole shifted-frame span. Negative delay needs no extra tail. A picture that ends
    before the take does (``ingest.json`` ``picture_end``: the sound runs on past the last video frame) holds its last
    frame to the take's end, so a piece that keeps the end of the last line is never short.
    """
    shifted = max(0.0, video_delay_ms(ingest, role)) * float(fps) / 1000.0
    end = (ingest.get("picture_end") or {}).get(role)
    if end is not None and ingest.get("duration") is not None:
        shifted = max(shifted, (float(ingest["duration"]) + video_offset_s(ingest, role) - float(end)) * float(fps))
    return TAIL_CLONE + math.ceil(shifted - 1e-9)


def video_offset_s(ingest: dict, role: str) -> float:
    """Rush VIDEO time for Take time ``t`` is ``t + video_offset_s(ingest, role)``.

    This is the only combination point: ingest's cross-correlated offset keeps every stream on the master audio clock,
    then the picture-only delay selects the rush frame whose mouth belongs at that Take time. Audio callers continue
    to read ``ingest["offsets"][role]`` directly.
    """
    audio_offset = float((ingest.get("offsets") or {}).get(role, 0.0) or 0.0)
    return audio_offset + video_delay_ms(ingest, role) / 1000.0


def load_pieces(ctx, role: str = "main") -> list[tuple[Piece, Path, float]]:  # noqa: ANN001
    """The EDL's pieces as seen from one rush: ``(piece, rush file, video offset)`` per piece, in output order.

    ``role`` is an ingest role ("main", "cam"). The piece keeps its Take-time ``src0``/``src1`` and output frames, and its
    ``hold`` is that rush's own (``Piece.held``); the
    VIDEO time of a Take instant ``t`` is ``t + offset`` (audio sync plus that role's picture-only delay). Source ranges for
    range engines come from ``rushes.range_cache.piece_range(piece, fps, out_fps, offset=offset)``. Every picture
    stage maps pieces to rushes through here."""
    from .artifacts import read_artifact  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415

    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    if not ing.get(role):
        raise RushesError("stage_failed", f"the take has no {role} rush", fix="check ingest.json (ingest.main / ingest.cam)")
    rush = Path(ing[role])
    offset = video_offset_s(ing, role)
    fps = output_fps(edl, ing)
    return [(replace(p, hold=p.held(role)), rush, offset) for p in from_dicts(edl["pieces"], fps)]
