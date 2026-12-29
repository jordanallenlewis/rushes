#!/usr/bin/env python3
"""Turn one `rushes run --events` log plus the run's output folder into the public-safe replay.json the page plays.

    rushes run ./take --profile talking-head --events events.jsonl --out ./run
    python3 scripts/make_site_replay.py events.jsonl ./run site/assets/replay/replay.json --clip "CC0 sample take" --machine "24-core CPU, no GPU"

Only stage names, timings, plain-language decisions and counts are kept; no file paths and no host names.
"""

import argparse
import json
import sys
from pathlib import Path

PHASES = {
    "Cut": "ingest analyze transcribe retakes plan cut scan broll cards layout moves".split(),
    "Look & sound": "picture audio matte skin bokeh camoverlay sfx".split(),
    "Package": "graphics chapterstrip scenes spokentype captions".split(),
    "Deliver": "render qa package thumbnails shorts".split(),
}
PHASE_OF = {s: p for p, ss in PHASES.items() for s in ss}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("events")
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--clip", default="sample take")
    ap.add_argument("--machine", default="CPU")
    ap.add_argument("--profile", default="talking-head")
    ap.add_argument(
        "--off", default="matte,skin,bokeh,broll,cards,camoverlay", help="stages the profile leaves off (they finish instantly)"
    )
    a = ap.parse_args()
    ev = [json.loads(l) for l in open(a.events, encoding="utf-8") if l.strip()]
    t0 = ev[0]["t"]
    rel = lambda e: round(e["t"] - t0, 2)
    st: dict = {}
    for e in ev:
        s = e.get("stage")
        if e["type"] == "start":
            st.setdefault(s, {})["start"] = rel(e)
        elif e["type"] == "done":
            d = st.setdefault(s, {})
            d["end"] = rel(e)
            d["skipped"] = e.get("cache") == "skip"
    stages = [
        {
            "name": s,
            "phase": PHASE_OF.get(s, "Deliver"),
            "start": d.get("start", 0),
            "end": d.get("end", 0),
            "off": s in a.off.split(","),
        }
        for s, d in st.items()
    ]
    run = Path(a.run)
    work = run / "work"
    ed = json.load(open(work / "edl.json", encoding="utf-8"))
    sents = {s["id"]: s for s in json.load(open(work / "sentences.json", encoding="utf-8"))["sentences"]}
    flags = json.load(open(work / "flags.json", encoding="utf-8"))["flags"]
    trims = json.load(open(work / "trims.json", encoding="utf-8"))
    dec = []
    why = {"retake": "A later take of the same line is kept", "editor": "Talk aimed at the editor", "false_start": "False start"}
    for sid in ed["cut_sentences"]:
        s = sents[sid]
        f = (flags.get(str(sid)) or ["pause"])[0]
        dec.append({"group": "Cuts", "title": f"Cut: “{s['text'].strip()}”", "why": why.get(f, f), "at": round(s["t0"], 1)})
    for t in trims["items"]:
        dec.append(
            {
                "group": "Cuts",
                "title": f"Trimmed {t['reason']}: “{' '.join(t['words']).strip(' ,.')}”",
                "why": "Word-level trim on aligned word times",
                "at": round(t["t0"], 1),
            }
        )
    for e in ev:
        # "music for the body" is how runs before #460 said "music under the main section"
        if e["type"] == "decided" and e.get("message") in ("music under the main section", "music for the body", "room ambience"):
            ch = e["chosen"]
            dec.append(
                {
                    "group": "Sound",
                    "title": (f"Music bed: {ch}" if "music" in e["message"] else f"Ambience: {ch}"),
                    "why": e.get("reason", ""),
                }
            )
    au = json.load(open(work / "audio.json", encoding="utf-8"))["out"]
    dec.append(
        {
            "group": "Sound",
            "title": f"Loudness {au['I']} LUFS, true peak {au['TP']} dBTP",
            "why": "Levelled to the platform target",
        }
    )
    cap = json.load(open(work / "captions.json", encoding="utf-8"))
    dec.append(
        {
            "group": "Captions",
            "title": f"{cap['chunks']} caption cues burned in, plus SRT and VTT",
            "why": "Readable chunks from the same word times as the cuts",
        }
    )
    for e in ev:
        if e["type"] == "decided" and e.get("message") == "video title":
            dec.append({"group": "Package", "title": f"Title: {e['chosen']['title']}", "why": e.get("reason", "")})
    gates = [e for e in ev if e["type"] == "gate"]
    out = {
        "clip": a.clip,
        "machine": a.machine,
        "profile": a.profile,
        "total_s": round(ev[-1]["t"] - t0, 1),
        "source_s": round(ed["source_duration"], 1),
        "result_s": round(ed["runtime"], 1),
        "stages": stages,
        "phases": list(PHASES),
        "decisions": dec,
        "gates": {"total": len(gates), "passed": sum(1 for g in gates if g["ok"])},
    }
    Path(a.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("wrote", a.out, len(stages), "stages", len(dec), "decisions")
    return 0


sys.exit(main())
