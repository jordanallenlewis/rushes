import json
import socket
from io import BytesIO
from pathlib import Path

import pytest

from rushes import disclosure, job_report, llm, roles
from tests.conftest import has_ffmpeg
from tests.test_plan_package_text import _ctx, _sentences

CLI = "cli:codex"
CFG = {"provider": "auto", "services": [CLI], "frames": True, "pins": ["review=auto"]}


@pytest.mark.parametrize("mode", ["local", "first", "best"])
def test_jobs(mode, monkeypatch):
    monkeypatch.setattr(llm, "detect_local", lambda cfg: ("http://127.0.0.1/v1", "demo", "up"))
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
    calls = []

    def complete(self, *args):
        calls.append(self.cfg["provider"])
        if calls[-1] != CLI:
            raise llm.LLMError("timeout")
        return '{"ok":true}'

    monkeypatch.setattr(llm.Provider, "complete", complete)
    for job, row in roles.JOBS.items():
        calls.clear()
        answer = llm.ask_tiers({**CFG, "routing": mode, "job": job}, "s", "u", {"type": "object"})
        remote = mode != "local" and not row.frames and (mode == "best" or row.hard)
        assert calls == ["openai-compatible"] + ([CLI] if remote else []), job
        assert bool(answer.data) == remote


def test_local_no_network(monkeypatch):
    calls = []
    monkeypatch.setattr(socket.socket, "connect", lambda *args: calls.append(args))
    cfg = {**CFG, "provider": "openai-compatible", "base_url": "https://example.invalid/v1", "routing": "local"}
    for job in roles.JOBS:
        assert llm.ask_tiers({**cfg, "job": job}, "s", "u", {}).data is None
    assert not calls


def test_consent():
    assert roles.order({**CFG, "routing": "best", "job": "review", "frames": False}) == []
    cfg = {**CFG, "routing": "best", "job": "plan", "pins": ["plan=off"]}
    assert not llm.tiers(cfg)[0]
    assert not llm.tiers({**cfg, "job": "review"})[0]
    assert not llm.tiers({**cfg, "job": "review", "pins": ["review=local"], "frames": False})[0]


def test_fallback_audit(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    _sentences(ctx)
    cfg = {
        **CFG,
        "routing": "best",
        "job": "plan",
        "pins": ["plan=" + CLI],
        "provider": "openai-compatible",
        "base_url": "http://127.0.0.1/v1",
    }

    def fail(*args):
        raise llm.ProviderUnavailable("signed out")

    def reply(*args, **kw):
        return BytesIO(json.dumps({"choices": [{"message": {"content": '{"ok":true}'}}]}).encode())

    monkeypatch.setattr("rushes.agent.text.complete", fail)
    monkeypatch.setattr(llm._DIRECT, "open", reply)
    with disclosure.bound(ctx):
        assert llm.ask_tiers(cfg, "s", "u", {}).data == {"ok": True}
    assert [(a["service"], a["outcome"], a["sent"]) for a in ctx._shared["ai_jobs"]] == [
        (CLI, "failed", []),
        ("local", "accepted", ["text"]),
    ]


@pytest.mark.parametrize("cards", [False, True])
def test_plan_ideas(tmp_path, monkeypatch, cards):
    from rushes.stages.plan import plan

    ctx = _ctx(tmp_path, **{"llm.routing": "local", "llm.pins": ["plan=off"], "cards.enabled": cards})
    _sentences(ctx)
    monkeypatch.setattr(llm, "detect_local", lambda cfg: ("http://127.0.0.1/v1", "demo", "up"))
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
    ideas = [{"id": 0, "kind": "card", "idea": "A map"}]

    def complete(self, system, user, schema):
        assert ('"card"' in system) == cards
        kinds = schema["properties"]["ideas"]["items"]["properties"]["kind"]["enum"]
        assert ("card" in kinds) == cards
        return json.dumps({"ideas": ideas})

    monkeypatch.setattr(llm.Provider, "complete", complete)
    with disclosure.bound(ctx):
        plan(ctx)
    assert json.loads(ctx.w("plan.json").read_text())["ideas"] == (ideas if cards else [])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_sample_review(tmp_path, monkeypatch):
    from PIL import Image

    from rushes.draft_review import review
    from rushes.util import run

    ctx = _ctx(tmp_path)
    _sentences(ctx)
    master = tmp_path / "sample.mp4"
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            Path("examples/sample-take/take.mp4"),
            "-t",
            "4",
            "-vf",
            "scale=320:-2,drawbox=color=black:t=fill:enable='between(t,1.9,2.2)'",
            "-an",
            master,
        ]
    )
    cfg = {**CFG, "routing": "local", "provider": "openai-compatible", "base_url": "http://127.0.0.1/v1"}

    def answer(req, **kw):
        content = json.loads(req.data)["messages"][1]["content"]
        data = json.loads(content[0]["text"])
        import base64

        findings = []
        if data["captions"][0]["text"] == "Welcom":
            findings.append({"kind": "caption", "time": 0.56, "reason": "Welcom misses e", "replacement": "Welcome"})
        if data["cuts"][0] == 1.7 and data["sound"]["I"] == -16:
            findings.append({"kind": "cut", "time": 1.7, "reason": "Cuts through sample"})
        for t, image in zip(data["times"], content[1:], strict=True):
            jpg = base64.b64decode(image["image_url"]["url"].split(",")[1])
            if Image.open(BytesIO(jpg)).convert("L").getextrema()[1] < 8:
                findings.append({"kind": "picture", "time": t, "reason": "Black frame"})
        return BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps({"findings": findings})}}]}).encode())

    monkeypatch.setattr(llm._DIRECT, "open", answer)
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
    with disclosure.bound(ctx):
        got = review(cfg, master, 4, [1.7], [{"t0": 0.56, "t1": 1.1, "text": "Welcom"}], {"I": -16})
    assert {f["kind"] for f in got} == {"picture", "caption", "cut"}
    assert got[0]["replacement"] == "Welcome"


