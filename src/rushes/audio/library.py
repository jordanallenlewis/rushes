"""Audio library import (``rushes style audio <folder>``): one licence declaration per folder, auto-tags, and a tag table
the creator corrects.

- ``licence.json`` in a folder (``licence``, ``source``, ``author``, optional ``terms``) covers every audio file under
  it; a deeper ``licence.json`` or a file's own ``<stem>.licence.json`` wins.
- The tagger is plain DSP, deterministic, CPU only: kind (sfx: short; music: a beat or changing level; ambience:
  steady), BPM and first beat (``soundscape.beat_grid``), the first downbeat (the bar phase with the most onset
  strength), and a mood from the tempo. Each tag has a confidence; a tag below ``MIN_CONF`` is left blank.
- ``rushes-tags.csv`` holds one row per file. A row whose values differ from what the tagger last wrote
  (``.rushes-tags.auto.json``) is the creator's correction: it wins and survives a re-import (``by = creator``).
- A file is untagged when its kind is blank, or it is music without a mood. Untagged and unlicensed files are listed by
  the import and refused by the soundscape (``soundscape.read_asset``), never used.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import numpy as np

from . import soundscape as ss

TAGS = "rushes-tags.csv"
AUTO = ".rushes-tags.auto.json"
FOLDER_LICENCE = "licence.json"
FIELDS = ("kind", "mood", "bpm", "beat0", "downbeat0")
COLUMNS = ("file", *FIELDS, "kind_conf", "mood_conf", "beat_conf", "by")
MIN_CONF = 0.5
SFX_MAX_S = 6.0  # s: shorter files are sound effects
PERIODIC = 0.3  # normalised onset autocorrelation above which a file has a beat
STEADY_DB = 0.8  # dB: level spread (0.4 s blocks) below which an aperiodic file is ambience
MOOD_BANDS = (("focus", 0.0, 64.0), ("calm", 64.0, 85.0), ("warm", 85.0, 100.0), ("upbeat", 100.0, 999.0))
BAND_EDGE = 5.0  # bpm from a band's edge for full mood confidence


def folder_licence(path: Path, root: Path) -> dict | None:
    """The nearest ``licence.json`` from ``path``'s folder up to ``root`` (inclusive); None when there is none."""
    d, root = path.parent.resolve(), root.resolve()
    while True:
        f = d / FOLDER_LICENCE
        if f.is_file():
            try:
                doc = json.loads(f.read_text())
            except ValueError:
                return {"problem": f"{f.name} in {d.name} is not valid JSON"}
            return doc if isinstance(doc, dict) else {"problem": f"{f.name} in {d.name} is not a JSON object"}
        if d == root or root not in d.parents:
            return None
        d = d.parent


def _clip(x: float) -> float:
    return round(float(min(1.0, max(0.0, x))), 3)


def periodicity(flux: np.ndarray, fr: float, lo_bpm: float = 60.0, hi_bpm: float = 180.0) -> float:
    """The onset envelope's highest normalised autocorrelation over beat-period lags (0: no beat, 1: a metronome)."""
    f = flux - flux.mean()
    e = float(np.dot(f, f))
    lags = np.arange(int(fr * 60 / hi_bpm), int(fr * 60 / lo_bpm) + 2)
    if e <= 0 or len(f) <= lags[-1]:
        return 0.0
    return max(0.0, max(float(np.dot(f[:-k], f[k:])) for k in lags) / e)


def _frame(t: np.ndarray, fr: float) -> np.ndarray:
    """The onset frame at time ``t``: ``onset_envelope``'s frame k sits at ``k * hop + 1024`` samples (k = t * fr - 2)."""
    return np.round(t * fr - 2).astype(int)


