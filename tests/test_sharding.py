"""The slices of the suite CI runs (tests/sharding.py): balanced by measured times, and no test is ever lost."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from . import sharding

_p = Path(__file__).resolve().parents[1] / "scripts/ci/test_times.py"
_spec = importlib.util.spec_from_file_location("test_times", _p)
T = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T)

PLAIN = frozenset()
files = st.dictionaries(st.text("abc", min_size=1, max_size=4), st.floats(0, 900), max_size=30)


@given(files, st.integers(1, 8))
def test_every_file_is_in_exactly_one_shard(cost, count):
    owner = sharding.split(cost, count)
    assert owner.keys() == cost.keys() and all(0 <= k < count for k in owner.values())
    assert owner == sharding.split(dict(reversed(cost.items())), count), "every job computes the same split"


def test_the_slices_are_even_in_time_and_the_first_leaves_room_for_the_budgets():
    known = {f"f{i}": float(s) for i, s in enumerate([600, 500, 400, 300, 200, 100, *[10] * 90])}
    owner = sharding.split(known, 3, first_extra_s=100)
    load = [sum(s for f, s in known.items() if owner[f] == k) for k in range(3)]
    assert max(load[0] + 400, *load[1:]) - min(load[0] + 400, *load[1:]) <= 20, load


def test_a_file_costs_what_its_chosen_tests_take():
    """The fast tier's slices were sized by the edits it leaves out: one took 9 minutes, another 18."""
    known = {"files": {"a.py": 100.0, "b.py": 6.0}, "slow": {"a.py::edit": 90.0, "gone.py::x": 50.0}}
    every = ["a.py::edit", "a.py::q1", "a.py::q2", "b.py::q[1]", "b.py::q[2]", "new.py::q"]
    assert sharding.costs(every, every, known) == {"a.py": 100, "b.py": 6, "new.py": sharding.GUESS_S}
    fast = [t for t in every if t not in ("a.py::edit", "b.py::q[2]")]
    assert sharding.costs(every, fast, known) == {"a.py": 10, "b.py": 3, "new.py": sharding.GUESS_S}
    # a test that got faster than its file's old total never makes a cost negative
    assert sharding.costs(["a.py::edit", "a.py::q"], ["a.py::q"], {"files": {"a.py": 80.0}, "slow": {"a.py::edit": 90.0}}) == {
        "a.py": 0
    }


some = st.lists(
    st.tuples(st.sampled_from([0, 0, 0, 7, 30, 90]), st.sampled_from(["", "sample_run", "built", "approved_run"])), max_size=80
)


@given(some, st.integers(1, 6))
def test_the_order_keeps_every_test_once(rows, workers):
    tests = [(f"t{i}", frozenset({f} - {""})) for i, (_, f) in enumerate(rows)]
    got = sharding.order(tests, workers, {f"t{i}": s for i, (s, _) in enumerate(rows) if s})
    assert sorted(got) == list(range(len(tests)))


def test_every_worker_begins_with_slow_tests_and_only_the_first_with_the_sample_run():
    sample = frozenset({"sample_run"})
    slow = {f"s{i}": 100.0 - i for i in range(8)} | {f"r{i}": 50.0 - i for i in range(4)}
    tests = [(f"q{i}", PLAIN) for i in range(88)] + [(n, sample if n[0] == "r" else PLAIN) for n in slow]
    out = [tests[i] for i in sharding.order(tests, 4, slow)]
    size = len(tests) // 4
    first = [out[k * size] for k in range(4)]
    assert all(name in slow for name, _ in first)
    assert [name[0] for name, _ in first] == ["r", "s", "s", "s"]


