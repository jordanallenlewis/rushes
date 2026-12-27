"""Wake a sleeping local model when a run starts, and tell a model that is loading from a server that is not there.

A local server may put its model to sleep when nobody uses it. It then answers ``/health`` and ``/v1/models`` at once,
but the first completion only after the model is loaded again, which can take minutes. ``for_run`` asks for one token as
the run starts, beside the first steps; ``settle`` is where a question waits for that answer.

When and whether a model is awake changes no result by itself, so this module re-keys no stage (``rushes.cache``).

Invariants:
- A routed wake skips detected tunnels before probing. Test: tests/test_model_wake.py::test_a_routed_wake_skips_tunnels_before_probing
- A job routed to a local model wakes only a server on this computer. Test: tests/test_model_wake.py::test_local_ideas_wake_only_a_local_model
- The plan can ask for visual ideas even with rules for chapters. Test: tests/test_model_wake.py::test_the_plan_can_ask_for_ideas_without_asking_for_chapters
- A model that loads beside the first steps costs the plan no wait. Test: tests/test_model_wake.py::test_the_model_loads_beside_the_first_steps
- Waking sends one short word and nothing of the recording. Test: tests/test_model_wake.py::test_the_model_loads_beside_the_first_steps
- With ``llm.routing = "local"`` no other computer is asked. Test: tests/test_model_wake.py::test_local_only_wakes_no_other_computer
- A run whose model steps are finished wakes nothing. Test: tests/test_model_wake.py::test_a_finished_project_wakes_nothing
- Steps the edit does not depend on have a wait of their own. Test: tests/test_model_wake.py::test_steps_beside_the_edit_have_a_wait_of_their_own
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any

from . import llm, llm_release
from .artifacts import chosen_shorts
from .job_report import STAGE_JOBS
from .util import is_loopback, log

if TYPE_CHECKING:
    from .pipeline import Ctx

# a model that is awake answers one token within this, and Windows takes 2 s to say that nobody listens: nothing is said
QUIET_S = 3.0
RETRY_S = 2.0  # between two tries at a server that says it is loading (HTTP 503)
LOAD_MAX_S = 1800.0  # the longest a load is followed
IDLE_S = 120.0  # after this long without a question the model may be asleep again

# What the built-in rules made in a step whose model did not come, in words for the result page.
PARTS = {
    "retakes": "the choice of takes",
    "plan": "the chapters and the topic",
    "package": "the title and the description",
    "thumbnails": "the thumbnails",
    "shorts": "the choice of Shorts",
}
BESIDE = ("package", "thumbnails", "shorts")  # made beside the picture: waiting here holds up nothing else
SIDE_JOBS = ("ideas", "judge")  # advice on top: the step's result does not come from the rules without it

_LOCK = threading.RLock()
_MODELS: dict[str, "Model"] = {}


def reset() -> None:
    with _LOCK:
        _MODELS.clear()
    llm_release.reset()


class Model:
    """One server, and what is known of its model: asking -> (loading) -> ready or down."""

    def __init__(self, cfg: dict[str, Any], base: str, tell: Callable[[str, float], None] | None):
        self.cfg, self.base, self.tell = cfg, base, tell
        self.changed = threading.Condition()
        self.run: llm_release.Run | None = None  # the run that loads it: it holds the model from then on
        self.unwanted: llm_release.Run | None = None  # the run whose last question came before this model did
        self.name = ""  # what the server calls the model it was asked to load
        self.busy = 0  # questions being answered now: the model is awake
        self.state = "down"
        self.last_answer = 0.0

    def begin(self) -> None:
        with self.changed:
            if self.state in ("asking", "loading"):
                return
            self.state, self.t0, self.unwanted = "asking", time.monotonic(), None
            self.gives_up: dict[str, float] = {}  # which steps -> until when they wait for this load
        threading.Thread(target=self._load, name="rushes-wake", daemon=True).start()
        quiet = threading.Timer(QUIET_S, self._loading, (self.t0,))
        quiet.daemon = True
        quiet.start()

    def still_loading(self, run: llm_release.Run) -> bool:
        """Whether the model is not there yet; ``run`` then hears of its end (``Run.late``)."""
        with self.changed:
            if self.state not in ("asking", "loading"):
                return False
            self.unwanted = run
            return True

    def _loading(self, t0: float) -> None:
        with self.changed:
            if self.state != "asking" or self.t0 != t0:
                return
            self.state = "loading"
            self.changed.notify_all()
        log(f"llm: the local model at {self.base} is loading")
        self._say("loading")

    def _end(self, state: str) -> None:
        with self.changed:
            told, secs = self.state == "loading", time.monotonic() - self.t0
            self.state, self.last_answer = state, time.monotonic()
            unwanted, self.unwanted = self.unwanted, None
            self.changed.notify_all()
        if told:
            log(f"llm: the local model at {self.base} {'is ready' if state == 'ready' else 'did not load'} after {secs:.0f} s")
            self._say(state)
        if unwanted is not None:
            unwanted.late(self)

    def _say(self, state: str) -> None:
        if self.tell:
            with contextlib.suppress(Exception):  # a progress line never costs the run its model
                self.tell(state, time.monotonic() - self.t0)

    def _load(self) -> None:
        end = self.t0 + LOAD_MAX_S
        state = "down"
        try:
            if self.run is not None:
                self.run.hold(self)
            else:
                llm_release.rouse(self.cfg, self.base)
            up, model = llm.probe(self.base, llm.detect_timeout(self.cfg), strict=False)
            if not up and llm.is_silent(self.base):  # it takes connections but says nothing until the model is there
                self._open(urllib.request.Request(f"{self.base}/models"), end)
                llm.forget(self.base)
                up, model = llm.probe(self.base, llm.detect_timeout(self.cfg), strict=False)
            if up:
                self.name = self.cfg.get("model") or model or "local"
                with llm_release.question(self.cfg, self.base, self.name, self.run):
                    self._one_token(end)
                state = "ready"
        except urllib.error.HTTPError:
            state = "ready"  # it answers; what it has against the request, the first real question will tell
        except (OSError, ValueError):  # gone, or not loaded within LOAD_MAX_S
            pass
        llm.forget(self.base)  # the name of the model may only be known now
        self._end(state)

    def _one_token(self, end: float) -> None:
        body = {
            "model": self.name,
            "messages": [{"role": "user", "content": "Hi"}],
            "max_tokens": 1,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        key = llm.api_key(self.cfg)
        headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
        while True:
            try:
                return self._open(
                    urllib.request.Request(f"{self.base}/chat/completions", data=json.dumps(body).encode(), headers=headers), end
                )
            except urllib.error.HTTPError as e:
                if e.code != 503:
                    raise
            time.sleep(RETRY_S)

    def _open(self, request: urllib.request.Request, end: float) -> None:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError
        opener = llm._DIRECT if is_loopback(self.base) else urllib.request.build_opener()
        with opener.open(request, timeout=left) as r:
            r.read(1 << 16)


def start(cfg: dict[str, Any], tell: Callable[[str, float], None] | None = None, run: llm_release.Run | None = None) -> None:
    """Ask the local model of ``cfg`` for one token, in the background. Returns at once. With detection the first server
    that is there is asked, as ``llm.detect_local`` picks it. ``run`` frees the model again, asked by a step or not."""
    skipped = False

    def allow(url: str) -> bool:
        nonlocal skipped
        if not cfg.get("routing") or not llm_release.tunnelled(url):
            return True
        if not skipped:
            log("Rushes skipped the wake request because the address leads through a tunnel.")
            skipped = True
        return False

    base = cfg.get("base_url")
    if cfg.get("provider") == "openai-compatible" and base and (not cfg.get("routing") or is_loopback(base)):
        if allow(base):
            _begin(cfg, base, tell, run)
    elif cfg.get("provider", "auto") != "none":
        url, model, _ = llm.detect_local(cfg, announce=False, allow=allow)
        if url:
            _begin(llm.local_cfg(cfg, url, model), url, tell, run)
        elif not skipped and cfg.get("routing") and base and not is_loopback(base):
            log("Rushes found no model on this computer to wake.")


def _begin(cfg: dict[str, Any], url: str, tell: Callable[[str, float], None] | None, run: llm_release.Run | None = None) -> None:
    base = url.rstrip("/")
    with _LOCK:
        model = _MODELS.get(base)
        if model is None:
            model = _MODELS[base] = Model(cfg, base, tell)
        model.tell, model.run = tell or model.tell, run
    if run is not None:
        run.waking(model, cfg)
    model.begin()


@contextlib.contextmanager
def asking(url: str) -> Iterator[None]:
    """A real question is with the server: an answer to it says that the model is awake."""
    with _LOCK:
        model = _MODELS.get(url.rstrip("/"))
    if model is None:
        yield
        return
    with model.changed:
        model.busy += 1
    try:
        yield
        model.last_answer = time.monotonic()
    finally:
        with model.changed:
            model.busy -= 1


def settle(url: str, wait_s: float, stage: str | None = None, ctx: Ctx | None = None) -> str | None:
    """Wait for the model at ``url`` for at most ``wait_s``: "ready", "loading" (the wait is over, the model is not
    there) or "down". None when nobody woke it. The steps before the cut share one wait, and so do those beside it: a
    run never waits once per question."""
    with _LOCK:
        model = _MODELS.get(url.rstrip("/"))
    if model is None:
        return None
    if model.state == "ready" and not model.busy and time.monotonic() - model.last_answer > IDLE_S:
        model.begin()
    group = "beside" if stage in BESIDE else "edit"
    said = False
    with model.changed:
        until = model.gives_up.setdefault(group, time.monotonic() + wait_s)
        while model.state in ("asking", "loading"):
            left = min(until - time.monotonic(), 0.5)
            if left <= 0 or (ctx is not None and ctx._shared.get("cancelled")):
                break
            if model.state == "loading" and ctx is not None and not said:
                said = True
                ctx.events.progress(message="Waiting for the local model to load", force=True)
            model.changed.wait(left)
        state = model.state
    if said and ctx is not None:
        ctx.events.end_message()
    return "loading" if state == "asking" else state


def missed(ctx: Ctx | None, job: str | None, reason: str) -> None:
    """The step at work goes on with its rules because the local model gave no answer: ``loading``, ``down`` or
    ``slow``. Kept in the step's record (``without_model``), so that the result can say so and a run can repeat it."""
    if ctx is None or ctx.stage not in PARTS or job in SIDE_JOBS:
        return
    record = ctx.state.setdefault("stages", {}).setdefault(ctx.stage, {})
    record["without_model"] = {"reason": reason, "parts": PARTS[ctx.stage]}


