"""After the last question of a run a local model server is asked to free its model's memory (#462)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from rushes import bench, disclosure, hardware, llm, llm_release, pipeline, wake
from rushes.pipeline import Stage
from rushes.profiles import load
from rushes.stages.skin import memory_concurrency
from tests.fake_llm import closed_port_url

SCHEMA = {"type": "object", "required": ["topic"], "properties": {"topic": {"type": "string"}}}
MODEL = "fake-35b"


class Server:
    """A model server as ``kind`` answers: ollama, router, router-by-hand (no autoload), vllm, or plain (one model, no way
    to free it). A question to a model that is out of memory loads it again, or fails where the real one needs a word."""

    def __init__(self, kind: str):
        self.kind, self.loaded, self.posts, self.block = kind, True, [], None
        self.model = f"{MODEL}:latest" if kind == "ollama" else MODEL
        fake = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code: int, doc) -> None:
                body = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                doc = fake.get(self.path)
                self._send(404 if doc is None else 200, doc or {})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                fake.posts.append((self.path, body))
                self._send(*fake.post(self.path, body))

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"
        threading.Thread(target=lambda: self.http.serve_forever(poll_interval=0.02), daemon=True).start()

    def get(self, path: str) -> dict | None:
        if path in ("/v1/models", "/models" if self.kind.startswith("router") else "/v1/models"):
            return {"data": [{"id": self.model, "status": {"value": "loaded" if self.loaded else "unloaded"}}]}
        return {
            "ollama": {"/api/version": {"version": "1"}, "/api/ps": {"models": [{"name": self.model}] if self.loaded else []}},
            "router": {"/props": {"role": "router", "models_autoload": True}},
            "router-by-hand": {"/props": {"role": "router", "models_autoload": False}},
            "vllm": {"/is_sleeping": {"is_sleeping": not self.loaded}},
            "plain": {"/props": {"model_path": "x.gguf"}},
        }[self.kind].get(path)

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        router = self.kind.startswith("router")
        if path == "/v1/chat/completions":
            if self.block is not None:
                self.block.wait(20)
            if not self.loaded and self.kind in ("vllm", "router-by-hand"):
                return 400, {"error": "asleep"}
            self.loaded = True
            return 200, {"choices": [{"message": {"content": json.dumps({"topic": "t"})}}]}
        if path == "/api/generate" and self.kind == "ollama" and body.get("keep_alive") == 0 and "prompt" not in body:
            self.loaded = False
        elif path == "/models/unload" and router and body == {"model": MODEL} and self.loaded:
            self.loaded = False
        elif path == "/models/load" and router and body == {"model": MODEL}:
            self.loaded = True
        elif path == "/sleep?level=1" and self.kind == "vllm":
            self.loaded = False
        elif path == "/wake_up" and self.kind == "vllm":
            self.loaded = True
        elif path != "/unload":
            return 404, {}
        return 200, {"success": True}

    @property
    def asked(self) -> list[str]:
        """The requests about the memory, in order."""
        return [p for p, _ in self.posts if p != "/v1/chat/completions"]


KINDS = {
    "ollama": ["/api/generate"],
    "router": ["/models/unload"],
    "router-by-hand": ["/models/unload", "/models/load"],
    "vllm": ["/sleep?level=1", "/wake_up"],
}


@pytest.fixture
def server():
    made = []

    def make(kind: str) -> Server:
        made.append(Server(kind))
        return made[-1]

    yield make
    for s in made:
        s.http.shutdown()
        s.http.server_close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    llm.reset_probes()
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
    ok, record = project(fake, **{"hardware.schedule": mode})()
    assert ok and dict(project.saw)["bokeh"] is False, "the step after the last question has the memory"
    assert fake.asked[0] == KINDS[kind][0] and fake.asked == KINDS[kind], "asked once, after the last question"
    asked = [p for p, _ in fake.posts]
    assert asked.index(KINDS[kind][0]) > max(i for i, p in enumerate(asked) if p == "/v1/chat/completions")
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
    assert fake.posts[-1][0] == "/api/generate" and saw["matte"] == 1


def test_a_sleeping_engine_is_awake_after_the_run(server, project):
    """These two do not take their model back by themselves: the next program to ask would get an error."""
    for kind in ("vllm", "router-by-hand"):
        fake = server(kind)
        run = project(fake, name=kind)
        assert run()[0] and fake.loaded
        assert run(force=True)[0] and fake.loaded  # and the next run is answered


@pytest.mark.parametrize("kind", ["vllm", "router-by-hand"])
def test_after_a_crash_the_next_question_wakes_it(server, project, kind, monkeypatch):
    fake = server(kind)
    monkeypatch.setattr(llm_release.Run, "close", lambda self: None)  # the process ended before it could
    assert project(fake)()[0] and not fake.loaded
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
        assert llm_release.kind_of(f"http://127.0.0.1:{http.server_address[1]}/v1") is None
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
    fake = server("vllm")
    other = llm_release.Hold(fake.url)
    ok, record = project(fake)()
    assert ok and fake.loaded and fake.asked == [] and record["models"][0]["why"] == llm_release.BUSY
    assert not [x for x in project.logs if "stays in memory" in x], "that is as it should be"
    other.drop()
    ok, record = project(fake, name="b")()
    assert ok and record["released"] and fake.asked == KINDS["vllm"]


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
    ctx = pipeline.Ctx(take=Path("x"), outdir=Path("x"), profile=load("talking-head"))
    run = llm_release.Run(ctx, ["thumbnails"])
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
        monkeypatch.setattr(llm_release, "_doc", answer)
        assert llm_release.free({"base_url": fake.url, "model": MODEL})["released"] is False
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
    assert project(fake)()[0] and not fake.loaded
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
    cfg = {"base_url": fake.url, "model": MODEL}
    assert llm_release.free(cfg)["released"]
    row = llm_release.free(cfg)
    assert not row["released"] and row["why"] == llm_release.ABSENT


def _run_of(ctx_name="x", waiting=("plan",)):
    ctx = pipeline.Ctx(take=Path(ctx_name), outdir=Path(ctx_name), profile=load("talking-head"))
    return llm_release.Run(ctx, waiting)


def _due(fake, *rows):
    with llm_release._gate(fake.url) as gate:
        llm_release._undo_write(gate, list(rows) or [{"how": "vllm"}])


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
        assert llm_release._undo_read(gate) == [{"how": "vllm"}]
    monkeypatch.undo()
    monkeypatch.setenv("RUSHES_LEASE_DIR", str(lease_dir))
    llm_release.rouse({}, fake.url)  # the next question has the key: nobody makes it wait
    with llm_release._gate(fake.url) as gate:
        assert llm_release._undo_read(gate) == []


def test_a_full_disk_costs_no_answer_and_leaves_no_hold(server, monkeypatch):
    fake = server("vllm")
    _due(fake)

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(llm_release, "_undo_write", full)
    cfg = {"provider": "openai-compatible", "base_url": fake.url, "model": MODEL, "detect_timeout": 5}
    assert llm.ask_tiers(cfg, "s", "u", SCHEMA).data == {"topic": "t"}
    assert not llm_release._others(fake.url)


def test_a_run_that_ends_wakes_only_what_it_put_to_sleep(server, monkeypatch):
    monkeypatch.setattr(llm_release, "_record", lambda ctx, doc: None)
    fake, a, b = server("vllm"), _run_of("a"), _run_of("b")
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
    ctx = _run_of().ctx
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
    ctx = pipeline.Ctx(take=Path("x"), outdir=Path("x"), profile=load("talking-head"))
    run = llm_release.Run(ctx, [])
    with run.using(llm_release._settings({}, fake.url, MODEL)):
        run.after("audio")
        assert fake.loaded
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
