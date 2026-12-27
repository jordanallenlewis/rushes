"""Which tests a CI job runs, and in which order (tests/conftest.py).

The times are measured ones (tests/times.json, written by scripts/ci/test_times.py). They only decide where and when a
test runs, never whether: a test or file they do not know gets a guess, a name that is gone is ignored.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

TIMES = Path(__file__).with_name("times.json")
GUESS_S = 0.4  # a test nobody measured: the mean of the suite without its slow tests
WORKERS = 4  # processors of a GitHub runner: a second of a job is worth so many of its tests' seconds
SAMPLE = "sample_run"  # the fixture every worker waits for while the first one makes it
# Group the most specific fixture first, so the tests of an approved edit stay together.
SHARED = ("built", "approved_run", "screen_edit", "screen_cam", "sample_board")


def times() -> dict:
    return json.loads(TIMES.read_text(encoding="utf-8"))


def costs(every: list[str], chosen: list[str], known: dict) -> dict[str, float]:
    """The seconds of each file's ``chosen`` tests. ``every``: all its tests, also those a marker leaves out: the edits of
    the full tier are most of some files' time, and a slice of the fast tier must not be sized by them."""
    quick: dict[str, int] = defaultdict(int)  # tests without a time of their own share the rest of their file's
    rest = dict(known["files"])
    for test in dict.fromkeys(every):
        file = test.split("::")[0]
        if test not in known["slow"]:
            quick[file] += 1
        elif file in rest:
            rest[file] -= known["slow"][test]
    out: dict[str, float] = defaultdict(float)
    for test in chosen:
        file = test.split("::")[0]
        if test in known["slow"]:
            out[file] += known["slow"][test]
        else:
            out[file] += max(0.0, rest[file]) / quick[file] if file in rest else GUESS_S
    return dict(out)


def split(cost: dict[str, float], count: int, first_extra_s: float = 0.0) -> dict[str, int]:
    """The shard (from 0) of each file of ``cost`` (file: seconds of its tests). Whole files go to the lightest shard, the
    slowest first, so module fixtures stay together. ``first_extra_s``: what else the first shard's job does."""
    load = [0.0] * count
    load[0] = first_extra_s * WORKERS
    owner = {}
    for name in sorted(cost, key=lambda f: (-cost[f], f)):
        owner[name] = k = load.index(min(load))
        load[k] += cost[name]
    return owner


def order(tests: list[tuple[str, frozenset[str]]], workers: int, slow: dict[str, float]) -> list[int]:
    """The order for ``--dist worksteal``, as positions in ``tests`` (id, fixtures). Each worker starts on an equal, connected
    part of the list, and an idle one takes from the end of another's part. So every part begins with its share of the
    slow tests, and what is left for the end is short. Only the first part begins with a test of the shared sample
    run: the other workers do something else while it is made."""
    if workers < 2 or len(tests) < 4 * workers:
        return list(range(len(tests)))
    groups: dict[object, list[int]] = defaultdict(list)
    rest = []
    for i, (name, fixtures) in enumerate(tests):
        shared = next((f for f in SHARED if f in fixtures), None)
        if shared:
            groups[shared].append(i)
        elif name in slow:
            groups[i].append(i)
        else:
            rest.append(i)
    cost = lambda i: slow.get(tests[i][0], GUESS_S)  # noqa: E731
    total = {k: sum(map(cost, g)) for k, g in groups.items()}
    size = len(tests) // workers
    parts: list[list[int]] = [[] for _ in range(workers)]
    load = [0.0] * workers
    for k in sorted(groups, key=lambda k: (-total[k], groups[k][0])):
        room = [w for w in range(workers) if len(parts[w]) + len(groups[k]) <= size]
        if not room:
            rest += groups[k]
            continue
        w = min(room, key=lambda w: load[w])
        parts[w] += groups[k]
        load[w] += total[k]
    needs_sample = lambda i: SAMPLE in tests[i][1]  # noqa: E731
    parts.sort(key=lambda p: not any(map(needs_sample, p)))
    for w, part in enumerate(parts):
        part.sort(key=lambda i: (needs_sample(i) == (w > 0), -total[_group(tests, i)], i))
    rest.sort()
    out: list[int] = []
    for w, part in enumerate(parts):
        n = len(rest) if w == workers - 1 else size - len(part)
        out += part + rest[:n]
        del rest[:n]
    return out


def _group(tests: list[tuple[str, frozenset[str]]], i: int) -> object:
    return next((f for f in SHARED if f in tests[i][1]), i)
