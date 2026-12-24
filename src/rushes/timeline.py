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
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path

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

    @property
    def frames(self) -> int:
        return self.f1 - self.f0


def frame_pieces(spans: list[tuple[float, float]], fps: float, rush: str = "main") -> list[Piece]:
    """Kept source spans (in order) -> pieces placed back to back on the output with frame indices at ``fps``."""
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
    """Where the edit plays a loud moment without words (output time): sound that is no room tone between the words."""
    return [(float(p["out0"]), float(p["out1"])) for p in edl.get("pieces") or [] if p.get("loud")]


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
    for p in pieces:
        if p.copy:
            continue
        if p.src0 - _EPS <= t_take <= p.src1 + _EPS:
            return min(p.out1, max(p.out0, p.out0 + (t_take - p.src0)))
    return None


def to_take(pieces: list[Piece], t_out: float) -> float | None:
    """Output time -> take time; None outside the output. At a cut instant, the next piece (its first frame shows)."""
    for i, p in enumerate(pieces):
        last = i == len(pieces) - 1
        if p.out0 - _EPS <= t_out and (t_out < p.out1 or (last and t_out <= p.out1 + _EPS)):
            return min(p.src1, max(p.src0, p.src0 + (t_out - p.out0)))
    return None


def words_in_pieces(words: list[dict], pieces: list[Piece], min_share: float = 0.5) -> list[list]:
    """Words ``{w, t0, t1}`` in take time -> ``[[t0_out, t1_out, w]]`` for every word at least ``min_share`` inside.

    Output times are clipped to the kept part of the word. A zero-length word is kept when its instant is kept. A word
    of a cold open comes twice: in the copy, then in the body (``runs``).
    """
    ends = {(a, b): end for p in pieces for a, b, end in p.word_ends}
    out: list[list] = []
    if len(split := runs(pieces)) > 1:
        return [w for run in split for w in words_in_pieces(words, [replace(p, copy=False) for p in run], min_share)]
    for w in words:
        a, b = float(w["t0"]), float(w["t1"])
        b = ends.get((a, b), b)
        if b <= a:
            o = to_output(pieces, a)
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
        )
        for p in pieces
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

    ``role`` is an ingest role ("main", "cam"). The piece keeps its Take-time ``src0``/``src1`` and output frames; the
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
    return [(p, rush, offset) for p in from_dicts(edl["pieces"], fps)]
