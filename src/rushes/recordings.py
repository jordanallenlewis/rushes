"""What happens to a recording because of how it was made, said in plain words before the long work starts, with a way out
(#1006, #1008, #1009): an HDR recording is brought to ordinary colours, an AVI file gets the times its pictures are shown at, a
file that was cut off ends where it stops, and a style of another shape cuts a part of the picture away.

The run says it on its event stream with its first step (`told`), the storyboard under what is good to know (`of_file`,
`shape`), the final check once more what was cut away. Only the final check knows which camera shots were used.

Invariants:
- Said before the first step does its work, once a run. Test: tests/test_recordings.py::test_a_run_says_it_with_its_first_step
- A recording nothing is done to is not talked about. Test: tests/test_recordings.py::test_an_ordinary_recording_is_not_talked_about
- A screen-only layout gives no camera crop warning. Test: tests/test_recordings.py::test_a_screen_only_layout_never_warns_about_a_full_screen_camera
- The shortest camera shot must fit after the opening. Test: tests/test_recordings.py::test_camera_warning_needs_room_for_a_whole_appearance
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from . import display_times, hdr
from .contract import RushesError
from .media import format_duration, fps_of, probe, video_stream

if TYPE_CHECKING:
    from collections.abc import Callable

    from .pipeline import Ctx

LOST = 0.2  # a style that cuts away this share of the picture says so: a 4:3 recording in a 16:9 video loses a quarter
SOFT = 1.5  # what is left is enlarged more than this: it can be seen


class Note(NamedTuple):
    """``text``: what happens. ``way``: what the person can do instead."""

    text: str
    way: str

    def __str__(self) -> str:
        return f"{self.text} {self.way}"


def of_file(path: str | Path) -> list[Note]:
    """What is done to this file whatever the style is."""
    path = Path(path)
    try:
        pr = probe(path)
        out = []
        if hdr.curve(video_stream(pr)):
            out.append(
                Note(
                    f"{path.name} was recorded in HDR, with extra bright colours. The video is made in ordinary colours, "
                    "which look right on every screen. Very bright places lose a little detail.",
                    "To decide yourself how it looks, export the recording without HDR and use that file.",
                )
            )
        if avi := str((pr.get("format") or {}).get("format_name")) == "avi":
            if display_times.cut_off(path):
                out.append(
                    Note(
                        f"{path.name} is not complete: the recording or the copy stopped before its end. What is there is used.",
                        "If the camera still has the whole file, copy it again.",
                    )
                )
        if avi and display_times.missing(path, pr):
            out.append(
                Note(
                    f"{path.name} is a kind of file in which lips and voice can come out of step. Rushes corrects that in a "
                    "copy; your file stays as it is.",
                    "If they still do not fit in the video, convert the recording to MP4 with a video program and use that.",
                )
            )
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):  # ingest says what is wrong with it
        return []
    return out


def _shape(w: float, h: float) -> str:
    return "wide" if w > 1.05 * h else "upright" if h > 1.05 * w else "square"


def lost(size: tuple[int, int], frame: tuple[int, int]) -> float:
    """The share of a picture of ``size`` that is cut away when it fills ``frame``."""
    a, b = size[0] * frame[1], size[1] * frame[0]
    return 1 - min(a, b) / max(a, b) if min(a, b) > 0 else 0.0


def shape(name: str, size: tuple[int, int], get: Callable) -> Note | None:
    """What a style that fills its frame (``picture.fit = "crop"``) takes from a recording of ``size`` (as it is shown).
    ``get``: a profile's settings."""
    if get("picture.fit") != "crop":
        return None
    (w, h), (W, H) = size, (int(get("render.width")), int(get("render.height")))
    if min(w, h, W, H) <= 0 or (share := lost(size, (W, H))) < LOST:
        return None
    film, own = _shape(W, H), _shape(w, h)
    apart = f"is {own} and this style makes {'an' if film == 'upright' else 'a'} {film} video" if own != film else (
        f"is {'wider' if w * H > h * W else 'narrower'} than the video this style makes"
    )  # fmt: skip
    sides = "left and right of" if w * H > h * W else "above and below"
    larger = max(W / w, H / h)
    text = f"{name} {apart}: {round(100 * share)}% of the picture is cut away, {sides} the middle." + (
        f" What stays is enlarged {larger:.1f} times and looks softer." if larger >= SOFT else ""
    )
    way = "To keep the whole picture with blurred edges, add --set picture.fit=blur to the command"
    if own == "upright" and film != "upright":
        way += "; for an upright video, use an upright style, such as --profile short-vertical"
    elif own == "wide" and film == "upright":
        way += "; for a wide video, use a wide style, such as --profile talking-head"
    return Note(text, way + ".")


