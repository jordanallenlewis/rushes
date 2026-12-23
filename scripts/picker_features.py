"""Score every sampled frame of a take once, offline and without rendering, and cache the picker's features.

    python scripts/picker_features.py RUSH ANALYSIS.json OUT.json [--stride 0.5] [--role main]

Per sampled take time: eyes open (EAR and relative to the take), gaze offset, eye-contact score, smile, jaw opening,
MAR, pucker, brows, face sharpness, pose look-score, and whether the time is in a pause. The ranking experiments and the
regression test read this file instead of decoding the video again.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from rushes.thumbs import pick as P


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("rush"), ap.add_argument("analysis"), ap.add_argument("out")
    ap.add_argument("--stride", type=float, default=0.5)
    ap.add_argument("--words")
    a = ap.parse_args()
    ana = json.loads(Path(a.analysis).read_text(encoding="utf-8"))
    rush = Path(a.rush)
    r = P._rush_entry(ana, rush)
    off = float(r.get("offset") or 0.0)
    faces = [s for s in (r.get("faces") or []) if s.get("box")]
    looks = P.look_scores(faces)
    words = json.loads(Path(a.words).read_text(encoding="utf-8")) if a.words else None
    words = words.get("words", words) if isinstance(words, dict) else words
    meas = P.default_measure()
    t0, t1 = float(faces[0]["t"]), float(faces[-1]["t"])
    times = [round(t0 + i * a.stride, 3) for i in range(int((t1 - t0) / a.stride) + 1)]
    rows = []
    for keys, rgb in P.grab_many(rush, [round(t + off, 3) for t in times], P.MEASURE_W, 0):
        if rgb is None:
            continue
        for k in keys:
            t = round(k - off, 3)
            j = int(np.argmin([abs(float(f["t"]) - t) for f in faces]))
            m = meas(t + off, rgb) if meas else None
            box = (m or {}).get("box")
            H, W = rgb.shape[:2]
            fb = faces[j]["box"][:4]
            fq = P.face_sharpness(rgb, box or [fb[0] * W, fb[1] * H, (fb[0] + fb[2]) * W, (fb[1] + fb[3]) * H])
            contact = P.eye_contact(m, looks[j])
            rows.append(
                {
                    "t": t,
                    "pose": round(float(looks[j]), 4),
                    "ear": None if not m else m.get("ear"),
                    "mar": None if not m else m.get("mar"),
                    "smile": None if not m else m.get("smile"),
                    "jaw_open": None if not m else m.get("jaw_open"),
                    "pucker": None if not m else m.get("pucker"),
                    "gaze": None if not m else m.get("gaze"),
                    "eye_symmetry": None if not m else m.get("eye_symmetry"),
                    "eye_contact": round(float(contact.get("score") or 0.0), 4),
                    "face_sharpness": None if not fq else round(fq["sharpness"], 3),
                    "isotropy": None if not fq else round(fq["isotropy"], 4),
                    "pause": bool(P.pause_at(t, words)) if words else False,
                }
            )
    rows.sort(key=lambda x: x["t"])
    Path(a.out).write_text(json.dumps({"schema": "rushes.picker-features/1", "stride": a.stride, "rows": rows}), encoding="utf-8")
    print(len(rows), "frames ->", a.out)


if __name__ == "__main__":
    main()