def test_studio(tmp_path, monkeypatch):
    from rushes import settings
    from rushes.contract import RushesError
    from rushes.serve import ai

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    doc = {"mode": "first", "frames": False, "services": [CLI], "pins": {"retakes": "off", "plan": CLI}}
    ai.choose_jobs(doc)
    assert settings.read()["llm.routing"] == "first"
    assert settings.read()["llm.pins"] == ["retakes=off", "plan=" + CLI]
    for bad in [{"frames": "yes"}, {"mode": "any"}, {"services": ["unknown"]}, {"pins": {"review": CLI}}]:
        with pytest.raises(RushesError):
            ai.choose_jobs({**doc, **bad})
    ai.choose("none")
    assert not settings.read().get("llm.routing")


def test_benchmark():
    from rushes.roles import benchmark

    records = [
        {"job": "plan", "service": s, "version": "1", "outcome": result}
        for s, result in [("a", "failed"), ("b", "accepted"), ("b", "failed")]
    ]
    assert benchmark(records)["order"]["plan"] == ["b", "a"]


def test_machine_permissions_do_not_travel():
    from rushes.profile_history import refusals

    for key, value in [("frames", True), ("routing", "best"), ("services", [CLI]), ("pins", ["review=auto"])]:
        assert refusals({"llm." + key: value})


def test_review_suggestions(tmp_path):
    from rushes import review_pack
    from tests.test_review_pack import _fixed_edit, _write_run

    _write_run(tmp_path, _fixed_edit())
    cue = review_pack.build(tmp_path)["captions"][0]
    finding = {"time": cue["t0"], "kind": "caption", "replacement": "Welcome", "reason": "missing letter"}
    (tmp_path / "work/draft/draft.json").write_text(json.dumps({"findings": [finding]}))
    pack = review_pack.build(tmp_path, draft=True)
    assert pack["findings"][0]["decision"] == {"id": cue["id"], "rev": cue["rev"], "action": "change", "text": "Welcome"}


def test_disabled_is_legacy(tmp_path):
    from rushes import reply_cache

    cfg = _ctx(tmp_path).profile.section("llm")
    legacy = {k: v for k, v in cfg.items() if k not in {"routing", "services", "pins", "frames"}}
    assert reply_cache.request_params(cfg) == reply_cache.request_params(legacy)
    assert roles.for_job(cfg, "plan") == cfg
    assert roles.ideas(cfg, []) == {}


def test_measured_order_and_local_first(tmp_path, monkeypatch):
    path = tmp_path / "scores.json"
    monkeypatch.setattr(job_report, "BENCHMARK", path)
    cfg = {**CFG, "routing": "best", "job": "plan"}
    path.write_text(json.dumps({"order": {"plan": [CLI, "local"]}}))
    assert roles.order(cfg) == [CLI, "local"]
    assert roles.order({**cfg, "routing": "first"}) == ["local", CLI]
    assert roles.order({**cfg, "routing": "local", "pins": ["plan=" + CLI]}) == ["local"]
    assert roles.order({**cfg, "job": "judge", "pins": ["judge=" + CLI]}) == ["local"]


def test_frames_still_need_ocr(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    _sentences(ctx)
    cfg = {**CFG, "routing": "best", "job": "judge", "services": ["openai"], "provider": "openai", "images": ["data"]}
    monkeypatch.setattr(llm.Provider, "_openai", lambda *a: pytest.fail("sent frames"))
    with disclosure.bound(ctx):
        assert not llm.ask_tiers(cfg, "s", "u", {}).data
    assert ctx._shared["ai_jobs"][0]["sent"] == []


def test_short_picks_are_limited_to_candidates(monkeypatch):
    from rushes.stages.shorts import find_windows

    spans = [{"id": k, "t0": k * 5, "t1": k * 5 + 4, "text": "Here is a good clip."} for k in range(3)]
    monkeypatch.setattr(llm, "detect_local", lambda cfg: ("http://127.0.0.1/v1", "demo", "up"))
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
    monkeypatch.setattr(llm.Provider, "complete", lambda *a: '{"index":1}')
    assert find_windows(spans, 3, 5, 1, {"routing": "local", "provider": "auto"})[0]["from"] == 1
    monkeypatch.setattr(llm.Provider, "complete", lambda *a: '{"index":999}')
    assert find_windows(spans, 3, 5, 1, {"routing": "local", "provider": "auto"}) == find_windows(spans, 3, 5, 1)


def test_no_loopback_redirects():
    import urllib.request

    handler = next(h for h in llm._DIRECT.handlers if isinstance(h, urllib.request.HTTPRedirectHandler))
    request = urllib.request.Request("http://127.0.0.1/v1/models")
    assert handler.redirect_request(request, None, 302, "redirect", {}, "https://example.invalid") is None


def test_qa_job_report(tmp_path):
    from rushes.artifacts import read_artifact, write_artifact

    ctx = _ctx(tmp_path, **{"llm.routing": "local"})
    write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "failed": [], "gates": {}})
    with disclosure.bound(ctx):
        roles.record({"routing": "local", "job": "plan"}, "local", "accepted", True, "v1")
    job_report.finish_report(ctx)
    assert read_artifact(ctx.o("qa.json"), "qa")["ai_jobs"] == [
        {"job": "plan", "service": "local", "sent": ["text"], "outcome": "accepted", "version": "v1", "model": None}
    ]
    ctx.profile.values["llm.routing"] = ""
    job_report.finish_report(ctx)
    assert "ai_jobs" not in read_artifact(ctx.o("qa.json"), "qa")


def test_a_job_kept_on_this_computer_never_goes_to_a_service():
    for mode in ("first", "best"):
        for key in roles.JOBS:
            assert roles.order({**CFG, "routing": mode, "job": key, "pins": [f"{key}=local"]}) == ["local"]


def test_a_cached_stage_keeps_what_it_sent(tmp_path):
    from rushes.artifacts import read_artifact, write_artifact

    ctx = _ctx(tmp_path, **{"llm.routing": "best"})

    def report(*jobs):
        ctx._shared.pop("ai_jobs", None)
        write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "failed": [], "gates": {}})  # QA ran again
        with disclosure.bound(ctx):
            for job, service in jobs:
                roles.record({"routing": "best", "job": job}, service, "accepted", True)
        job_report.finish_report(ctx)
        return [(a["job"], a["service"]) for a in read_artifact(ctx.o("qa.json"), "qa")["ai_jobs"]]

    assert report(("plan", CLI), ("package", CLI)) == [("package", CLI), ("plan", CLI)]
    assert report() == [("package", CLI), ("plan", CLI)]  # every stage cached
    assert report(("plan", "local")) == [("package", CLI), ("plan", "local")]  # asked again: only its new attempts


def test_shipped_order_claims_no_measurement():
    assert job_report.recommendations() == {}


def test_retake_pin(tmp_path, monkeypatch):
    from rushes.stages.retakes import retakes

    ctx = _ctx(tmp_path, **{"llm.routing": "best", "llm.services": [CLI], "llm.pins": ["retakes=" + CLI]})
    _sentences(ctx)
    monkeypatch.setattr("rushes.agent.text.complete", lambda *a: ('{"0":["tangent"]}', "1.0"))
    with disclosure.bound(ctx):
        retakes(ctx)
    assert json.loads(ctx.w("flags.json").read_text())["model"] == {"0": ["tangent"]}


def test_job_settings_round_trip(tmp_path, monkeypatch):
    from rushes.profiles import load
    from rushes.serve import ai

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    doc = {"mode": "local", "services": [], "frames": True, "pins": {"plan": "off"}}
    ai.choose_jobs(doc)
    data = ai.services(load("talking-head").section("llm"), "talking-head")["routing"]
    assert all(data[k] == v for k, v in doc.items())
    assert {job["id"] for job in data["jobs"]} == roles.JOBS.keys()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.e2e
