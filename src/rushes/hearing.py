"""What was heard in a recording, kept once for the storyboard and the full edit (#1016).

The storyboard listens first, with the recogniser, the model and the checks of the full edit
(``stages.transcribe.hear``), and keeps the result beside its other parts of the file. The full edit takes that transcript
when it would listen to the same sound with the same settings; else it listens itself and says what the storyboard did not
have. Of a take joined from clips, only the clips without such a transcript are listened to.

Invariants:
- A kept transcript is only used for the same sound and the same settings. Test: tests/test_hearing.py::test_only_the_same_sound_and_settings_are_reused
- Each clip's transcript follows the voice saved at ingest. Test: tests/test_storyboard_voice.py::test_swapped_microphones_follow_each_clip
- Another level, and a start between two samples, are the same sound. Test: tests/test_hearing.py::test_the_real_ingest_gives_a_sound_that_is_recognised
- A damaged kept file counts as none. Test: tests/test_hearing.py::test_a_damaged_kept_file_is_heard_again
- Words the storyboard did not have are named, never slipped in. Test: tests/test_hearing.py::test_what_the_edit_hears_in_addition_is_named
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .cache import read_text_shared, rush_hash
from .decision_id import digest
from .util import vhash

if TYPE_CHECKING:
    import soundfile

    from .pipeline import Ctx

LOOK_DIR = ".look"
VOICE = "heard16.wav"  # the sound the storyboard listens to; "voice16.wav" was mixed quieter, before both heard one sound
RECIPE = 5  # raise it when anything the light read keeps of a file changes its meaning (``storyboard.read``)
RATE = 16000
SHIFT_MAX_S = 0.2  # a joined file can start a clip this much earlier or later than the clips before it say
SAME_SOUND = 0.1  # the difference between two copies of one sound, as a share of its level
STEP = 1.0 / 32768  # two 16-bit copies of a very quiet sound differ by about this much, whatever its level
FIND_S = 4.0  # the loudest seconds say where a sound lies
EDGE_S = 0.05  # where two clips meet, the sound of one runs into the other
BLOCK = 60 * RATE  # never a second copy of a long take
TAPS = 32  # samples on each side that say what lies between two samples
TIMES = ("t0", "t1", "asr_t0", "asr_t1", "gap_t0", "gap_t1")


def look_key(file_hash: str, audio_track: int | None = None) -> str:
    """Keep the original key for silent files and track zero, the only track older storyboards heard."""
    key = digest([file_hash, audio_track]) if audio_track else file_hash
    return f"{key[:20]}-r{RECIPE}"


def folder(path: Path, take: Path, memo: Path, audio_track: int | None = None) -> Path:
    """Where the light read keeps what it knows of one recording."""
    return Path(take) / "_rushes" / LOOK_DIR / look_key(rush_hash(path, memo), audio_track)


def moved(rows: list[dict], by: float, keys: tuple[str, ...] = TIMES) -> list[dict]:
    return [{k: round(v + by, 4) if k in keys and v is not None else v for k, v in r.items()} for r in rows]


def _between(by: float) -> np.ndarray:
    """The weights of the samples around an instant ``by`` of a sample (0 to 1) after a sample: what lies there."""
    k = np.arange(-TAPS, TAPS + 1) - by
    w = np.sinc(k) * np.cos(np.pi * k / (2 * (TAPS + 1))) ** 2
    return (w / w.sum()).astype(np.float32)


def _samples(f: soundfile.SoundFile, a: int, b: int) -> np.ndarray:
    """Samples ``a`` to ``b`` of an open sound file, silence before its start and after its end."""
    out = np.zeros(b - a, np.float32)
    lo, hi = max(0, a), min(f.frames, b)
    if hi > lo:
        f.seek(lo)
        got = f.read(hi - lo, dtype="float32")
        out[lo - a : lo - a + len(got)] = got
    return out


def _loudest(f: soundfile.SoundFile, n: int) -> int:
    """Where the loudest ``n`` samples of a sound file start."""
    hop = RATE // 100
    levels = []
    for k in range(0, f.frames, BLOCK):
        x = np.abs(_samples(f, k, min(f.frames, k + BLOCK)))
        x = x[: len(x) // hop * hop]
        levels.append(x.reshape(-1, hop).mean(1))
    level = np.concatenate(levels)
    w = max(1, min(len(level), n // hop))
    if not len(level):
        return 0
    total = np.concatenate([[0.0], np.cumsum(level, dtype=np.float64)])
    return min(int(np.argmax(total[w:] - total[:-w])) * hop, f.frames - n)


def _lies_at(take: soundfile.SoundFile, own: soundfile.SoundFile, first: int) -> float:
    """The sample of ``take``, to a hundredth, where ``own`` starts: near ``first``, where both go up and down together."""
    from scipy.signal import correlate  # noqa: PLC0415

    room, n = int(SHIFT_MAX_S * RATE), min(own.frames, int(FIND_S * RATE))
    a = _loudest(own, n)
    x = _samples(own, a, a + n)
    field = _samples(take, first + a - room - TAPS, first + a + n + room + TAPS)
    power = np.concatenate([[0.0], np.cumsum(field.astype(np.float64) ** 2)])
    level = np.sqrt(np.maximum(power[n:] - power[:-n], 0.0)) + 1e-9
    fits = correlate(field, x, "valid") / level
    k = TAPS + int(np.argmax(fits[TAPS : len(fits) - TAPS]))
    if fits[k] < 0.5 * float(np.sqrt(np.sum(x**2, dtype=np.float64))) + 1e-6:
        return float(first)  # silence, or another sound: nothing says where it lies
    near = fits[k - TAPS : k + TAPS + 1]
    part = max((n / 100 for n in range(-50, 51)), key=lambda by: float(near @ _between(by)))
    return first - room - TAPS + k + part


def shift_of(take: Path, own: Path, at: float, end: float | None = None) -> float | None:
    """How much later than ``at`` the sound of the file ``own`` starts in the file ``take`` (s), or None when it is another
    sound. A joined file starts a clip between two samples, and stereo is mixed louder there than here: neither makes it
    another sound. ``end``: where the next sound starts, at the same shift; without it ``own`` goes on to the end of ``take``."""
    import soundfile as sf  # noqa: PLC0415

    try:
        with sf.SoundFile(take) as t, sf.SoundFile(own) as o:
            room = int(SHIFT_MAX_S * RATE)
            first = int(round(at * RATE))
            if (t.samplerate, t.channels, o.samplerate, o.channels) != (RATE, 1, RATE, 1) or not o.frames:
                return None
            if first + o.frames > t.frames + room or (end is None and first + o.frames < t.frames - room):
                return None
            start = _lies_at(t, o, first)
            whole, part = math.floor(start), start - math.floor(start)
            edge = int(EDGE_S * RATE) if o.frames > 20 * EDGE_S * RATE else 0
            last = o.frames if end is None else min(o.frames, int(round((end - at) * RATE)))
            b0, b1 = max(edge, -whole), min(last - edge, t.frames - whole)
            if b1 - b0 < o.frames - 2 * edge - room:
                return None
            weights = _between(part)
            xx = xy = yy = 0.0
            for k in range(b0, b1, BLOCK):
                m = min(b1, k + BLOCK)
                x, y = _samples(o, k, m), _samples(t, whole + k - TAPS, whole + m + TAPS)
                y = np.convolve(y, weights[::-1], "valid") if 0.01 < part < 0.99 else y[TAPS + round(part) :][: m - k]
                xx += float(np.sum(x**2, dtype=np.float64))
                xy += float(np.sum(x * y, dtype=np.float64))
                yy += float(np.sum(y**2, dtype=np.float64))
    except (OSError, RuntimeError):  # a damaged sound file (soundfile raises RuntimeErrors)
        return None
    gain = max(0.0, xy / xx) if xx else 0.0  # as much louder as it is there
    apart = yy - gain * xy
    return (start - first) / RATE if apart <= SAME_SOUND**2 * yy + (b1 - b0) * STEP**2 else None


def sources(ctx: Ctx) -> list[tuple[Path, float, float | None]]:
    """(recording, where it starts and ends in the take's sound), for every recording the voice is made of."""
    return [(path, at, end) for path, at, end, _ in _recordings(ctx)]


def _recordings(ctx: Ctx) -> list[tuple[Path, float, float | None, int | None]]:
    """Use the track that made voice.wav, even if the project selection has since changed."""
    from .artifacts import read_artifact  # noqa: PLC0415

    if not ctx.w("ingest.json").is_file():
        return []
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    tracks = {r["file"]: r["audio_track"] for r in ing.get("sources", [])}
    if ing.get("clips") and not ing.get("audio_file"):
        return [(Path(ctx.take) / c["file"], float(c["t0"]), float(c["t1"]), tracks.get(c["file"])) for c in ing["clips"]]
    main = ing.get("audio_file") or ing.get("main")
    return [(Path(main), 0.0, None, tracks.get(Path(main).name))] if main else []


def _is_row(row: Any, *texts: str) -> bool:
    """A word or a gap as the light read keeps it: its texts, and times that are numbers in order."""
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in texts):
        return False
    times = [row.get("t0"), row.get("t1")] + [row[k] for k in (*TIMES, "speech_s") if row.get(k) is not None]
    return all(isinstance(t, (int, float)) and math.isfinite(t) for t in times) and 0 <= row["t0"] <= row["t1"]


