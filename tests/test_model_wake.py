"""The local model is asked for one token as a run starts (``rushes.wake``), so that it is loaded when a step needs it."""

import json
import sys
import threading
import time

import pytest

from rushes import llm, llm_release, pipeline, reply_cache, skill_guides, wake
from rushes.artifacts import write_artifact
from rushes.events import Events, check_sequence
from rushes.pipeline import Stage, load_stages
from rushes.profiles import load
from tests.fake_llm import FakeLLM, closed_port_url

REAL_QUIET_S = wake.QUIET_S  # the tests wait a tenth of a second; how long a refusal takes is the system's own
PLAN = json.dumps(
    {
        "topic": "How stations track temperature anomalies",
        "chapters": [
            {"id": 0, "title": "Intro"},
            {"id": 2, "title": "Why stations disagree"},
            {"id": 4, "title": "Averaging the anomalies"},
        ],
    }
)
TEXTS = [
    "So the way that we keep track of what's going on is we use temperature anomalies.",
    "If you have a weather station in New York City and one in Montreal, they tell very different stories.",
    "So Montreal is colder, New York is often warmer.",
    "But when there's a warm month, it's basically the same in all three locations.",
    "So by looking at the anomalies at all those different points, you can average those.",
    "It turns out that you can fill out the gaps in the temperature record much more effectively.",
]
ONE = {"type": "object", "required": ["topic"], "properties": {"topic": {"type": "string"}}}


class Sleeper(FakeLLM):
    """A server whose model sleeps when idle: ``/v1/models`` answers at once, a completion waits until the model is there
    (``loaded``, set by the test), or gets HTTP 503 with ``refuses``, like llama.cpp."""

    def __init__(self, loaded: bool = False, refuses: bool = False):
        super().__init__([PLAN])
        self.loaded = threading.Event()
        if loaded:
            self.loaded.set()
        self.loading = (lambda: not self.loaded.is_set()) if refuses else None
        self.respond = self._reply

    def _reply(self, body: dict) -> str:
        self.loaded.wait(60)
        return "ok" if body["max_tokens"] == 1 else PLAN

    def close(self) -> None:
        self.loaded.set()
        super().close()


def _until(what, limit: float = 30.0) -> None:
    end = time.monotonic() + limit
    while not what():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def detection(monkeypatch):
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    monkeypatch.setattr(wake, "QUIET_S", 0.1)
    monkeypatch.setattr(wake, "RETRY_S", 0.05)
    llm.reset_probes()
    yield
    llm.reset_probes()


