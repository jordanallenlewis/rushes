"""``rushes bench llm`` (#463): the share of structured calls valid on the first try, per tier and constraint mode,
read from the text-tier records finished runs left behind."""

import json

import pytest

from rushes import llm
from rushes.bench import llm_first_try, llm_table
from rushes.cli import main
from rushes.stages.plan import plan
from tests.fake_llm import FakeLLM, closed_port_url
from tests.test_plan_package_text import _ctx, _sentences

GOOD = {"topic": "How stations track temperature anomalies",
        "chapters": [{"id": 0, "title": "Temperature anomalies explained"}, {"id": 2, "title": "Comparing two stations"},
                     {"id": 4, "title": "Filling gaps in the record"}]}  # fmt: skip
OUT_OF_ORDER = {**GOOD, "chapters": GOOD["chapters"][::-1]}  # schema-valid; only the code rule rejects it


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    llm.reset_probes()
    f = FakeLLM()
    yield f
    f.close()
    llm.reset_probes()


def _run(tmp_path, name, **values):
    ctx = _ctx(tmp_path, name, **{"llm.local_urls": [], "llm.provider": "openai-compatible", **values})
    _sentences(ctx)
    plan(ctx)


def test_first_try_share_per_tier_and_mode(tmp_path, fake, capsys):
    fake.replies = [json.dumps(GOOD)]
    _run(tmp_path, "a", **{"llm.base_url": fake.url})  # valid first try
    fake.replies = [json.dumps(OUT_OF_ORDER), json.dumps(GOOD)]
    _run(tmp_path, "b", **{"llm.base_url": fake.url})  # valid after the repair round
    fake.replies = [json.dumps(GOOD)]
    _run(tmp_path, "c", **{"llm.base_url": fake.url, "llm.structured_output": "none"})
    _run(tmp_path, "d", **{"llm.base_url": closed_port_url()})  # endpoint down: no call made, not counted

    res = llm_first_try([tmp_path])
    assert res["records"] == 4
    rows = {(r["tier"], r["constraint"]): r for r in res["rows"]}
    assert set(rows) == {("local", "json_schema"), ("local", "none")}
    assert rows["local", "json_schema"] == {"tier": "local", "constraint": "json_schema", "calls": 2, "valid": 2,
                                            "first_try": 1, "first_try_share": 0.5}  # fmt: skip
    assert rows["local", "none"]["first_try_share"] == 1.0
    assert "json_schema" in llm_table(res) and "50%" in llm_table(res)

    assert main(["bench", "llm", "--runs", str(tmp_path), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] and doc["data"]["rows"] == res["rows"]


def test_bench_llm_needs_runs(capsys):
    assert main(["bench", "llm", "--json"]) != 0
    assert "--runs" in capsys.readouterr().out
