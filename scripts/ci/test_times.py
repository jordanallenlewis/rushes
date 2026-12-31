#!/usr/bin/env python3
"""Write tests/times.json, which balances the CI shards, from the output of one or more test runs.

    gh api repos/<owner>/rushes/actions/jobs/<id>/logs > run.txt    # a `shard` job of a full run: each prints its times
    python3 scripts/ci/test_times.py run.txt [more.txt ...]

Every time is the median over the runs that have it. The times of fixtures are left out: most of them are a worker that
waits for another one. Do it again when the slices drift apart; a file nobody measured only gets a guess.
"""

import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "tests" / "times.json"
LINE = re.compile(r"(\d+\.\d+)s call +(tests/\S.*?)\s*$", re.M)
SLOW_S = 5.0  # a test this long is placed by itself


def read(outputs: list[str]) -> dict:
    seen: dict[str, list[float]] = defaultdict(list)
    for text in outputs:
        for seconds, test in LINE.findall(text):
            seen[test].append(float(seconds))
    test_s = {t: statistics.median(v) for t, v in seen.items()}
    files: dict[str, float] = defaultdict(float)
    for t, s in test_s.items():
        files[t.split("::")[0]] += s
    return {
        "files": {f: round(s, 1) for f, s in sorted(files.items())},
        "slow": {t: round(s, 1) for t, s in sorted(test_s.items()) if s >= SLOW_S},
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    found = read([Path(p).read_text(encoding="utf-8", errors="replace") for p in sys.argv[1:]])
    if not found["files"]:
        sys.exit("no times in these files: they come from pytest --durations=0")
    OUT.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.name}: {len(found['files'])} files, {len(found['slow'])} slow tests")