def refine(flux: np.ndarray, fr: float, bpm: float, beat0: float, rounds: int = 3) -> tuple[float, float]:
    """(bpm, first beat) refitted to the onset peaks: each predicted beat snaps to the strongest frame within a quarter
    beat, and a strength-weighted least-squares line through the snapped times gives the new grid."""
    for _ in range(rounds):
        per = 60 / bpm
        idx = np.arange(int((len(flux) / fr - beat0) / per) + 1)
        k = _frame(beat0 + idx * per, fr)
        w = max(1, int(per * fr / 4))
        pts = []
        for i, c in zip(idx, k):
            lo, hi = max(0, c - w), min(len(flux), c + w + 1)
            if hi - lo > 0 and flux[lo:hi].max() > 0:
                j = lo + int(np.argmax(flux[lo:hi]))
                pts.append((i, (j + 2) / fr, float(flux[j])))
        if len(pts) < 4:
            break
        i_, t_, s_ = (np.array(v) for v in zip(*pts))
        slope, icpt = np.polyfit(i_, t_, 1, w=np.sqrt(s_))
        bpm, beat0 = 60 / float(slope), float(icpt) % float(slope)
    return round(bpm, 3), round(beat0, 4)


def downbeat(flux: np.ndarray, fr: float, bpm: float, beat0: float, per_bar: int = 4) -> tuple[float, float]:
    """(first downbeat in s, confidence): the beat phase in the bar whose beats carry the most onset strength."""
    per = 60 / bpm
    k = np.clip(_frame(np.arange(beat0, len(flux) / fr, per), fr), 0, len(flux) - 1)
    near = np.maximum(0, k - 1), k, np.minimum(len(flux) - 1, k + 1)
    sums = np.array([float(sum(flux[n[i::per_bar]].sum() for n in near)) for i in range(per_bar)])
    order = np.argsort(-sums, kind="stable")
    best, second = sums[order[0]], sums[order[1]]
    return round(beat0 + int(order[0]) * per, 4), _clip((best - second) / best if best > 0 else 0.0)


def _lag_strength(flux: np.ndarray, lag: float) -> float:
    f = flux - flux.mean()
    k = round(lag)
    return float(np.dot(f[:-k], f[k:])) / (float(np.dot(f, f)) or 1.0) if 0 < k < len(f) else 0.0


def tag(y: np.ndarray, sr: int) -> dict:
    """The tagger's row for one file (blank where unsure), with its confidences."""
    x = y.mean(1) if y.ndim > 1 else y
    dur = len(x) / sr
    row: dict = dict.fromkeys(FIELDS, "") | {"kind_conf": 0.0, "mood_conf": 0.0, "beat_conf": 0.0}
    if dur < SFX_MAX_S:
        row["kind"], row["kind_conf"] = "sfx", _clip((SFX_MAX_S - dur) / 2)
        return row
    flux = ss.onset_envelope(x, sr)
    fr = sr / 512
    p = periodicity(flux, fr)
    blk = int(sr * 0.4)
    n = len(x) // blk
    spread = float(np.std(10 * np.log10(np.mean(x[: n * blk].reshape(n, blk) ** 2, 1) + 1e-12)))
    if p >= PERIODIC or spread >= STEADY_DB:
        row["kind"] = "music"
        row["kind_conf"] = _clip(max((p - PERIODIC) / 0.2, (spread - STEADY_DB) / 0.4))
    else:
        row["kind"] = "ambience"
        row["kind_conf"] = _clip(min((PERIODIC - p) / 0.2, (STEADY_DB - spread) / 0.4))
    row["beat_conf"] = _clip((p - PERIODIC) / 0.3)
    g = ss.beat_grid(x, sr) if row["kind"] == "music" else None
    if g and row["beat_conf"] >= MIN_CONF:
        bpm, beat0 = g
        if bpm * 2 <= 180 and _lag_strength(flux, fr * 30 / bpm) >= 0.5 * _lag_strength(flux, fr * 60 / bpm):
            g2 = ss.beat_grid(x, sr, lo_bpm=bpm * 1.5)  # accented bars can make half the tempo look strongest
            bpm, beat0 = g2 if g2 else (bpm * 2, beat0)
        bpm, beat0 = refine(flux, fr, bpm, beat0)
        d0, _dconf = downbeat(flux, fr, bpm, beat0)
        row |= {"bpm": round(bpm, 2), "beat0": round(beat0, 4), "downbeat0": d0}
        mood, lo, hi = next(b for b in MOOD_BANDS if b[1] <= bpm < b[2])
        row["mood_conf"] = _clip(min(bpm - lo if lo else BAND_EDGE, hi - bpm) / BAND_EDGE * row["beat_conf"])
        row["mood"] = mood if row["mood_conf"] >= MIN_CONF else ""
    if row["kind_conf"] < MIN_CONF:
        row["kind"] = ""
    return row