def asks(ctx: Ctx, stage: str) -> bool:
    """Whether ``stage`` asks a model with these settings."""
    routing = bool(ctx.p("llm.routing"))
    if stage in (ctx.p("stages.skip") or []) or ctx.p("llm.provider", "auto") == "none":
        return False
    if stage == "plan" and routing:
        from .roles import order  # noqa: PLC0415

        cfg = ctx.profile.section("llm")
        return bool(order({**cfg, "job": "ideas"}) or (ctx.p("plan.llm") and order({**cfg, "job": "plan"})))
    if stage == "thumbnails":
        concept, judge = ctx.p("thumbnails.creative.provider"), ctx.p("thumbnails.judge.provider")
        concept = "auto" if routing and concept != "none" else concept  # as thumbs.creative does: the services decide
        return ctx.p("thumbnails.count", 0) != 0 and "auto" in (concept, judge)
    if stage == "shorts":
        return routing and ctx.p("shorts.count", 0) != 0 and not chosen_shorts(ctx.take)  # chosen: nobody is asked
    return stage in STAGE_JOBS and bool(ctx.p(f"{stage}.llm") or (routing and stage == "retakes"))


def for_run(ctx: Ctx, stages: Iterable[str]) -> None:
    """Wake the local model for the steps of ``stages`` that will ask it. A replayed run asks nobody."""
    cfg = ctx.profile.section("llm")
    store = ctx._shared.get("reply_cache")
    asking_ = [s for s in stages if asks(ctx, s)]
    if not asking_ or (store is not None and store.mode != "record"):
        return
    if cfg.get("routing"):
        from .roles import order  # noqa: PLC0415

        if not any("local" in order({**cfg, "job": job}) for s in asking_ for job in STAGE_JOBS[s]):
            return
    start(cfg, ctx.events.model, ctx._shared.get("llm_release"))
