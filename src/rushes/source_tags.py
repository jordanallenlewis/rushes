"""What a camera or phone wrote about the owner into a recording must not reach a file the user shares.

Recordings carry the GPS position, the device's make, model and owner, the recording time, a timecode track and chapter
names. ffmpeg copies its first input's metadata and chapters into every output unless told not to, so a master used to
publish them. ``ff.ffmpeg`` (`rushes.render.ff`), which runs every encode of a render, adds ``DROP`` to each command;
an encode that does not go through it adds ``DROP`` itself. The NLE zip carries the recordings: ``clean_copy`` makes
them safe without re-encoding. Take files and the working files read from them are never changed.

Invariants:
- No output of an encode carries the source's metadata, chapters or timecode; rotation, colour and tags Rushes writes itself stay. Test: tests/test_source_tags.py::test_a_delivery_carries_nothing_the_camera_wrote
- A new encode of a finished file cannot skip this. Test: tests/test_source_tags.py::test_every_encoder_of_a_finished_file_drops_the_source_tags
- A recording that cannot be cleaned is left out of the NLE zip, never packed as it is. Test: tests/test_source_tags.py::test_a_recording_that_cannot_be_cleaned_is_left_out_of_the_zip
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .media import audio_streams, probe, video_stream
from .util import run

# Output options: copy no metadata (file, stream, chapter) and no chapters from any input. An explicit ``-metadata``
# still applies. Rotation and colour (also HDR) are not metadata to ffmpeg, so they are kept.
DROP = ("-map_metadata", "-1", "-map_chapters", "-1")

# Tags that say how a file is stored, not who made it, where or when.
TECHNICAL = {"major_brand", "minor_version", "compatible_brands", "encoder", "language", "vendor_id", "duration", "rotate"}
DEFAULT_HANDLERS = {"VideoHandler", "SoundHandler"}
# In a file with sound only (a music track), title and artist are the credit and stay; these never do.
PERSONAL = ("location", "gps", "xyz", "make", "model")
# None of these may be left in a cleaned copy. (An MXF file always has a maker and ids: there ffmpeg writes its own.)
DESCRIPTIVE = (*PERSONAL, "title", "artist", "author", "comment", "description", "creation", "date")
START_TOLERANCE_S = 0.002
LENGTH_TOLERANCE_S = 0.1


def without_source_tags(cmd: list[str]) -> list[str]:
    """An ffmpeg command (its output last) that copies nothing its inputs say about their origin."""
    if len(cmd) < 3 or Path(cmd[0]).stem != "ffmpeg" or "-i" not in cmd:
        return cmd
    return [*cmd[:-1], *DROP, cmd[-1]]


def _keys(pr: dict) -> set[str]:
    """The names of the file's and its streams' tags that say more than how the file is stored."""
    tags = [(k.lower(), v) for p in (pr.get("format") or {}, *pr["streams"]) for k, v in (p.get("tags") or {}).items()]
    plain = {k for k, v in tags if k in TECHNICAL or k.startswith("_statistics") or v in DEFAULT_HANDLERS}
    return {k for k, _ in tags} - plain


def carries_source_tags(pr: dict) -> bool:
    """Does the file behind this ffprobe result say more than how it is stored?"""
    keys = _keys(pr)
    if video_stream(pr) is None:
        return any(p in k for k in keys for p in PERSONAL)
    return bool(keys) or any(s.get("codec_type") not in ("video", "audio") for s in pr["streams"])


def _shape(pr: dict) -> list[tuple[float, float]]:
    """(start against the picture's start, length) of the picture and of each readable sound stream."""
    vs = video_stream(pr)
    streams = [s for s in (vs, *_sounds(pr)) if s]
    zero = float(streams[0].get("start_time") or 0) if streams else 0.0
    whole = float((pr.get("format") or {}).get("duration") or 0)
    return [(float(s.get("start_time") or 0) - zero, float(s.get("duration") or whole)) for s in streams]


def _sounds(pr: dict) -> list[dict]:
    """The sound streams ffmpeg can name; a phone's extra spatial track may be one it cannot, nor copy."""
    return [s for s in audio_streams(pr) if s.get("codec_name") not in (None, "unknown", "none")]


def clean_copy(src: Path, dst: Path) -> bool:
    """Write ``src`` to ``dst`` with its streams copied and its source tags, chapters and data tracks (timecode, a
    camera's position log) left behind; the language of each sound stream stays. False, and no ``dst``, when that
    cannot be done or would move or shorten a stream: the timeline's frame numbers must still fit."""
    pr = probe(src)
    video, sounds = video_stream(pr), _sounds(pr)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(src)]
    for s in [video, *sounds] if video else sounds:
        cmd += ["-map", f"0:{s['index']}"]
    cmd += ["-c", "copy", *DROP]
    for i, s in enumerate(sounds):
        if lang := (s.get("tags") or {}).get("language"):
            cmd += [f"-metadata:s:a:{i}", f"language={lang}"]
    try:
        run([*cmd, str(dst)], capture_output=True)
        made = probe(dst)
        before, after = _shape(pr), _shape(made)
        ok = len(before) == len(after) and not any(d in k for k in _keys(made) for d in DESCRIPTIVE)
        ok = ok and all(
            abs(a[0] - b[0]) <= START_TOLERANCE_S and abs(a[1] - b[1]) <= LENGTH_TOLERANCE_S
            for a, b in zip(before, after, strict=True)
        )
    except (subprocess.CalledProcessError, ValueError, KeyError):
        ok = False
    if not ok:
        dst.unlink(missing_ok=True)
    return ok
