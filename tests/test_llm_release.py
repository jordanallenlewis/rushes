"""After the last question of a run a local model server is asked to free its model's memory (#462)."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

import pytest

from rushes import bench, disclosure, draft, draft_review, hardware, llm, llm_release, pipeline, wake
from rushes import eval as ev
from rushes.pipeline import Stage
from rushes.profiles import load
from rushes.stages.skin import memory_concurrency
from tests.fake_llm import closed_port_url
from tests.fake_model_server import MODEL, Server, ask_over_http

SCHEMA = {"type": "object", "required": ["topic"], "properties": {"topic": {"type": "string"}}}


KINDS = {
    "ollama": ["/api/generate"],
    "router": ["/models/unload"],
    "router-by-hand": ["/models/unload", "/models/load"],
    "vllm": ["/sleep?level=1", "/wake_up"],
}
ITSELF = ("ollama", "router")  # they load a model again for anybody who asks
BY_HAND = ("vllm", "router-by-hand")  # they wait for a word first
ALWAYS = {"llm.release": "always"}


@pytest.fixture
def server():
    made = []

    def make(kind: str, **k) -> Server:
        made.append(Server(kind, **{"loaded": kind in BY_HAND, **k}))
        return made[-1]

    yield make
    for s in made:
        s.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    llm.reset_probes()
    monkeypatch.chdir(tmp_path)  # the runs in a folder "x"
    monkeypatch.setattr(llm_release, "SETTLE_S", 0.2)


@pytest.fixture
def memory(monkeypatch, tmp_path):
    """``/proc/meminfo`` of a machine that has 19 GB more while ``server`` holds no model."""

    def make(server: Server) -> None:
        real = llm_release.available_mib
        meminfo = tmp_path / "meminfo"
        monkeypatch.setattr(hardware, "PROC_MEMINFO", str(meminfo))

        def available():
            meminfo.write_text(f"MemTotal: 1 kB\nMemAvailable:   {(20 if server.loaded else 39) << 20} kB\n")
            return real()

        monkeypatch.setattr(llm_release, "available_mib", available)

    return make


def ask(ctx, **cfg) -> llm.TierAnswer:
    return llm.ask_tiers({**ctx.profile.section("llm"), **cfg}, "s", "u", SCHEMA)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A run in the shape of the real one: the plan asks, then a heavy step; the thumbnails ask beside it, then another
    heavy step waits for both. ``saw`` is what each step found: is the model in memory?"""
    saw: list[tuple[str, bool]] = []
    logs: list[str] = []
    monkeypatch.setattr(llm_release, "log", logs.append)

    def make(server: Server | None, *, steps=("plan", "matte", "thumbnails", "bokeh"), fail: str = "", name="a", **values):
        def step(name: str, needs: list[str], asks_model: bool) -> Stage:
            def fn(ctx):
                saw.append((name, bool(server and server.loaded)))
                if asks_model:
                    ask(ctx)
                if name == fail:
                    raise pipeline.StageFailed("broken")
                ctx.w(f"{name}.txt").write_text("x")

            needs = [f"work/{n}.txt" for n in needs if n in steps]
            return Stage(name, fn, ["llm"] if asks_model else [], needs, [f"work/{name}.txt"], "", module="rushes.pipeline")

        stages = {
            "plan": step("plan", [], True),
            "matte": step("matte", ["plan"], False),
            "thumbnails": step("thumbnails", ["plan"], True),
            "bokeh": step("bokeh", ["matte", "thumbnails"], False),
        }
        stages = {n: stages[n] for n in steps}
        monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
        prof = load("talking-head", hardware="cpu")
        prof.values |= {"llm.provider": "openai-compatible", "llm.base_url": server.url if server else closed_port_url()}
        prof.values |= {"llm.local_urls": [], "llm.detect_timeout": 5, "llm.model": MODEL, "hardware.utilization": False}
        prof.values |= values
        take = tmp_path / name
        take.mkdir(exist_ok=True)

        def run(**k):
            saw.clear()
            logs.clear()
            ctx = pipeline.Ctx(take=take, outdir=take / "_rushes" / "t", profile=prof)
            ok = pipeline.run(ctx, only=list(stages), **k)
            return ok, pipeline.load_state(ctx).get("llm_release")

        return run

    make.saw, make.logs = saw, logs
    return make


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("mode", ["dag", "serial"])
def test_the_model_is_gone_before_the_next_step(server, project, memory, kind, mode):
    fake = server(kind)
    memory(fake)
    ok, record = project(fake, **{"hardware.schedule": mode, **(ALWAYS if kind in BY_HAND else {})})()
    assert ok and dict(project.saw)["bokeh"] is False, "the step after the last question has the memory"
    assert fake.asked[0] == KINDS[kind][0] and fake.asked == KINDS[kind], "asked once, after the last question"
    assert fake.order.index("free") > max(i for i, p in enumerate(fake.order) if p == "ask")
    (row,) = record["models"]
    assert row["model"] == MODEL and row["released"] and row["how"] == ("llama.cpp" if "router" in kind else kind)
    assert record["released"] and record["after"] == "thumbnails" and "undo" not in row
    assert (record["before_mib"], record["after_mib"], record["freed_mib"]) == (20 * 1024, 39 * 1024, 19 * 1024)
    assert any("19.0 GB more memory is free" in line for line in project.logs)


def test_the_memory_bounded_steps_see_what_was_freed(server, project, memory, monkeypatch):
    """They size themselves by ``hardware.mem_headroom_bytes``, which reads the same number."""
    fake = server("ollama")
    memory(fake)
    monkeypatch.setattr(hardware, "cgroup_limit_gb", lambda *a: None)
    project(fake)()
    assert hardware.mem_headroom_bytes(hardware.PROC_MEMINFO) == 39 << 30


FRAMES = ("matte", "skin", "bokeh")


@pytest.fixture
def real_order(server, memory, tmp_path, monkeypatch):
    """Every step of the program in its real order (``stage_graph``), its work replaced: what each one found."""

    def make(mode: str, **values):
        fake, saw = server("ollama"), {}
        memory(fake)
        monkeypatch.setattr(hardware, "cgroup_limit_gb", lambda *a: None)
        real = pipeline.load_stages()
        prof = load("talking-head", hardware="cpu")
        prof.values |= {f"{n}.enabled": True for n in FRAMES} | {"llm.provider": "openai-compatible", "llm.base_url": fake.url}
        prof.values |= {"llm.local_urls": [], "llm.detect_timeout": 5, "llm.model": MODEL, "hardware.utilization": False}
        prof.values |= values | {"hardware.schedule": mode}
        deps = pipeline.stage_graph(prof, real)

        def step(name: str) -> Stage:
            reads = [r for r in real[name].reads if r == "llm"]

            def fn(ctx):
                llm_release.available_mib()  # brings the faked /proc/meminfo up to date
                saw[name] = memory_concurrency(4, 8.0)  # as the skin step sizes itself: pieces of 8 GB at once
                if reads and llm_release.asks(ctx, stages, name):
                    ask(ctx)
                ctx.w(f"{name}.txt").write_text("x")

            needs = [f"work/{d}.txt" for d in sorted(deps[name])]
            return Stage(name, fn, reads, needs, [f"work/{name}.txt"], "", module="rushes.pipeline")

        stages = {n: step(n) for n in real}
        monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
        (tmp_path / "take").mkdir()
        ctx = pipeline.Ctx(take=tmp_path / "take", outdir=tmp_path / "take" / "_rushes" / "t", profile=prof)
        assert pipeline.run(ctx, only=list(stages)), pipeline.load_state(ctx)["stages"]
        return fake, saw, pipeline.load_state(ctx)["llm_release"]

    return make


@pytest.mark.parametrize("mode", ["dag", "serial"])
def test_in_the_real_order_the_frame_steps_have_the_memory_when_only_the_plan_asks(real_order, mode):
    only_the_plan = {"package.llm": False, "thumbnails.creative.provider": "none", "thumbnails.judge.provider": "none"}
    fake, saw, record = real_order(mode, **only_the_plan)
    assert record["after"] == "plan" and record["released"] and fake.asked == ["/api/generate"]
    assert {n: saw[n] for n in ("plan", *FRAMES)} == {"plan": 1, "matte": 3, "skin": 3, "bokeh": 3}


@pytest.mark.parametrize("mode", ["dag", "serial"])
def test_in_the_real_order_the_last_question_is_the_thumbnails(real_order, mode):
    """The model is freed once, after the last step that asks, and never taken from one that still will. The cut-out does
    not wait for the thumbnails, so by default it works beside the model (docs/models.md says so)."""
    fake, saw, record = real_order(mode)
    assert record["after"] == "thumbnails" and fake.asked == ["/api/generate"] and not fake.loaded
    assert fake.order[-1] == "free" and saw["matte"] == 1


def test_a_sleeping_engine_is_awake_after_the_run(server, project):
    """These two do not take their model back by themselves: the next program to ask would get an error."""
    for kind in ("vllm", "router-by-hand"):
        fake = server(kind)
        run = project(fake, name=kind, **ALWAYS)
        assert run()[0] and fake.loaded and fake.asked
        assert run(force=True)[0] and fake.loaded  # and the next run is answered


