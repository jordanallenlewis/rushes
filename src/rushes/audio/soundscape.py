"""The soundscape (DESIGN North Star; PLAN v0.3 SC1-SC5): a music bed by section, an ambience bed under the whole
voice, subtle SFX on picture events, every asset licence-checked, every choice a reviewable decision.

Assets come from the bundled starter pack (``soundpack``, CC0, project-made) and the user's library folder
(``sound.library``). Every asset needs a ``<stem>.licence.json`` next to it (``licence``, ``source``, ``author``,
``title``, ``kind``: music / ambience / sfx; music may add ``mood``, ``bpm``, ``beat0``). Accepted: CC0, public domain,
or an explicit licence with its ``terms``; anything non-commercial (``NC``) is refused. A plugin-made track
(``source = "plugin:<id>"``, e.g. an AI music generator) is refused unless ``<id>`` is in ``plugins.allow``.

Pure functions over numpy arrays and plain records; the audio and sfx stages do the file and event work.
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import signal

from ..cache import read_text_shared
from .dsp import STEP_S, ballistics, close_out, ctrl, integrated_loudness, momentary, rms_env_db, step_of, to_samples, undb

SPEECH_PAD = 0.1  # s: chain.SPEECH_PAD, how far speech activity widens each word (chain imports this module's users)

AUDIO_EXT = (".wav", ".flac", ".ogg", ".mp3", ".aif", ".aiff")
FREE = {"cc0", "cc0-1.0", "pd", "public-domain", "public domain", "pddl-1.0", "unlicense"}
KINDS = ("music", "ambience", "sfx")
MOODS = ("calm", "warm", "upbeat", "focus")
_NEAR = {"calm": {"warm", "focus"}, "warm": {"calm", "upbeat"}, "upbeat": {"warm"}, "focus": {"calm"}}
# section -> (preferred mood when sound.music_mood = "auto", tempo range in bpm)
SECTION_WANT = {"intro": ("upbeat", (95.0, 125.0)), "body": ("calm", (60.0, 95.0)), "outro": ("warm", (70.0, 100.0))}
# what a person reads for a section (#460): "body" is the main section of the video, not the speaker's body
SECTION_SAY = {"intro": "the intro", "body": "the main section", "outro": "the outro"}
CONTINUITY = 1.0  # score bonus for keeping the body's track in the intro / outro
NONE_SCORE = 0.25  # "none" is always a candidate; it wins only when no track fits at all
MIN_GAP = 0.5  # s: a section change needs a word gap at least this long
XFADE_MAX = 2.0  # s: the longest crossfade between section tracks
WORD_CLEAR = 0.05  # s: fades keep this far from a word
LOOKAHEAD_TAU = 4.0  # the duck starts this many attack time constants before a word: fully down when it starts
ROOMTONE_MAX_GAIN = 12.0  # dB: the most the take's own room tone may be raised to the ambience level
ROOMTONE_MIN_POOL = 1.0  # s: less unique room tone than this loops with an audible cycle: the pack's air instead
AMBIENCE_DUCK_DB = 24.0  # fully under speech; the top of the documented normal voice-to-bed margin

MOMENT_SOUNDS = {
    "impact": "click-soft",
    "hit": "click-soft",
    "fail": "whoosh-low",
    "win": "pop-soft",
    "reveal": "whoosh-soft",
    "scene-change": "swish-soft",
    "laughter": "pop-soft",
}
SFX_STYLES = {
    "subtle": {
        "cap": 4,
        "under_db": 16.0,
        "kinds": {
            **MOMENT_SOUNDS,
            "graphic": "whoosh-soft",
            "transition": "swish-soft",
            "punch-in": "click-soft",
            "punchline": "pop-soft",
        },
    },
    "energetic": {
        "cap": 8,
        "under_db": 11.0,
        "kinds": {
            **MOMENT_SOUNDS,
            "graphic": "whoosh-soft",
            "transition": "swish-soft",
            "punch-in": "click-soft",
            "push-in": "whoosh-low",
            "ken-burns": "whoosh-low",
            "punchline": "pop-soft",
        },
    },
}
PRIORITY = {
    **dict.fromkeys(MOMENT_SOUNDS, 1),
    "graphic": 0,
    "transition": 1,
    "punchline": 1,
    "punch-in": 2,
    "push-in": 3,
    "ken-burns": 3,
}
SFX_SPACING = 1.5  # s: two SFX never closer than this
# sound.sfx_density: (SFX per minute, minimum gap in s). sparse is None: sound.sfx_max_per_min (or the style's cap)
# and SFX_SPACING, the limits from before the presets.
SFX_DENSITY: dict[str, tuple[int, float] | None] = {"sparse": None, "lively": (6, 1.0), "energetic": (12, 0.6)}
# What a sound-effect generator is asked for in place of each pack sound (sound.sfx_source, rushes.generate.sound).
SFX_PROMPTS = {
    "whoosh-soft": "a soft whoosh",
    "swish-soft": "a soft swish",
    "click-soft": "a soft click",
    "pop-soft": "a soft pop",
    "whoosh-low": "a low, deep whoosh",
}
SFX_SLIDE_S = 0.3  # s: a sound may move this far from its picture event to stay clear of speech
SFX_SPEECH_GUARD_S = 0.05  # s: and keeps this far from a word on either side (also the room a generated sound leaves)
SFX_FIT_MIN_S = 0.08  # s: no shorter sound is generated to fit a pause (a pause shorter than this keeps the pack length)
WINDOW_S = 60.0


# ------------------------------------------------------------------------------------------------ assets and licences
@dataclass
class Asset:
    id: str
    path: Path
    kind: str
    origin: str  # pack / library / path
    meta: dict = field(default_factory=dict)
    problem: str | None = None  # why it may not be used (None: licensed)

    @property
    def licensed(self) -> bool:
        return self.problem is None

    @property
    def mood(self) -> str | None:
        m = self.meta.get("mood")
        return str(m) if m else None

    @property
    def bpm(self) -> float | None:
        b = self.meta.get("bpm")
        return float(b) if isinstance(b, (int, float)) and b > 0 else None

    def sha256(self) -> str:
        h = hashlib.sha256()
        with open(self.path, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        return h.hexdigest()

    def record(self) -> dict:
        """The provenance record (work/audio.json, work/sfx.json, qa.json)."""
        m = self.meta
        rec = {
            "id": self.id,
            "kind": self.kind,
            "origin": self.origin,
            "file": self.path.name,
            "sha256": self.sha256() if self.path.exists() else None,
            "licence": m.get("licence"),
            "source": m.get("source"),
            "author": m.get("author"),
            "title": m.get("title"),
            "licensed": self.licensed,
        }
        if m.get("terms"):
            rec["terms"] = str(m["terms"])
        if self.problem:
            rec["problem"] = self.problem
        return rec


def licence_file(audio: Path) -> Path:
    return audio.with_name(audio.stem + ".licence.json")


def licence_problem(meta: dict | None, allowed_plugins: set[str] | frozenset[str] = frozenset()) -> str | None:
    """None when ``meta`` (a licence file) allows use in a published video; else why not."""
    if meta is None:
        return "no licence file"
    lic = str(meta.get("licence") or "").strip()
    if not lic:
        return "the licence file names no licence"
    if not str(meta.get("source") or "").strip():
        return "the licence file names no source"
    low = lic.lower()
    if "nc" in low.replace("-", " ").split() or "noncommercial" in low.replace("-", "").replace(" ", ""):
        return f"{lic} is non-commercial"
    src = str(meta.get("source"))
    if src.startswith("plugin:"):
        pid = src.removeprefix("plugin:").strip()
        if pid not in allowed_plugins:
            return f"made by plugin {pid!r}, which plugins.allow does not list"
        if not meta.get("terms"):
            return f"made by plugin {pid!r} without its terms"
    if low not in FREE and not str(meta.get("terms") or "").strip():
        return f"{lic} without its terms (CC0 or public domain, or add the licence's terms)"
    return None


FOLDER_KEYS = ("licence", "source", "author", "terms")  # what a folder's licence.json gives each file under it


def read_asset(
    path: Path,
    origin: str,
    allowed_plugins: set[str] | frozenset[str] = frozenset(),
    kind: str | None = None,
    root: Path | None = None,
    table: dict[str, dict] | None = None,
) -> Asset:
    """``root``: the library folder, whose ``licence.json`` files cover the audio under them (``audio.library``);
    ``table``: its tag table (relative file -> row), when it has one: then an untagged file is refused."""
    from . import library  # noqa: PLC0415 - library imports this module

    path = Path(path)
    lf = licence_file(path)
    meta: dict | None = None
    problem = None
    if lf.exists():
        try:
            meta = json.loads(read_text_shared(lf))
            if not isinstance(meta, dict):
                meta, problem = None, f"{lf.name} is not a JSON object"
        except ValueError as e:
            problem = f"{lf.name} is not valid JSON ({e})"
    elif root is not None and (doc := library.folder_licence(path, root)) is not None:
        problem = doc.get("problem")
        meta = None if problem else {k: doc[k] for k in FOLDER_KEYS if k in doc}
    problem = problem or licence_problem(meta, allowed_plugins)
    if table is not None and root is not None:
        row = table.get(path.resolve().relative_to(Path(root).resolve()).as_posix())
        problem = problem or library.untagged(row)
        if row and not problem:
            meta = (meta or {}) | library.table_meta(row)  # the table is the creator's: its tags win
    want = str((meta or {}).get("sha256") or "")
    if not problem and want and Asset("", path, "music", origin).sha256() != want.lower():
        problem = (
            f"{path.name} does not match the sha256 in {lf.name}: the file changed after its licence was recorded "
            "(re-check the licence and update sha256, or restore the file)"
        )
    meta = meta or {}
    k = kind or str(meta.get("kind") or "music")
    return Asset(str(meta.get("id") or slug(path.stem)), path, k if k in KINDS else "music", origin, meta, problem)


def slug(s: str) -> str:
    out = "".join(c if c.isalnum() or c in "._-" else "-" for c in s.lower()).strip("-.")
    return out or "track"


def scan(folder: Path | None, origin: str, allowed_plugins: set[str] | frozenset[str] = frozenset()) -> list[Asset]:
    if folder is None or not Path(folder).is_dir():
        return []
    from .library import read_table  # noqa: PLC0415 - library imports this module

    files = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in AUDIO_EXT and p.is_file())
    table = read_table(Path(folder))
    assets = [read_asset(p, origin, allowed_plugins, root=Path(folder), table=table) for p in files]
    # Keep existing profile selectors for unique names. Include the extension for alternate formats.
    counts = Counter(a.id for a in assets)
    for asset in assets:
        if counts[asset.id] > 1:
            asset.id = asset.path.relative_to(folder).as_posix()
    return assets


def catalogue(pack: Path, library: Path | None, allowed_plugins: set[str] | frozenset[str] = frozenset()) -> list[Asset]:
    """The library's assets, then the pack's (a library id shadows a pack id)."""
    lib = scan(library, "library", allowed_plugins)
    ids = {a.id for a in lib}
    return lib + [a for a in scan(pack, "pack", allowed_plugins) if a.id not in ids]


# ------------------------------------------------------------------------------------------------ sections
Words = list[tuple[float, float]]


def word_gaps(words: Words, runtime: float) -> list[tuple[float, float]]:
    """The silences of the edit in output time: before the first word, between words, after the last."""
    ws = sorted((float(a), float(b)) for a, b in words)
    if not ws:
        return [(0.0, runtime)]
    out = [(0.0, ws[0][0])]
    end = ws[0][1]
    for a, b in ws[1:]:
        if a > end:
            out.append((end, a))
        end = max(end, b)
    out.append((end, max(end, runtime)))
    return [(a, b) for a, b in out if b > a]


def _gap_near(gaps: list[tuple[float, float]], target: float, lo: float, hi: float) -> tuple[float, float] | None:
    inner = [g for g in gaps[1:-1] if g[1] - g[0] >= MIN_GAP and lo <= (g[0] + g[1]) / 2 <= hi]
    return min(inner, key=lambda g: (abs((g[0] + g[1]) / 2 - target), g[0])) if inner else None


def crossfade_in(gap: tuple[float, float]) -> tuple[float, float]:
    """The crossfade inside a word gap: centred, at most XFADE_MAX, WORD_CLEAR from both words."""
    a, b = gap[0] + WORD_CLEAR, gap[1] - WORD_CLEAR
    ln = min(XFADE_MAX, b - a)
    c = (a + b) / 2
    return (round(c - ln / 2, 4), round(c + ln / 2, 4))


def sections(
    runtime: float, words: Words, chapters: list[float] | None = None, split: bool = True, max_end: float | None = None
) -> list[dict]:
    """intro / body / outro in output time, split at word gaps (``fade``: the crossfade into the section). One body
    section under 60 s, without words or with ``split`` off. The intro ends at the first chapter inside 5-30 s (else
    near 12 s), the outro starts near the last 15 s; a boundary without a word gap of MIN_GAP nearby is dropped.
    ``max_end``: the intro and the outro last at most this long (bookends)."""
    if not split or runtime < 60 or not words:
        return [{"name": "body", "t0": 0.0, "t1": round(runtime, 4)}]
    gaps = word_gaps(words, runtime)
    ch = [c for c in sorted(chapters or []) if 5.0 <= c <= 30.0]
    t_in = ch[0] if ch else 12.0
    cap = float(max_end) if max_end else 35.0
    edge = min(4.0, cap / 4) if max_end else 4.0  # a short bookend cap still leaves a window to end the intro in
    g_in = _gap_near(gaps, min(t_in, cap), edge, min(35.0, cap))
    t_out = max(runtime - 15.0, runtime - cap)
    lo_out = max(runtime - 30.0, runtime - cap, (g_in[1] if g_in else 0.0) + 20.0)
    g_out = _gap_near(gaps, t_out, lo_out, runtime - (min(6.0, cap / 4) if max_end else 6.0))
    out: list[dict] = []
    t = 0.0
    if g_in:
        x = crossfade_in(g_in)
        out.append({"name": "intro", "t0": 0.0, "t1": round((x[0] + x[1]) / 2, 4)})
        t = out[-1]["t1"]
        body_fade = x
    else:
        body_fade = None
    if g_out:
        y = crossfade_in(g_out)
        m = round((y[0] + y[1]) / 2, 4)
        out.append({"name": "body", "t0": t, "t1": m, **({"fade": list(body_fade)} if body_fade else {})})
        out.append({"name": "outro", "t0": m, "t1": round(runtime, 4), "fade": list(y)})
    else:
        out.append({"name": "body", "t0": t, "t1": round(runtime, 4), **({"fade": list(body_fade)} if body_fade else {})})
    return out


# ------------------------------------------------------------------------------------------------ choosing tracks
def say_section(name: str) -> str:
    """A section as a person reads it: "the main section", not "the body"."""
    return SECTION_SAY.get(name, f"the {name}")


def _pace(words: Words | None, t0: float, t1: float) -> int | None:
    """Words a minute spoken in ``[t0, t1)`` (output time), None without words there."""
    n = sum(1 for w in words or [] if t0 <= float(w[0]) < t1)
    return round(n / ((t1 - t0) / 60.0)) if n and t1 > t0 else None


def mood_tempo(mood: str) -> tuple[float, float]:
    """The tempo range of a mood (``library.MOOD_BANDS``)."""
    from .library import MOOD_BANDS  # noqa: PLC0415 - library imports this module

    return next(((lo, hi) for name, lo, hi in MOOD_BANDS if name == mood), (0.0, 999.0))


def _range(lo: float, hi: float) -> str:
    return f"range from {lo:g} up" if hi >= 999 else f"range up to {hi:g}" if lo <= 0 else f"{lo:g}-{hi:g} range"


def _why(a: Asset, want: str, tempo: tuple[float, float], mood: str, pace: int | None) -> list[str]:
    """Why a track fits a section, from what the choice weighed: its mood against the one wanted (and where that came
    from), its tempo against the section's range, and the take's speech pace under it. No word said twice."""
    lo, hi = tempo
    track = f"{a.mood} track" if a.mood == want else f"{a.mood} track, the nearest to {want}" if a.mood else "a track"
    if a.bpm is None:
        bits = [f"{track}, tempo unknown"]
    else:
        fit = "inside" if lo <= a.bpm <= hi else "outside"
        bits = [f"{track} at {a.bpm:g} bpm, {fit} the {_range(lo, hi)}"]
    if pace:
        bits.append(f"under speech at {pace} words a minute")
    if mood != "auto":
        bits.append("as sound.music_mood asks")
    return bits


def score(a: Asset, mood: str | None, tempo: tuple[float, float]) -> float:
    s = 0.0
    if mood and a.mood:
        s += 1.0 if a.mood == mood else 0.5 if a.mood in _NEAR.get(mood, set()) else 0.0
    bpm = a.bpm
    if bpm is None:
        s += 0.5
    else:
        lo, hi = tempo
        d = 0.0 if lo <= bpm <= hi else min(abs(bpm - lo), abs(bpm - hi))
        s += max(0.0, 1.0 - d / 30.0)
    return round(s, 3)


def choose(
    tracks: list[Asset],
    secs: list[dict],
    mood: str = "auto",
    forced: str | None = None,
    where: str = "all",
    words: Words | None = None,
) -> list[dict]:
    """One decision per section: candidates (every licensed music track and "none") with scores, the choice, why
    (``words``, output time: the speech pace under the section is part of the why).
    The body is chosen first; the intro and outro get a continuity bonus toward the body's track. ``forced``: a track
    id for every section (``sound.music``), used even when unlicensed (the qa gate then refuses the master).
    ``where = "bookends"``: the body gets none (music under the intro and outro only; an edit with no intro or outro
    gets none at all)."""
    music = [a for a in tracks if a.kind == "music"]
    by_id = {a.id: a for a in music}
    order = sorted(range(len(secs)), key=lambda i: secs[i]["name"] != "body")
    picks: dict[int, dict] = {}
    body_id = None
    for i in order:
        s = secs[i]
        want, tempo = SECTION_WANT[s["name"]]
        m = want
        if mood != "auto":  # what a person asks for: the tempo range is that mood's too, not the section's
            m, tempo = mood, mood_tempo(mood)
        if mood == "auto" and s["name"] == "body":
            m = "calm"
        cands = []
        for a in music:
            if not a.licensed and a.id != forced:
                continue
            sc = score(a, m, tempo) + (CONTINUITY if body_id and a.id == body_id and s["name"] != "body" else 0.0)
            cands.append({"id": a.id, "score": round(sc, 3), "mood": a.mood, "bpm": a.bpm})
        cands.sort(key=lambda c: (-c["score"], c["id"]))
        cands.append({"id": "none", "score": NONE_SCORE, "mood": None, "bpm": None})
        if where == "bookends" and s["name"] == "body":
            chosen = None
            why = "sound.music_where = bookends: no music under the main section" + (
                "" if len(secs) > 1 else " (no intro or outro: under 60 s or no word gap to end them in)"
            )
            conf = 1.0
        elif forced:
            chosen = forced if forced in by_id else None
            why = f"sound.music = {forced!r}" if chosen else f"sound.music = {forced!r} is not in the library or the pack"
            conf = 1.0
        else:
            best = max(cands, key=lambda c: (c["score"], c["id"] != "none"))
            chosen = None if best["id"] == "none" else best["id"]
            rest = [c["score"] for c in cands if c is not best]
            margin = best["score"] - (max(rest) if rest else 0.0)
            conf = round(float(np.clip(0.5 + margin / 2, 0.0, 1.0)), 2)
            if chosen is None:
                why = "no licensed track fits (none is always allowed)"
            else:
                bits = _why(by_id[chosen], m, tempo, mood, _pace(words, float(s["t0"]), float(s["t1"])))
                if body_id == chosen and s["name"] != "body":
                    bits.append(f"kept from {say_section('body')}")
                why = ", ".join(bits)
        picks[i] = {
            "section": s["name"],
            "t0": s["t0"],
            "t1": s["t1"],
            "mood": m,
            "chosen": chosen,
            "candidates": cands,
            "reason": why,
            "confidence": conf,
            "key": ["music", s["name"]],
            **({"fade": list(s["fade"])} if s.get("fade") else {}),
        }
        if s["name"] == "body":
            body_id = chosen
    return [picks[i] for i in range(len(secs))]


# ------------------------------------------------------------------------------------------------ beats
def onset_envelope(y: np.ndarray, sr: int, hop: int = 512) -> np.ndarray:
    """Spectral-flux onset strength per hop (frame k: around sample ``(k + 1) * hop + 1024 - hop``), local mean removed."""
    x = y.mean(1) if y.ndim > 1 else y
    _, _, z = signal.stft(x, sr, nperseg=2048, noverlap=2048 - hop, boundary=None, padded=False)
    mag = np.log1p(100 * np.abs(z))
    flux = np.maximum(0.0, np.diff(mag, axis=1)).sum(0)
    flux = flux - np.convolve(flux, np.ones(16) / 16, mode="same")
    return np.maximum(flux, 0)


def beat_grid(y: np.ndarray, sr: int, lo_bpm: float = 60.0, hi_bpm: float = 180.0) -> tuple[float, float] | None:
    """(bpm, first beat in s) by a small onset tracker: spectral-flux onset envelope, autocorrelation tempo (parabolic
    peak), comb phase. None when nothing periodic is found."""
    hop = 512
    if len(y) < sr * 4:
        return None
    flux = onset_envelope(y, sr, hop)
    if not flux.any():
        return None
    fr = sr / hop
    lags = np.arange(int(fr * 60 / hi_bpm), int(fr * 60 / lo_bpm) + 2)
    ac = np.array([float(np.dot(flux[:-k], flux[k:])) for k in lags])
    if ac.max() <= 0:
        return None
    j = int(np.argmax(ac))
    if 0 < j < len(ac) - 1:
        a, b, c = ac[j - 1], ac[j], ac[j + 1]
        d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    else:
        d = 0.0
    period = lags[j] + float(np.clip(d, -0.5, 0.5))
    n = len(flux)
    best, phase = -1.0, 0.0
    for p in np.arange(0, period, 0.25):
        idx = np.round(p + period * np.arange(int((n - p) / period))).astype(int)
        idx = idx[idx < n]
        v = float(flux[idx].sum())
        if v > best:
            best, phase = v, p
    # the envelope's frame k covers samples around (k + 1) * hop + 1024 (diff + window centre)
    t0 = ((phase + 1) * hop + 1024 - hop) / sr
    bp = 60 * fr / period
    return round(bp, 3), round(t0 % (60 / bp), 4)


def beats_of(a: Asset, y: np.ndarray, sr: int) -> tuple[float, float, str] | None:
    """(bpm, beat0, where from): the licence file's grid, else the tracker."""
    if a.bpm:
        return a.bpm, float(a.meta.get("beat0", 0.0) or 0.0), "licence file"
    g = beat_grid(y, sr)
    return (g[0], g[1], "beat tracker") if g else None


