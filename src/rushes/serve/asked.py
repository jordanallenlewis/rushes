"""What the studio asks and lets a person hear before they decide (#849): the offer to stop asking, the level each profile
starts with, and the music behind an option.

Apart from ``serve.storyboard``, which the steps of a run import: what stands here reads the learn rules and the audio step,
and a change of those must not make every step of every video again. Test: tests/test_contract.py::test_stage_fingerprints_leave_out_the_cli
"""

from __future__ import annotations

import re
from pathlib import Path

from ..contract import RushesError
from ..util import log
from .storyboard import _profile

MOOD = re.compile(r"profile|calm|warm|upbeat|focus|track-[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}")


def offer(prof: str, dirs: list[str], take: Path) -> dict | None:
    """Whether to ask once if an answer goes into the profile (``style_learn.offer``); a problem there never stops the page."""
    from .. import style_learn  # noqa: PLC0415

    p = _profile(prof, dirs)
    try:
        return style_learn.offer(p, take) if p is not None else None
    except (OSError, ValueError, RushesError) as e:
        log(f"storyboard: what was answered before could not be read ({e})")
        return None


def levels(files: dict[str, Path], dirs: list[str]) -> dict[str, str]:
    """Profile -> the level it starts with, only for those that name one (``review.level``)."""
    from ..profiles import BUILTIN  # noqa: PLC0415

    own = [n for n, file in files.items() if file.resolve().parent != BUILTIN.resolve()]  # no built-in one names a level
    got = {n: str(p.get("review.level") or "") for n in own if (p := _profile(n, dirs)) is not None}
    return {n: level for n, level in got.items() if level}


def track(prof: str, dirs: list[str], mood: str) -> Path | None:
    """The track the full edit would most likely play for ``mood`` (``profile``: what the profile asks for), by the audio
    step's own rule, so that an answer about the music can be heard before it is given. None when nothing fits."""
    from ..audio import soundpack, soundrun, soundscape  # noqa: PLC0415

    p = _profile(prof, dirs)
    if p is None:
        return None
    own, S = str(p.get("audio.music") or ""), p.section("sound")
    if mood == "profile" and own:
        file = Path(own).expanduser()
        return file if file.is_file() and file.suffix.lower() in soundscape.AUDIO_EXT else None
    if mood != "profile":
        S |= {"music": "auto", "music_mood": mood}
    if S.get("music", "none") == "none":
        return None
    library = Path(str(S["library"])).expanduser() if S.get("library") else None
    tracks = soundscape.catalogue(soundpack.materialise(), library, {str(x) for x in p.get("plugins.allow") or []})
    if mood.startswith("track-"):
        return next((a.path for a in tracks if a.kind == "music" and a.licensed and a.id == mood[6:]), None)
    pick = soundrun.choose_music({**S, "music_where": "all"}, tracks, 60.0, [], [], whole=True)[0]
    return next((a.path for a in tracks if a.id == pick["chosen"]), None)