def transcript(path: Path) -> dict | None:
    """What the light read kept of the words of one file, or None when it is not there or damaged in any way."""
    try:
        doc = json.loads(read_text_shared(path))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("words"), list) or not isinstance(doc.get("timing", ""), str):
        return None
    rows: list[tuple[list, tuple[str, ...]]] = [(doc["words"], ("w",))]
    if "heard" in doc:
        heard = doc["heard"]
        if not isinstance(heard, dict) or not all(isinstance(heard.get(k), dict) for k in ("record", "ran")):
            return None
        if not isinstance(heard.get("gaps"), list) or not isinstance(heard.get("words", []), list):
            return None
        if not all(isinstance(g, dict) and g.get("speech_s") is not None for g in heard["gaps"]):
            return None
        if not isinstance(heard.get("left", []), list):
            return None
        rows += [(heard["gaps"], ()), *((heard.get(k, []), ("w",)) for k in ("words", "left"))]
    pairs = doc.get("unclear") or []
    if not isinstance(pairs, list) or not all(isinstance(p, list) and len(p) == 2 for p in pairs):
        return None
    if not all(isinstance(t, (int, float)) and math.isfinite(t) for p in pairs for t in p):
        return None
    return doc if all(_is_row(r, *texts) for some, texts in rows for r in some) else None


