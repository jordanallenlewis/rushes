"""INV-54: no transcript text leaves the machine (a hosted model, or an endpoint off loopback) before local discovery
has covered it, and never when it holds a secret or a prohibited span. Fake providers count outbound calls."""

from __future__ import annotations

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import disclosure, llm
from rushes.artifacts import write_artifact
from tests.fake_llm import FakeLLM

SCHEMA = {"type": "object", "required": ["topic"], "properties": {"topic": {"type": "string"}}}
REPLY = json.dumps({"topic": "a clean topic"})
SECRET = "AKIA" + "ABCDEFGHIJKLMNOP"  # split so secret scanners do not flag the fixture


@pytest.fixture
def fake():
    f = FakeLLM([REPLY] * 200)
    yield f
    f.close()


@pytest.fixture
def remote(monkeypatch, fake):
    """The fake server as if it were another machine: not on loopback, so a call to it is a disclosure."""
    monkeypatch.setattr(llm, "is_loopback", lambda url: not url.startswith(fake.url))
    return {"provider": "openai-compatible", "base_url": fake.url, "model": "m"}


def _posts(fake) -> int:
    return sum(r["method"] == "POST" for r in fake.requests)


def _take(ctx_factory, texts, **values):
    ctx = ctx_factory(**values)
    ctx.work.mkdir(parents=True, exist_ok=True)
    sents = [{"id": i, "t0": 2.0 * i, "t1": 2.0 * i + 1.5, "text": t} for i, t in enumerate(texts)]
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    return ctx


def test_a_secret_in_the_transcript_means_zero_outbound_calls(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, ["hello there", f"the key is {SECRET}"])
    with disclosure.bound(ctx), pytest.raises(llm.LLMError, match="refused"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_a_covered_clean_transcript_may_be_sent(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, ["hello there", "a clean sentence"])
    with disclosure.bound(ctx):
        assert llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)["topic"]
    assert _posts(fake) == 1


