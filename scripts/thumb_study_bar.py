#!/usr/bin/env python3
"""Measure the judge bar (#305): how often a run's judged best beats study thumbnails with a similar layout.

    python scripts/thumb_study_bar.py STUDY/cards.json path/to/out/thumbnails.json [...] [--record OUT.json]

STUDY/cards.json is a private, local study set (strong, high-performing thumbnails across genres), measured the way
the thumbnails stage measures its own items (``file``, ``layout``, ``text``, ``frame_scores``, ``score``) and never
committed. Each run's judged best (``judged_best``, else its rank-1 item) meets every study item with the same layout,
and the rules decide. Prints the win rate and exits 1 when it is under the bar (40 %). ``--record`` writes the
measurement as JSON so the number can be recorded.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rushes.thumbs.judge import STUDY_BAR, study_bar


def best_items(run: Path) -> list[dict]:
    items = json.loads(run.read_text(encoding="utf-8"))["items"]
    chosen = [item for item in items if item.get("judged_best")]
    if not chosen:
        chosen = [item for item in items if (item.get("score") or {}).get("rank") == 1][:1]
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("study", type=Path, help="the study set's cards.json (private, local)")
    parser.add_argument("runs", nargs="+", type=Path, help="out/thumbnails.json files of stage runs")
    parser.add_argument("--bar", type=float, default=STUDY_BAR)
    parser.add_argument("--record", type=Path, help="write the measurement here as JSON")
    args = parser.parse_args(argv)
    study = json.loads(args.study.read_text(encoding="utf-8"))
    ours = [item for run in args.runs for item in best_items(run)]
    result = study_bar(ours, list(study.get("items") or study), bar=args.bar)
    for meeting in result["meetings"]:
        print(f"{'won ' if meeting['won'] else 'lost'}  {meeting['layout']:<12}  {meeting['ours']}  vs  {meeting['study']}")
    rate = "n/a" if result["rate"] is None else f"{result['rate']:.0%}"
    print(f"win rate {rate} over {len(result['meetings'])} meetings (bar {args.bar:.0%})")
    if args.record:
        args.record.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0 if result["passes"] else 1


if __name__ == "__main__":
    sys.exit(main())