# ------------------------------------------------------------------------------------------------ beds
def lookahead(act: np.ndarray, blocks: int) -> np.ndarray:
    """``act`` widened ``blocks`` earlier: true wherever activity starts within the next ``blocks``."""
    act = np.asarray(act, bool)
    if blocks <= 0 or not act.any():
        return act.copy()
    c = np.concatenate([np.cumsum(act[::-1])[::-1], [0]])
    idx = np.arange(len(act))
    return (c[idx] - c[np.minimum(idx + blocks + 1, len(act))]) > 0


def duck_env(act: np.ndarray, duck_db: float, attack: float, release: float, hold_blocks: int) -> np.ndarray:
    """The music duck (dB per control block): held through short gaps (``hold_blocks``), started ``LOOKAHEAD_TAU``
    attack constants early, so the bed is down when a word starts and does not swell in a breath."""
    from .chain import hold_gaps  # noqa: PLC0415 - chain imports this module's users, not the other way round

    held = hold_gaps(act, hold_blocks)
    k = round(LOOKAHEAD_TAU * attack / STEP_S)
    g = np.where(lookahead(held, k), -float(duck_db), 0.0)
    if not len(g):
        return g
    warm = np.full(k + 1, g[0])  # an edit that opens on speech starts ducked
    return ballistics(np.concatenate([warm, g]), STEP_S, attack, release)[k + 1 :]


