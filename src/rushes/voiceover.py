"""Narration from a written script, placed at cue times over a screen recording (``rushes voiceover``, rushes#465).

A script has one section per cue: ``0:12 Open the settings page. Then pick a plan.`` (``m:ss``, ``h:mm:ss`` or seconds,
optionally in brackets; a line without a cue continues the section above; ``#`` lines are comments). Each sentence of
a section is one chunk, spoken by ``rushes.generate.voice`` (any voice provider: ``cli:<name>``, ``local:wangp``).

Placement (``place``, pure): a section's first chunk starts at its cue, the chunks after it follow ``gap_s`` apart.
When a section's narration runs past the next cue (less ``gap_s``), the picture is held there: the last frame before
the next cue stays on screen until the narration has ended, so every section still starts with its own picture.
Narration that runs past the end of the recording holds the last frame. Holds are whole frames.

``build`` writes a take folder that ``rushes run`` edits like any other: ``screen.mkv`` (the recording with the holds,
H.264, with the narration as its one audio stream, 24-bit PCM), ``narration.wav`` (the same narration, 48 kHz mono),
``transcript.srt`` (one cue per chunk on its speech; transcribe then aligns the known words to the audio, so captions
split into lines on the spoken words) and ``voiceover.json`` (the plan and the provenance of every generated line).

Invariants:
- No section starts before its cue, and no chunk overlaps the one before it. Test: tests/test_voiceover.py::test_place_holds_the_picture_when_a_line_overruns
- A section starts exactly at its cue plus the holds before it, so picture and narration stay together. Test: tests/test_voiceover.py::test_place_holds_the_picture_when_a_line_overruns
- A line no voice provider can speak stops the build with the notices; no narration is written with a line missing. Test: tests/test_voiceover.py::test_no_voice_provider_is_an_error_naming_the_fix
"""

from __future__ import annotations

import itertools
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .made_facts import KINDS, look, mark, safely, sha256_of
from .util import run

SR = 48000
TAKE_VIDEO = "screen.mkv"  # the take's only video: ingest picks it as main, and its one audio stream is the narration
GAP_S = 0.3  # between the chunks of a section, and the least gap before the next section's narration
SPEECH_DB = -40.0  # a chunk's speech is where its level is within this of its peak (the .srt cue for alignment)
CUE = re.compile(r"^\s*\[?(\d+(?::\d{1,2}){0,2}(?:\.\d+)?)\]?\s+(\S.*)$")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=\S)")


@dataclass
class Section:
    cue_s: float
    text: str
    chunks: list[str] = field(default_factory=list)


