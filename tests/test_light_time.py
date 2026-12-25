"""What the colour near white costs in a whole job, against the curves alone (#1101: at most 5 % more)."""

import importlib.util
from pathlib import Path

import pytest


@pytest.mark.budget
def test_a_corrected_third_costs_at_most_a_twentieth_of_the_job():
    spec = importlib.util.spec_from_file_location("bench_light", Path(__file__).parents[1] / "scripts" / "bench_light.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    got = bench.measure(frames=60, runs=3)
    print("\n", got)
    assert got["more_processor_percent"] <= 5