def _duck_samples(
    act: np.ndarray, db: float, attack: float, release: float, hold: int, n: int, step: int, compiled: bool
) -> tuple[np.ndarray, np.ndarray]:
    def python() -> tuple[np.ndarray, np.ndarray]:
        env = duck_env(act, db, attack, release, hold)
        return env, to_samples(env, n, step)

    if not compiled or not len(act):
        return python()
    from ..native.exact import pick_arrays
    from ..native.music import bed_duck

    return pick_arrays("bed_duck", lambda: bed_duck(act, db, attack, release, hold, n, step), python)


LOOP_XFADE = 0.1  # s: equal-power crossfade at the loop seam of a track not made to loop (library, path)


def seam_cycle(y: np.ndarray, sr: int, xfade: float = LOOP_XFADE) -> np.ndarray:
    """One loop cycle of a track not made to loop: its last ``xfade`` seconds crossfade (equal power) into its
    first, so the cycle (``len(y) - xfade`` long) loops with no jump at the seam."""
    k = round(xfade * sr)
    if len(y) <= 4 * k or k <= 0:
        return y
    a = _ramp(k, True)[:, None] if y.ndim > 1 else _ramp(k, True)
    b = _ramp(k, False)[:, None] if y.ndim > 1 else _ramp(k, False)
    head = y[:k] * a + y[len(y) - k :] * b
    return np.concatenate([head, y[k : len(y) - k]]).astype(np.float32)


