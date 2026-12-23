#!/usr/bin/env python3
"""Put a run's thumbnail candidates on the reference set's scale (rushes.thumbs.score, #281).

    python scripts/thumb_rank.py [path/to/out/thumbnails.json ...] [--targets docs/assets/thumbs-target]

Renders and scores every reference, reads the score each candidate got in the thumbnails stage, prints one ranked
table, and exits 1 when a weak candidate (one that fails a scorer rule) scores at or above the weakest reference: the
scorer would then be preferring something its own rules reject.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rushes.thumbs.score import score_targets

TARGETS = Path(__file__).resolve().parents[1] / "docs" / "assets" / "thumbs-target"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="*", type=Path, help="out/thumbnails.json files of stage runs")
    parser.add_argument("--targets", type=Path, default=TARGETS)
    parser.add_argument("--ocr", choices=["auto", "off"], default="off", help="OCR read-back for the references")
    args = parser.parse_args(argv)
    rows = [("reference", name, s) for name, s in score_targets(args.targets, {"ocr": args.ocr}).items()]
    for run in args.runs:
        for item in json.loads(run.read_text(encoding="utf-8"))["items"]:
            if item.get("score"):
                rows.append(("output", f"{run}:{Path(item['file']).name}", item["score"]))
    floor = min(s["total"] for kind, _, s in rows if kind == "reference")
    bad = []
    for kind, name, s in sorted(rows, key=lambda row: -row[2]["total"]):
        failed = sorted(gate for gate, ok in s["gates"].items() if not ok)
        print(f"{s['total']:.3f}  {kind:9}  {name}  {'fails: ' + ', '.join(failed) if failed else 'passes'}")
        if kind == "output" and failed and s["total"] >= floor:
            bad.append(name)
    if bad:
        print(f"weak candidates at or above the weakest reference ({floor:.3f}): {', '.join(bad)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