def camera_shape(name: str, size: tuple[int, int], get: Callable, *, main: Path | None = None) -> Note | None:
    """The same for the camera beside a screen recording, where the style shows it in the whole picture now and then."""
    from .layout import face_starts  # noqa: PLC0415

    if not get("layout.enabled") or "layout" in (get("stages.skip") or []):
        return None
    (w, h), (W, H) = size, (int(get("render.width")), int(get("render.height")))
    if min(w, h, W, H) <= 0 or (share := lost(size, (W, H))) < LOST:
        return None
    if main is not None:
        try:
            pr = probe(main)
            fps = float(get("render.fps") or fps_of(video_stream(pr) or {}))
            total = round(format_duration(pr, main) * fps)
        except (OSError, ValueError, OverflowError, RushesError, subprocess.SubprocessError):
            return None
        if not face_starts(get("layout.mode"), get("layout.first_beat_s"), get("layout.min_s"), total, fps):
            return None
    elif get("layout.mode") == "screen":
        return None
    text = (
        f"If {name} appears full screen, {round(100 * share)}% of its picture will be cut away."
        if main is not None
        else f"{name} is shown full screen now and then in this style. Its picture has another shape, so "
        f"{round(100 * share)}% of it is cut away then."
    )
    return Note(text, "To leave those moments out, add --set layout.enabled=false to the command.")


def told(ctx: Ctx) -> list[Note]:
    """What a run has to say about its recordings before it starts. The same thing about several files is said once."""
    from . import canvas  # noqa: PLC0415
    from .stages.ingest import _outside, choose_rushes, clip_files, media_files  # noqa: PLC0415

    try:
        files = media_files(ctx.take)
        if _outside(files, ctx.take):  # ingest refuses them: no file is opened here first
            return []
        main, cam, brolls = choose_rushes(ctx, files)
    except (OSError, ValueError, RushesError):
        return []
    used = [main, *([cam] if cam else [])]
    used = [*(clip_files(ctx, [f for f in files if f not in brolls.values()]) or used), *(f for f in brolls.values() if f)]
    by_text: dict[str, tuple[Note, Path, int]] = {}
    for path in dict.fromkeys(used):
        for note in of_file(path):
            key = note.text.removeprefix(path.name)
            first, name, n = by_text.get(key, (note, path, 0))
            by_text[key] = (first, name, n + 1)
    out = [
        Note(note.text.replace(name.name, f"{name.name} (and {n - 1} more like it)", 1) if n > 1 else note.text, note.way)
        for note, name, n in by_text.values()
    ]
    size = canvas.source_size(ctx)
    cut = shape(main.name, size, ctx.p) if size else None
    beside = camera_shape(cam.name, _shown(cam), ctx.p, main=main) if cam else None
    return [*(n for n in (cut, beside) if n), *out]


def _shown(path: Path) -> tuple[int, int]:
    from .engines.face import display_size  # noqa: PLC0415

    try:
        return display_size(path)
    except (OSError, ValueError, RushesError, subprocess.SubprocessError):  # ingest says what is wrong with it
        return 0, 0