def _seconds(cue: str) -> float:
    parts = [float(p) for p in cue.split(":")]
    if any(p >= 60 for p in parts[1:]):
        raise ValueError(f"cue {cue!r}: minutes and seconds must be under 60")
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def parse_script(text: str) -> list[Section]:
    """The sections of a script, in cue order. Raises ValueError (with the line number) on a bad script."""
    sections: list[Section] = []
    for n, raw in enumerate(str(text).splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = CUE.match(line)
        if m:
            cue = _seconds(m.group(1))
            if sections and cue <= sections[-1].cue_s:
                raise ValueError(f"line {n}: cue {m.group(1)} is not after the cue before it")
            sections.append(Section(cue, " ".join(m.group(2).split())))
        elif sections:
            sections[-1].text = f"{sections[-1].text} {' '.join(line.split())}"
        else:
            raise ValueError(f"line {n}: the script must start with a cue (e.g. 0:00 Welcome.)")
    if not sections:
        raise ValueError("the script has no lines")
    for s in sections:
        s.chunks = [c for c in SENTENCE.split(s.text) if c.strip()]
    return sections


def place(sections: list[tuple[float, list[float]]], recording_s: float, fps: float, gap_s: float = GAP_S) -> dict[str, Any]:
    """Where each chunk goes and where the picture holds. ``sections``: (cue in recording seconds, chunk lengths).

    Returns ``lines`` ({section, chunk, t0, t1} in output seconds), ``holds`` ({at_s: recording second, hold_s,
    frames}), ``duration_s`` (the output length) and ``shift_s`` per section (the holds before it)."""
    if fps <= 0:
        raise ValueError("fps must be positive")
    lines: list[dict[str, Any]] = []
    holds: list[dict[str, Any]] = []
    shifts: list[float] = []
    shift = 0.0
    cursor: float | None = None
    for i, (cue, lengths) in enumerate(sections):
        cue = round(cue * fps) / fps
        if cue >= recording_s:
            raise ValueError(f"cue {cue:.2f} s is at or after the end of the recording ({recording_s:.2f} s)")
        start = cue + shift
        if cursor is not None and cursor + gap_s > start + 1e-9:
            frames = math.ceil((cursor + gap_s - start) * fps - 1e-6)
            holds.append({"at_s": round(cue, 6), "hold_s": round(frames / fps, 6), "frames": frames, "before": i})
            shift += frames / fps
            start = cue + shift
        shifts.append(round(shift, 6))
        t = start
        for k, length in enumerate(lengths):
            if k:
                t += gap_s
            lines.append({"section": i, "chunk": k, "t0": round(t, 6), "t1": round(t + length, 6)})
            t += length
        cursor = t
    end = recording_s + shift
    if cursor is not None and cursor > end:
        frames = math.ceil((cursor - end) * fps - 1e-6)
        holds.append({"at_s": round(recording_s, 6), "hold_s": round(frames / fps, 6), "frames": frames, "before": None})
        shift += frames / fps
    return {"lines": lines, "holds": holds, "duration_s": round(recording_s + shift, 6), "shift_s": shifts}


def speech_span(y: np.ndarray, sr: int = SR) -> tuple[float, float]:
    """The first and last moment (s) a chunk's level is within ``SPEECH_DB`` of its peak (10 ms windows)."""
    y = np.asarray(y, np.float32)
    hop = max(1, sr // 100)
    n = len(y) // hop
    if n == 0:
        return 0.0, len(y) / sr
    rms = np.sqrt(np.mean(y[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)
    loud = np.flatnonzero(20 * np.log10(rms / rms.max()) > SPEECH_DB)
    return float(loud[0] * hop / sr), float((loud[-1] + 1) * hop / sr)


def _srt_time(t: float) -> str:
    ms = round(max(0.0, t) * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def hold_filter(holds: list[dict[str, Any]], frames: int, fps: float) -> str:
    """An ffmpeg filter graph over a recording of ``frames`` frames: cut at each hold, the last frame before the cut
    repeated for the hold (``loop``: frame-exact, where ``tpad`` after ``trim`` adds nothing), joined again."""
    cuts = [h for h in holds if h["before"] is not None]
    tail = next((h for h in holds if h["before"] is None), None)
    edges = [0, *(round(h["at_s"] * fps) for h in cuts), frames]
    pads = [int(h["frames"]) for h in cuts] + [int(tail["frames"]) if tail else 0]
    n = len(edges) - 1
    parts = [f"[0:v]split={n}" + "".join(f"[i{k}]" for k in range(n))] if n > 1 else []
    for k, (a, b) in enumerate(itertools.pairwise(edges)):
        source = f"[i{k}]" if n > 1 else "[0:v]"
        loop = f",loop=loop={pads[k]}:size=1:start={b - a - 1}" if pads[k] > 0 else ""
        parts.append(f"{source}trim=start_frame={a}:end_frame={b}{loop},setpts=N/FRAME_RATE/TB[s{k}]")
    return ";".join(parts) + ";" + "".join(f"[s{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[v]"


def _voice_of(line: Any) -> tuple:
    """Who spoke a line. The version counts: an update of the program can bring another voice under the same name."""
    return line.provider, line.model, line.version, line.speaker


def speak(chunks: list[str], ctx: Any, voice_description: str = "", cache_dir: Path | None = None) -> tuple[list[Any], list[str]]:
    """Every line by one speaker, and what a person should know of it. A service that cannot speak them all makes room for
    the next one, which speaks them all again. Lines made before in another voice (an older model or version) are spoken
    again. RuntimeError with every reason when nobody can."""
    from . import generate  # noqa: PLC0415

    told: list[str] = []
    who = generate.speakers(ctx)
    for service in who:
        lines: list[Any] = []

        def say(chunk: str, fresh: bool = False, service: str = service):  # noqa: ANN202
            got = generate.voice(
                chunk, voice_description=voice_description, ctx=ctx, cache_dir=cache_dir, provider=service, fresh=fresh
            )
            if got.path is None:
                before = ", and what was made before is in another voice" if fresh else ""
                told.append(f"{service} could not speak {chunk!r}{before} ({'; '.join(got.notices)})")
            return got if got.path else None

        for chunk in chunks:
            if (line := say(chunk)) is None:
                break
            lines.append(line)
        if len(lines) < len(chunks):
            continue
        for _ in range(2):  # the second time when nothing was new, and speaking one again showed that the voice changed
            voice = _voice_of(next((line for line in reversed(lines) if not line.cached), lines[-1]))
            other = [i for i, line in enumerate(lines) if _voice_of(line) != voice]
            for i in other:
                if (line := say(chunks[i], fresh=True)) is None:
                    break
                lines[i] = line
            else:
                continue
            break
        else:
            if len({_voice_of(line) for line in lines}) == 1:
                return lines, [f"{service} speaks every line: {why}" for why in told]
            told.append(f"{service} spoke with more than one voice")
    if not who:
        raise RuntimeError(f"no voice provider could speak {chunks[0]!r}: none is set up")
    raise RuntimeError("no voice provider could speak the whole script with one voice: " + "; ".join(told))


def build(
    recording: Path,
    script: str,
    out: Path,
    *,
    ctx: Any = None,
    voice_description: str = "",
    gap_s: float = GAP_S,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Speak the script, place it on the recording and write the narrated take folder ``out`` (see the module doc).

    Raises ValueError for a bad script and RuntimeError (with every provider notice) when a line cannot be spoken."""
    from .media import fps_of, probe, video_stream  # noqa: PLC0415
    from .source_tags import DROP  # noqa: PLC0415

    sections = parse_script(script)
    info = probe(recording)
    vs = video_stream(info)
    if vs is None:
        raise ValueError(f"{recording.name} has no video stream")
    fps = fps_of(vs)
    frames = int(vs.get("nb_frames") or 0) or round(float(info["format"]["duration"]) * fps)
    recording_s = frames / fps
    made, notices = speak([c for s in sections for c in s.chunks], ctx, voice_description, cache_dir)
    lines = iter(made)
    spoken: list[list[dict[str, Any]]] = []
    for s in sections:
        chunk_records = []
        for chunk in s.chunks:
            res = next(lines)
            y, sr = sf.read(str(res.path), dtype="float32", always_2d=True)
            y = y.mean(1)
            if sr != SR:
                raise RuntimeError(f"{res.path.name}: voice lines are {SR} Hz, this one is {sr} Hz")
            meta = res.path.with_name(res.path.name + ".json")
            chunk_records.append(
                {"text": chunk, "y": y, "provider": res.provider, "model": res.model, "cached": res.cached, "sidecar": meta.name}
            )
        spoken.append(chunk_records)
    plan = place(
        [(s.cue_s, [len(c["y"]) / SR for c in cs]) for s, cs in zip(sections, spoken, strict=True)], recording_s, fps, gap_s
    )

    out.mkdir(parents=True, exist_ok=True)
    track = np.zeros(round(plan["duration_s"] * SR) + 1, np.float32)
    srt: list[str] = []
    records: list[dict[str, Any]] = []
    flat = [c for cs in spoken for c in cs]
    for n, (line, c) in enumerate(zip(plan["lines"], flat, strict=True), 1):
        a = round(line["t0"] * SR)
        track[a : a + len(c["y"])] += c["y"][: len(track) - a]
        s0, s1 = speech_span(c["y"])
        srt.append(f"{n}\n{_srt_time(line['t0'] + s0)} --> {_srt_time(line['t0'] + s1)}\n{c['text']}\n")
        records.append(
            {k: v for k, v in c.items() if k != "y"} | line | {"speech": [round(line["t0"] + s0, 3), round(line["t0"] + s1, 3)]}
        )
    sf.write(str(out / "narration.wav"), np.clip(track, -1.0, 1.0), SR, subtype="PCM_24")
    (out / "transcript.srt").write_text("\n".join(srt), encoding="utf-8")

    under = safely(lambda: look(recording, filmed=True))  # its own sound is not used
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(recording), "-i", str(out / "narration.wav")]
    cmd += ["-filter_complex", hold_filter(plan["holds"], frames, fps), "-map", "[v]", "-map", "1:a", "-r", f"{fps:.6f}"]
    cmd += ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "pcm_s24le"]
    cmd += [*DROP, "-metadata:s:a:0", "title=voice", *mark(under, "voice")]
    cmd += [str(out / TAKE_VIDEO)]
    done = run(cmd, capture_output=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode:
        raise RuntimeError(f"could not write {TAKE_VIDEO}: {done.stderr.strip()[-400:]}")

    doc = {
        "schema": "rushes.voiceover/1",
        "generated": True,
        "recording": recording.name,
        "recording_s": round(recording_s, 6),
        "fps": fps,
        "gap_s": gap_s,
        "voice": voice_description,
        "duration_s": plan["duration_s"],
        "sections": [{"cue_s": s.cue_s, "text": s.text, "shift_s": sh} for s, sh in zip(sections, plan["shift_s"], strict=True)],
        "lines": records,
        "holds": plan["holds"],
        **({"notices": notices} if notices else {}),
        # what the recording under the voice was itself, where it was generated
        "under": [k for k in KINDS if k in under.found.values()] + (["unknown"] if under.unsure else []),
        # to know both again under another name: the upload details name a generated voice (rushes.generated_media)
        "files": {
            n: {"bytes": (out / n).stat().st_size, "sha256": sha256_of(out / n)}
            for n in (TAKE_VIDEO, "narration.wav")
            if (out / n).is_file()
        },
    }
    (out / "voiceover.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc
