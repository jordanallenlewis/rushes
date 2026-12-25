"""What was heard in a recording, kept once for the storyboard and the full edit (#1016).

The storyboard listens first, with the recogniser, the model and the checks of the full edit
(``stages.transcribe.hear``), and keeps the result beside its other parts of the file. The full edit takes that transcript
when it would listen to the same sound with the same settings; else it listens itself and says what the storyboard did not
have.

Invariants:
- A kept transcript is only used for the same sound and the same settings. Test: tests/test_hearing.py::test_only_the_same_sound_and_settings_are_reused
- Words the storyboard did not have are named, never slipped in. Test: tests/test_hearing.py::test_what_the_edit_hears_in_addition_is_named
"""

from __future__ import annotations

import json
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .cache import read_text_shared, rush_hash

if TYPE_CHECKING:
    from .pipeline import Ctx

LOOK_DIR = ".look"
RECIPE = 3  # raise it when anything the light read keeps of a file changes its meaning (``storyboard.read``)
RATE = 16000
SHIFT_MAX_S = 0.2  # a joined file can start a clip this much earlier or later than its length says
SAME_SOUND = 0.1  # the difference between two copies of one sound, as a share of its level
TIMES = ("t0", "t1", "asr_t0", "asr_t1", "gap_t0", "gap_t1")


def folder(path: Path, take: Path, memo: Path) -> Path:
    """Where the light read keeps what it knows of one recording."""
    return Path(take) / "_rushes" / LOOK_DIR / f"{rush_hash(path, memo)[:20]}-r{RECIPE}"


def moved(rows: list[dict], by: float, keys: tuple[str, ...] = TIMES) -> list[dict]:
    return [{k: round(v + by, 4) if k in keys and v is not None else v for k, v in r.items()} for r in rows]


def shift_of(take: np.ndarray, own: np.ndarray, at: float) -> float | None:
    """How much later than ``at`` the sound ``own`` starts in ``take`` (s), or None when it is another sound."""
    from scipy.signal import correlate  # noqa: PLC0415

    room = int(SHIFT_MAX_S * RATE)
    first = int(round(at * RATE))
    if not len(own) or first + len(own) > len(take) + room:
        return None
    n = min(len(own), 4 * RATE)  # the loudest seconds say where it lies
    level = np.convolve(np.abs(own[:: RATE // 100]), np.ones(max(1, n * 100 // RATE)), "valid")
    a = min(int(np.argmax(level)) * (RATE // 100), len(own) - n)
    lo = max(0, first + a - room)
    field = take[lo : first + a + n + room]
    if len(field) < n:
        return None
    lag = lo + int(np.argmax(correlate(field, own[a : a + n], "valid"))) - (first + a)
    start = first + lag
    b0, b1 = max(0, -start), min(len(own), len(take) - start)
    if b1 - b0 < len(own) - room:
        return None
    apart = whole = 0.0
    for k in range(b0, b1, 60 * RATE):  # never a second copy of a long take
        x, y = own[k : min(b1, k + 60 * RATE)], take[start + k : start + min(b1, k + 60 * RATE)]
        apart += float(np.sum((x - y) ** 2, dtype=np.float64))
        whole += float(np.sum(x**2, dtype=np.float64))
    return lag / RATE if apart <= SAME_SOUND**2 * whole else None


def sources(ctx: Ctx) -> list[tuple[Path, float, float | None]]:
    """(recording, where it starts and ends in the take's sound), for every recording the voice is made of."""
    from .artifacts import read_artifact  # noqa: PLC0415

    if not ctx.w("ingest.json").is_file():
        return []
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    if ing.get("clips"):
        return [(Path(ctx.take) / c["file"], float(c["t0"]), float(c["t1"])) for c in ing["clips"]]
    main = ing.get("audio_file") or ing.get("main")
    return [(Path(main), 0.0, None)] if main else []


def _load(path: Path) -> dict | None:
    try:
        return json.loads(read_text_shared(path))
    except (OSError, ValueError):
        return None


def kept(ctx: Ctx, wav16: Path, key: str) -> dict | None:
    """The transcript the storyboard kept of this take's sound (``stages.transcribe.hear``), on the take's clock, or None:
    no storyboard, another sound track or other settings."""
    import soundfile as sf  # noqa: PLC0415

    out: dict[str, Any] = {"words": [], "gaps": [], "record": {}, "ran": {}}
    take = None
    for path, at, end in sources(ctx):
        if not path.is_file() or not (Path(ctx.take) / "_rushes" / LOOK_DIR).is_dir():
            return None
        own = folder(path, ctx.take, Path(ctx.take) / "_rushes" / "hashes.json")
        doc = _load(own / f"words-{key}.json")
        if doc is None or "heard" not in doc or not (own / "voice16.wav").is_file():
            return None  # not listened to, or too little voice in it for the storyboard
        if take is None:
            take = sf.read(str(wav16), dtype="float32")[0]
        by = shift_of(take, sf.read(str(own / "voice16.wav"), dtype="float32")[0], at)
        if by is None:
            return None
        heard = doc["heard"]
        words = moved(heard["words"] if "words" in heard else doc["words"], at + by)
        if end is not None:  # a last word never runs into the next clip
            words = [w | {"t0": min(w["t0"], end), "t1": min(w["t1"], end)} for w in words]
        out["words"] += words
        out["gaps"] += moved(heard["gaps"], at + by)
        out["record"], out["ran"] = heard["record"], heard["ran"]
    return out if take is not None else None


def shown(ctx: Ctx) -> list[dict] | None:
    """The words the storyboard of this take was made from, on the take's clock, or None without a storyboard."""
    out: list[dict] = []
    looked = False
    for path, at, _ in sources(ctx):
        if not path.is_file() or not (Path(ctx.take) / "_rushes" / LOOK_DIR).is_dir():
            return None
        own = folder(path, ctx.take, Path(ctx.take) / "_rushes" / "hashes.json")
        files = sorted(own.glob("words-*.json"), key=lambda p: p.stat().st_mtime)
        if files and (doc := _load(files[-1])) is not None:
            looked = True
            out += moved(doc["words"], at)
    return out if looked else None


def added(before: list[dict], words: list[dict]) -> list[dict]:
    """The stretches of ``words`` that ``before`` does not have: ``{t0, t1, words}``. A word heard as another one, and a
    lone "uh", is no addition."""
    from .trims import is_filler, norm  # noqa: PLC0415

    old, new = ([w for w in ws if norm(w["w"]) and not is_filler(w["w"])] for ws in (before, words))
    out = []
    same = SequenceMatcher(None, [norm(w["w"]) for w in old], [norm(w["w"]) for w in new], autojunk=False)
    for _, i0, i1, j0, j1 in (op for op in same.get_opcodes() if op[0] in ("insert", "replace")):
        if (j1 - j0) - (i1 - i0) >= 1:
            row = new[j0:j1]
            out.append({"t0": row[0]["t0"], "t1": row[-1]["t1"], "words": " ".join(w["w"] for w in row)})
    return out


def told(more: list[dict], most: int = 3) -> str:
    """The additions in words: The edit heard words the storyboard does not have: "we measured it" at 0:12, and 2 more."""

    def short(text: str) -> str:
        return text if len(text) <= 60 else text[:60].rsplit(" ", 1)[0] + " ..."

    names = [f'"{short(m["words"])}" at {int(m["t0"]) // 60}:{int(m["t0"]) % 60:02d}' for m in more[:most]]
    rest = len(more) - most
    return "The edit heard words the storyboard does not have: " + ", ".join(names) + (f", and {rest} more" if rest > 0 else "")