@pytest.mark.parametrize("kind", ["vllm", "router-by-hand"])
def test_after_a_crash_the_next_question_wakes_it(server, project, kind, monkeypatch):
    fake = server(kind)
    monkeypatch.setattr(llm_release.Run, "close", lambda self: None)  # the process ended before it could
    assert project(fake, **ALWAYS)()[0] and not fake.loaded
    cfg = {"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}
    assert llm.ask_tiers(cfg, "s", "u", SCHEMA).data == {"topic": "t"}  # no run: the studio, a note
    assert fake.asked == KINDS[kind]


def test_another_computer_is_never_asked(server, project, monkeypatch):
    fake = server("ollama")
    monkeypatch.setattr(disclosure, "refusal", lambda *a, **k: None)
    for module in (llm, llm_release):
        monkeypatch.setattr(module, "is_loopback", lambda url: False)
    ok, record = project(fake)()
    assert ok and fake.asked == [] and fake.loaded and [p for p, _ in fake.posts]
    assert not record["released"] and record["models"][0]["why"] == "the model is on another computer"
    with pytest.raises(PermissionError):
        llm_release._ask("http://192.0.2.1:11434/v1", "/api/version")
    assert llm.Provider({"provider": "anthropic", "model": "m"}).release()["released"] is False


def test_a_redirect_leads_to_no_other_computer(monkeypatch):
    class R(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(302)
            self.send_header("location", "http://192.0.2.1/api/version")
            self.end_headers()

        def log_message(self, *a):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), R)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        assert llm_release.Server(f"http://127.0.0.1:{http.server_address[1]}/v1", None, 5).kind() is None
    finally:
        http.shutdown()
        http.server_close()


def test_off_leaves_it_and_re_runs_nothing(server, project):
    fake = server("ollama")
    ok, record = project(fake, **{"llm.release": "off"})()
    assert ok and fake.asked == [] and fake.loaded and record["models"][0]["why"] == "llm.release = off"
    before = len(fake.posts)
    assert project(fake, **{"llm.release": "auto", "llm.release_cmd": ["x"]})()[0]
    assert project.saw == [] and len(fake.posts) == before, "how the memory is freed is no reason to plan again"


def test_a_server_that_cannot_is_named_once(server, project):
    fake = server("plain")
    ok, record = project(fake)()
    assert ok and fake.asked == [] and not record["released"] and record["freed_mib"] == 0
    (line,) = [x for x in project.logs if "stays in memory" in x]
    assert "docs/models.md#give-the-memory-back" in line
    assert (Path(__file__).parent.parent / "docs" / "models.md").read_text(encoding="utf-8").count(
        "### Give the memory back"
    ) == 1


