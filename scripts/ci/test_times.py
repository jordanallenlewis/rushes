#!/usr/bin/env python3
"""Write tests/times.json, which balances the CI shards, from the output of one or more test runs.

    gh api repos/<owner>/rushes/actions/jobs/<id>/logs > run.txt    # a `shard` job of a full run: each prints its times
    python3 scripts/ci/test_times.py run.txt [more.txt ...]

In CI each shard runs pytest with -p scripts.ci.test_times --times-file times-PYTHON-SHARD.json.
Combine the downloaded measurements in the job summary with

    python3 scripts/ci/test_times.py --summary 3.13 timings

Every time is the median over the runs that have it. The times of fixtures are left out: most of them are a worker that
waits for another one. Do it again when the slices drift apart; a file nobody measured only gets a guess.
"""

import html
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "tests" / "times.json"
LINE = re.compile(r"(\d+\.\d+)s call +(tests/\S.*?)\s*$", re.M)
SLOW_S = 5.0  # a test this long is placed by itself


# CI loads this module explicitly with -p. Collect the unrounded times at the controller, including
# short tests that pytest omits from --durations. Keep the historical 0.5 s subtotal comparable.
def pytest_addoption(parser):
    parser.addoption("--times-file", help="Write the timings for this CI shard")


def pytest_configure(config):
    if (path := config.getoption("--times-file")) and not hasattr(config, "workerinput"):
        config.pluginmanager.register(Timings(Path(path)))


class Timings:
    def __init__(self, path: Path):
        self.path = path
        self.calls = defaultdict(float)
        self.fixtures = 0.0

    def pytest_runtest_logreport(self, report):
        if report.when == "call":
            self.calls[report.nodeid] += report.duration
        else:
            self.fixtures += report.duration

    def pytest_sessionfinish(self):
        self.path.write_text(json.dumps({"calls": self.calls, "fixtures": self.fixtures}), encoding="utf-8")


def summary(python: str, shards: list[dict], budget: dict | None = None) -> str:
    """Add disjoint slices of one run. Median times below are for balancing future runs only."""
    calls = [(name, seconds) for shard in shards for name, seconds in shard["calls"].items()]
    measured = sum(s for _, s in calls if s >= 0.5)
    fixtures = sum(shard["fixtures"] for shard in shards)
    if budget:
        calls.extend(budget["calls"].items())
        fixtures += budget["fixtures"]
    total = sum(s for _, s in calls)
    rows = [
        f"### Test time for Python {python} ({len(shards)} shards)",
        "",
        f"**{measured:,.1f} s** in parallel test calls of at least 0.5 s.",
        f"All {len(calls):,} calls took {total:,.1f} s" + (" including the budget tests." if budget else "."),
        f"Setup and teardown took {fixtures:,.1f} s including worker waits. Times are summed across workers.",
        "",
        "#### 20 slowest tests",
        "",
        "<pre>",
    ]
    rows.extend(f"{s:8.2f} s  {html.escape(name)}" for name, s in sorted(calls, key=lambda row: (-row[1], row[0]))[:20])
    return "\n".join([*rows, "</pre>"])


def from_directory(python: str, directory: Path) -> str:
    shards, budget = [], None
    for path in sorted(directory.glob(f"times-{python}-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if path.stem.endswith("-budget"):
            budget = data
        else:
            shards.append(data)
    if not shards:
        sys.exit("no test timings received")
    return summary(python, shards, budget)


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
    if sys.argv[1] == "--summary":
        if len(sys.argv) != 4:
            sys.exit(__doc__)
        print(from_directory(sys.argv[2], Path(sys.argv[3])))
        sys.exit(0)
    found = read([Path(p).read_text(encoding="utf-8", errors="replace") for p in sys.argv[1:]])
    if not found["files"]:
        sys.exit("no times in these files: they come from pytest --durations=0")
    OUT.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.name}: {len(found['files'])} files, {len(found['slow'])} slow tests")