def untagged(row: dict | None) -> str | None:
    """Why a table row may not be used (None: tagged)."""
    if not row:
        return f"no row in {TAGS} (run rushes style audio on the folder)"
    if not row.get("kind"):
        return f"untagged: fill its kind in {TAGS}"
    if row["kind"] == "music" and not row.get("mood"):
        return f"untagged: fill its mood in {TAGS}"
    return None


def read_table(folder: Path) -> dict[str, dict] | None:
    """``rushes-tags.csv`` as {relative file: row}; None when the folder has no table."""
    f = Path(folder) / TAGS
    if not f.is_file():
        return None
    return {r["file"]: {k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(f.read_text()))}


def write_table(folder: Path, rows: list[dict]) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, COLUMNS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in sorted(rows, key=lambda r: r["file"]):
        w.writerow({k: r.get(k, "") for k in COLUMNS})
    (Path(folder) / TAGS).write_text(buf.getvalue())


def table_meta(row: dict) -> dict:
    """The soundscape metadata a tagged row gives (``kind``, ``mood``, ``bpm``, ``beat0`` on the first downbeat)."""
    meta: dict = {k: row[k] for k in ("kind", "mood") if row.get(k)}
    if row.get("bpm"):
        meta["bpm"] = float(row["bpm"])
        meta["beat0"] = float(row.get("downbeat0") or row.get("beat0") or 0.0)
    return meta


def _norm(v: object) -> str:
    return "" if v in (None, "") else str(v).strip()


def import_library(folder: Path, allowed_plugins: frozenset[str] = frozenset()) -> dict:
    """Tag every audio file under ``folder`` and write the table. Corrections (rows that differ from the tagger's last
    values) are kept. Returns the files by state: tagged, corrected, untagged, unlicensed."""
    import soundfile as sf  # noqa: PLC0415

    folder = Path(folder).resolve()
    old = read_table(folder) or {}
    auto_f = folder / AUTO
    last_auto = json.loads(auto_f.read_text()) if auto_f.is_file() else {}
    rows, auto, out = [], {}, {"tagged": [], "corrected": [], "untagged": [], "unlicensed": []}
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in ss.AUDIO_EXT):
        rel = path.relative_to(folder).as_posix()
        y, sr = sf.read(str(path), dtype="float32", always_2d=True)
        t = tag(y, sr)
        auto[rel] = {k: _norm(t[k]) for k in FIELDS}
        prev = old.get(rel)
        mine = prev is not None and (
            prev.get("by") == "creator" or any(_norm(prev.get(k)) != v for k, v in last_auto.get(rel, {}).items())
        )
        row = {**prev, "by": "creator"} if mine else {"file": rel, **t, "by": "tagger"}
        rows.append(row)
        why = ss.read_asset(path, "library", allowed_plugins, root=folder).problem or untagged(row)
        state = "corrected" if mine else "tagged"
        if why:
            state = "untagged" if why == untagged(row) else "unlicensed"
        out[state].append({"file": rel, **({"problem": why} if why else {})})
    write_table(folder, rows)
    auto_f.write_text(json.dumps(auto, indent=1, sort_keys=True) + "\n")
    return out | {"table": str(folder / TAGS)}