def test_your_own_way_for_any_other_server(server, project, tmp_path):
    fake = server("plain")
    ok, record = project(fake, **{"llm.release_url": fake.url.removesuffix("/v1") + "/unload"})()
    assert ok and fake.asked == ["/unload"] and record["models"][0]["how"] == "url" and record["released"]
    told = tmp_path / "told; echo no shell"
    cmd = [sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write('x')", str(told)]
    ok, record = project(fake, name="b", **{"llm.release_cmd": cmd})()
    assert ok and told.read_text() == "x" and record["models"][0]["how"] == "cmd" and record["released"]
    for bad in (
        {"llm.release_url": "http://192.0.2.1/unload"},
        {"llm.release_cmd": [str(tmp_path / "none")]},
        {"llm.release_cmd": [sys.executable, "-c", "raise SystemExit(3)"]},
    ):
        ok, record = project(fake, name="c", **bad)(force=True)
        assert ok and not record["released"] and record["models"][0]["why"], bad


def test_a_server_that_is_known_comes_before_your_own_way(server, project):
    fake = server("ollama")
    project(fake, **{"llm.release_url": fake.url.removesuffix("/v1") + "/unload"})()
    assert fake.asked == ["/api/generate"]


def test_a_failed_run_frees_it_too(server, project):
    fake = server("ollama")
    ok, record = project(fake, fail="matte")()
    assert not ok and not fake.loaded and record["released"]
    fake = server("ollama")
    ok, record = project(fake, name="b", steps=("plan", "matte"), fail="plan")()
    assert not ok and not fake.loaded and record["released"]


def test_a_run_that_asks_nobody_asks_for_nothing(server, project):
    fake = server("ollama")
    run = project(fake)
    first = run()[1]
    fake.loaded, before = True, list(fake.posts)  # somebody else uses it now
    ok, record = run()
    assert ok and project.saw == [] and fake.posts == before and record == first
    assert project(fake, name="b", **{"llm.provider": "none"})() == (True, None) and fake.posts == before


def test_a_finished_step_that_asked_is_not_waited_for(server, project):
    """The thumbnails are there; only the plan is made again, and the heavy step after it has the memory."""
    fake = server("ollama")
    run = project(fake, steps=("plan", "matte"))
    assert run(force=True)[1]["after"] == "plan"
    assert dict(project.saw)["matte"] is False


def test_a_model_that_was_woken_and_never_asked_goes_too(server, project, monkeypatch):
    fake = server("ollama")
    monkeypatch.setattr(f"{__name__}.ask", lambda ctx: time.sleep(0.5))
    ok, record = project(fake)()
    assert ok and not fake.loaded and record["released"]


def test_a_dead_server_costs_nothing(project):
    ok, record = project(None)()
    assert ok and not [x for x in project.logs if "stays in memory" in x]
    assert record is None or not record["released"]


def test_the_last_of_two_runs_frees_the_model(server, project):
    fake = server("ollama")
    other = llm_release.Hold(fake.url)
    ok, record = project(fake)()
    assert ok and fake.loaded and fake.asked == [] and record["models"][0]["why"] == llm_release.BUSY
    assert not [x for x in project.logs if "stays in memory" in x], "that is as it should be"
    other.drop()
    ok, record = project(fake, name="b")()
    assert ok and record["released"] and fake.asked == KINDS["ollama"] and fake.loads == 1


def test_a_process_that_died_holds_nothing(server, project, tmp_path):
    fake = server("ollama")
    code = "import os, sys; from rushes.llm_release import Hold; h = Hold(sys.argv[1]); print(h.path, flush=True); os._exit(9)"
    done = subprocess.run([sys.executable, "-c", code, fake.url], capture_output=True, text=True, env=dict(os.environ))
    left = Path(done.stdout.strip())
    assert left.exists()
    assert project(fake)()[1]["released"] and not left.exists()


def test_two_models_of_one_server_are_both_freed_and_loaded_again(server, monkeypatch):
    fake = server("router-by-hand")
    there = {"m1", "m2"}

    def get(path):
        rows = [{"id": m, "status": {"value": "loaded" if m in there else "unloaded"}} for m in ("m1", "m2")]
        return {"/models": {"data": rows}, "/props": {"role": "router", "models_autoload": False}}.get(path)

    def post(path, body):
        (there.discard if path == "/models/unload" else there.add)(body["model"])
        return 200, {}

    monkeypatch.setattr(fake, "get", get)
    monkeypatch.setattr(fake, "post", post)
    monkeypatch.setattr(llm_release, "_record", lambda ctx, doc: None)
    run = _run_of(waiting=("thumbnails",), **ALWAYS)
    for model in ("m1", "m2"):
        with run.using(llm_release._settings({}, fake.url, model)):
            pass
    run.after("plan")
    assert there == {"m1", "m2"}
    run.after("thumbnails")
    assert there == set()
    run.close()
    assert there == {"m1", "m2"}


def test_without_a_place_for_locks_nothing_is_freed_and_nothing_breaks(server, project, tmp_path, monkeypatch):
    fake = server("ollama")
    (tmp_path / "file").write_text("x")
    monkeypatch.setenv("RUSHES_LEASE_DIR", str(tmp_path / "file" / "leases"))
    ok, record = project(fake)()
    assert ok and fake.loaded and "nothing can be locked" in record["models"][0]["why"]


@pytest.mark.parametrize("url", ["http://127.0.0.1:PORT/unload", "http://127.0.0.1:8080/un load", "ftp://localhost/x"])
def test_a_wrong_address_never_costs_a_run(server, project, url):
    ok, record = project(server("plain"), **{"llm.release_url": url})()
    assert ok and dict(project.saw)["bokeh"] is True and not record["released"] and record["models"][0]["why"]


def test_a_server_that_answers_nonsense_never_costs_a_run(server, project, monkeypatch):
    fake = server("vllm")
    deep = "[" * 100_000
    for answer in (
        lambda *a: json.loads(deep),
        lambda *a: "x",
        lambda *a: ["a"],
        lambda *a: (_ for _ in ()).throw(KeyError("x")),
    ):
        monkeypatch.setattr(llm_release.Server, "doc", answer)
        llm_release.reset()
        for release in ("auto", "always"):
            assert llm_release.free({"base_url": fake.url, "model": MODEL, "release": release}, mine="x")["released"] is False
        assert llm.ask_tiers(_cfg(fake), "s", "u", SCHEMA).data == {"topic": "t"}
    monkeypatch.setattr(llm_release, "_settled", answer)
    monkeypatch.setattr(llm_release.Run, "_free_one", answer)
    assert project(fake)()[0] and any("the run goes on" in x for x in project.logs)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("kind", ["vllm", "router-by-hand"])
def test_a_process_that_dies_while_it_asks_leaves_word(server, project, kind, monkeypatch):
    """The server has the request, Rushes is gone before the answer: the next question must find the model."""
    fake = server(kind)
    post = fake.post

    def dies(path, body):
        if path in ("/sleep?level=1", "/models/unload"):
            post(path, body)
            raise SystemExit  # no answer
        return post(path, body)

    monkeypatch.setattr(fake, "post", dies)
    monkeypatch.setattr(llm_release.Run, "close", lambda self: None)
    assert project(fake, **ALWAYS)()[0] and not fake.loaded
    monkeypatch.setattr(fake, "post", post)
    cfg = {"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}
    assert llm.ask_tiers(cfg, "s", "u", SCHEMA).data == {"topic": "t"}


def test_a_wake_up_without_an_answer_is_tried_again_and_waited_for_once(server, monkeypatch):
    fake, ask_, tries = server("vllm"), llm_release._ask, []
    _due(fake)
    fake.loaded = False

    def hangs(base, path, *a, **k):
        if path == "/wake_up":
            tries.append(path)
            raise TimeoutError
        return ask_(base, path, *a, **k)

    monkeypatch.setattr(llm_release, "_ask", hangs)
    for _ in range(3):
        llm_release.rouse({}, fake.url)
    assert tries == ["/wake_up"], "the questions behind the first one do not wait too"
    monkeypatch.setattr(llm_release, "_ask", ask_)
    monkeypatch.setattr(llm_release, "_AGAIN", {})
    llm_release.rouse({}, fake.url)
    assert fake.loaded


def test_a_command_may_leave_a_program_running(server):
    code = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'])"
    t0 = time.monotonic()
    row = llm_release.free({"base_url": server("plain").url, "model": MODEL, "release_cmd": [sys.executable, "-c", code]})
    assert row["released"] and time.monotonic() - t0 < 7


def test_a_run_holds_the_model_from_the_moment_it_loads_it(server):
    fake = server("ollama")
    ctx = pipeline.Ctx(take=Path("x"), outdir=Path("x"), profile=load("talking-head"))
    run = llm_release.Run(ctx, ["plan"])
    wake.start({"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}, None, run)
    assert wake.settle(fake.url, 30) == "ready"
    assert llm_release._others(fake.url), "another run that ends now leaves it there"
    run.close()
    assert not llm_release._others(fake.url)


def test_a_model_that_was_not_there_was_not_freed(server):
    fake = server("ollama")
    cfg = {"base_url": fake.url, "model": MODEL, "release": "always"}
    fake.somebody_asks()
    assert llm_release.free(cfg)["released"]
    row = llm_release.free(cfg)
    assert not row["released"] and row["why"] == llm_release.ABSENT


def _run_of(ctx_name="x", waiting=("plan",), **values):
    ctx = pipeline.Ctx(take=Path(ctx_name), outdir=Path(ctx_name), profile=load("talking-head"))
    ctx.profile.values |= values
    return llm_release.Run(ctx, waiting)


def _cfg(fake: Server, **more) -> dict:
    return {"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5, **more}


def _due(fake, *rows):
    with llm_release._gate(fake.url) as gate:
        llm_release._write(gate, list(rows) or [{"how": "vllm"}])


def test_a_slow_wake_up_holds_up_no_other_step(server, monkeypatch):
    fake, go = server("vllm"), threading.Event()
    _due(fake)
    post = fake.post
    monkeypatch.setattr(fake, "post", lambda path, body: (go.wait(20), post(path, body))[1])
    run = _run_of()
    wake.start({"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}, None, run)
    end = time.monotonic() + 10
    while not fake.posts and time.monotonic() < end:
        time.sleep(0.01)
    t0 = time.monotonic()
    run.after("ingest")
    assert time.monotonic() - t0 < 2
    go.set()
    assert wake.settle(fake.url, 30) == "ready"
    run.close()
    model = wake._MODELS[fake.url]
    run.hold(model)
    assert not llm_release._others(fake.url), "a run that is over holds nothing"


@pytest.mark.parametrize("code", [401, 403, 429, 503])
def test_an_engine_that_refuses_to_wake_stays_due(server, monkeypatch, code):
    from rushes import lease

    fake, lease_dir = server("vllm"), lease.lease_dir()
    _due(fake)
    monkeypatch.setattr(fake, "post", lambda path, body: (code, {}))
    llm_release.rouse({}, fake.url)
    with llm_release._gate(fake.url) as gate:
        assert llm_release._rows(gate) == [{"how": "vllm"}]
    monkeypatch.undo()
    monkeypatch.setenv("RUSHES_LEASE_DIR", str(lease_dir))
    llm_release.rouse({}, fake.url)  # the next question has the key: nobody makes it wait
    with llm_release._gate(fake.url) as gate:
        assert llm_release._rows(gate) == []


def test_a_full_disk_costs_no_answer_and_leaves_no_hold(server, monkeypatch):
    fake = server("vllm")
    _due(fake)

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(llm_release, "_write", full)
    cfg = {"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}
    assert llm.ask_tiers(cfg, "s", "u", SCHEMA).data == {"topic": "t"}
    assert not llm_release._others(fake.url)


def test_a_run_that_ends_wakes_only_what_it_put_to_sleep(server, monkeypatch):
    monkeypatch.setattr(llm_release, "_record", lambda ctx, doc: None)
    fake, a, b = server("vllm"), _run_of("a", **ALWAYS), _run_of("b", **ALWAYS)
    cfg = llm_release._settings({}, fake.url, MODEL)
    for run in (a, b):  # the second one's question wakes it, and then it needs the memory itself
        with run.using(cfg):
            pass
        assert fake.loaded
        run.after("plan")
        assert not fake.loaded
    a.close()
    assert not fake.loaded, "the second run still works with that memory"
    b.close()
    assert fake.loaded


def test_a_model_that_comes_too_late_goes_at_once(server, monkeypatch):
    fake = server("ollama")
    fake.block = threading.Event()
    run = _run_of()
    monkeypatch.setattr(llm_release, "_record", lambda ctx, doc: None)
    wake.start({"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}, None, run)
    end = time.monotonic() + 10
    while not fake.loaded and time.monotonic() < end:
        time.sleep(0.01)
    run.after("plan")  # its rules did it
    assert fake.asked == [] and fake.loaded
    run.close()
    fake.block.set()
    end = time.monotonic() + 10
    while fake.loaded and time.monotonic() < end:
        time.sleep(0.02)
    assert not fake.loaded


def test_a_model_that_never_comes_is_not_held(server, monkeypatch):
    fake, run = server("ollama"), _run_of()
    fake.block = threading.Event()
    wake.start({"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}, None, run)
    end = time.monotonic() + 10
    while not fake.posts and time.monotonic() < end:
        time.sleep(0.01)
    run.after("plan")
    assert llm_release._others(fake.url)
    wake._MODELS[fake.url]._end("down")
    assert not llm_release._others(fake.url)
    fake.block.set()


def test_the_second_pass_of_a_run_keeps_the_model_it_waits_for(server, monkeypatch):
    fake = server("vllm")
    monkeypatch.setattr(llm_release, "_record", lambda ctx, doc: None)
    fake.block = threading.Event()
    cfg = {"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}
    ctx = _run_of(**ALWAYS).ctx
    first = llm_release.open_run(ctx, [])
    wake.start(cfg, None, first)
    first.end()
    second = llm_release.open_run(ctx, ["plan"])
    wake.start(cfg, None, second)
    fake.block.set()
    assert wake.settle(fake.url, 30) == "ready"
    time.sleep(0.2)
    assert fake.loaded and fake.asked == []
    second.after("plan")
    assert not fake.loaded
    llm_release.close_run(ctx)
    assert fake.loaded


def test_a_hold_that_failed_is_tried_again(server, monkeypatch):
    fake, run = server("ollama"), _run_of()
    cfg = llm_release._settings({}, fake.url, MODEL)
    monkeypatch.setattr(llm_release, "GATE_S", 0.2)
    with llm_release._gate(fake.url), run.using(cfg):
        assert not run._holds
    with run.using(cfg):
        assert llm_release._others(fake.url)
    run.close()


def test_localhost_and_its_number_are_one_server(server):
    fake = server("ollama")
    hold = llm_release.Hold(fake.url)
    try:
        assert llm_release._others(fake.url.replace("127.0.0.1", "localhost"))
        assert not llm_release._others(closed_port_url())
    finally:
        hold.drop()


def test_a_question_that_is_going_on_is_not_cut_off(server, project):
    """A step that was not expected to ask is still asking when another one ends."""
    fake = server("ollama")
    run = _run_of(waiting=())
    with run.using(llm_release._settings({}, fake.url, MODEL)), fake.request():
        run.after("audio")
        assert fake.loaded and fake.asked == []
    run.close()


def test_bench_shows_what_the_runs_got_back(server, project, memory, tmp_path):
    fake = server("ollama")
    memory(fake)
    project(fake)()
    res = bench.llm_first_try([tmp_path])
    (row,) = res["freed"]
    assert row["model"] == MODEL and row["how"] == "ollama" and row["released"] and row["freed_mib"] == 19 * 1024
    assert "19.0 GB" in bench.llm_table(res) and MODEL in bench.llm_table(res)
    json.dumps(res)


# ------------------------------------------------------------------------------------- only what is certain to be ours
def _said(project) -> str:
    (line,) = [x for x in project.logs if "stays in memory" in x]
    assert "docs/models.md#give-the-memory-back" in line
    return line


@pytest.fixture
def quiet_runs(monkeypatch):
    """Runs without a folder: what they record goes here, what they log there."""
    kept, logs = [], []
    monkeypatch.setattr(llm_release, "_record", lambda ctx, doc: kept.append(doc))
    monkeypatch.setattr(llm_release, "log", logs.append)
    kept_logs = type("Kept", (), {"records": kept, "logs": logs})
    return kept_logs


def _question(run, fake: Server) -> None:
    with run.using(llm_release._settings({}, fake.url, MODEL)):
        assert ask_over_http(fake.url) == 200


@pytest.mark.parametrize("kind", ["ollama", "router", "vllm"])
def test_a_model_that_was_there_before_stays(server, project, kind):
    fake = server(kind, loaded=True)
    ok, record = project(fake)()
    assert ok and fake.loaded and fake.asked == [] and not record["released"]
    assert record["models"][0]["why"] in _said(project)
    if kind != "vllm":
        assert record["models"][0]["why"] == llm_release.FOREIGN


@pytest.mark.parametrize("release", ["auto", "always"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_model_that_another_program_is_asking_stays(server, project, monkeypatch, kind, release):
    """The other program's question is still open when the last one of the run is over. It is real: over HTTP."""
    fake, answer, got = server(kind), threading.Event(), []
    real = llm_release.Run._free
    others = threading.Thread(target=lambda: got.append(ask_over_http(fake.url)))

    def free(self, *a, **k):
        if a[1] and others.ident is None:  # there is something to free
            fake.block = answer
            others.start()
            while not fake.open:
                time.sleep(0.01)
        return real(self, *a, **k)

    monkeypatch.setattr(llm_release.Run, "_free", free)
    ok, record = project(fake, **{"llm.release": release})()
    held = fake.loaded, list(fake.asked)
    answer.set()
    others.join(20)
    assert ok and held == (True, []) and got == [200]
    if kind in ITSELF or release == "always":
        assert record["models"][0]["why"] == llm_release.OPEN and llm_release.OPEN in _said(project)


@pytest.mark.parametrize("kind", ITSELF)
@pytest.mark.parametrize("when", ["between two questions", "after the last one", "during the last one"])
def test_a_model_that_another_program_used_since_stays(server, quiet_runs, kind, when):
    fake, run = server(kind), _run_of()
    _question(run, fake)
    if when != "during the last one":
        fake.somebody_asks()
        if when == "between two questions":
            _question(run, fake)
        run.after("plan")
    else:
        with fake.request():
            _question(run, fake)
        run.after("plan")
    assert fake.asked == [] and fake.loaded and quiet_runs.records[-1]["models"][0]["why"] == llm_release.FOREIGN
    run.close()


@pytest.mark.parametrize("kind", ITSELF)
def test_a_model_that_went_and_was_loaded_by_another_program_stays(server, quiet_runs, kind):
    """An hour of work lies between the plan and the thumbnails: the server dropped the model, a chat loaded it."""
    fake, run = server(kind), _run_of()
    _question(run, fake)
    fake.expire()
    fake.somebody_asks()
    _question(run, fake)
    run.after("plan")
    assert fake.asked == [] and fake.loaded
    run.close()


@pytest.mark.parametrize("kind", ITSELF)
def test_a_model_that_went_and_was_loaded_by_the_run_again_goes(server, quiet_runs, kind):
    fake, run = server(kind), _run_of()
    _question(run, fake)
    fake.expire()
    _question(run, fake)
    run.after("plan")
    assert fake.asked == KINDS[kind] and not fake.loaded and fake.loads == 2
    run.close()


@pytest.mark.parametrize("kind", ITSELF)
def test_when_the_server_does_not_show_who_uses_it_the_model_stays(server, project, kind):
    fake = server(kind)
    fake.shows = False
    ok, record = project(fake)()
    assert ok and fake.loaded and fake.asked == [] and record["models"][0]["why"] == llm_release.UNSURE
    assert llm_release.UNSURE in _said(project)
    if kind == "router":  # Ollama always answers its own question, so there it is asked to go only when that shows
        assert project(fake, name="b", **ALWAYS)()[1]["released"]


def test_the_monitoring_page_is_enough_for_a_router_without_slots(server, project, monkeypatch):
    fake = server("router")
    get = fake.get

    def metrics(path):
        if path.startswith("/slots"):
            return None
        if path == f"/metrics?model={MODEL}&autoload=false" and fake.loaded:
            busy = f"llamacpp:requests_processing {fake.open}\nllamacpp:requests_deferred 0\n"
            return f"# TYPE x gauge\n{busy}llamacpp:prompt_tokens_total {fake.tasks * 7}\n"
        return get(path)

    monkeypatch.setattr(fake, "get", metrics)
    assert project(fake)()[1]["released"]
    with fake.request():
        assert not project(fake, name="b", **ALWAYS)()[1]["released"]


@pytest.mark.parametrize("kind", BY_HAND)
def test_auto_never_puts_a_server_to_sleep_that_others_could_not_wake(server, project, kind):
    fake = server(kind)
    ok, record = project(fake)()
    assert ok and fake.asked == [] and fake.loaded and record["models"][0]["why"] == llm_release.NO_WAKE
    assert "llm.release = always" in _said(project)


def test_a_router_that_does_not_say_whether_it_loads_by_itself_is_left_alone(server, project, monkeypatch):
    fake = server("router")
    get = fake.get
    monkeypatch.setattr(fake, "get", lambda path: {"role": "router"} if path == "/props" else get(path))
    assert project(fake)()[1]["models"][0]["why"] == llm_release.NO_WAKE and fake.loaded


@pytest.mark.parametrize("kind", ITSELF)
def test_always_frees_a_model_that_was_there_before(server, project, kind):
    fake = server(kind, loaded=True)
    assert project(fake, **ALWAYS)()[1]["released"] and fake.asked == KINDS[kind]


def test_your_own_way_waits_for_an_open_question(server, project, tmp_path):
    fake = server("plain")
    way = {"llm.release_url": fake.root + "/unload"}
    with fake.request():
        assert project(fake, **way)()[1]["models"][0]["why"] == llm_release.OPEN and fake.asked == []
        told = tmp_path / "told"
        cmd = {"llm.release_cmd": [sys.executable, "-c", f"open({str(told)!r}, 'w')"]}
        assert project(fake, name="b", **cmd)()[1]["models"][0]["why"] == llm_release.OPEN and not told.exists()


def test_a_question_outside_a_run_counts_as_ours(server, project):
    """The studio asked something; the run after it finds the model there, and it is Rushes' own."""
    fake = server("ollama")
    assert llm.ask_tiers(_cfg(fake), "s", "u", SCHEMA).data == {"topic": "t"}
    assert project(fake)()[1]["released"] and fake.loads == 1


def test_two_runs_that_ask_at_once_do_not_take_each_other_for_strangers(server, quiet_runs):
    fake, a, b = server("ollama"), _run_of("a"), _run_of("b")
    cfg = llm_release._settings({}, fake.url, MODEL)
    for run in (a, b):
        run._take(fake.url, cfg, lambda: True)
    with a.question(cfg), fake.request():
        with b.question(cfg):
            ask_over_http(fake.url)
        _question(b, fake)
    _question(a, fake)
    a.after("plan")
    assert fake.loaded and quiet_runs.records[-1]["models"][0]["why"] == llm_release.BUSY
    b._used["x"] = cfg
    b.after("plan")
    assert not fake.loaded
    a.close(), b.close()


@pytest.mark.parametrize("kind", ITSELF)
@pytest.mark.parametrize("after", [0.3, 0.7])
def test_an_answer_that_ends_a_moment_after_ours_is_no_answer_of_ours(server, quiet_runs, kind, after):
    """Another program asks during the run's question and has its answer a moment later."""
    fake, run, others = server(kind), _run_of(), None

    def somebody():
        with fake.request():
            asks.set()
            time.sleep(after)

    asks = threading.Event()
    with run.using(llm_release._settings({}, fake.url, MODEL)):
        assert ask_over_http(fake.url) == 200
        others = threading.Thread(target=somebody)
        others.start()
        assert asks.wait(5)
    others.join(5)
    run.after("plan")
    assert fake.asked == [] and fake.loaded and quiet_runs.records[-1]["models"][0]["why"] == llm_release.FOREIGN
    run.close()


@pytest.mark.parametrize("kind", ITSELF)
@pytest.mark.parametrize("after", [0.3, 0.7])
def test_an_answer_that_ends_while_the_server_is_looked_at_keeps_the_model(server, quiet_runs, kind, after):
    fake, run, asks = server(kind), _run_of(), threading.Event()
    _question(run, fake)

    def somebody():
        with fake.request():
            asks.set()
            time.sleep(after)

    others = threading.Thread(target=somebody)
    others.start()
    assert asks.wait(5)
    run.after("plan")
    others.join(5)
    assert fake.asked == [] and fake.loaded
    run.close()


def test_a_question_that_begins_between_the_two_looks_keeps_the_model(server, quiet_runs, monkeypatch):
    fake, run = server("router"), _run_of()
    _question(run, fake)
    monkeypatch.setattr(llm_release.time, "sleep", lambda s, real=time.sleep: (fake.somebody_asks(), real(0.01)))
    run.after("plan")
    monkeypatch.undo()
    assert fake.asked == [] and fake.loaded


def test_an_open_question_before_ours_is_seen_without_slots(server, quiet_runs, monkeypatch):
    """The counters of the page for monitoring only move later: that it is open says enough."""
    fake, run = server("router"), _run_of()
    get, moved = fake.get, []

    def metrics(path):
        if path.startswith("/metrics"):
            return f"llamacpp:requests_processing {fake.open}\nllamacpp:prompt_tokens_total {len(moved)}\n"
        return None if path.startswith("/slots") else get(path)

    monkeypatch.setattr(fake, "get", metrics)
    moved.append(1)
    _question(run, fake)
    with fake.request():
        asking = llm_release.Asking(fake.url, MODEL, None)
    moved.append(1)
    asking.done()
    run.after("plan")
    assert fake.asked == [] and quiet_runs.records[-1]["models"][0]["why"] == llm_release.FOREIGN


def test_a_server_that_says_nothing_while_it_frees_is_waited_for(server, quiet_runs, monkeypatch):
    """Ollama answers no look until the graphics card has its memory back."""
    fake, run = server("ollama"), _run_of()
    monkeypatch.setattr(llm_release, "ASK_S", 0.3)
    _question(run, fake)
    get = fake.get
    monkeypatch.setattr(fake, "get", lambda path: (time.sleep(0 if fake.loaded else 0.5), get(path))[1])
    threading.Timer(1.5, lambda: monkeypatch.setattr(fake, "get", get)).start()
    run.after("plan")
    assert quiet_runs.records[-1]["released"] and not fake.loaded
    run.close()


def test_of_two_that_end_at_once_the_last_one_notes_what_the_server_shows(server, quiet_runs):
    """The first one is at the door when the other's question ends. It notes nothing that is out of date by then."""
    fake, run = server("ollama"), _run_of()
    a, b = (llm_release.Asking(fake.url, MODEL, None) for _ in range(2))
    ask_over_http(fake.url)
    with llm_release._gate(fake.url):
        first = threading.Thread(target=a.done)
        first.start()
        time.sleep(0.2)
        ask_over_http(fake.url)
    first.join(10)
    ask_over_http(fake.url)
    b.done()
    run._used["x"] = llm_release._settings({}, fake.url, MODEL)
    run.after("plan")
    assert quiet_runs.records[-1]["released"]


def test_a_note_that_was_cut_off_before_its_old_tail_went_is_read(server):
    fake = server("vllm", loaded=False)
    _due(fake, {"how": "vllm"})
    with open(llm_release._file(fake.url, ".lock"), "ab") as f:
        f.write(b'mp": "old"}]')
    llm_release.rouse({}, fake.url)
    assert fake.loaded


def test_who_reads_without_the_lock_finds_whole_notes(server):
    fake, stop, missed = server("ollama"), threading.Event(), []
    path = llm_release._file(fake.url, ".lock")
    _due(fake, {"mine": "a", "stamp": "x"})

    def write():
        with llm_release._gate(fake.url) as gate:
            while not stop.is_set():
                for stamp in ("x" * 300, "y"):
                    llm_release._write(gate, [{"mine": "a", "stamp": stamp}])
                    time.sleep(0.0005)

    writer = threading.Thread(target=write)
    writer.start()
    for _ in range(3000):
        missed += [1] if not llm_release._unlocked(path) else []
    stop.set()
    writer.join(10)
    assert not missed


def test_two_names_of_one_model_are_one(server, quiet_runs):
    fake, run = server("ollama"), _run_of()
    for name in (MODEL, f"{MODEL}:latest", MODEL.upper()):
        with run.using(llm_release._settings({}, fake.url, name)):
            ask_over_http(fake.url)
    run.after("plan")
    assert quiet_runs.records[-1]["released"] and fake.loads == 1
    run.close()


def test_a_model_that_gave_its_memory_back_by_itself_is_left_alone(server, project, monkeypatch):
    fake = server("router")
    get = fake.get
    rows = {"data": [{"id": MODEL, "status": {"value": "sleeping"}}]}
    monkeypatch.setattr(fake, "get", lambda path: rows if path == "/models" else get(path))
    assert project(fake, **ALWAYS)()[1]["models"][0]["why"] == llm_release.ASLEEP and fake.asked == []


def test_a_server_with_a_key_is_asked_with_it(server, quiet_runs, monkeypatch):
    fake, run, seen = server("ollama"), _run_of(), []
    monkeypatch.setenv("SOME_KEY", "word")
    open_ = llm._DIRECT.open
    monkeypatch.setattr(llm._DIRECT, "open", lambda r, **k: seen.append(r.get_header("Authorization")) or open_(r, **k))
    cfg = llm_release._settings({"api_key_env": "SOME_KEY"}, fake.url, MODEL)
    with run.using(cfg):
        ask_over_http(fake.url)
    run.after("plan")
    assert not fake.loaded and seen and set(seen) == {"Bearer word"}
    run.close()


def test_a_server_that_drips_its_answer_does_not_get_more_time():
    class Drips(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("content-length", "1000")
            self.end_headers()
            with contextlib.suppress(OSError):
                for _ in range(1000):
                    self.wfile.write(b" ")
                    time.sleep(0.05)

        def log_message(self, *a):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Drips)
    http.daemon_threads = True
    threading.Thread(target=http.serve_forever, daemon=True).start()
    t0 = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            llm_release._ask(f"http://127.0.0.1:{http.server_address[1]}/v1", "/x", timeout=0.5)
    finally:
        http.shutdown()
        http.server_close()
    assert time.monotonic() - t0 < 2


def test_a_damaged_file_of_one_server_keeps_no_other_asleep(server):
    fake = server("vllm", loaded=False)
    _due(fake, {"how": "vllm", "group": 7, "base": fake.url, "key": None})
    for i, bad in enumerate((b"[{", b"\xff", b"[" * 60_000, b"[1]", b"{}")):
        for name in (f"llm-0{i}.lock", f"llm-z{i}.lock"):
            (llm_release.lease.lease_dir() / name).write_bytes(b" " + bad)
    llm_release.wake_left(7)
    assert fake.loaded


def test_a_slow_wake_up_does_not_hold_up_who_stops_a_run(server, monkeypatch):
    fake, go = server("vllm", loaded=False), threading.Event()
    _due(fake, {"how": "vllm", "group": 7, "base": fake.url, "key": None})
    post = fake.post
    monkeypatch.setattr(fake, "post", lambda path, body: (go.wait(20), post(path, body))[1])
    t0 = time.monotonic()
    llm_release.wake_left(7, wait=0.2)
    assert time.monotonic() - t0 < 2
    go.set()
    assert _soon(lambda: fake.loaded)


def test_a_run_that_stands_still_does_not_hold_up_the_questions_of_others(server, monkeypatch):
    """Paused while it kept the lock, with nothing to wake: a question waits as long as freeing may take, no longer."""
    fake = server("ollama")
    monkeypatch.setattr(llm_release, "FREE_S", 0.3)
    with llm_release._gate(fake.url):
        t0 = time.monotonic()
        llm_release.Hold(fake.url).drop()
        assert time.monotonic() - t0 < 3


def test_a_look_that_failed_before_the_question_makes_the_model_nobodys(server, quiet_runs, monkeypatch):
    fake, run = server("ollama"), _run_of()
    _question(run, fake)
    look = llm_release.Server.look
    monkeypatch.setattr(llm_release.Server, "look", lambda self, model: (_ for _ in ()).throw(TimeoutError))
    with run.using(llm_release._settings({}, fake.url, MODEL)):
        monkeypatch.setattr(llm_release.Server, "look", look)
        ask_over_http(fake.url)
    run.after("plan")
    assert fake.asked == [] and fake.loaded


@pytest.mark.parametrize("code", [401, 403])
def test_a_server_that_refuses_us_is_said_to(server, monkeypatch, code):
    fake = server("ollama", loaded=True)
    assert llm_release.Server(fake.url, None, 5).kind() == "ollama"

    def refuse(base, path, *a, **k):
        raise urllib.error.HTTPError(base, code, "no", None, None)

    monkeypatch.setattr(llm_release, "_ask", refuse)
    row = llm_release.free(_cfg(fake, release="always"))
    assert not row["released"] and str(code) in row["why"]
    llm_release.reset()  # nor does it say what it is
    assert str(code) in llm_release.free(_cfg(fake, release="always"))["why"]


@pytest.mark.parametrize("listener", llm_release.TUNNELS)
@pytest.mark.parametrize("url", ["http://localhost:9090/free", "https://[::1]/unload"])
def test_a_custom_release_url_through_a_tunnel_is_left_alone(monkeypatch, listener, url):
    sent = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(llm_release, "_listeners", lambda port: [] if port == 8080 else [listener])
    monkeypatch.setattr(llm_release.Server, "ask", lambda *a, **kw: "" if kw.get("text") else {})
    monkeypatch.setattr(llm_release, "_post", lambda url, timeout: sent.append(url))
    cfg = {"base_url": "http://localhost:8080/v1", "model": MODEL, "release_url": url}
    result = llm_release.free(cfg)
    assert not sent and not result["released"] and result["why"] == llm_release.TUNNEL
    monkeypatch.setattr(llm_release, "_listeners", lambda port: ["server"])
    assert llm_release.free(cfg)["released"] and sent == [url]


def test_your_own_way_leads_to_no_other_computer(server, monkeypatch):
    sent = []
    monkeypatch.setattr(llm_release, "_post", lambda url, timeout: sent.append(url))
    cfg = _cfg(server("plain"))
    assert not llm_release.free({**cfg, "release_url": "http://192.0.2.1/unload"})["released"] and sent == []
    assert llm_release.free({**cfg, "release_url": "http://127.0.0.1:1/unload"})["released"] and len(sent) == 1


# ------------------------------------------------------------------------------------ killed, stopped, paused
SCRIPT = """
import signal, sys, time
from pathlib import Path
from rushes import llm_release, pipeline
from rushes.profiles import load
from tests.fake_model_server import MODEL, ask_over_http

url, release, end = sys.argv[1:4]
ctx = pipeline.Ctx(take=Path("x"), outdir=Path("x"), profile=load("talking-head"))
ctx.profile.values["llm.release"] = release
llm_release._record = lambda ctx, doc: None
run = llm_release.open_run(ctx, ["plan"])
ready = Path(sys.argv[4])

def stop(*a):
    raise KeyboardInterrupt

signal.signal(signal.SIGTERM, signal.SIG_IGN if end == "deaf" else stop)
try:
    with run.using(llm_release._settings({}, url, MODEL)):
        ask_over_http(url)
        if end == "asking":
            ready.write_text("x")
            time.sleep(60)
    if end != "stop before":
        run.after("plan")
    ready.write_text("x")
    time.sleep(60)
except KeyboardInterrupt:
    llm_release.close_run(ctx)
"""


@pytest.fixture
def studio(server, tmp_path):
    """A run that a studio started: it asked, freed the model and works on. ``end``: how it takes a Stop."""
    from rushes.serve.runs import Runs

    script = tmp_path / "run.py"
    script.write_text(f"import sys; sys.path.insert(0, {str(Path(__file__).parents[1])!r})\n{SCRIPT}")
    runs = Runs(tmp_path)
    runs.prefix = [sys.executable, str(script)]

    def start(kind: str, release: str, end: str):
        fake, ready = server(kind), tmp_path / f"ready-{len(runs.list())}"
        out = tmp_path / f"out-{len(runs.list())}"
        run = runs.start(out.name, "p", out, [fake.url, release, end, str(ready)], events=False)
        assert _soon(ready.exists, 30), run.stderr_tail()
        return fake, runs, run

    yield start
    runs.shutdown()
    for r in runs.list():
        r.done.wait(10)


def _soon(done, seconds: float = 10.0) -> bool:
    return llm_release._until(done, time.monotonic() + seconds, 0.02)


posix = pytest.mark.skipif(os.name != "posix", reason="signals")


@posix
@pytest.mark.parametrize("kind", BY_HAND)
def test_a_paused_run_leaves_no_server_asleep(studio, kind):
    fake, runs, run = studio(kind, "always", "stop")
    assert not fake.loaded
    runs.pause(run)
    assert _soon(lambda: fake.loaded) and ask_over_http(fake.url) == 200
    runs.resume(run)
    runs.cancel(run)
    assert run.done.wait(10) and fake.loaded and fake.asked == KINDS[kind], "woken once"


@posix
@pytest.mark.parametrize("kind", BY_HAND)
def test_a_stopped_run_that_does_not_end_leaves_no_server_asleep(studio, kind):
    """A step works on for longer than the studio waits, so the run is killed."""
    fake, runs, run = studio(kind, "always", "deaf")
    assert not fake.loaded
    runs.cancel(run, grace_s=0.3)
    assert run.done.wait(10) and run.exit_code == -9 and _soon(lambda: fake.loaded)


@posix
@pytest.mark.parametrize("kind", BY_HAND)
def test_a_killed_run_of_a_studio_leaves_no_server_asleep(studio, kind):
    fake, runs, run = studio(kind, "always", "stop")
    os.kill(run.proc.pid, 9)
    assert run.done.wait(10) and _soon(lambda: fake.loaded) and ask_over_http(fake.url) == 200


@posix
@pytest.mark.parametrize("kind", ["ollama", "router", "vllm", "router-by-hand"])
def test_under_auto_a_paused_or_killed_run_changes_nothing_for_others(studio, kind):
    fake, runs, run = studio(kind, "auto", "stop")
    freed = fake.asked
    assert freed == (KINDS[kind] if kind in ITSELF else [])
    runs.pause(run)
    assert ask_over_http(fake.url) == 200
    runs.resume(run)
    os.kill(run.proc.pid, 9)
    assert run.done.wait(10) and ask_over_http(fake.url) == 200 and fake.asked == freed


@posix
@pytest.mark.parametrize("kind", ITSELF)
def test_a_stopped_run_frees_what_it_loaded(studio, kind):
    fake, runs, run = studio(kind, "auto", "stop before")
    assert fake.loaded and fake.asked == []
    runs.cancel(run)
    assert run.done.wait(10) and fake.asked == KINDS[kind] and not fake.loaded


@posix
@pytest.mark.parametrize("since", [False, True])
def test_the_run_after_a_killed_one_knows_whose_the_model_is(studio, project, since):
    """Its own, unless another program used it since."""
    fake, _, run = studio("ollama", "auto", "stop before")
    os.kill(run.proc.pid, 9)
    assert run.done.wait(10) and fake.loaded
    if since:
        fake.somebody_asks()
    assert project(fake)()[1]["released"] is not since and fake.loads == 1


@posix
def test_a_run_killed_while_it_asks_leaves_a_model_that_is_nobodys(studio, project):
    fake, _, run = studio("ollama", "auto", "asking")
    os.kill(run.proc.pid, 9)
    assert run.done.wait(10)
    assert project(fake)()[1]["models"][0]["why"] == llm_release.FOREIGN and fake.loaded


@posix
@pytest.mark.parametrize("do", ["pause", "stop"])
def test_an_agents_run_leaves_no_server_asleep_either(server, tmp_path, do):
    from rushes.agent import procs

    fake, ready, script = server("vllm"), tmp_path / "ready", tmp_path / "run.py"
    script.write_text(f"import sys; sys.path.insert(0, {str(Path(__file__).parents[1])!r})\n{SCRIPT}")
    p = procs.popen([sys.executable, str(script), fake.url, "always", "deaf", str(ready)])
    try:
        assert _soon(ready.exists, 30) and not fake.loaded
        if do == "pause":
            assert procs.hold(p, True)
        else:
            procs.stop_group(p, 0.2)
        assert _soon(lambda: fake.loaded)
    finally:
        procs.stop_group(p, 0.2)


def test_a_run_paused_while_it_frees_the_model_leaves_no_server_asleep(server, monkeypatch):
    """It keeps the lock while it stands still. What it did is on file."""
    fake = server("vllm")
    _due(fake, {"how": "vllm", "group": 7, "base": fake.url, "key": None}, {"mine": MODEL, "stamp": "x"})
    fake.loaded = False
    llm_release.wake_left(8)
    assert not fake.loaded, "another run's"
    with llm_release._gate(fake.url) as gate:
        llm_release.wake_left(7)
        assert fake.loaded and len(llm_release._rows(gate)) == 2
    llm_release.wake_left(7)
    with llm_release._gate(fake.url) as gate:
        assert [r.get("mine") for r in llm_release._rows(gate)] == [MODEL]


def test_a_stop_wakes_the_server_before_the_steps_have_ended(server, quiet_runs):
    fake = server("vllm")
    ctx = _run_of(**ALWAYS).ctx
    run = llm_release.open_run(ctx, ["plan"])
    _question(run, fake)
    run.after("plan")
    assert not fake.loaded
    pipeline.cancel_run(ctx)
    assert _soon(lambda: fake.loaded)
    llm_release.close_run(ctx)
    assert fake.asked == KINDS["vllm"]


def test_a_stopped_run_ends_when_the_server_is_awake(server, quiet_runs, monkeypatch):
    """The wake-up began when the run was stopped. The process, and with it the request, does not end before it."""
    fake, post = server("vllm"), None
    ctx = _run_of(**ALWAYS).ctx
    run = llm_release.open_run(ctx, ["plan"])
    _question(run, fake)
    run.after("plan")
    post = fake.post
    monkeypatch.setattr(fake, "post", lambda path, body: (time.sleep(1.0), post(path, body))[1])
    pipeline.cancel_run(ctx)
    time.sleep(0.2)
    llm_release.close_run(ctx)
    assert fake.loaded and fake.asked == KINDS["vllm"]


def test_a_step_on_another_computer_can_still_be_cancelled(project, server, monkeypatch):
    """The frames sent to a worker add their own way to stop beside the one of the model (``engines.frames.Remote``)."""
    from types import SimpleNamespace

    from rushes.engines import frames

    stopped, asked = [], ask

    def step(ctx):
        frames.Remote(ctx, SimpleNamespace(engine=SimpleNamespace(cancel_all=lambda: stopped.append(1))))
        pipeline.cancel_run(ctx)
        ctx._shared.pop("cancelled")
        return asked(ctx)

    monkeypatch.setattr(f"{__name__}.ask", step)
    assert project(server("ollama"), steps=("plan",))()[0] and stopped == [1]


def test_the_key_of_the_server_wakes_it(server, monkeypatch):
    fake, seen = server("vllm", loaded=False), []
    monkeypatch.setenv("SOME_KEY", "word")
    open_ = llm._DIRECT.open
    monkeypatch.setattr(llm._DIRECT, "open", lambda r, **k: seen.append(r.get_header("Authorization")) or open_(r, **k))
    _due(fake, {"how": "vllm", "group": 7, "base": fake.url, "key": "SOME_KEY"})
    llm_release.wake_left(7)
    assert fake.loaded and seen == ["Bearer word"]


# ------------------------------------------------------------------------------ a server that hangs, takes in a row
def test_a_server_that_hangs_holds_up_no_other_step(server, monkeypatch, quiet_runs):
    fake, run, hang = server("router"), _run_of(), threading.Event()
    monkeypatch.setattr(llm_release, "FREE_S", 2.0)
    _question(run, fake)
    post = fake.post
    monkeypatch.setattr(fake, "post", lambda path, body: (hang.wait(20), post(path, body))[1])
    done = []
    freeing = threading.Thread(target=lambda: (run.after("plan"), done.append(time.monotonic())))
    t0 = time.monotonic()
    freeing.start()
    assert _soon(lambda: fake.asked)
    for step in ("matte", "audio"):
        t = time.monotonic()
        run.after(step)
        assert time.monotonic() - t < 0.5
    freeing.join(20)
    hang.set()
    assert done[0] - t0 < 2.0 + 1.0 and quiet_runs.records[-1]["models"][0]["why"] == llm_release.LATE
    assert any(llm_release.LATE in line for line in quiet_runs.logs)
    run.close()


def test_the_limit_is_for_all_of_it(server, monkeypatch):
    """Every answer comes late: not each of them gets the whole time."""
    fake = server("ollama", loaded=True)
    get = fake.get
    monkeypatch.setattr(fake, "get", lambda path: (time.sleep(0.4), get(path))[1])
    t0 = time.monotonic()
    row = llm_release.free(_cfg(fake, release="always"), seconds=1.0)
    assert not row["released"] and time.monotonic() - t0 < 1.6


def test_the_memory_is_waited_for_within_the_same_limit(server, quiet_runs, monkeypatch):
    """The model goes late, and then the memory grows on and on."""
    fake, run, grows = server("ollama"), _run_of(), iter(range(0, 10**9, 1000))
    monkeypatch.setattr(llm_release, "FREE_S", 1.5)
    monkeypatch.setattr(llm_release, "SETTLE_S", 5.0)
    monkeypatch.setattr(llm_release, "available_mib", lambda: next(grows))
    _question(run, fake)
    post = fake.post
    monkeypatch.setattr(fake, "post", lambda path, body: (time.sleep(0.8 if "keep_alive" in body else 0), post(path, body))[1])
    t0 = time.monotonic()
    run.after("plan")
    assert time.monotonic() - t0 < 2.5 and quiet_runs.records[-1]["released"]
    run.close()


@pytest.mark.parametrize("kind", ITSELF)
def test_a_server_that_answers_slowly_still_shows_whose_the_model_is(server, quiet_runs, monkeypatch, kind):
    fake, run = server(kind), _run_of()
    get = fake.get
    monkeypatch.setattr(fake, "get", lambda path: (time.sleep(0.2), get(path))[1])
    _question(run, fake)
    _question(run, fake)
    run.after("plan")
    assert quiet_runs.records[-1]["released"]
    run.close()


def test_takes_in_a_row_load_the_model_once(server, project):
    fake = server("ollama")
    with llm_release.in_a_row() as row:
        for name in "abc":
            row.more = name != "c"
            assert project(fake, name=name)()[0] and fake.loaded is (name != "c")
    assert fake.loads == 1 and fake.asked == ["/api/generate"]
    assert not llm_release._others(fake.url)


def test_a_row_that_breaks_off_frees_the_model_too(server, project):
    fake = server("ollama")
    with contextlib.suppress(ZeroDivisionError), llm_release.in_a_row():
        project(fake)()
        assert fake.loaded
        raise ZeroDivisionError
    assert not fake.loaded and not llm_release._others(fake.url)


@pytest.mark.parametrize("first", ["off", "auto", "always"])
@pytest.mark.parametrize("last", ["off", "auto", "always"])
@pytest.mark.parametrize("use", ["question", "wake", "defaults"])
def test_a_clip_that_asks_nothing_cannot_change_another_clips_release(monkeypatch, first, last, use):
    base = "http://localhost:8080/v1"
    url = "http://localhost:9090/free"
    a = _run_of("a", **{"llm.release": first, "llm.release_url": url}).ctx
    b = _run_of("b", **{"llm.provider": "none", "llm.release": last, "llm.release_cmd": ["unload"]}).ctx
    targets = []
    monkeypatch.setattr(llm_release.Run, "_free", lambda self, stage, batch, *a, **kw: targets.extend(batch))
    monkeypatch.setattr(llm_release.Run, "_take", lambda *a: None)
    monkeypatch.setattr(llm_release, "_here", lambda base: False)
    with llm_release.in_a_row() as row:
        run = llm_release.open_run(a, ["plan"])
        cfg = a.profile.section("llm")
        if use == "wake":
            model = wake.Model({}, base, None)
            model.state, model.name = "ready", MODEL
            monkeypatch.setitem(wake._MODELS, base, model)
            monkeypatch.setattr(model, "begin", lambda: None)
            wake._begin(cfg, base, None, run)
        else:
            with run.using(llm_release._settings(cfg if use == "question" else {}, base, MODEL)):
                pass
        llm_release.close_run(a)
        row.more = False
        llm_release.open_run(b, []).end()
        llm_release.close_run(b)
    (target,) = targets
    assert target["release"] == first and target["release_url"] == url and not target["release_cmd"]


@pytest.fixture
def ollama_ports(monkeypatch):
    listed = f"{MODEL}:latest"
    loaded, asked, freed = {}, [], []

    def reply(req, **kw):
        port = int(req.host.rsplit(":", 1)[1])
        if req.selector == "/v1/chat/completions":
            asked.append(json.loads(req.data)["model"])
            loaded[port] = time.monotonic_ns()
        if req.selector == "/api/generate":
            if json.loads(req.data).get("keep_alive") == 0:
                freed.append(json.loads(req.data)["model"])
                loaded.pop(port, None)
            else:
                loaded[port] = time.monotonic_ns()
        doc = {
            "/v1/models": {"data": [{"id": listed}]},
            "/v1/chat/completions": {"choices": [{"message": {"content": '{"topic":"t"}'}}]},
            "/api/version": {"version": "1"},
            "/api/ps": {"models": [{"name": listed, "expires_at": loaded[port]}] if port in loaded else []},
        }
        return BytesIO(json.dumps(doc.get(req.selector, {})).encode())

    monkeypatch.setattr(llm._DIRECT, "open", reply)
    return loaded, asked, freed


@pytest.fixture
def preloaded_ollama(ollama_ports):
    loaded, asked, freed = ollama_ports
    loaded[11434] = 1
    return "http://localhost:11434/v1", f"{MODEL}:latest", asked, freed


@pytest.mark.parametrize("first,last", [("always", "off"), ("off", "always")])
@pytest.mark.parametrize(
    "names", [(MODEL, f"{MODEL}:latest"), (MODEL, ""), (MODEL.upper(), MODEL), (MODEL, f"library/{MODEL}", MODEL)]
)
def test_the_last_clip_to_ask_an_ollama_model_decides_whether_it_stays(preloaded_ollama, quiet_runs, names, first, last):
    base, listed, asked, freed = preloaded_ollama
    with llm_release.in_a_row() as row:
        for i, name in enumerate(names):
            row.more = i < len(names) - 1
            ctx = _run_of(str(i), **{"llm.release": first if row.more else last}).ctx
            run = llm_release.open_run(ctx, ["plan"])
            with disclosure.bound(ctx):
                assert ask(ctx, provider="openai-compatible", base_url=base, model=name).data
            run.after("plan")
            llm_release.close_run(ctx)
    assert asked == [name or listed for name in names]
    assert freed == ([asked[-1]] if last == "always" else [])
    (model,) = quiet_runs.records[-1]["models"]
    assert model["model"] == asked[-1] and model["released"] == (last == "always")


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]"])
@pytest.mark.parametrize("last", ["off", "auto", "always"])
@pytest.mark.parametrize("name", ["", MODEL, MODEL.upper(), f"library/{MODEL}:latest"])
def test_release_follows_the_last_question_across_loopback_addresses(preloaded_ollama, quiet_runs, monkeypatch, host, last, name):
    base, listed, asked, freed = preloaded_ollama
    detected = base.replace("localhost", host)
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    with llm_release.in_a_row() as row:
        for i, url in enumerate((base, detected, base)):
            row.more = i < 2
            ctx = _run_of(str(i), **{"llm.release": "always" if row.more else last}).ctx
            run = llm_release.open_run(ctx, ["plan"])
            with disclosure.bound(ctx):
                if i == 1:
                    assert ask(ctx, provider="auto", base_url="", local_urls=[url]).data
                else:
                    assert ask(ctx, provider="openai-compatible", base_url=url, model=MODEL if i == 0 else name).data
            run.after("plan")
            llm_release.close_run(ctx)
    assert asked == [MODEL, listed, name or listed]
    assert freed == ([asked[-1]] if last == "always" else [])
    (model,) = quiet_runs.records[-1]["models"]
    assert model["model"] == asked[-1] and model["released"] == (last == "always")
    assert not llm_release._others(base)


def _delay_wake(monkeypatch, url):
    started, go = Future(), threading.Event()
    send = wake.Model._one_token

    def delayed(model, end):
        if model.base == url:
            started.set_result(threading.current_thread())
            assert go.wait(10)
        send(model, end)

    def finish():
        worker = started.result(timeout=10)
        go.set()
        worker.join(10)
        assert not worker.is_alive()

    monkeypatch.setattr(wake.Model, "_one_token", delayed)
    return started, finish


@pytest.mark.parametrize("delay", [False, True])
def test_two_wakes_at_one_server_keep_the_last_settings(preloaded_ollama, quiet_runs, monkeypatch, delay):
    base, listed, _, freed = preloaded_ollama
    url = base.replace("localhost", "127.0.0.1")
    run = _run_of(**ALWAYS)
    wake.start({"provider": "openai-compatible", "base_url": base, "model": MODEL}, run=run)
    assert wake.settle(base, 10) == "ready"
    run.ctx.profile.values["llm.release"] = "off"
    started, finish = _delay_wake(monkeypatch, url)
    wake.start({"provider": "openai-compatible", "base_url": url, "model": listed}, run=run)
    started.result(timeout=10)
    if delay:
        run.after("plan")
    finish()
    run.after("plan")
    run.close()
    assert not freed
    (decision,) = quiet_runs.records[-1]["models"]
    assert decision["why"] == "llm.release = off"


@pytest.mark.parametrize("when,policy", [("before", "off"), ("after", "off"), ("closed", "off"), ("after", "always")])
@pytest.mark.parametrize("name", [MODEL, "", MODEL.upper(), f"library/{MODEL}:latest"])
@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_a_wake_cannot_override_a_question(ollama_ports, preloaded_ollama, quiet_runs, monkeypatch, host, name, when, policy):
    base, listed, asked, freed = preloaded_ollama
    url = base.replace("localhost", host)
    started, finish = _delay_wake(monkeypatch, url)
    with llm_release.in_a_row() as row:
        a = _run_of("a", **{"llm.release": policy}).ctx
        run = llm_release.open_run(a, ["plan"])
        with disclosure.bound(a):
            assert ask(a, provider="openai-compatible", base_url=base, model=MODEL).data
        run.after("plan")
        llm_release.close_run(a)
        row.more = False
        b = _run_of("b", **{"llm.release": "always" if policy == "off" else "off"}).ctx
        run = llm_release.open_run(b, ["plan"])
        wake.start(
            {**b.profile.section("llm"), "provider": "openai-compatible", "routing": "local", "base_url": url, "model": name},
            run=run,
        )
        started.result(timeout=10)
        if when != "before":
            run.after("plan")
        if when == "closed":
            llm_release.close_run(b)
        finish()
        if when == "before":
            run.after("plan")
        llm_release.close_run(b)
    assert asked == [MODEL, name or listed]
    assert bool(ollama_ports[0]) == (policy == "off")
    assert freed == ([] if policy == "off" else [MODEL])
    (decision,) = quiet_runs.records[-1]["models"]
    assert decision["why"] == ("llm.release = off" if policy == "off" else "")
    assert not llm_release._others(base)


@pytest.mark.parametrize("first", [8080, 1234])
@pytest.mark.parametrize("delay", [False, True])
@pytest.mark.parametrize(
    "early,late", [("auto", "auto"), ("off", "always"), ("always", "off"), ("always", "always"), ("off", "off")]
)
def test_switching_servers_keeps_each_wake_for_release(ollama_ports, quiet_runs, monkeypatch, first, early, late, delay):
    loaded, asked, freed = ollama_ports
    monkeypatch.setattr(llm_release, "SETTLE_S", 0)
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    started, finish = _delay_wake(monkeypatch, f"http://127.0.0.1:{first}/v1")
    servers = [(first, early), (11434, late)]
    with llm_release.in_a_row() as row:
        for port, policy in servers:
            row.more = port == first
            url = f"http://127.0.0.1:{port}/v1"
            ctx = _run_of(str(port), **{"llm.release": policy}).ctx
            run = llm_release.open_run(ctx, ["plan"])
            cfg = {"provider": "openai-compatible", "base_url": url, "model": MODEL}
            wake.start({"routing": "local", "local_urls": [url]} if row.more else cfg, run=run)
            if row.more:
                started.result(timeout=10)
                if not delay:
                    finish()
            else:
                assert wake.settle(url, 10) == "ready"
                with disclosure.bound(ctx):
                    assert ask(ctx, **cfg).data
            run.after("plan")
            if delay and not row.more:
                finish()
            llm_release.close_run(ctx)
    assert sorted(asked) == [MODEL, MODEL, f"{MODEL}:latest"]
    assert set(loaded) == {port for port, policy in servers if policy == "off"}
    assert len(freed) == 2 - len(loaded)
    assert len(quiet_runs.records[-1]["models"]) == 2
    assert quiet_runs.records[-1]["released"] == bool(freed)


def test_uncertain_model_names_leave_the_model_alone(monkeypatch, preloaded_ollama, quiet_runs):
    base, listed, _, freed = preloaded_ollama

    def unavailable(*a, **kw):
        raise TimeoutError

    run = _run_of(**ALWAYS)
    with monkeypatch.context() as patch:
        patch.setattr(llm_release, "_ask", unavailable)
        for name, release in ((MODEL, "always"), (listed, "off")):
            run.ctx.profile.values["llm.release"] = release
            with run.using(llm_release._settings({}, base, name)):
                pass
    run.after("plan")
    assert not freed
    (line,) = quiet_runs.logs
    assert "same model" in line


def test_the_clips_of_an_eval_load_the_model_once(server, project, tmp_path, monkeypatch):
    fake = server("ollama")
    (tmp_path / "corpus.toml").write_text("x")
    clips = [ev.Clip(id=n, take=n) for n in ("a", "b", "c")]

    def run_clip(corpus, clip, *a):
        assert project(fake, name=clip.id)()[0]
        return {"ok": True, "failed": None, "qa": None, "replay": {}}

    monkeypatch.setattr(ev, "run_clip", run_clip)
    ev.evaluate(ev.Corpus(tmp_path / "corpus.toml", "c", clips, []), tmp_path / "out", only=["a", "b"])
    assert fake.order.count("free") == 1 and fake.order[-1] != "ask" and fake.loads == 1


@pytest.mark.parametrize("routing", ["local", ""])
def test_a_draft_frees_the_model_once_after_its_last_question(server, tmp_path, monkeypatch, routing):
    """With the services on, somebody looks at the finished draft: that is the last question, and no step asks it."""
    fake, frames = server("ollama"), []
    real = pipeline.load_stages()

    def step(name: str) -> Stage:
        def fn(ctx):
            if name == "plan":
                ask(ctx, job="plan")
            ctx.w(f"{name}.txt").write_text("x")

        reads = [r for r in real[name].reads if r == "llm"]
        return Stage(name, fn, reads, [], [f"work/{name}.txt"], "", module="rushes.pipeline")

    stages = {n: step(n) for n in real}
    for module in (pipeline, draft):
        monkeypatch.setattr(module, "load_stages", lambda: stages)
    monkeypatch.setattr(draft, "seed", lambda *a: None)
    monkeypatch.setattr(draft, "place_placeholders", lambda *a: [])
    video = {"file": "x", "width": 2, "height": 2, "frames": 1, "fps": 1}
    monkeypatch.setattr(draft, "render_draft", lambda dctx: frames.append(fake.loaded) or video)

    def after_render(ctx, dctx, video):
        if ctx.p("llm.routing"):
            with disclosure.bound(ctx):
                ask(ctx, job="review")
        return {}

    monkeypatch.setattr(draft_review, "after_render", after_render)
    prof = load("talking-head", hardware="cpu")
    prof.values |= {"llm.provider": "openai-compatible", "llm.base_url": fake.url, "llm.model": MODEL, "llm.detect_timeout": 5}
    prof.values |= {
        "llm.local_urls": [],
        "llm.frames": True,
        "llm.routing": routing,
        "llm.pins": ["review=local"],
        "hardware.utilization": False,
    }
    (tmp_path / "take").mkdir()
    ctx = pipeline.Ctx(take=tmp_path / "take", outdir=tmp_path / "take" / "_rushes" / "t", profile=prof)
    draft.run_draft(ctx)
    assert fake.order[-1] == "free" and fake.order.count("free") == 1 and fake.loads == 1 and not fake.loaded
    assert frames == [bool(routing)], "without that question the render has the memory"
    assert not llm_release._others(fake.url)


def test_the_co_pilot_and_the_run_after_it_load_the_model_once(server, project, tmp_path, monkeypatch):
    from rushes import cli, copilot

    fake, there = server("ollama"), []
    real = pipeline.run

    def small(name: str) -> bool:
        with monkeypatch.context() as m:
            m.setattr(pipeline, "run", real)
            return project(fake, name=name)()[0]

    monkeypatch.setattr(copilot, "prepare", lambda ctx, *a, **k: small("draft") and there.append(fake.loaded))
    monkeypatch.setattr(pipeline, "run", lambda ctx, *a, **k: small("whole"))
    (tmp_path / "take").mkdir()
    cli.main(["run", str(tmp_path / "take"), "--copilot", "advise", "--json"])
    assert there == [True] and dict(project.saw)["bokeh"] is False, "the steps after the last question have the memory"
    assert fake.loads == 1 and fake.order.count("free") == 1


# ------------------------------------------------------------------------------------- a tunnel to another computer
def test_a_tunnel_leads_to_another_computer(server, project, monkeypatch):
    fake = server("ollama")
    monkeypatch.setattr(llm_release, "_listeners", lambda port: ["ssh"])
    monkeypatch.setattr(llm_release, "_listeners_lsof", lambda port: ["ssh"])
    monkeypatch.setattr(sys, "platform", "linux")
    ok, record = project(fake, **ALWAYS)()
    assert ok and fake.asked == [] and fake.loaded and record["models"][0]["why"] == llm_release.TUNNEL
    assert {p for p, _ in fake.posts} == {"/v1/chat/completions"} and not list(llm_release.lease.lease_dir().glob("*.ask"))
    monkeypatch.setattr(llm_release, "Asking", None)  # a question does not even look
    with _run_of().using(llm_release._settings({}, fake.url, MODEL)):
        pass


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_the_program_at_a_port_is_seen(server, tmp_path):
    """A program called ssh that listens: seen by its name. The same one under another name is no tunnel."""
    import shutil
    import socket

    code = "import socket, sys, time; s = socket.create_server(('127.0.0.1', 0)); print(s.getsockname()[1], flush=True); time.sleep(60)"
    for name, far in (("ssh", True), ("models", False)):
        link = tmp_path / name
        shutil.copy(os.path.realpath(sys.executable), link)
        env = {**os.environ, "PYTHONHOME": sys.base_prefix}
        p = subprocess.Popen([str(link), "-S", "-c", code], stdout=subprocess.PIPE, text=True, env=env)
        try:
            port = int(p.stdout.readline())
            assert llm_release._listeners(port) == [name]
            assert llm_release.tunnelled(f"http://localhost:{port}/v1") is far
        finally:
            p.kill()
            p.wait()
    with socket.create_server(("127.0.0.1", 0)) as s:
        assert not llm_release.tunnelled(f"http://127.0.0.1:{s.getsockname()[1]}/v1")
    assert not llm_release.tunnelled("http://127.0.0.1:notaport/v1")