def test_no_transcript_yet_is_unchecked_and_refused(ctx_factory, fake, remote):
    ctx = ctx_factory()
    with disclosure.bound(ctx), pytest.raises(llm.LLMError, match="unchecked"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_a_prohibited_span_is_refused(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, ["hello there", "a clean sentence"])
    ctx.w("scan.json").write_text(
        json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[1.0, 2.0, "redact"]]}), encoding="utf-8"
    )
    with disclosure.bound(ctx), pytest.raises(llm.LLMError, match="prohibited"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_a_loopback_model_is_not_a_disclosure(ctx_factory, fake):
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    with disclosure.bound(ctx):
        llm.ask_json(llm.Provider({"provider": "openai-compatible", "base_url": fake.url}), "s", "u", SCHEMA)
    assert _posts(fake) == 1


def test_the_tiers_skip_a_refused_tier_without_a_call(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    with disclosure.bound(ctx):
        ans = llm.ask_tiers(remote, "s", "u", SCHEMA)
    assert ans.data is None and "refused" in ans.attempts[0]["error"] and _posts(fake) == 0


def test_the_refusal_names_no_secret(ctx_factory):
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    why = disclosure.refusal("api_model", ctx)
    assert why and SECRET not in why and "sentence 0" in why


def test_the_coverage_record_names_its_source_detector_and_policy(ctx_factory):
    ctx = _take(ctx_factory, ["hello there"], **{"scan.words": ["nope"]})
    rec = disclosure.transcript_coverage(ctx)
    assert rec["state"] == "complete" and rec["modality"] == "transcript" and rec["member"] == "main"
    assert rec["interval"] == [0.0, 1.5] and rec["detector"].startswith("rushes.scan")
    assert rec["source"] and rec["policy"] and rec["hits"] == []


def test_every_stage_runs_bound_to_its_run(ctx_factory, monkeypatch):
    from rushes import pipeline

    ctx = ctx_factory()
    seen = []
    st = pipeline.Stage("probe", lambda c: seen.append(disclosure.current()), [], [], [], "probe")
    monkeypatch.setitem(pipeline.REGISTRY, "probe", st)
    pipeline._run_stage(ctx, st, True, None)
    assert seen == [ctx] and disclosure.current() is None


def test_the_codex_cli_tier_is_refused_without_running(ctx_factory, monkeypatch):
    import shutil

    from rushes import procs
    from rushes.thumbs import creative

    ran = []
    monkeypatch.delenv("RUSHES_AGENT_DETECT", raising=False)

    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/usr/bin/codex" if name == "codex" else real(name, *a, **k))
    monkeypatch.setattr(procs, "run_group", lambda *a, **k: ran.append(a))
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    with disclosure.bound(ctx):
        brief, attempts = creative._ask_codex("s", "u", None, 5.0)
    assert brief is None and "refused" in attempts[0]["error"] and ran == []


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
@given(
    st.lists(
        st.sampled_from(["a clean line", "we ship today", f"key {SECRET}", "mail me at user@example.com"]), min_size=1, max_size=6
    )
)
def test_a_model_off_loopback_is_called_only_for_a_clean_covered_transcript(ctx_factory, fake, remote, texts):
    """INV-54 (and INV-44's model-context read path): outbound calls happen exactly when discovery finds nothing."""
    llm.reset_probes()
    before = _posts(fake)
    ctx = _take(ctx_factory, texts)
    disclosure._COVERAGE.clear()
    clean = all(t in ("a clean line", "we ship today") for t in texts)
    with disclosure.bound(ctx):
        try:
            llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
        except llm.LLMError:
            assert not clean
    assert _posts(fake) - before == (1 if clean else 0)


def test_the_scan_writes_a_coverage_record_per_member_and_modality(ctx_factory):
    from rushes.artifacts import read_artifact
    from rushes.stages import scan as scan_mod

    from .test_redact import make_scan_inputs

    ctx = ctx_factory(**{"scan.ocr": False, "scan.secrets": True, "scan.pii": True})
    make_scan_inputs(ctx)
    scan_mod.scan(ctx)
    recs = read_artifact(ctx.w("scan.json"), "scan")["coverage"]["records"]
    assert [(r["member"], r["modality"], r["state"]) for r in recs] == [
        ("main", "transcript", "complete"),
        ("main", "ocr", "off"),
    ]
    assert all({"source", "interval", "detector", "policy"} <= set(r) for r in recs)


def test_with_no_run_bound_the_check_fails_closed(fake, remote):
    assert disclosure.current() is None and "no take is bound" in disclosure.refusal("hosted model")
    with pytest.raises(llm.LLMError, match="refused"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_feedback_propose_checks_the_take_before_a_remote_model(tmp_path, fake, remote):
    """``rushes feedback apply --propose`` runs outside a stage: it binds the take itself, so the check still runs."""
    from rushes import feedback as fb
    from rushes.pipeline import Ctx
    from rushes.profiles import Profile

    from .test_feedback import _doc, _synthetic_run

    take, run, _ = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(json.dumps(_doc(text="tighter")), encoding="utf-8")
    values = {"llm.provider": "openai-compatible", "llm.base_url": remote["base_url"], "llm.model": "m"}
    base = Profile(name="t", path=tmp_path / "t.toml", values=values)
    ctx = Ctx(take=take, outdir=run, profile=base)
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": f"key {SECRET}"}])
    fb.apply_to_run(ctx, base, llm=True, dry_run=True)
    assert _posts(fake) == 0
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": "a clean line"}])
    fb.apply_to_run(ctx, base, llm=True, dry_run=True)
    assert _posts(fake) >= 1  # clean: the model is asked (with its repair round)


def test_a_number_split_over_two_sentences_is_still_found(ctx_factory):
    ctx = _take(ctx_factory, ["my card is 4111 1111 1111", "1111 thanks"])
    assert "card-number" in disclosure.refusal("hosted model", ctx)


def test_the_outgoing_text_itself_is_checked(ctx_factory):
    ctx = _take(ctx_factory, ["a clean line"])
    assert disclosure.refusal("hosted model", ctx, text="a clean prompt") is None
    assert "outgoing text" in disclosure.refusal("hosted model", ctx, text=f"prompt with {SECRET}")


@pytest.fixture
def sent_prompts(monkeypatch):
    sent = []

    def send(self, provider, system, user, schema):
        self.sent = True
        sent.append(user)
        return '{"decisions": []}'

    monkeypatch.setattr(llm.Provider, "_send", send)
    return sent


def _review(ctx):
    from rushes import review_pack

    trim = {"rush": "main", "t0": 0, "t1": 2.8, "reason": "filler", "action": "keep"}
    pack = review_pack.pack({"fps": 25, "pieces": []}, trims=[trim, trim])
    write_artifact(ctx.w("draft/review.json"), "review_pack", pack)
    return pack


@pytest.mark.parametrize("service", ["openai", *llm.TEXT_PROGRAMS])
def test_only_the_request_check_shortens_known_ids(ctx_factory, sent_prompts, service, monkeypatch):
    from rushes import detect, feedback, review_pack

    ctx = _take(ctx_factory, ["clean"])
    graphic = {"kind": "lower-third", "f0": 0, "f1": 25, "out0": 0, "out1": 1, "anchor": {"t": 1}}
    pack = review_pack.pack({"fps": 25, "pieces": []}, graphics=[graphic, graphic])
    write_artifact(ctx.w("draft/review.json"), "review_pack", pack)
    own, duplicate = (g["id"] for g in pack["graphics"])
    checked = []
    monkeypatch.setattr(detect, "gitleaks_scan", lambda text: (checked.append(text) or [], "ran"))
    note = {"t": 0, "near": [own, duplicate], "text": "shorten this"}
    with disclosure.bound(ctx):
        assert feedback.propose(llm.Provider({"provider": service}), pack, {"notes": [note]}) == ([], {}, [])
    assert f"on screen: {own}, {duplicate}" in sent_prompts[0]
    assert "on screen: graphic:lower-third:, graphic:lower-third:" in checked[-1] and own not in checked[-1]


def test_5000_generated_decision_ids_pass_the_request_check(ctx_factory):
    from rushes import review_pack

    ctx = _take(ctx_factory, ["clean"])
    graphic = {"kind": "lower-third", "f0": 0, "f1": 25, "out0": 0, "out1": 1, "anchor": {"t": 1}}
    trims = [{"rush": "main", "t0": i, "t1": i + 0.5, "reason": "filler", "action": "keep"} for i in range(4000)]
    pack = review_pack.pack({"fps": 25, "pieces": []}, trims=trims, graphics=[graphic] * 1000)
    write_artifact(ctx.w("draft/review.json"), "review_pack", pack)
    ids = {r["id"] for r in pack["trims"] + pack["graphics"]}
    assert len(ids) == 5000 and "graphic:lower-third:de0c170837-1000" in ids
    assert disclosure.refusal(ctx=ctx, text=" ".join(sorted(ids))) is None


def test_saved_edit_ids_survive_a_new_pack(ctx_factory, sent_prompts):
    from rushes import feedback, standing

    ctx = _take(ctx_factory, ["clean"])
    pack = _review(ctx)
    profile = {"sound.sfx_mute": ["sfx:6324209223"], "cut.straight_joins": ["split:7637885787"]}
    write_artifact(ctx.take / "edits.json", "edits", {"keep_trims": ["trim:8295717433"], "profile": profile})
    context = standing.standing(ctx.take, ctx.outdir, pack, ctx.profile, structure_only=True)
    with disclosure.bound(ctx):
        request = {"text": "keep trim:8295717433", "structure_only": True}
        assert feedback.propose(llm.Provider({"provider": "openai"}), pack, request, standing=context) == ([], {}, [])
    assert all(ref in sent_prompts[0] for ref in ("trim:8295717433", "sfx:6324209223", "split:7637885787"))


@pytest.mark.parametrize(
    "text",
    [
        "trim:8282771666 202-555-0100",
        "call:2025550100",
        "trim:2025550100",
        "call:trim:8282771666",
        "longtrim:8282771666",
        "trim:8282771666more",
        "trim:8282771666-3",
        r"C:\clips\trim:2025550100.mov",
        "/Volumes/clips/trim:2025550100.mov",
    ],
)
def test_unknown_or_partial_ids_and_nearby_phones_are_refused(ctx_factory, sent_prompts, text):
    ctx = _take(ctx_factory, ["clean"])
    _review(ctx)
    with disclosure.bound(ctx), pytest.raises(llm.LLMError, match="phone"):
        llm.Provider({"provider": "openai"}).complete("edit", text)
    assert not sent_prompts


def test_a_known_id_in_the_transcript_is_still_checked(ctx_factory):
    ctx = _take(ctx_factory, ["trim:8282771666"])
    _review(ctx)
    assert "sentence 0 (phone)" in disclosure.refusal(ctx=ctx, text="trim:8282771666")


@pytest.mark.parametrize("windows", [True, False], ids=["windows", "macos"])
def test_only_readable_decisions_count_during_a_pack_replacement(ctx_factory, monkeypatch, windows):
    from rushes import cache

    from .test_atomic_replace import _flaky_read

    ctx = _take(ctx_factory, ["clean"])
    _review(ctx)
    monkeypatch.setattr(cache, "_on_windows", lambda: windows)
    _flaky_read(monkeypatch, ctx.w("draft/review.json"), 1)
    # Windows retries a sharing violation. Elsewhere the unreadable pack supplies no ids.
    why = disclosure.refusal(ctx=ctx, text="trim:8282771666")
    assert (why is None) if windows else ("phone" in why)


def test_only_decision_references_in_saved_edits_count(ctx_factory):
    ctx = _take(ctx_factory, ["clean"])
    edits = {"profile": {"sound.sfx_mute": ["call:2025550100"]}, "keep_trims": ["trim:main:0-2025550100"]}
    write_artifact(ctx.take / "edits.json", "edits", edits)
    for text in ("call:2025550100", "trim:main:0-2025550100"):
        assert "phone" in disclosure.refusal(ctx=ctx, text=text)


@pytest.mark.parametrize(
    "edits",
    [
        {"profile": {"sound.sfx_mute": ["sfx:4111111111111111"]}},
        {"keep_trims": ["trim:202-555-0100"]},
        {"keep_trims": ["trim:8282771666-2025550100"]},
    ],
)
def test_a_saved_reference_needs_the_exact_form_of_an_id(ctx_factory, edits):
    ctx = _take(ctx_factory, ["clean"])
    write_artifact(ctx.take / "edits.json", "edits", edits)
    ref = (edits.get("keep_trims") or edits["profile"]["sound.sfx_mute"])[0]
    assert "personal data" in disclosure.refusal(ctx=ctx, text=f"shorten {ref}")


def test_an_id_its_row_does_not_make_is_no_id(ctx_factory):
    wrong = "trim:2025550100"
    ctx = _take(ctx_factory, ["clean"])
    pack = _review(ctx)
    pack["trims"][0]["id"] = wrong
    write_artifact(ctx.w("draft/review.json"), "review_pack", pack)
    assert "phone" in disclosure.refusal(ctx=ctx, text=f"Reach me at {wrong}")


@pytest.mark.parametrize("kind,rule", [("202-555-0100", "phone"), ("4111-1111-1111-1111", "card")])
def test_the_kind_inside_an_id_is_still_checked(ctx_factory, kind, rule):
    from rushes import review_pack

    ctx = _take(ctx_factory, ["clean"])
    graphic = {"kind": kind, "f0": 0, "f1": 25, "out0": 0, "out1": 1, "anchor": {"t": 1}}
    pack = review_pack.pack({"fps": 25, "pieces": []}, graphics=[graphic])
    write_artifact(ctx.w("draft/review.json"), "review_pack", pack)
    assert rule in disclosure.refusal(ctx=ctx, text=pack["graphics"][0]["id"])


def test_punctuation_after_an_id_is_not_part_of_it(ctx_factory):
    ctx = _take(ctx_factory, ["clean"])
    _review(ctx)
    assert disclosure.refusal(ctx=ctx, text="trim:8282771666: please shorten, or trim:8282771666-2.") is None


def test_copilot_decisions_in_the_ballot_and_program_schema(ctx_factory, monkeypatch):
    from rushes import copilot

    ctx = _take(ctx_factory, ["clean"])
    _review(ctx)
    own = "trim:8282771666"
    data = {"decisions": [{"id": own, "text": "clean"}]}
    schema = {"type": "object", "properties": {"id": {"enum": [own]}}}
    reply = {"id": own}
    sent = []
    monkeypatch.setattr(llm.Provider, "_send", lambda self, p, system, user, schema: sent.append(user) or json.dumps(reply))
    with disclosure.bound(ctx):
        assert copilot._ask({"provider": next(iter(llm.TEXT_PROGRAMS))}, "Choose", data, schema) == reply
    assert json.loads(sent[0].splitlines()[0]) == data
    assert json.loads(sent[0].splitlines()[-1]) == schema


def test_pictures_need_complete_ocr_coverage(ctx_factory):
    ctx = _take(ctx_factory, ["a clean line"])
    ctx.w("scan.json").write_text(
        json.dumps({"enabled": True, "hits": [], "review": [], "coverage": {"ocr": {"main": "sampled"}}}), encoding="utf-8"
    )
    assert "OCR coverage" in disclosure.refusal("hosted model", ctx, text=json.dumps({disclosure.FRAMES_KEY: ["aGk="]}))
    assert disclosure.refusal("hosted model", ctx, text="no pictures") is None


def test_redaction_boxes_in_edits_refuse_before_the_scan_has_run(ctx_factory):
    ctx = _take(ctx_factory, ["a clean line"])
    box = {"rush": "main", "t0": 0.0, "t1": 1.0, "x": 0, "y": 0, "w": 0.5, "h": 0.5}
    (ctx.take / "edits.json").write_text(json.dumps({"redact": [box]}), encoding="utf-8")
    assert "restricted" in disclosure.refusal("hosted model", ctx)


def test_a_rewritten_transcript_with_the_same_mtime_is_checked_again(ctx_factory):
    import os

    ctx = _take(ctx_factory, ["a clean line"])
    assert disclosure.refusal("hosted model", ctx) is None
    st_ = ctx.w("sentences.json").stat()
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": f"key {SECRET}"}])
    os.utime(ctx.w("sentences.json"), ns=(st_.st_atime_ns, st_.st_mtime_ns))
    assert disclosure.refusal("hosted model", ctx)


def test_a_failed_gitleaks_is_not_clean(ctx_factory, monkeypatch):
    from rushes import detect

    monkeypatch.setattr(detect, "gitleaks_scan", lambda text: ([], "failed"))
    disclosure._COVERAGE.clear()
    ctx = _take(ctx_factory, ["a clean line"])
    rec = disclosure.transcript_coverage(ctx)
    assert rec["gitleaks"] == "failed" and rec["state"] == "failed" and "gitleaks failed" in disclosure.refusal("x", ctx)


def test_scan_disabled_still_writes_coverage_records(ctx_factory):
    from rushes.artifacts import read_artifact
    from rushes.stages import scan as scan_mod

    from .test_redact import make_scan_inputs

    ctx = ctx_factory(**{"scan.enabled": False})
    make_scan_inputs(ctx)
    scan_mod.scan(ctx)
    cov = read_artifact(ctx.w("scan.json"), "scan")["coverage"]
    assert cov["ocr"] == {"main": "off"} and [r["modality"] for r in cov["records"]] == ["transcript", "ocr"]


CLIENTS = ("googleapiclient", "google.auth", "anthropic", "requests", "httpx", "http.client")


def _agent_programs() -> set[str]:
    """The program every headless adapter starts (``default_exe``), found by class, so a new adapter is included."""
    from rushes.agent import ADAPTERS, get_adapter
    from rushes.agent.headless import HeadlessCLI

    return {ad.default_exe for ad in map(get_adapter, ADAPTERS) if isinstance(ad, HeadlessCLI)}


def _network_calls() -> set[str]:
    """``module:qualname`` of every function in the package that opens a network request or names an agent program,
    every agent adapter, and every place in ``rushes.agent`` that starts a program for one."""
    import ast
    from pathlib import Path

    import rushes
    from rushes.agent import ADAPTERS

    root = Path(rushes.__file__).parent
    programs = _agent_programs()
    assert {"claude", "codex"} <= programs
    names = {"urlopen", "Request", "build_opener", "Anthropic", "HTTPConnection", "HTTPSConnection"} | {
        "snapshot_download",
        "model_info",
    }
    found = set(ADAPTERS.values())
    for f in root.rglob("*.py"):
        mod = "rushes." + ".".join(f.relative_to(root).with_suffix("").parts)
        mod = mod.removesuffix(".__init__")

        def walk(node, qual, mod=mod):
            for ch in ast.iter_child_nodes(node):
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    walk(ch, [*qual, ch.name])
                    continue
                for n in ast.walk(ch):
                    fn = getattr(n, "func", None)
                    name = getattr(fn, "attr", None) or getattr(fn, "id", None)
                    if name == "Request" and not isinstance(fn, ast.Attribute):
                        name = None  # rushes.generate.Request is a dataclass; urllib's is always urllib.request.Request
                    program = isinstance(n, ast.Constant) and n.value in programs and qual
                    adapter = isinstance(n, ast.Attribute) and n.attr == "build_argv" and mod.startswith("rushes.agent.")
                    client = isinstance(n, (ast.Import, ast.ImportFrom)) and any(
                        (getattr(n, "module", None) or a.name).startswith(CLIENTS) for a in n.names
                    )
                    if (isinstance(n, ast.Call) and name in names) or program or adapter or client:
                        found.add(f"{mod}:{'.'.join(qual) or '<module>'}")
                        break

        walk(ast.parse(f.read_text(encoding="utf-8")), [])
    return found


def test_a_new_agent_adapter_must_be_registered(monkeypatch):
    from rushes import agent
    from rushes.agent import codex

    class Other(codex.HeadlessCLI):
        name, default_exe = "other", "other-agent"

    monkeypatch.setattr(codex, "Other", Other, raising=False)
    monkeypatch.setitem(agent.ADAPTERS, "other", "rushes.agent.codex:Other")
    assert "other-agent" in _agent_programs()
    assert "rushes.agent.codex:Other" in _network_calls() - set(disclosure.OUTBOUND)


def test_every_outbound_call_is_registered_and_gated():
    """A new network path must be added to disclosure.OUTBOUND: gated (it calls ``refusal``) or said to carry no take
    data. The registry also never lists a path that no longer exists."""
    import importlib
    import inspect

    calls = _network_calls()
    wild = {k.removesuffix("*") for k in disclosure.OUTBOUND if k.endswith("*")}
    missing = sorted(c for c in calls if c not in disclosure.OUTBOUND and not any(c.startswith(w) for w in wild))
    assert not missing, f"outbound calls missing from disclosure.OUTBOUND: {missing}"
    stale = sorted(k for k in disclosure.OUTBOUND if not k.endswith("*") and k not in calls)
    assert not stale, f"disclosure.OUTBOUND lists paths that make no network call: {stale}"
    for how in disclosure.OUTBOUND.values():
        if how.startswith("gated:"):
            mod, _, qual = how.removeprefix("gated:").partition(":")
            obj = importlib.import_module(mod)
            for part in qual.split("."):
                obj = getattr(obj, part)
            assert "refusal(" in inspect.getsource(obj), how


@pytest.mark.parametrize("stage", ["plan", "retakes", "thumbnails"])
@pytest.mark.parametrize("key, value", [("scan.words", ["café"]), ("scan.secrets", True), ("scan.pii", True)])
def test_scan_policy_key(ctx_factory, stage, key, value):
    from rushes.pipeline import cache_key, load_stages

    st = load_stages()[stage]
    assert cache_key(ctx_factory(), st) != cache_key(ctx_factory(**{key: value}), st)


@pytest.mark.parametrize("channel", ["creative", "concept", "api", "wangp"])
def test_unicode_phrase_visible_to_disclosure(channel, monkeypatch, tmp_path):
    from rushes.generate.builtin import OpenAICompatibleProvider
    from rushes.generate.providers import Capability, Request
    from rushes.generate.wangp import McpClient
    from rushes.thumbs import concept, creative

    if channel in ("creative", "concept"):
        request = creative.CreativeRequest("café", "", [], "", {})
        module = concept if channel == "concept" else creative
        assert "café" in module.build_prompt(request)[1]
        return

    def refuse(reason, *, text):
        assert "café" in text
        return "blocked"

    monkeypatch.setattr(disclosure, "refusal", refuse)
    monkeypatch.setenv("TEST_IMAGE_URL", "https://example.invalid")
    with pytest.raises(RuntimeError, match="blocked"):
        if channel == "api":
            OpenAICompatibleProvider().generate(
                Request(Capability.IMAGE, "café", (64, 36), tmp_path / "out.png", settings={"base_url_env": "TEST_IMAGE_URL"})
            )
        else:
            McpClient("https://example.invalid")._post({"prompt": "café"})


@pytest.mark.parametrize(("code", "report"), [(1, ""), (2, "[]"), (0, ""), (0, "{}"), (0, "null"), (0, "[{}]")])
def test_gitleaks_rejects_failed_or_invalid_reports(monkeypatch, code, report):
    import subprocess

    from rushes import detect

    monkeypatch.setattr(detect, "which", lambda name: name)
    monkeypatch.setattr(detect.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], code, report))
    assert detect.gitleaks_scan("clean") == ([], "failed")


def test_gitleaks_accepts_valid_reports(monkeypatch):
    import subprocess

    from rushes import detect

    monkeypatch.setattr(detect, "which", lambda name: name)
    reports = iter(["[]", json.dumps([{"RuleID": "demo", "Secret": "example value"}])])
    monkeypatch.setattr(detect.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, next(reports)))
    assert detect.gitleaks_scan("clean") == ([], "ran")
    assert detect.gitleaks_scan("example value") == ([{"kind": "secret", "rule": "gitleaks:demo", "match": "example ..."}], "ran")