def _loop_to(y: np.ndarray, n: int, offset: int = 0) -> np.ndarray:
    """``y`` looped to ``n`` samples from ``offset``: a plain tile (``seam_cycle`` first for a track not made to loop)."""
    if len(y) == 0 or n <= 0:
        return np.zeros((max(n, 0), y.shape[1] if y.ndim > 1 else 2), np.float32)
    if offset >= 0 and y.ndim == 2:
        offset %= len(y)
        if n + offset <= len(y):
            return y[offset : offset + n]
    k = -(-(n + offset) // len(y)) + (y.ndim == 1 or offset < 0)
    return np.tile(y, (k, 1))[offset : offset + n]


def _ramp(n: int, up: bool) -> np.ndarray:
    t = (np.arange(n) + 0.5) / max(n, 1) * (np.pi / 2)
    return np.sin(t) if up else np.cos(t)


def _music_lanes_python(n: int, lanes: list[tuple]) -> np.ndarray:
    """Mix the runs in section order. Multiply in double precision, then add each run in single precision."""
    bed = np.zeros((n, 2), np.float32)
    for y, start, stop, off, gain, up, down in lanes:
        for i in range(start, stop, 65536):
            j = min(i + 65536, stop)
            pos = (off + i - start) % max(1, len(y))
            lane = _loop_to(y, j - i, pos)
            part = np.multiply(lane, gain, dtype=np.float64)
            if i < start + len(up) or j > stop - len(down):
                g = np.ones(j - i)
                if i < start + len(up):
                    ramp = up[i - start : j - start]
                    g[: len(ramp)] *= ramp
                if j > stop - len(down):
                    ramp = down[max(0, i - stop + len(down)) : j - stop + len(down)]
                    g[len(g) - len(ramp) :] *= ramp
                part *= g[:, None]
            bed[i:j] += part.astype(np.float32)
    return bed


def music_bed(
    picks: list[dict],
    loaded: dict[str, np.ndarray],
    assets: dict[str, Asset],
    voice: np.ndarray,
    sr: int,
    act: np.ndarray,
    words: Words,
    *,
    under_db: float,
    gap_db: float,
    attack: float,
    release: float,
    hold: float,
    beat_align: bool = False,
    pad: float = SPEECH_PAD,
    start_s: float = 0.0,
    head_s: float | None = None,
    ref: float | None = None,
    compiled: bool = False,
) -> tuple[np.ndarray, dict]:
    """The stereo bed ``(n, 2)``: each section's track looped, levelled to ``gap_db`` under the voice's integrated
    loudness, equal-power crossfades inside the word gaps at section changes (consecutive sections with one track
    play on), head fade ending at the first word, tail fade after the last; ducked ``under_db - gap_db`` while the
    voice speaks (``duck_env``; ``hold`` is the real pause between words: ``act`` was widened by ``pad`` each side). With ``beat_align`` the incoming track starts on the phase that puts one of its beats
    on the crossfade centre. ``start_s``: where in its track the first music starts; ``head_s``: the length of the head
    fade (None: up to the first word). ``ref``: the loudness to sit under instead of the voice's (an edit without speech)."""
    n = len(voice)
    runtime = n / sr
    lanes = []
    iv = integrated_loudness(voice, sr) if ref is None else ref
    want = iv - gap_db
    # runs of sections that share a track
    runs: list[dict] = []
    for p in picks:
        if runs and runs[-1]["chosen"] == p["chosen"]:
            runs[-1]["t1"] = p["t1"]
            continue
        runs.append({"chosen": p["chosen"], "t0": p["t0"], "t1": p["t1"], "fade": p.get("fade")})
    info: dict = {"gap_db": gap_db, "under_db": under_db, "duck_db": round(under_db - gap_db, 2), "runs": [], "fades": []}
    gains: dict[str, float] = {}
    for i, r in enumerate(runs):
        fin = r.get("fade")
        nxt = runs[i + 1].get("fade") if i + 1 < len(runs) else None
        a = fin[0] if fin else 0.0
        b = nxt[1] if nxt else runtime
        rec = {"track": r["chosen"], "t0": round(a, 4), "t1": round(b, 4)}
        if fin and i > 0:  # the change into this run: a crossfade, or a fade in / out against no music
            prev = runs[i - 1]["chosen"]
            kind = "crossfade" if prev and r["chosen"] else ("in" if r["chosen"] else "out")
            info["fades"].append({"kind": kind, "t0": fin[0], "t1": fin[1]})
        if r["chosen"] is None:
            info["runs"].append(rec)
            continue
        y = loaded[r["chosen"]]
        if assets[r["chosen"]].origin != "pack":  # the pack's beds loop on whole bars; anything else gets a seam fade
            y = seam_cycle(y, sr)
        if r["chosen"] not in gains:
            gains[r["chosen"]] = want - integrated_loudness(_loop_to(y, max(len(y), round(0.5 * sr))), sr)
        s0, s1 = round(a * sr), min(n, round(b * sr))
        off = round(start_s * sr) % max(1, len(y)) if i == 0 else 0
        if off:
            rec["start_s"] = round(off / sr, 4)
        if beat_align and fin:
            bt = beats_of(assets[r["chosen"]], y, sr)
            if bt:
                per = 60.0 / bt[0]
                c = (fin[0] + fin[1]) / 2 - a  # crossfade centre in the lane's own time
                off = round(((bt[1] - c) % per) * sr) % max(1, len(y))
                rec |= {"bpm": bt[0], "beat0": bt[1], "beats_from": bt[2], "beat_at": round((fin[0] + fin[1]) / 2, 4)}
        up = min(s1 - s0, round((fin[1] - fin[0]) * sr)) if fin else 0
        down = min(s1 - s0, round((nxt[1] - nxt[0]) * sr)) if nxt else 0
        lanes.append((y, s0, s1, off, float(undb(gains[r["chosen"]])), _ramp(up, True), _ramp(down, False)))
        rec["gain_db"] = round(gains[r["chosen"]], 2)
        info["runs"].append(rec)
    if compiled and len(lanes) <= 3 and all(y.dtype == np.float32 and y.size for y, *_ in lanes):
        from ..native.exact import pick_arrays
        from ..native.music import bed_mix

        bed = pick_arrays("bed_mix", lambda: bed_mix(n, lanes), lambda: _music_lanes_python(n, lanes))
    else:
        bed = _music_lanes_python(n, lanes)
    # the head fade ends at the first word, the tail fade starts after the last (from the words themselves: an edit
    # that opens or closes on a word has no gap there)
    first = min((float(a) for a, _ in words), default=1.5)
    head = (0.0, max(0.2, min(XFADE_MAX, first)) if head_s is None else head_s)
    kh = min(n, round(head[1] * sr))  # an edit can be shorter than the fade
    bed[:kh] *= _ramp(kh, True)[:, None] ** 2
    tail = close_out(bed, sr, words)
    info["fades"] = [  # the head and tail fades only where music plays
        *([{"kind": "in", "t0": head[0], "t1": round(head[1], 4)}] if runs and runs[0]["chosen"] else []),
        *info["fades"],
        *([{"kind": "out", "t0": round(tail[0], 4), "t1": tail[1]}] if runs and runs[-1]["chosen"] else []),
    ]
    duck = max(0.0, under_db - gap_db)
    blocks = round(max(0.0, hold - 2 * pad) / STEP_S) - 1
    env, samples = _duck_samples(act, duck, attack, release, blocks, n, step_of(sr), compiled)
    bed *= undb(samples).astype(np.float32)[:, None]
    info["ducked_pct"] = round(float((env < -duck / 2).mean() * 100), 1)
    return bed, info


# ------------------------------------------------------------------------------------------------ the dip before the peak
DIP_S = 1.5  # s: the bed is down over this long before the top-salience moment (the rule: 1-2 s)
DIP_FADE = 0.25  # s: it goes down over this, ending DIP_S before the moment
DIP_RELEASE = 0.5  # s: and comes back over this once the moment lands (recovered well within 1 s)
DIP_REF_S = 3.0  # s: the measurement compares the dip with this long before it
DIP_MIN_SALIENCE = 0.5  # the top sentence needs at least this salience to be a moment worth a dip


def peak_moment(sentences: list[dict], salience: list[dict] | None, pieces: list[dict]) -> dict | None:
    """The top-salience kept sentence (``work/salience.json``; ties: the earlier) with its start in output time:
    ``{sid, t, score, reason}``; None without salience, without a kept sentence or under ``DIP_MIN_SALIENCE``."""
    from ..timeline import from_dicts, to_output  # noqa: PLC0415

    ps = from_dicts(pieces)
    sal = {int(r["id"]): r for r in salience or []}
    best: dict | None = None
    for s in sorted(sentences or [], key=lambda s: float(s["t0"])):
        r = sal.get(int(s["id"]))
        if r is None or float(r.get("score") or 0.0) < DIP_MIN_SALIENCE:
            continue
        t = to_output(ps, float(s["t0"]))
        if t is None:  # cut from the edit
            continue
        if best is None or float(r["score"]) > best["score"]:
            best = {"sid": int(s["id"]), "t": round(t, 4), "score": float(r["score"]), "reason": str(r.get("reason") or "")}
    return best


def _median_db(x: np.ndarray, sr: int, a: float, b: float) -> float | None:
    """The median 50 ms RMS level of ``x`` (mono) over [a, b]; None when the span holds no whole block."""
    w = round(0.05 * sr)
    seg = x[max(0, round(a * sr)) : max(0, round(b * sr))]
    if seg.ndim > 1:
        seg = seg.mean(1)
    k = len(seg) // w
    if k == 0:
        return None
    return float(np.median(10 * np.log10(np.mean(seg[: k * w].astype(np.float64).reshape(k, w) ** 2, 1) + 1e-20)))


def dip_measure(bed: np.ndarray, sr: int, t: float) -> dict:
    """What the bed did around the moment at ``t`` (median 50 ms levels): ``measured_db``, how much lower it sat in the
    ``DIP_S`` before ``t`` than in the ``DIP_REF_S`` before that; ``recovered_db``, its level 1-2 s after ``t`` against
    that reference (0: fully back; speech under the moment ducks it, so it is a fact, not a target)."""
    ref = _median_db(bed, sr, t - DIP_S - DIP_REF_S, t - DIP_S)
    dip = _median_db(bed, sr, t - DIP_S, t)
    after = _median_db(bed, sr, t + 1.0, t + 2.0)
    return {
        "measured_db": None if ref is None or dip is None else round(ref - dip, 2),
        "recovered_db": None if ref is None or after is None else round(after - ref, 2),
    }


def peak_dip(bed: np.ndarray, sr: int, t: float, db: float) -> tuple[np.ndarray, dict]:
    """The bed ``db`` lower over the ``DIP_S`` before the moment at ``t`` (going down over ``DIP_FADE`` before that,
    back over ``DIP_RELEASE`` after ``t``), then measured (``dip_measure``). ``db`` 0 leaves the bed as it is."""
    out = bed
    if db > 0:
        # Outside the two ramps the gain is exactly one. Keep the original sample numbers.
        lo = max(0, round((t - DIP_S - DIP_FADE) * sr) - 1)
        hi = min(len(bed), round((t + DIP_RELEASE) * sr) + 2)
        out = bed.astype(np.float32)
        lo, hi = min(lo, len(bed)), max(0, hi)
        s = np.arange(lo, hi) / sr
        down = np.clip((s - (t - DIP_S - DIP_FADE)) / DIP_FADE, 0.0, 1.0)
        up = np.clip((t + DIP_RELEASE - s) / DIP_RELEASE, 0.0, 1.0)
        g = undb(-db * np.minimum(down, up)).astype(np.float32)
        out[lo:hi] = bed[lo:hi] * (g[:, None] if bed.ndim > 1 else g)
    return out, {"t": round(float(t), 4), "db": float(db), "s": DIP_S, **dip_measure(out, sr, t)}


def rms_db(y: np.ndarray) -> float:
    p = float(np.mean(np.square(y, dtype=np.float64)))
    return 10 * np.log10(p + 1e-20)


def ambience_bed(
    mode: str,
    voice: np.ndarray,
    sr: int,
    words: Words | None,
    level_db: float,
    pack_ambience: np.ndarray | None,
    *,
    exclude: Words | None = None,
    attack: float = 0.05,
    release: float = 0.05,
    hold: float = 0.0,
    compiled: bool = False,
) -> tuple[np.ndarray | None, dict]:
    """The ambience bed at ``level_db`` dBFS RMS in gaps, ducked 24 dB under speech. ``auto`` uses the voice's own
    room tone when ROOMTONE_MAX_GAIN dB reaches the level, else the pack's; ``roomtone`` / ``pack`` force one."""
    from .chain import room_tone, speech_activity  # noqa: PLC0415

    n = len(voice)
    info: dict = {"mode": mode, "level_db": level_db}
    if mode == "none":
        return None, info | {"source": None}
    src = None
    if mode in ("auto", "roomtone"):
        pool: dict = {}
        seed = int(hashlib.sha256(np.ascontiguousarray(voice[::997]).tobytes()).hexdigest()[:8], 16)  # the take's own
        rt = room_tone(voice, sr, words or None, seconds=n / sr, seed=seed, info=pool, exclude=exclude, compiled=compiled)
        lv = rms_db(rt) if rt.any() else -120.0
        gain = level_db - lv
        info |= {"roomtone_dbfs": round(lv, 1), "roomtone_gain_db": round(gain, 1), "roomtone_pool_s": pool.get("unique_s", 0.0)}
        small = pool.get("unique_s", 0.0) < ROOMTONE_MIN_POOL
        if mode == "roomtone" or (gain <= ROOMTONE_MAX_GAIN and not small):
            g = min(gain, ROOMTONE_MAX_GAIN) if mode == "roomtone" else gain
            scaled = rt * undb(g)
            src = np.empty((len(rt), 2), scaled.dtype)
            src[:, 0] = scaled
            mid = len(rt) // 2
            src[:mid, 1] = scaled[len(rt) - mid :]
            src[mid:, 1] = scaled[: len(rt) - mid]
            info["source"] = "roomtone"
            if g < gain:
                info["short_db"] = round(gain - g, 1)
        elif small:
            info["fallback"] = (
                f"the take has only {pool.get('unique_s', 0.0):g} s of clean room tone (a loop needs {ROOMTONE_MIN_POOL:g} s "
                "without an audible cycle)"
            )
        else:
            info["fallback"] = f"the take's room tone sits {gain:.0f} dB under the level (at most {ROOMTONE_MAX_GAIN:g})"
    if src is None:
        if pack_ambience is None:
            info["source"] = None
            return None, info
        y = _loop_to(pack_ambience, n)
        src = y * undb(level_db - rms_db(y))
        del y
        info["source"] = "pack"
    k = min(n, round(0.05 * sr))
    src = np.asarray(src, np.float64)
    src[:k] *= _ramp(k, True)[:, None]
    src[n - k :] *= _ramp(k, False)[:, None]
    info["measured_db"] = round(rms_db(src), 2)
    act = speech_activity(voice, sr, words)
    mono = np.asarray(voice).mean(1) if np.asarray(voice).ndim > 1 else np.asarray(voice)
    width = max(1, round(0.05 * sr))
    if compiled and mono.dtype == np.float32:
        from ..native.exact import pick_arrays
        from ..native.music import bed_power
        from .dsp import mean_square

        power = pick_arrays("bed_power", lambda: bed_power(mono, width), lambda: mean_square(mono, width))
        lv = ctrl(10 * np.log10(power + 1e-24), step_of(sr))
        del power
    else:
        lv = ctrl(rms_env_db(mono, width), step_of(sr))
    act &= lv > np.percentile(lv, 95) - 30  # a digital hole inside a word is a gap, not speech to duck under
    blocks = round(max(0.0, hold) / STEP_S) - 1
    env, samples = _duck_samples(act, AMBIENCE_DUCK_DB, attack, release, blocks, n, step_of(sr), compiled)
    src *= undb(samples)[:, None]
    del samples
    info["duck_db"] = AMBIENCE_DUCK_DB
    info["ducked_pct"] = round(float((env < -AMBIENCE_DUCK_DB / 2).mean() * 100), 1)
    info["mixed_db"] = round(rms_db(src), 2)
    return src.astype(np.float32), info


# ------------------------------------------------------------------------------------------------ sfx
def sfx_limits(density: str, cap: int) -> tuple[int, float]:
    """``(per minute, minimum gap s)`` for ``sound.sfx_density``; ``cap`` is sparse's (``sound.sfx_max_per_min`` or
    the style's)."""
    preset = SFX_DENSITY.get(density)
    return (cap, SFX_SPACING) if preset is None else preset


def sfx_candidates(
    graphics: list[dict],
    transitions: list[dict],
    moves: list[dict],
    style: str,
    on: set[str] | None = None,
    jokes: list[dict] | None = None,
) -> list[dict]:
    """Events that may carry a sound: graphic entrances, screen transitions (camera overlay entrances) and moves on the
    picture, and punchlines in what is said (``jokes``: ``{t, ref, reason}``, ``t`` the end of the line), each
    ``{kind, t, ref}`` in output time (a punchline with its ``reason``). Plain cuts are never events."""
    kinds = SFX_STYLES.get(style, {}).get("kinds", {})
    on = {"graphics", "transitions", "moves"} if on is None else on
    ev = []
    if "graphics" in on:
        for g in graphics:
            if g.get("kind") == "subscribe":  # the on-screen cursor supplies the click visually; this cue is always silent
                continue
            ev.append({"kind": "graphic", "t": float(g["out0"]), "ref": str(g.get("id", ""))})
    if "transitions" in on:
        for o in transitions:
            ev.append({"kind": "transition", "t": float(o["out0"]), "ref": str(o.get("id", ""))})
    if "moves" in on:
        for m in moves:
            k = str(m.get("kind", ""))
            if k in PRIORITY and not m.get("flow"):  # the flow's slow continuous motion never carries a sound
                ev.append({"kind": k, "t": float(m["out0"]), "ref": str(m.get("id", ""))})
    if "jokes" in on:
        for j in jokes or []:
            ev.append({"kind": "punchline", "t": float(j["t"]), "ref": str(j["ref"]), "reason": str(j["reason"])})
    return sorted((e for e in ev if e["kind"] in kinds), key=lambda e: (e["t"], PRIORITY[e["kind"]], e["ref"]))


def cap_events(
    events: list[dict], cap: int, spacing: float = SFX_SPACING, window: float = WINDOW_S
) -> tuple[list[dict], list[dict]]:
    """Keep events by priority (graphic > transition > punch-in > move), then time, so that no two are closer than
    ``spacing`` and no ``window``-second window holds more than ``cap``. Returns (kept in time order, dropped with
    the reason)."""
    kept: list[dict] = []
    dropped: list[dict] = []
    times: list[float] = []
    for e in sorted(events, key=lambda e: (PRIORITY[e["kind"]], e["t"], e["ref"])):
        t = e["t"]
        i = bisect_left(times, t)
        if any(abs(x - t) < spacing for x in times[max(0, i - 1) : i + 1]):
            dropped.append({**e, "reason": f"within {spacing:g} s of another sound"})
            continue
        times.insert(i, t)
        starts = times[bisect_right(times, t - window) : bisect_right(times, t)]
        if any(bisect_left(times, s + window) - bisect_left(times, s) > cap for s in starts):
            times.pop(i)
            dropped.append({**e, "reason": f"over the cap of {cap} per {window:g} s"})
            continue
        kept.append(e)
    return sorted(kept, key=lambda e: e["t"]), dropped


def accent_peak(y: np.ndarray, sr: int) -> int:
    """Centre of the loudest 10 ms, ignoring isolated sample spikes in a sweep."""
    return int(np.argmax(rms_env_db(y, max(1, round(sr * 0.01)))))


def pause_at(
    t: float, words: list[tuple[float, float]], end: float, guard: float = SFX_SPEECH_GUARD_S
) -> tuple[float, float] | None:
    """The pause around output time ``t`` between the words (``(t0, t1)``, output time), less ``guard`` on each side
    that borders a word; ``(0, end)`` without words; None when ``t`` is inside a word or the pause is used up."""
    if any(a <= t < b for a, b in words):
        return None
    lo = max((b + guard for _a, b in words if b <= t), default=0.0)
    hi = min((a - guard for a, _b in words if a > t), default=end)
    return (lo, hi) if hi > lo else None


def sound_on_speech(
    t: float, y: np.ndarray, sr: int, words: list[tuple[float, float]], guard: float = SFX_SPEECH_GUARD_S
) -> bool:
    """Whether ``y`` placed peaking on ``t`` (``mix_sfx``) plays under a word or within ``guard`` of one
    (the same test ``clear_of_speech`` applies)."""
    a, b = sfx_span(t, y, sr)
    return any(w0 - guard < b and a < w1 + guard for w0, w1 in words)


def fit_length(
    t: float, native_s: float, words: list[tuple[float, float]], end: float
) -> tuple[float, tuple[float, float] | None]:
    """The length to generate for a sound on ``t`` whose pack sound is ``native_s`` long: the pack length, or the room
    in the pause around ``t`` (``pause_at``) when that is shorter and at least ``SFX_FIT_MIN_S``; with the pause to fit
    (None: no pause to fit)."""
    gap = pause_at(t, words, end)
    if gap is None or not words:
        return native_s, None
    room = gap[1] - gap[0]
    if room >= native_s:
        return native_s, gap
    return (room, gap) if room >= SFX_FIT_MIN_S else (native_s, None)


def place_in(t: float, y: np.ndarray, sr: int, gap: tuple[float, float]) -> float:
    """The event time for ``y`` (peaking on it, ``mix_sfx``) nearest ``t`` that keeps the whole sound inside ``gap``."""
    y = y.mean(1) if y.ndim > 1 else y
    lead = accent_peak(y, sr) / sr
    start = min(max(t - lead, gap[0]), gap[1] - len(y) / sr)
    return start + lead


def sfx_span(t: float, y: np.ndarray, sr: int) -> tuple[float, float]:
    """Output time the sound ``y`` (peaking on its event at ``t``, ``mix_sfx``) occupies."""
    y = y.mean(1) if y.ndim > 1 else y
    a = t - accent_peak(y, sr) / sr
    return a, a + len(y) / sr


def clear_of_speech(
    placed: list[dict],
    sounds: dict[str, np.ndarray],
    sr: int,
    words: list[tuple[float, float]],
    end: float,
    slide: float = SFX_SLIDE_S,
    guard: float = SFX_SPEECH_GUARD_S,
) -> tuple[list[dict], list[dict]]:
    """Keep every sound off the dialogue: a sound whose span (``sfx_span``) touches a word (``words``, output-time
    ``(t0, t1)``, padded by ``guard``) moves to the nearest time within ``slide`` of its event where it lands in a pause,
    else it is dropped with the reason, as is one that would run past the edit's audio (``end``) or start before it.
    Returns (kept, each with ``t`` moved and ``moved_s`` when it moved; dropped)."""
    from itertools import accumulate

    busy = sorted((a - guard, b + guard) for a, b in words)
    starts = [a for a, _ in busy]
    stops = sorted(b for _, b in busy)
    latest = list(accumulate((b for _, b in busy), max))
    peaks = {}
    kept: list[dict] = []
    dropped: list[dict] = []
    for e in placed:
        key = e["asset"]
        if key not in peaks:
            y = np.asarray(sounds[key], np.float32)
            peaks[key] = accent_peak(y.mean(1) if y.ndim > 1 else y, sr) / sr, len(y) / sr
        delay, duration = peaks[key]
        a0 = float(e["t"]) - delay
        b0 = a0 + duration
        length, lead = b0 - a0, float(e["t"]) - a0

        def clear(a: float, length: float = length) -> bool:
            # 1 us slack: a sound fitted flush to a pause (``fit_length``, ``place_in``) is whole samples long
            i = bisect_left(starts, a + length - 1e-6)
            return a >= -1e-6 and a + length <= end + 1e-6 and (not i or a + 1e-6 >= latest[i - 1])

        limit = 0.0 if e["kind"] in MOMENT_SOUNDS else slide

        # Only try word edges within sliding distance. Test the original subtraction at the boundary.
        def nearby(edges, offset, at=a0, reach=limit):
            j = bisect_left(edges, at, key=lambda v: v - offset)
            for indices in (range(j - 1, -1, -1), range(j, len(edges))):
                for k in indices:
                    a = edges[k] - offset
                    if abs(a - at) > reach + 1e-9:
                        break
                    yield a

        options = [a0, *nearby(stops, 0.0), *nearby(starts, length)]
        ok = sorted((abs(a - a0), a) for a in options if clear(a))
        if not ok:
            why = "would land on speech" if a0 >= 0.0 and b0 <= end + 1e-9 else "would run outside the edit's audio"
            dropped.append({**e, "reason": f"{why} (no pause within {limit:g} s of the event)"})
            continue
        a = ok[0][1]
        moved = round(a - a0, 4)
        kept.append(
            {**e, "t": a + lead} | ({"moved_s": round(float(e.get("moved_s", 0.0)) + moved, 4)} if abs(moved) > 1e-6 else {})
        )
    return kept, dropped


def mix_sfx(
    mix: np.ndarray,
    sr: int,
    placed: list[dict],
    sounds: dict[str, np.ndarray],
    ref_m: float,
    under_db: float,
    words: list[tuple[float, float]] | None = None,
) -> tuple[np.ndarray, list[dict]]:
    """Each SFX measured alone (max momentary loudness) and placed ``under_db`` under ``ref_m`` (the voice's
    95th-percentile momentary loudness), centred (-3 dB per channel), peaking on its event."""
    out = np.asarray(mix, np.float32).copy()
    n = len(out)
    recs = []
    counts: dict[str, int] = {}
    measured = {}
    spans = sorted((a * sr, b * sr) for a, b in words or [])
    from itertools import accumulate

    starts = [a for a, _ in spans]
    latest = list(accumulate((b for _, b in spans), max))
    for e in placed:
        key = e["asset"]
        if key not in measured:
            y = np.asarray(sounds[key], np.float32)
            y = y.mean(1) if y.ndim > 1 else y
            mm = momentary(np.pad(y, (0, max(0, round(0.4 * sr) - len(y)))), sr)
            measured[key] = y, float(mm.max()) if mm.size else -70.0, accent_peak(y, sr)
        y, mx, peak = measured[key]
        i = round(e["t"] * sr) - peak
        # Duck the entire effect on any overlap so gain modulation cannot move its peak.
        j = bisect_left(starts, i + len(y))
        overlap = j > 0 and latest[j - 1] > i
        count = counts.get(e["asset"], 0)
        counts[e["asset"]] = count + 1
        g = ref_m - under_db - mx - (6 if overlap else 0) - (0, 2, 1, 3)[count % 4]
        lo, hi = max(0, i), min(n, i + len(y))
        if hi > lo:  # at the opening, discard the pre-roll without delaying the peak
            out[lo:hi] += (y[lo - i : hi - i] * np.float32(undb(g) * np.sqrt(0.5)))[:, None]
        recs.append({**e, "gain_db": round(g, 2), "M_max": round(mx + g, 1)})
    return out, recs
