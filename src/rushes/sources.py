"""The recordings selected for a take, shared by its profiles in _rushes/sources.json.

Invariants:
- Only a missing record means automatic discovery. Test: tests/test_sources.py::test_unusable_selection_stops_the_edit
- Save the resolved voice of each file, in selection order. Test: tests/test_sources.py::test_join_uses_each_recordings_microphone
- The saved voice must exist before a storyboard uses the recording. Test: tests/test_storyboard_voice.py::test_an_unavailable_voice_cannot_reuse_the_mix
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .cache import EditsLock, rush_hashes
from .contract import RushesError
from .media import AUDIO_EXT, VIDEO_EXT, audio_streams, open_recording, real_duration, video_stream
from .util import jload, jsave

FILE = Path("_rushes/sources.json")
SCHEMA = "rushes.sources/1"


def _bad(message: str, fix: str = "Select the recordings again.") -> RushesError:
    return RushesError("bad_input", message, fix=fix)


def sync_audio(ingest: dict, role: str, voice: Path) -> dict:
    """Sound on this picture's clock. For a join only the voice WAV follows each original's selection."""
    tracks = [r["audio_track"] for r in ingest.get("sources", []) if r["role"] == role]
    if len(tracks) > 1:
        return {"audio": voice}
    return {"audio_track": tracks[0]} if tracks and tracks[0] is not None else {}


@dataclass
class Selection:
    take: Path
    rows: list[dict]

    def files(self, role: str | None = None) -> list[Path]:
        return [self.take / r["file"] for r in self.rows if role is None or r["role"] == role]

    def one(self, role: str) -> Path | None:
        return next(iter(self.files(role)), None)

    def probes(self) -> dict[Path, dict]:
        """Check the saved ordinals against the originals, before any clip is joined or converted."""
        found = {}
        for row, path in zip(self.rows, self.files(), strict=True):
            pr = _probe(row, path)
            check_track(row, len(audio_streams(pr)))
            found[path] = pr
        return found


def check_track(row: dict, count: int) -> None:
    """A null selection is only valid for a recording with no audio streams."""
    track = row["audio_track"]
    if (track is None and count) or (track is not None and track >= count):
        raise _bad(f"{row['file']} has no matching voice track.", "Choose an available track for this file.")


def _probe(row: dict, path: Path) -> dict:
    pr = open_recording(path)
    if row["role"] == "audio":
        if not audio_streams(pr):
            raise _bad(f"{path.name} has no sound.", "Choose a file with a voice track.")
    elif not video_stream(pr):
        raise _bad(f"{path.name} has no picture.", "Choose a video file.")
    return pr


def _selection(take: Path, rows: list[dict], *, saving: bool = False) -> Selection:
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise _bad("The recording list is missing or empty.")
    if saving:
        rows = [{"role": "main", "state": "ready", **r} for r in rows]
    names = set()
    for row in rows:
        name, role = row.get("file"), row.get("role")
        if role not in ("main", "cam", "audio", "broll"):
            raise _bad("A recording has an unknown role.")
        if not isinstance(name, str) or not name or name.startswith(".") or any(c in name for c in ":/\\\r\n\0"):
            raise _bad("Use a file name from the project folder.")
        if name in names:
            raise _bad(f"{name} is listed twice.", "List each recording once.")
        names.add(name)
        allowed = VIDEO_EXT | AUDIO_EXT if role == "audio" else VIDEO_EXT
        if Path(name).suffix.lower() not in allowed:
            raise _bad(f"{name} cannot be used as {role}.")
    saved = Selection(take, rows)
    main = saved.files("main")
    if not main:
        raise _bad("No main video was selected.", "Choose a main video.")
    if len(saved.files("cam")) > 1 or len(saved.files("audio")) > 1:
        raise _bad("Choose at most one extra camera and one sound recording.")
    if len(main) > 1 and (saved.one("cam") or saved.one("audio")):
        raise _bad("Joined clips need their own sound.", "Remove the separate camera or sound recording.")
    return saved


def _hashes(take: Path, paths: list[Path]) -> list[str]:
    for p in paths:
        if p.is_symlink() or not p.is_file():
            raise _bad(f"{p.name} is missing.", "Copy the recording into the project folder.")
    return rush_hashes(paths, take / "_rushes" / "hashes.json")


def read(take: Path) -> Selection | None:
    """Read one complete selection. A partial import must never turn into a different edit."""
    path = take / FILE
    try:
        if not path.exists() and not path.is_symlink():
            return None
        if path.is_symlink() or path.parent.is_symlink():
            raise _bad("The recording list is linked to another location.")
        doc = jload(path)
    except (OSError, ValueError, RecursionError) as e:
        raise _bad("The recording list could not be read.", "Check _rushes/sources.json.") from e
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise _bad("The recording list has an unknown format.")
    saved = _selection(take, doc.get("sources"))
    for row in saved.rows:
        if row.get("state") != "ready":
            raise _bad(f"{row['file']} is not ready.", "Finish importing the recording and try again.")
        track, duration = row.get("audio_track"), row.get("duration")
        if "audio_track" not in row or (track is not None and (type(track) is not int or track < 0)):
            raise _bad(f"{row['file']} has an invalid voice track.")
        if type(duration) not in (int, float) or not 0 < duration < math.inf:
            raise _bad(f"{row['file']} has an invalid duration.")
    for row, digest in zip(saved.rows, _hashes(take, saved.files()), strict=True):
        if row.get("hash") != digest:
            raise _bad(f"{row['file']} has changed.", "Check the recording and select it again.")
    return saved


def save(take: Path, rows: list[dict], *, audio_track: object = "auto") -> None:
    """Save ordered project files. Resolve a title or automatic choice once, separately for each recording."""
    from .stages.ingest import choose_audio_track  # noqa: PLC0415

    path = take / FILE
    if path.is_symlink() or path.parent.is_symlink():
        raise _bad("The recording list is linked to another location.")
    saved = _selection(take, rows, saving=True)
    ready = [take / r["file"] for r in saved.rows if r["state"] == "ready"]
    hashes = dict(zip(ready, _hashes(take, ready), strict=True))
    for row, p in zip(saved.rows, saved.files(), strict=True):
        if row["state"] == "pending":
            continue
        if row["state"] != "ready":
            raise _bad(f"{p.name} has an unknown import state.")
        pr = _probe(row, p)
        streams = audio_streams(pr)
        setting = row.get("audio_track", audio_track if streams else "auto")
        if setting is not None and (type(setting) not in (int, str) or isinstance(setting, int) and setting < 0):
            raise _bad(f"{p.name} has an invalid voice track.")
        try:
            choice = choose_audio_track(streams, setting)
        except RushesError as e:
            raise _bad(f"{p.name} has no track matching {setting!r}.", "Choose another track or use auto.") from e
        track = choice.index if streams else None
        row.update(hash=hashes[p], duration=real_duration(pr, p)[0], audio_track=track)
    with EditsLock(take, shared=False):
        jsave(path, {"schema": SCHEMA, "sources": saved.rows})
