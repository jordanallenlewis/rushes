""" "What ran" records (DESIGN 8.3): an engine's own account of its call reaches the stage's engine record, locally and
through a remote worker."""

from __future__ import annotations

from rushes.engines import Port, select
from rushes.engines import remote as rm

PORT = Port("rantest", core=False)


@PORT.engine("rantest/says", licence="MIT", backends=("cpu",), params={})
def says(req, ctx):
    ctx.diagnostics({"inference_batches": [4]})  # other diagnostics are not part of the record
    ctx.diagnostics({"ran": {"component": "x", "flags": {"a": True}}})
    return req


def test_an_engine_record_carries_what_ran(ctx_factory):
    ctx = ctx_factory(**{"rantest.engine": "rantest/says", "plugins.allow": ["rantest/says"]})
    assert select("rantest", ctx).run(7, ctx) == 7
    (entry,) = ctx.state["stages"]["rantest"]["engines"]
    assert entry["engine"] == "rantest/says" and entry["ran"] == {"component": "x", "flags": {"a": True}}


def test_a_worker_relays_what_ran():
    eng = object.__new__(rm.RemoteEngine)
    eng._batches = set()
    eng._on_diagnostics({"ran": {"component": "birefnet", "precision": "fp16"}})
    assert eng.run_diagnostics() == {"ran": {"component": "birefnet", "precision": "fp16"}}
    eng._on_diagnostics({"inference_batches": [8]})
    assert eng.run_diagnostics() == {"ran": {"component": "birefnet", "precision": "fp16"}, "worker_inference_batches": [8]}
