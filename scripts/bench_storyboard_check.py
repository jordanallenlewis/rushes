#!/usr/bin/env python3
"""How well `storyboard_match` tells the right part of a recording from a wrong one, measured on finished edits.

    uv run python scripts/bench_storyboard_check.py RUN_FOLDER ... --out numbers.json

A run folder is `<take>/_rushes/<profile>`; it is only read. Its list of cuts says which part of the recording really
plays at every time of the finished video: that is a right pair. Wrong pairs are the recording 0.5, 2 and 10 s beside it, the
same words said another time, another part of the edit, and the other runs' recordings. The result holds numbers only: runs
are numbered, and no name, word or picture is written.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from rushes.broll import norm
from rushes.storyboard import check
from rushes.timeline import video_offset_s

SHIFTS = (0.5, 2.0, 10.0)
BANDS = ((0.0, 1.5, "under 1.5 s"), (1.5, 3.0, "1.5 to 3 s"), (3.0, 1e9, "over 3 s"))


def _inks(ass: Path) -> list[tuple[int, int, int]]:
    """The colours the captions were really written in: the style's own and every one a word lights up in."""
    text = ass.read_text(encoding="utf-8") if ass.is_file() else ""
    found = re.findall(r"^Style: Cap,[^,]*,[^,]*,&H..([0-9A-F]{6})", text, re.M) + re.findall(r"\\1?c&H([0-9A-F]{6})&", text)
    return [tuple(bytes.fromhex(c)[::-1]) for c in dict.fromkeys(found)][:4]


class Run:
    def __init__(self, folder: Path):
        work = folder / "work"
        read = lambda n: json.loads((work / f"{n}.json").read_text()) if (work / f"{n}.json").is_file() else {}  # noqa: E731
        self.edl, self.ingest, words = read("edl"), read("ingest"), read("words")
        self.words = words.get("words", []) if isinstance(words, dict) else words
        self.fps = float(self.edl.get("out_fps") or self.edl["fps"])
        self.pieces = self.edl["pieces"]
        self.main = Path(self.ingest["main"])
        master = json.loads((folder / "out/master.json").read_text()) if (folder / "out/master.json").is_file() else {}
        from rushes.timeline import master_offset_s

        lead = round(master_offset_s(self.edl, master) * self.fps)
        self.film = check.Film(folder / "out/master.mp4", self.fps, lead, (0, 0), voice=work / "voice.wav")
        self.spans = read("broll").get("spans") or []
        self.over = [*self.spans, *(read("graphics").get("cues") or [])]
        self.cards = [c for c in read("graphics").get("cues") or [] if c.get("clip") and c.get("box")]
        self.moves = read("moves").get("moves") or []
        self.cues = [c for c in (read("captions").get("placement") or {}).get("cues") or [] if c.get("box")]
        self.inks = _inks(work / "captions.ass") if master.get("captions_burned") else []
        self.add = video_offset_s(self.ingest, "main")
        self.end = float(self.ingest["duration"])

    def spoken(self, a: float, b: float) -> float:
        return sum(max(0.0, min(b, w["t1"]) - max(a, w["t0"])) for w in self.words)

    def again(self, p: dict) -> list[float]:
        """Where else the first four words of a piece are said: the start that puts them at the same place."""
        inside = [i for i, w in enumerate(self.words) if w["t0"] >= p["src0"] - 0.05 and w["t1"] <= p["src1"] + 0.05]
        if len(inside) < 4:
            return []
        said, key = [norm(w["w"]) for w in self.words], [norm(self.words[i]["w"]) for i in inside[:4]]
        lead = self.words[inside[0]]["t0"] - p["src0"]
        found = [i for i in range(len(said) - 3) if said[i : i + 4] == key and i != inside[0]]
        return [self.words[i]["t0"] - lead for i in found]