@pytest.fixture
def sleeper():
    made = []

    def make(*a, **k):
        made.append(Sleeper(*a, **k))
        return made[-1]

    yield make
    for f in made:
        f.close()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A run of three steps: the footage is read (and ``meanwhile`` happens), the real plan step, and one that reads its
    result."""
    ran: list[str] = []

    def make(url: str, meanwhile=lambda: None, **values):
        def ingest(ctx):
            ran.append("ingest")
            meanwhile()
            sents = [{"id": i, "t0": i * 30.0, "t1": i * 30.0 + 29, "text": t} for i, t in enumerate(TEXTS)]
            write_artifact(ctx.w("sentences.json"), "sentences", sents)

        def qa(ctx):
            ran.append("after")
            ctx.w("after.txt").write_text("x")

        real = load_stages()["plan"]

        def plan(ctx):
            ran.append("plan")
            real.fn(ctx)

        stages = {
            "ingest": Stage("ingest", ingest, [], [], ["work/sentences.json"], "footage"),
            "plan": Stage(
                "plan", plan, real.reads, ["work/sentences.json"], ["work/plan.json"], "plan", key_values=real.key_values
            ),
            "after": Stage("after", qa, [], ["work/plan.json"], ["work/after.txt"], "reads the plan"),
        }
        monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
        prof = load("talking-head", hardware="cpu")
        prof.values.update(
            {"llm.provider": "openai-compatible", "llm.base_url": url, "llm.local_urls": [], "llm.detect_timeout": 5}
            | {"hardware.utilization": False}
            | values
        )
        take = tmp_path / "take"
        take.mkdir(exist_ok=True)

        def run(**k):
            ran.clear()
            ctx = pipeline.Ctx(take=take, outdir=take / "_rushes" / "t", profile=prof, **k)
            assert pipeline.run(ctx, only=list(stages)), pipeline.load_state(ctx)["stages"]
            events = [json.loads(x) for x in ctx.w("events.ndjson").read_text(encoding="utf-8").splitlines()]
            assert check_sequence(events) == []
            return ctx, json.loads(ctx.w("plan.json").read_text(encoding="utf-8")), events

        return run

    make.ran = ran
    return make


def _model(events):
    return [e["state"] for e in events if e["type"] == "model"]


def _state(url):
    model = wake._MODELS.get(url)
    return model and model.state


def _said(events, stage="plan"):
    return [e.get("message") for e in events if e["type"] == "progress" and e["stage"] == stage]


WAITS = "Waiting for the local model to load"


def test_the_model_loads_beside_the_first_steps(sleeper, project):
    server = sleeper()

    def load():
        _until(lambda: _state(server.url) == "loading")
        server.loaded.set()
        _until(lambda: _state(server.url) == "ready")

    _, plan, events = project(server.url, load)()
    assert plan["text_tier"]["tier"] == "local" and plan["source"] == "llm"
    assert WAITS not in _said(events), "no wait where the plan is made"
    first = server.completions[0]["body"]
    assert first["max_tokens"] == 1 and len(first["messages"]) == 1, "one token, and nothing of the recording"
    assert _model(events) == ["loading", "ready"]


@pytest.mark.parametrize("refuses", [False, True])
@pytest.mark.parametrize("provider", ["openai-compatible", "auto"])
def test_a_model_that_is_still_loading_is_waited_for(sleeper, project, provider, refuses, monkeypatch):
    server = sleeper(refuses=refuses)
    tell = Events.progress

    def progress(self, **k):
        tell(self, **k)
        if k.get("message") == WAITS:
            server.loaded.set()

    monkeypatch.setattr(Events, "progress", progress)
    ctx, plan, events = project(server.url, **{"llm.provider": provider})()
    assert plan["text_tier"]["tier"] == "local"
    assert _model(events) == ["loading", "ready"]
    assert WAITS in _said(events)
    assert "without_model" not in pipeline.load_state(ctx)["stages"]["plan"]


def test_a_model_that_is_awake_is_not_announced(sleeper, project, monkeypatch):
    monkeypatch.setattr(wake, "QUIET_S", 20.0)
    _, plan, events = project(sleeper(loaded=True).url)()
    assert plan["text_tier"]["tier"] == "local" and _model(events) == []


def test_when_the_wait_ends_the_rules_are_named_and_only_they_are_repeated(sleeper, project):
    server = sleeper()
    run = project(server.url, lambda: _until(lambda: _state(server.url) == "loading"), **{"llm.timeout": 0.3})
    ctx, plan, events = run()
    assert plan["text_tier"]["tier"] == "rules"
    assert "still loading" in plan["text_tier"]["why"] and "endpoint down" not in plan["text_tier"]["why"]
    record = pipeline.load_state(ctx)["stages"]["plan"]
    assert record["without_model"] == {"reason": "loading", "parts": "the chapters and the topic"}
    assert _model(events) == ["loading"]

    server.loaded.set()
    _until(lambda: _state(server.url) == "ready")
    run = project(server.url, **{"llm.timeout": 0.3})
    run()
    assert project.ran == [], "a plain run keeps what is finished"
    patient = project(server.url, **{"llm.timeout": 30})
    ctx, plan, _ = patient(retry_model=True)
    assert project.ran == ["plan", "after"], "only the part without the model, and what is made from it"
    assert plan["text_tier"]["tier"] == "local"
    assert "without_model" not in pipeline.load_state(ctx)["stages"]["plan"]
    patient(retry_model=True)
    assert project.ran == [], "nothing is left to repeat"


def test_nothing_answers_is_said_at_once(project, monkeypatch):
    monkeypatch.setattr(wake, "QUIET_S", REAL_QUIET_S)
    t0 = time.monotonic()
    ctx, plan, events = project(closed_port_url())()
    assert time.monotonic() - t0 < (10 if sys.platform == "win32" else 5)  # Windows takes 2 s to say that nobody listens
    assert "endpoint down" in plan["text_tier"]["why"] and _model(events) == []
    assert pipeline.load_state(ctx)["stages"]["plan"]["without_model"]["reason"] == "down"


def test_a_server_that_is_not_there_is_not_asked_again_and_again(project, monkeypatch):
    """Windows takes 2 s to say that nobody listens: five questions in one step made it 9 s."""
    asked = []
    real = llm._DIRECT.open
    monkeypatch.setattr(llm._DIRECT, "open", lambda r, *a, **k: asked.append(r.full_url) or real(r, *a, **k))
    project(closed_port_url())()
    assert 1 <= len(asked) <= 2, asked


def _started(url: str, how: str, size: int) -> FakeLLM:
    """A server that somebody starts now, at an address where nothing was. It says its context as llama.cpp does
    (``props``) or in its list of models."""
    models = {"data": [{"id": "small", "max_model_len": size}]} if how == "models" else None
    server = FakeLLM([PLAN], models_doc=models, port=int(url.split(":")[2].split("/")[0]))
    server.props = {"n_ctx": size} if how == "props" else None
    return server


@pytest.mark.parametrize("how", ["props", "models"])
def test_a_model_started_after_a_look_in_vain_is_asked_for_its_size(how):
    """It counted as one of unknown size for 5 minutes: a text too large for it was sent, and one that fits went with the
    short skills only."""
    cfg = {"provider": "openai-compatible", "base_url": closed_port_url(), "job": "package", "detect_timeout": 5}
    assert skill_guides.context(cfg) == 0
    server = _started(cfg["base_url"], how, 2048)
    try:
        with pytest.raises(llm.NoRoom, match="2048 tokens"):
            llm.ask_json(llm.Provider(cfg), "job", "word " * 4000, ONE)
        assert not [r for r in server.completions if r["path"] == "/v1/chat/completions"], "nothing is sent that does not fit"
    finally:
        server.close()

    llm.reset_probes()
    assert skill_guides.context(cfg) == 0
    before = skill_guides.fingerprint("package", cfg)
    server = _started(cfg["base_url"], how, 200_000)
    try:
        provider = llm.Provider(cfg)
        llm.ask_json(provider, "job", "word", ONE)
        assert {s["form"] for s in provider.skills} == {"full"}
        now = skill_guides.fingerprint("package", cfg)
        llm.reset_probes()
        assert before != now == skill_guides.fingerprint("package", cfg), "a step made now is not made again for nothing"
    finally:
        server.close()


@pytest.mark.parametrize("stored", [False, True])
def test_the_next_question_goes_to_a_model_started_since(tmp_path, stored):
    """Also through the list of services; and what is recorded then is found again by a new process."""
    cfg = {"provider": "openai-compatible", "base_url": closed_port_url(), "job": "plan", "detect_timeout": 5}

    def ask(text, mode="record"):
        with reply_cache.using(reply_cache.ReplyStore(tmp_path, mode) if stored else None):
            return llm.ask_tiers(cfg, "job", text, ONE)

    assert "endpoint down" in ask("one").why
    server = _started(cfg["base_url"], "props", 200_000)
    try:
        assert ask("two").tier == "local"
        if stored:
            llm.reset_probes()
            assert ask("two", "strict").tier == "local"
    finally:
        server.close()


@pytest.mark.parametrize("tiers", [False, True])
def test_a_model_started_since_that_still_loads_is_waited_for(tiers):
    """A server that was just started says "Loading model" first: the question waits, it is not lost."""
    cfg = {"provider": "openai-compatible", "base_url": closed_port_url(), "job": "plan", "detect_timeout": 5, "timeout": 30}
    assert skill_guides.context(cfg) == 0
    server = _started(cfg["base_url"], "props", 200_000)
    ready = threading.Event()
    server.starting, server.loading = True, lambda: not ready.is_set()
    threading.Timer(0.5, ready.set).start()
    try:
        if tiers:
            assert llm.ask_tiers(cfg, "job", "word", ONE).tier == "local"
        else:
            assert llm.ask_json(llm.Provider(cfg), "job", "word", ONE)["topic"]
    finally:
        server.close()


def test_a_reply_made_beside_a_server_that_just_started_is_found_again(tmp_path):
    """Within one step the server counts as down for the question, or not, but its key says one thing."""
    cfg = {"provider": "openai-compatible", "base_url": closed_port_url(), "job": "plan", "detect_timeout": 5}
    store = reply_cache.ReplyStore(tmp_path)
    with skill_guides.one_look():
        skill_guides.fingerprint("plan", cfg, for_key=True)
        server = _started(cfg["base_url"], "props", 200_000)
        try:
            now = reply_cache.tiers_fingerprint(cfg, store, ("job", "two", ONE))
            llm.reset_probes()
            assert now == reply_cache.tiers_fingerprint(cfg, store, ("job", "two", ONE))
        finally:
            server.close()


def test_a_busy_server_that_answers_again_says_its_size(monkeypatch):
    """It took the connection without a word at the last look; that look is no answer either."""
    server = FakeLLM(models_doc={"data": [{"id": "small", "max_model_len": 2048}]})
    try:
        cfg = {"provider": "openai-compatible", "base_url": server.url, "job": "package", "detect_timeout": 5}
        monkeypatch.setitem(llm._PROBES, (server.url, False), (time.monotonic(), False, None, True))
        assert skill_guides.context(cfg) == 2048
    finally:
        server.close()


def test_a_question_to_a_server_that_is_not_there_looks_once(monkeypatch):
    """Its skills and the earlier talk both ask for the size: one look, then the question itself."""
    asked = []
    real = llm._DIRECT.open
    monkeypatch.setattr(llm._DIRECT, "open", lambda r, *a, **k: asked.append(r.full_url) or real(r, *a, **k))
    cfg = {"provider": "openai-compatible", "base_url": closed_port_url(), "job": "copilot", "talk": ["one", "two"]}
    for _ in range(2):
        asked.clear()
        with pytest.raises(llm.LLMError):
            llm.Provider(cfg).complete("job", "word")
        assert [u.rsplit("/", 1)[1] for u in asked] == ["models", "completions"]


def test_a_model_started_between_two_steps_is_used_and_the_step_stays_finished(project):
    """The plan looks for it anew, though the run found nothing there when it began."""
    url, servers = closed_port_url(), []

    def start_it():
        _until(lambda: _state(url) == "down")
        servers.append(_started(url, "props", 64_000))

    run = project(url, start_it)
    try:
        ctx, plan, _ = run()
        assert "without_model" not in pipeline.load_state(ctx)["stages"]["plan"] and plan["text_tier"]["tier"] == "local"
        run()
        assert project.ran == [], "its key says the size the model has"
    finally:
        for s in servers:
            s.close()


def test_without_any_server_nothing_is_missing(project):
    """The default looks for a local server. Someone who has none is not told about one."""
    ctx, plan, _ = project("", **{"llm.provider": "auto"})()
    assert plan["text_tier"]["tier"] == "rules"
    assert "without_model" not in pipeline.load_state(ctx)["stages"]["plan"]


def test_a_finished_project_wakes_nothing(sleeper, project):
    server = sleeper(loaded=True)
    run = project(server.url)
    run()
    before = len(server.completions)
    run()
    assert project.ran == [] and len(server.completions) == before


def test_local_only_wakes_no_other_computer(monkeypatch):
    monkeypatch.setattr(wake.Model, "begin", lambda self: pytest.fail(f"asked {self.base}"))
    wake.start({"provider": "openai-compatible", "base_url": "https://example.invalid/v1", "routing": "local", "local_urls": []})


@pytest.mark.parametrize("routing", ["first", "best"])
@pytest.mark.parametrize("services", [[], ["openai-compatible"]])
@pytest.mark.parametrize("local", [[], ["http://localhost:8080/v1"]])
def test_local_ideas_wake_only_a_local_model(tmp_path, monkeypatch, routing, services, local):
    prof = load("talking-head")
    prof.values |= {
        "plan.llm": False,
        "llm.routing": routing,
        "llm.provider": "openai-compatible",
        "llm.base_url": "https://example.invalid/v1",
        "llm.services": services,
        "llm.pins": ["ideas=local"],
        "llm.local_urls": local,
    }
    ctx = pipeline.Ctx(take=tmp_path, outdir=tmp_path, profile=prof)
    probed, woken, logs = [], [], []
    monkeypatch.setattr(wake, "log", logs.append)
    monkeypatch.setattr(llm, "probe", lambda url, *a, **kw: probed.append(url) or (True, "demo"))
    monkeypatch.setattr(wake.Model, "begin", lambda self: woken.append(self.base))
    wake.for_run(ctx, ["plan"])
    assert woken == probed == local
    assert logs == ([] if local else ["Rushes found no model on this computer to wake."])


@pytest.mark.parametrize("listener", llm_release.TUNNELS)
@pytest.mark.parametrize("source", ["configured", "detected", "fallback"])
def test_a_routed_wake_skips_tunnels_before_probing(tmp_path, monkeypatch, listener, source):
    tunnel, local = "http://127.0.0.1:8080/v1", "http://localhost:11434/v1"
    prof = load("talking-head")
    prof.values |= {
        "plan.llm": False,
        "llm.routing": "local",
        "llm.provider": "openai-compatible",
        "llm.base_url": tunnel if source == "configured" else "https://example.invalid/v1",
        "llm.local_urls": [tunnel, local] if source == "fallback" else [tunnel],
    }
    probed, woken, logs = [], [], []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(llm_release, "_listeners", lambda port: [listener] if port == 8080 else ["server"])
    monkeypatch.setattr(llm, "probe", lambda url, *a, **kw: probed.append(url) or (True, "demo"))
    monkeypatch.setattr(wake.Model, "begin", lambda self: woken.append(self.base))
    monkeypatch.setattr(wake, "log", logs.append)
    wake.for_run(pipeline.Ctx(take=tmp_path, outdir=tmp_path, profile=prof), ["plan"])
    assert woken == probed == ([local] if source == "fallback" else [])
    assert len(logs) == 1 and "tunnel" in logs[0]


def test_a_model_left_idle_is_woken_again(sleeper, monkeypatch):
    """Between two questions of a long run the server may have put the model to sleep."""
    server = sleeper(loaded=True)
    cfg = {"provider": "openai-compatible", "base_url": server.url, "timeout": 0.3, "detect_timeout": 5}
    wake.start(cfg)
    assert wake.settle(server.url, 30) == "ready"
    monkeypatch.setattr(wake, "IDLE_S", 0.0)
    server.loaded.clear()
    ans = llm.ask_tiers(cfg, "s", "u", ONE)
    assert ans.data is None and "still loading" in ans.why
    server.loaded.set()
    _until(lambda: _state(server.url) == "ready")
    assert llm.ask_tiers({**cfg, "timeout": 30}, "s", "u", ONE).tier == "local"


def test_steps_beside_the_edit_have_a_wait_of_their_own(sleeper):
    """The plan holds up the whole run; the title does not. So the title may still wait after the plan has given up."""
    server = sleeper()
    wake.start({"provider": "openai-compatible", "base_url": server.url, "detect_timeout": 5})
    assert wake.settle(server.url, 0.1, "plan") == "loading"
    t0 = time.monotonic()
    assert wake.settle(server.url, 30, "retakes") == "loading"
    assert time.monotonic() - t0 < 20, "the steps before the cut share one wait"
    threading.Timer(0.1, server.loaded.set).start()
    assert wake.settle(server.url, 30, "package") == "ready"


@pytest.mark.parametrize("routing", ["", "local", "first", "best"])
@pytest.mark.parametrize(
    ("plan", "pins"), [(False, []), (False, ["ideas=off"]), (False, ["plan=off"]), (True, []), (True, ["plan=off", "ideas=off"])]
)
def test_the_plan_can_ask_for_ideas_without_asking_for_chapters(tmp_path, routing, plan, pins):
    prof = load("talking-head")
    prof.values |= {"llm.routing": routing, "llm.pins": pins, "plan.llm": plan}
    ctx = pipeline.Ctx(take=tmp_path, outdir=tmp_path, profile=prof)
    expected = (plan and (not routing or "plan=off" not in pins)) or (bool(routing) and "ideas=off" not in pins)
    assert wake.asks(ctx, "plan") is expected
    assert llm_release.asks(ctx, pipeline.load_stages(), "plan") is expected


@pytest.mark.parametrize(
    ("concept", "judge", "routing", "asks"),
    [
        ("auto", "none", "", True),
        ("cli:codex", "none", "", False),
        ("cli:codex", "none", "local", True),
        ("none", "none", "local", False),
        ("none", "auto", "local", True),
        ("cli:codex", "auto", "", True),
    ],
)
def test_the_thumbnails_ask_whom_their_concepts_ask(tmp_path, concept, judge, routing, asks):
    """With the services on they decide, whatever program the thumbnails name (``thumbs.creative``)."""
    prof = load("talking-head")
    prof.values |= {"llm.routing": routing, "thumbnails.creative.provider": concept, "thumbnails.judge.provider": judge}
    ctx = pipeline.Ctx(take=tmp_path, outdir=tmp_path, profile=prof)
    assert wake.asks(ctx, "thumbnails") is asks
    assert llm_release.asks(ctx, pipeline.load_stages(), "thumbnails") is asks