def test_draft_audit(sample_run, tmp_path, monkeypatch):
    from rushes.draft import run_draft
    from tests.test_draft import _ctx as draft_context

    # Reuse the take store but give the draft an empty output folder to prove it writes no final QA.
    ctx = draft_context(sample_run.take, tmp_path / "run", ["render.width=320", "render.height=180"])
    ctx.profile.values.update(
        {
            "llm.routing": "local",
            "llm.frames": True,
            "llm.provider": "openai-compatible",
            "llm.base_url": "http://127.0.0.1/v1",
            "llm.pins": ["review=auto", "ideas=off", "plan=off", "retakes=off"],
        }
    )

    def answer(req, **kw):
        body = json.loads(req.data)
        parts = body["messages"][1]["content"]
        assert len(parts) > 1
        assert json.loads(parts[0]["text"])["sound"]["I"]
        return BytesIO(json.dumps({"choices": [{"message": {"content": '{"findings":[]}'}}]}).encode())

    monkeypatch.setattr(llm._DIRECT, "open", answer)
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
    rec = run_draft(ctx)
    audit = json.loads(ctx.w("draft/qa.json").read_text())
    assert audit["ai_jobs"] == rec["ai_jobs"]
    from rushes.skill_guides import guidance

    assert rec["ai_jobs"][-1] == {
        "skills": guidance("review")[1],
        "job": "review",
        "service": "local",
        "version": "demo",
        "model": "demo",
        "sent": ["text", "frames"],
        "outcome": "accepted",
    }
    assert not ctx.o("qa.json").exists()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.e2e
def test_local_run_audit_without_network(sample_run, monkeypatch):
    from rushes.pipeline import run
    from tests.conftest import _blocked
    from tests.test_draft import _ctx as context

    ctx = context(sample_run.take, sample_run.out)
    ctx.profile.values.update(
        {
            "llm.routing": "local",
            "llm.provider": "openai-compatible",
            "llm.base_url": "https://example.invalid/v1",
            "llm.services": ["openai-compatible", CLI],
            "llm.pins": ["retakes=" + CLI],
        }
    )
    calls = []
    refuse = _blocked(calls)
    monkeypatch.setattr(socket.socket, "connect", refuse("connect"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("lookup"))
    monkeypatch.setattr("rushes.agent.text.complete", lambda *args: pytest.fail("ran external program"))
    # Exercise every routed job again, including those with no answer. A cached audit cannot pass.
    ctx.w("ai_jobs.json").unlink(missing_ok=True)
    assert run(ctx, only=list(job_report.STAGE_JOBS), force=True)
    assert calls == []
    audit = json.loads(ctx.o("qa.json").read_text())["ai_jobs"]
    assert audit == json.loads(ctx.w("ai_jobs.json").read_text())
    assert {"retakes", "plan", "package", "ideas"} <= {a["job"] for a in audit}
    assert all(a["service"] == "rules" and a["sent"] == [] for a in audit)


def test_benchmark_command_drives_routing(monkeypatch, tmp_path):
    import sys

    from scripts import bench_jobs

    ctx = _ctx(tmp_path, **{"llm.routing": "best", "llm.services": [CLI], "llm.frames": True, "llm.pins": ["review=auto"]})
    path = tmp_path / "job-order.json"
    monkeypatch.setattr(job_report, "BENCHMARK", path)
    monkeypatch.setattr(bench_jobs, "load", lambda name: ctx.profile)
    monkeypatch.setattr(sys, "argv", ["bench_jobs.py", "--profile", "talking-head"])
    monkeypatch.setattr(llm, "detect_local", lambda cfg: ("http://127.0.0.1/v1", "stand-in/1", "up"))

    def complete(self, system, prompt, schema):
        question, first, _ = prompt.splitlines()
        key, good = next((key, good) for key, (q, good, _) in bench_jobs.CASES.items() if q == question)
        if self.cfg["provider"] == CLI:
            self.version = "program/1"
        if (key == "plan") != (self.cfg["provider"] == CLI):
            return '{"pick":"A"}'
        return json.dumps({"pick": "A" if first[3:] == good else "B"})

    monkeypatch.setattr(llm.Provider, "complete", complete)
    bench_jobs.main()
    result = json.loads(path.read_text())
    assert set(result["order"]) == set(roles.JOBS)
    assert result["scores"]["plan"][CLI]["versions"] == ["program/1"]
    cfg = ctx.profile.section("llm")
    assert roles.order({**cfg, "job": "plan"}) == [CLI, "local"]
    assert roles.order({**cfg, "job": "package"}) == ["local", CLI]
    assert roles.order({**cfg, "job": "review"}) == ["local"]