def sounds(k: int, runs: list[Run], rows: list[dict]) -> None:
    r = runs[k]
    for i, p in enumerate(r.pieces):
        a, b, f0, f1 = p["src0"], p["src1"], p["f0"], p["f1"]
        length = b - a

        def add(pair: str, value: float | None, start: float, own: Run = r) -> None:
            spoken = round(own.spoken(start, start + (f1 - f0) / r.fps), 2)  # noqa: B023
            rows.append({"run": k, "what": "sound", "pair": pair, "s": round(length, 2), "spoken": spoken, "value": value})  # noqa: B023

        add("right", r.film.sounds_like(f0, f1, a), a)
        for s in SHIFTS:
            for u in (a - s, a + s):
                if u >= 0 and u + length <= r.end:
                    add(f"{s:g} s beside", r.film.sounds_like(f0, f1, u), u)
        for u in r.again(p):
            add("same words again", r.film.sounds_like(f0, f1, u), u)
        for step in (1, 3):
            q = r.pieces[(i + step) % len(r.pieces)]
            if q is not p and abs(q["src0"] - a) > length:
                add("another part", r.film.sounds_like(f0, f1, q["src0"]), q["src0"])
        for o in runs[k + 1 :][:1] or runs[:1]:
            if o is not r and o.main != r.main and o.film.voice and i < o.end / max(length, 0.1):
                film = check.Film(r.film.path, r.fps, r.film.lead, (0, 0), voice=o.film.voice)
                film._waves = {"film": r.film._wave("film"), "voice": o.film._wave("voice")}
                add("another recording", film.sounds_like(f0, f1, min(i * length, o.end - length)), i * length, o)