@pytest.mark.parametrize("shared", sharding.SHARED)
def test_the_tests_of_one_shared_run_go_to_one_worker(shared):
    tests = [(f"q{i}", PLAIN) for i in range(60)] + [(f"b{i}", frozenset({"sample_run", shared})) for i in range(4)]
    out = sharding.order(tests, 4, {})
    assert {out.index(i) // 16 for i in range(60, 64)} in ({0}, {1}, {2}, {3})


def test_the_times_are_read_from_what_pytest_prints(tmp_path):
    run = "{a}s call     tests/test_a.py::test_x[a b]\n9.00s setup    tests/test_a.py::test_x[a b]\n1.50s call     tests/test_a.py::test_y\n"
    got = T.read([run.format(a="6.00"), "2026-01-01T00:00:00Z " + run.format(a="8.00"), run.format(a="30.00")])
    assert got == {"files": {"tests/test_a.py": 9.5}, "slow": {"tests/test_a.py::test_x[a b]": 8.0}}


def test_only_the_controller_collects_worker_times(tmp_path):
    path = tmp_path / "times-3.13-1.json"
    plugins = []
    config = SimpleNamespace(getoption=lambda name: str(path), pluginmanager=SimpleNamespace(register=plugins.append))
    T.pytest_configure(config)
    config.workerinput = {}
    T.pytest_configure(config)
    [collector] = plugins
    for when, duration in [("setup", 50), ("call", 0.499), ("teardown", 2)]:
        collector.pytest_runtest_logreport(SimpleNamespace(when=when, duration=duration, nodeid="one"))
    collector.pytest_sessionfinish()
    assert json.loads(path.read_text()) == {"calls": {"one": 0.499}, "fixtures": 52}


def test_summary_ranks_all_shards_together_and_counts_even_the_tests_below_the_table():
    shards = [
        {"calls": {f"test_{i}": i for i in range(1, 22)}, "fixtures": 5},
        {"calls": {"a[<x> & y]": 21, "edge": 0.5}, "fixtures": 7},
        {"calls": {"b": 23, "short": 0.499}, "fixtures": 10},
    ]
    report = T.summary("3.13", shards)
    assert "Python 3.13 (3 shards)" in report and "275.5 s" in report
    assert "All 25 calls took 276.0 s" in report and "22.0 s including worker waits" in report
    rows = report.split("<pre>\n")[1].split("\n</pre>")[0].splitlines()
    assert [line.split(" s  ")[1] for line in rows] == ["b", "a[&lt;x&gt; &amp; y]", *(f"test_{i}" for i in range(21, 3, -1))]


def test_summary_keeps_the_parallel_baseline_separate_from_budgets_and_other_pythons(tmp_path):
    for name, seconds in [("3.11-1", 99), ("3.13-1", 2), ("3.13-1-budget", 9)]:
        (tmp_path / f"times-{name}.json").write_text(json.dumps({"calls": {name: seconds}, "fixtures": 1}))
    report = T.from_directory("3.13", tmp_path)
    assert "**2.0 s**" in report and "All 2 calls took 11.0 s including the budget tests" in report
    assert report.index("3.13-1-budget") < report.index("3.13-1\n") and "3.11" not in report
    with pytest.raises(SystemExit, match="no test timings"):
        T.from_directory("3.12", tmp_path)


def test_shared_project_is_built_once_and_each_copy_is_private(tmp_path, share_run):
    first, second = tmp_path / "first", tmp_path / "second"

    def make():
        first.mkdir()
        (first / "master").write_bytes(b"original")
        (first / "run.lock").touch()
        return {"parts": [1, 2]}

    result = share_run("isolation", first, make)
    stamp = (first / "master").stat().st_mtime_ns
    result["parts"].clear()
    (first / "master").write_bytes(b"changed")
    second.mkdir()
    (second / "stale").touch()
    assert share_run("isolation", second, lambda: pytest.fail("built twice")) == {"parts": [1, 2]}
    assert list(second.iterdir()) == [second / "master"]
    assert (second / "master").stat().st_mtime_ns == stamp
    assert (second / "master").read_bytes() == b"original"
    (second / "master").unlink()
    assert (first / "master").read_bytes() == b"changed"


def test_the_kept_times_can_be_used():
    kept = sharding.times()
    assert kept == json.loads(sharding.TIMES.read_text(encoding="utf-8")) and kept.keys() == {"files", "slow"}
    assert all(s >= 0 for part in kept.values() for s in part.values())
    known = [f for f in kept["files"] if (sharding.TIMES.parents[1] / f).exists()]
    assert len(known) > 0.8 * len(kept["files"]), "most of the files are gone: run scripts/ci/test_times.py again"


@pytest.mark.parametrize("shard", [1, 2, 3])
def test_a_slice_is_what_split_says(slices, shard):
    """The hook itself (conftest.pytest_collection_modifyitems): the three slices of these files are the whole."""
    assert slices[shard - 1]
    everything = [t for part in slices for t in part]
    assert len(everything) == len(set(everything)) == len(slices.all)


@pytest.fixture(scope="module")
def slices():
    import os
    import subprocess
    import sys

    names = [f"tests/{n}.py" for n in ("test_tooling", "test_ci_scripts", "test_no_runner_retry", "test_sharding")]

    def collected(shard):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "RUSHES_TEST_"))} | {
            "RUSHES_TEST_SHARD": shard
        }
        cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *names]
        out = subprocess.run(cmd, env=env, cwd=_p.parents[2], capture_output=True, encoding="utf-8", check=True).stdout
        return [line for line in out.splitlines() if "::" in line]

    class Parts(list):
        all = collected("")

    return Parts(collected(f"{k}/3") for k in (1, 2, 3))