def newest(own: Path) -> dict | None:
    """The words of one file as they were heard last."""
    files = sorted(own.glob("words-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return next((doc for p in files if (doc := transcript(p)) is not None), None)


def _looked(ctx: Ctx) -> list[tuple[Path, float, float | None]]:
    """``sources`` with the folder the light read keeps of each instead of the recording, or [] without a storyboard."""
    take = Path(ctx.take)
    if not (take / "_rushes" / LOOK_DIR).is_dir():
        return []
    rows = _recordings(ctx)
    if not all(path.is_file() for path, _, _, _ in rows):
        return []
    return [(folder(path, take, take / "_rushes" / "hashes.json", track), at, end) for path, at, end, track in rows]


def _placed(doc: dict, by: float, end: float | None) -> dict:
    """What was heard in one recording, on the take's clock. A last word never runs into the next clip."""
    heard = doc["heard"]
    lists = {"words": heard.get("words", doc["words"]), "gaps": heard["gaps"], "left": heard.get("left", [])}
    out = {k: moved(rows, by) for k, rows in lists.items()}
    for row in (row for rows in out.values() for row in rows):
        for k in ("t0", "t1"):
            row[k] = max(0.0, row[k] if end is None else min(row[k], end))
    return {**out, "record": heard["record"], "ran": heard["ran"]}


# what is heard in a recording without a sound track
SILENT: dict = {"words": [], "heard": {"gaps": [], "record": {}, "ran": {}}}


def _heard(own: Path, key: str) -> dict | None:
    """The kept transcript the full edit can take, or None if missing or damaged."""
    doc = transcript(own / f"words-{key}.json")
    if doc is not None and "heard" in doc:
        return doc
    return SILENT if _silent(own) else None


def _silent(own: Path) -> bool:
    """A recording without a sound track."""
    try:
        about = json.loads(read_text_shared(own / "file.json"))
    except (OSError, ValueError):
        return False
    return isinstance(about, dict) and about.get("sound") is False


def _starts(rows: list[tuple[Path, float, float | None]], wav16: Path) -> list[float] | None:
    """Where the sound of each recording starts in the take's (s), or None when one of them is not found. Clips joined
    without encoding them again lie sound to sound, however much shorter it is than their picture; others lie at their
    places, moved by what the ones before them were moved."""
    import soundfile as sf  # noqa: PLC0415

    out: list[float] = []
    by = after = 0.0  # how much the last clip was moved, and where its sound ended
    for own, at, end in rows:
        if _silent(own):
            out.append(max(0.0, at + by))
            after = out[-1] if end is None else end + by
            continue
        for place in dict.fromkeys((at + by, after)):
            got = shift_of(wav16, own / VOICE, place, None if end is None else place + end - at)
            if got is not None:
                break
        else:
            return None
        start = place + got
        by, after = start - at, start + sf.info(own / VOICE).duration
        out.append(max(0.0, start))
    return out


def kept(ctx: Ctx, wav16: Path, keys: list[str], listen: Callable[[int, float, float | None], dict]) -> dict | None:
    """The transcript the storyboard kept of this take's sound (``stages.transcribe.hear``), on the take's clock, or None:
    no storyboard, another sound track or other settings. Clips of a joined take without one are listened to by
    ``listen(index, from, to)``, but only when it is known where every clip lies; ``again`` holds their numbers."""
    rows = _looked(ctx)
    docs = [_heard(own, key) for (own, _, _), key in zip(rows, keys)]
    if not any(doc["heard"].get("words", doc["words"]) for doc in docs if doc):
        return None  # a take in which the storyboard heard nobody is listened to as if there were none
    starts = _starts(rows, wav16)
    if starts is None:
        return None
    return joined(docs, starts, listen)


def joined(docs: list[dict | None], starts: list[float], listen: Callable[[int, float, float | None], dict]) -> dict:
    """Keep the decision for every recording, including clips without a cached transcript."""
    out: dict[str, Any] = {"words": [], "gaps": [], "left": [], "record": {}, "ran": {}, "again": [], "records": []}
    for n, (doc, start) in enumerate(zip(docs, starts)):
        end = starts[n + 1] if n + 1 < len(starts) else None
        if doc is None:
            out["again"].append(n)
        one = listen(n, start, end) if doc is None else _placed(doc, start, end)
        out["records"].append(one["record"])
        for k in ("words", "gaps", "left"):
            out[k] += one[k]
        out["record"], out["ran"] = one["record"] or out["record"], one["ran"] or out["ran"]
    return out


def shown(ctx: Ctx) -> list[dict] | None:
    """The words the storyboard of this take was made from, on the take's clock, or None without a storyboard. An empty
    list is a storyboard that heard no words."""
    out: list[dict] = []
    looked = False
    for own, at, _ in _looked(ctx):
        if (doc := newest(own)) is not None:
            looked = True
            out += moved(doc["words"], at)
    return out if looked else None


def said(words: list[dict]) -> str:
    """What was said, whatever the times and the punctuation: two transcripts with the same words have the same."""
    from .trims import norm  # noqa: PLC0415

    return vhash([t for w in words if (t := norm(w["w"]))])[:12]


def kept_said(ctx: Ctx, keys: list[str]) -> str | None:
    """``said`` of the transcript the storyboard kept for these settings, or None when it kept none. A clip it has no
    transcript of makes it another one."""
    docs = [_heard(own, key) for (own, _, _), key in zip(_looked(ctx), keys)]
    if not any(doc["heard"].get("words", doc["words"]) for doc in docs if doc):
        return None
    if None in docs:
        return vhash([said(doc["heard"].get("words", doc["words"])) if doc else None for doc in docs])[:12]
    return said([w for doc in docs if doc for w in doc["heard"].get("words", doc["words"])])


def added(before: list[dict], words: list[dict]) -> list[dict]:
    """The stretches of ``words`` that ``before`` does not have: ``{t0, t1, words}``. A word heard as another one, a number
    written another way and a lone "uh" are no addition."""
    from .align import spell_number  # noqa: PLC0415
    from .trims import is_filler, norm  # noqa: PLC0415

    def spoken(ws: list[dict]) -> list[tuple[str, dict]]:
        return [(t, w) for w in ws if not is_filler(w["w"]) for part in spell_number(w["w"]).split() if (t := norm(part))]

    old, new = spoken(before), spoken(words)
    out = []
    same = SequenceMatcher(None, [t for t, _ in old], [t for t, _ in new], autojunk=False)
    for _, i0, i1, j0, j1 in (op for op in same.get_opcodes() if op[0] in ("insert", "replace")):
        if (j1 - j0) - (i1 - i0) >= 1:
            row = list({id(w): w for _, w in new[j0:j1]}.values())
            out.append({"t0": row[0]["t0"], "t1": row[-1]["t1"], "words": " ".join(w["w"] for w in row)})
    return out


def told(more: list[dict], most: int = 3) -> str:
    """The additions in words: The edit heard words the storyboard does not have: "we measured it" at 0:12, and 2 more."""

    def short(text: str) -> str:
        return text if len(text) <= 60 else text[:60].rsplit(" ", 1)[0] + " ..."

    names = [f'"{short(m["words"])}" at {int(m["t0"]) // 60}:{int(m["t0"]) % 60:02d}' for m in more[:most]]
    rest = len(more) - most
    return "The edit heard words the storyboard does not have: " + ", ".join(names) + (f", and {rest} more" if rest > 0 else "")