def pictures(k: int, runs: list[Run], rows: list[dict], most: int) -> None:
    r = runs[k]
    free = [p for p in r.pieces if not any(s["f0"] <= (p["f0"] + p["f1"]) // 2 < s["f1"] for s in r.over)]
    for i, p in enumerate(free[:: max(1, -(-len(free) // most))]):
        f, mid, length = (p["f0"] + p["f1"]) // 2, check.source_s(p, (p["f0"] + p["f1"]) // 2, r.fps), p["src1"] - p["src0"]
        seen = r.film.frame(f)
        if seen is None:
            continue

        def add(pair: str, path: Path, t: float) -> None:
            still = check._still(path, t, None)
            if still is None:
                return
            same, points = check.picture_match(seen, still)  # noqa: B023
            detail = min(len(check.details(seen)[0]), len(check.details(still)[0]))  # noqa: B023
            rows.append({"run": k, "what": "picture", "pair": pair, "s": round(length, 2), "value": points, "same": bool(same),  # noqa: B023
                         "detail": detail, "light": round(float(seen.mean()), 1)})  # fmt: skip # noqa: B023

        add("right", r.main, mid + r.add)
        for s in SHIFTS:
            t = mid + s if mid + s < r.end else mid - s
            add(f"{s:g} s beside", r.main, t + r.add)
        q = r.pieces[(r.pieces.index(p) + max(1, len(r.pieces) // 2)) % len(r.pieces)]
        if q is not p:
            add("another part", r.main, (q["src0"] + q["src1"]) / 2 + r.add)
        for o in runs[k + 1 :][:1] or runs[:1]:
            if o.main != r.main:
                add("another recording", o.main, o.end * (i + 0.5) / most)
    some = free[:: max(1, -(-len(free) // most))]
    mid = lambda p: (p["f0"] + p["f1"]) // 2  # noqa: E731
    shown = [r.film.frame(mid(p)) for p in some]
    there = [check._still(r.main, check.source_s(p, mid(p), r.fps) + r.add, None) for p in some]
    a, b = ([None if x is None else check.details(x) for x in xs] for xs in (shown, there))
    for i in range(len(some)):  # which part of the edit is shown: the right one against the best of the others
        score = [check.spots(a[i], y)[0] if a[i] and y else 0 for y in b]
        others = [v for j, v in enumerate(score) if j != i]
        if others:
            length = round(some[i]["src1"] - some[i]["src0"], 2)
            row = {"run": k, "what": "rank", "s": length, "right": score[i], "other": max(others)}
            rows.append({**row, "pair": "right", "value": round(score[i] / max(1, max(others)), 2)})
    files = {x["insert"]: x for x in r.spans}
    for s in r.spans:  # pictures laid over the voice: the three looks of the check
        wrong = [("another part", x, 0.0) for name, x in files.items() if name != s["insert"]][:4]
        frames: dict[float, object] = {}
        for pair, x, off in [("right", s, 0.0), ("2 s beside", s, 2.0), *wrong]:
            path, n, looks = Path(str(x["file"])), s["f1"] - s["f0"], []
            video = path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp")
            if not path.is_file() or (off and not video):
                continue
            for share in (0.5, 0.25, 0.75):
                seen = frames.setdefault(share, None)
                if seen is None:
                    seen = frames[share] = r.film.frame(s["f0"] + round(n * share))
                still = check._still(path, off + (int(x.get("clip_f0") or 0) + round(n * share)) / r.fps if video else None, None)
                if seen is not None and still is not None:
                    looks.append(check.picture_match(seen, still))
            if looks:
                values = [v for _, v in looks if v is not None]
                rows.append({"run": k, "what": "insert", "pair": pair, "s": round(n / r.fps, 2), "same": any(ok for ok, _ in looks),
                             "value": max(values, default=None), "looks": [v for _, v in looks]})  # fmt: skip


def overlays(k: int, runs: list[Run], rows: list[dict], most: int) -> None:
    """Captions, cards and camera moves in the finished picture; the wrong pair is the same place while there is none."""
    r = runs[k]
    row = lambda what, pair, value: rows.append({"run": k, "what": what, "pair": pair, "s": 9.0, "value": value})  # noqa: E731
    for c in r.cues[:: max(1, -(-len(r.cues) // most))] if r.inks else []:
        seen = r.film.frame(int((c["t0"] + c["t1"]) / 2 * r.fps))
        row("caption", "right", None if seen is None else check._ink(seen, c["box"], r.inks))
        gaps = [(a["t1"], b["t0"]) for a, b in zip(r.cues, r.cues[1:]) if b["t0"] - a["t1"] > 0.25]
        if gaps:
            a, b = min(gaps, key=lambda g: abs(g[0] - c["t0"]))
            seen = r.film.frame(int((a + b) / 2 * r.fps))
            row("caption", "no caption there", None if seen is None else check._ink(seen, c["box"], r.inks))
    for c in r.cards:
        mid, n = (int(c["f0"]) + int(c["f1"])) // 2, int(c["f1"]) - int(c["f0"])
        for pair, f in (("right", mid), ("no card there", int(c["f0"]) - 12 if int(c["f0"]) > n else int(c["f1"]) + 12)):
            row("card", pair, check._Look.unlike(r.film.frame(f), c, (mid - int(c["f0"])) / r.fps))
    grown = [m for m in r.moves if float(m["scale1"]) > float(m["scale0"]) + 1e-6]
    still = [p for p in r.pieces if not any(m["f0"] < p["f1"] and p["f0"] < m["f1"] for m in r.moves)]
    for m in grown[:: max(1, -(-len(grown) // most))]:
        size = check.growth(r.film, r.main, r.pieces, r.over, r.add, (int(m["f0"]), int(m["f1"]) - 1))
        plan = float(m["scale1"]) / float(m["scale0"]) - 1
        row("camera", "right", None if size is None else (size - 1) / plan)
    for p in still[:most]:  # nothing moves: what would be measured of a usual push-in of 6 %
        size = check.growth(r.film, r.main, r.pieces, r.over, r.add, (int(p["f0"]), int(p["f1"]) - 1))
        row("camera", "no move there", None if size is None else (size - 1) / 0.06)


def table(rows: list[dict]) -> str:
    out = []
    for what, limit in (
        ("sound", check.SAME_SOUND),
        ("picture", check.SPOTS),
        ("rank", 1),
        ("insert", check.SPOTS),
        ("caption", check.INK),
        ("card", 2 * check.FAR),
        ("camera", check.MOVED),
    ):
        out.append(f"\n{what}, limit {limit}")
        for lo, hi, name in BANDS:
            mine = [r for r in rows if r["what"] == what and lo <= r["s"] < hi]
            for pair in dict.fromkeys(r["pair"] for r in mine):
                got = [r for r in mine if r["pair"] == pair]
                v = sorted(r["value"] for r in got if r["value"] is not None)
                if what == "sound":
                    v = sorted(r["value"] for r in got if r["value"] is not None and r["spoken"] >= check.SPOKEN_S)
                good = lambda x: x <= limit if what == "card" else x >= limit  # noqa: B023, E731
                bad = sum(good(x) != (pair == "right") for x in v)
                q = lambda x: round(v[int(x * (len(v) - 1))], 3)  # noqa: B023, E731
                nums = (
                    f"min {q(0)} p5 {q(0.05)} median {q(0.5)} p95 {q(0.95)} max {q(1)}, over the limit wrongly {bad}" if v else ""
                )
                out.append(f"  {name:12} {pair:18} {len(got):4} pairs, {len(v):4} compared  {nums}")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--pictures", type=int, default=12, help="parts per run whose picture is compared")
    ap.add_argument("--no-sound", action="store_true")
    ap.add_argument("--overlays", action="store_true", help="captions, cards and camera moves instead of sound and picture")
    a = ap.parse_args()
    runs, rows = [Run(p) for p in a.runs], []
    for k in range(len(runs)):
        if a.overlays:
            overlays(k, runs, rows, a.pictures)
        else:
            if not a.no_sound:
                sounds(k, runs, rows)
            pictures(k, runs, rows, a.pictures)
        print(f"run {k + 1} of {len(runs)}: {sum(r['run'] == k for r in rows)} pairs", file=sys.stderr, flush=True)
        if a.out:
            a.out.write_text(json.dumps(rows))
    print(table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
