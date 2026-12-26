"""WanGP provider: B-roll clips, stills, music beds and voice lines from a WanGP the user runs themselves.

WanGP (https://github.com/deepbeepmeep/WanGP) runs open generation models on one consumer GPU and serves them over MCP
(``python wgp.py --mcp --mcp-transport streamable-http --mcp-async``). Rushes only talks to a running WanGP over HTTP;
it never installs, bundles or redistributes it (WanGP has its own licence). See docs/generate.md.

The provider uses WanGP's task templates, so the user's WanGP decides which model answers each capability unless the
profile names a template:

=============  =============================  ====================================================
capability     WanGP task                     what Rushes sends
=============  =============================  ====================================================
image          gen_image                      prompt, negative prompt, resolution, seed
video-clip     gen_video                      prompt, negative prompt, resolution, frame count, seed
music          gen_song                       ``[Instrumental]`` lyrics, the style as caption, seconds
voice          gen_speech_from_description    the words, a voice description (never a voice sample)
=============  =============================  ====================================================

Protocol (MCP streamable HTTP, JSON-RPC 2.0 over POST ``<url>/mcp``): ``initialize``, then ``tools/call`` of
``wangp_templates`` (probe: which tasks exist), ``wangp_generate`` (``wait=false`` -> a job id), ``wangp_session``
``get_job`` until it reports ``done`` (its ``result`` then holds ``success``, ``errors`` and ``gallery_items``), ``wangp_session`` ``create_gallery_download`` for each output, then a plain GET of the
returned short-lived URL (relative to the server). Unreachable servers are remembered for a few minutes so a run does
not wait on them once per asset.
"""

from __future__ import annotations

import contextvars
import http.client
import itertools
import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .. import net, origin
from ..media import play_rate
from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request, StillWorking, register

TASKS = {
    Capability.IMAGE: "gen_image",
    Capability.VIDEO_CLIP: "gen_video",
    Capability.MUSIC: "gen_song",
    Capability.VOICE: "gen_speech_from_description",
}
# Named templates (not WanGP's per-task defaults, which change between releases and may pick a model that is not
# downloaded yet): the ones tested on a 16 GB card. A profile overrides any of them in [generate.providers."local:wangp".templates].
DEFAULT_TEMPLATES = {
    Capability.IMAGE: "Qwen Image 2.1 Turbo 8 Steps",
    Capability.VIDEO_CLIP: "LTX-2 2.5 Distilled",
    Capability.MUSIC: "ACE-Step 1.5 Turbo LM 1.7B",
    Capability.VOICE: "Qwen3 1.7B",
}
MEDIA = {Capability.IMAGE: "image", Capability.VIDEO_CLIP: "video", Capability.MUSIC: "audio", Capability.VOICE: "audio"}
NEGATIVE = "text, letters, captions, watermark, signature, logo, recognisable real person, celebrity likeness"
DEFAULT_VOICE = "A neutral, clear adult narrator voice, medium pace, calm and friendly."
IMAGE_AREA = 1600 * 900  # WanGP image models are set up for about 1-2 megapixels; Rushes resizes to the exact size
VIDEO_AREA = 1280 * 720  # 720p class: the fast models' sweet spot on a 16 GB card
# the file names a server may give what it made; any other says that it is something else
SUFFIXES = {
    "image": (".png", ".jpg", ".jpeg", ".webp"),
    "video": (".mp4", ".m4v", ".mov", ".mkv", ".webm"),
    "audio": (".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac"),
}
MAX_DOWNLOAD_BYTES = 2 * 1024**3
UNREACHABLE_TTL_S = 300.0
PROBE_TTL_S = 300.0
TERMINAL = {"done", "completed", "complete", "succeeded", "success", "finished", "error", "failed", "cancelled", "canceled"}
OK_STATES = {"done", "completed", "complete", "succeeded", "success", "finished"}
# timeout_s bounds an attempt end to end (probe, submit, polling, download). Cancelling a job that ran out of time is
# the one call made after it, and it gets at most this long.
CANCEL_GRACE_S = 5.0
NAME_GRACE_AGENT_S = 6.0  # an agent program kills what does not end within ten seconds (rushes.agent.procs)
NAME_GRACE_S = 20.0  # stopped while the server took the request: how long its answer, which names the job, is waited for
WATCHED_S = 2  # how long one poll waits while somebody watches the progress and may stop it
LOOK_S = 4.0  # a question whether the server is there, asked while a person waits for the page
_READ_BYTES = 1 << 20

_LOCK = threading.Lock()
_UNREACHABLE: dict[str, float] = {}
_PROBES: dict[str, tuple[float, dict[str, Any]]] = {}
_ASKING: dict[str, threading.Thread] = {}
SLOW = "It answers too slowly."
_IDS = itertools.count(1)
TICK_S = 0.05


class WanGPError(RuntimeError):
    pass


class Refused(WanGPError):
    """Rushes itself did not send the request, because of what is in it or in the take."""


class WanGPTimeout(WanGPError):
    """The attempt's ``timeout_s`` ran out (never a sign that the server is unreachable)."""


def _left(deadline: float | None, fallback: float) -> float:
    """Seconds a blocking call may take: ``fallback`` capped by what is left before ``deadline``; raises
    ``WanGPTimeout`` when nothing is left."""
    if deadline is None:
        return fallback
    left = deadline - time.monotonic()
    if left <= 0:
        raise WanGPTimeout("the generation time budget (timeout_s) is spent")
    return min(fallback, left)


def _spent(deadline: float | None) -> bool:
    """Whether a wait that just timed out used up the attempt's time. The system may end a wait a little early (a timer
    tick, 16 ms on Windows): judged by the clock alone that looked like a server that cannot be reached."""
    return deadline is not None and time.monotonic() >= deadline - TICK_S


def _sock_timeout(response: Any, seconds: float) -> None:
    """Re-arm the socket timeout of an open urllib response, so no single read outlasts the deadline (urllib sets it
    once, when the connection opens)."""
    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
    if sock is not None:
        sock.settimeout(seconds)


def _read_all(response: Any, limit: int, deadline: float | None, fallback: float, sink: Any = None) -> bytes:
    """Read ``response`` in chunks, each read bounded by the deadline; ``limit`` bytes at most (an error past it when
    writing to ``sink``, a truncation otherwise)."""
    parts: list[bytes] = []
    total = 0
    read = getattr(response, "read1", response.read)  # what is there now: a server that drips cannot outlast the deadline
    while True:
        if deadline is not None:
            _sock_timeout(response, _left(deadline, fallback))
        try:
            block = read(min(_READ_BYTES, limit - total + 1) if sink is not None else min(_READ_BYTES, limit - total))
        except TimeoutError as e:
            if _spent(deadline):
                raise WanGPTimeout("the generation time budget (timeout_s) is spent") from e
            raise
        if not block:
            break
        total += len(block)
        if sink is not None:
            if total > limit:
                raise WanGPError("output exceeds the 2 GB download limit")
            sink.write(block)
        else:
            parts.append(block)
            if total >= limit:
                break
    return b"".join(parts)


def endpoint(settings: dict[str, Any]) -> str:
    """The WanGP base URL: ``url`` from the provider table, else the environment variable named by ``base_url_env``."""
    url = str(settings.get("url") or "").strip()
    if not url and settings.get("base_url_env"):
        url = os.environ.get(str(settings["base_url_env"]), "").strip()
    url = url.rstrip("/")
    if url.endswith("/mcp"):
        url = url[: -len("/mcp")]
    return url


def _opener(url: str) -> urllib.request.OpenerDirector:
    return net.opener(url)  # the token never follows a redirect to another origin


def _connection_failure(error: BaseException) -> bool:
    """The endpoint could not be reached or stopped answering (not a refused call, a failed job or a local disk error)."""
    if isinstance(error, urllib.error.HTTPError):
        return False
    return isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError))


def _mark_unreachable(base: str) -> None:
    with _LOCK:
        _UNREACHABLE[base] = time.time()
        _PROBES.pop(base, None)


class McpClient:
    """The few MCP calls Rushes needs, over streamable HTTP (JSON or single-event SSE replies)."""

    def __init__(self, base: str, *, token: str = "", timeout: float = 60.0, deadline: float | None = None):
        self.base, self.token, self.timeout, self.deadline = base, token, timeout, deadline
        self.session: str | None = None
        self.version: str | None = None  # the negotiated protocol version, sent with every later request
        self.server: dict[str, Any] = {}

    def _post(self, body: dict[str, Any], timeout: float | None = None) -> dict[str, Any] | None:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.version:  # without it a server assumes 2025-03-26
            headers["MCP-Protocol-Version"] = self.version
        payload = json.dumps(body, ensure_ascii=False)
        from ..disclosure import refusal, words_of  # noqa: PLC0415
        from ..llm import is_loopback  # noqa: PLC0415

        # the ids of its own jobs and files go back to the server that gave them
        words = words_of(body, frozenset({"job_id", "media_id"}))
        if not is_loopback(self.base) and (why := refusal("generation service on another computer", text=words)):
            raise Refused(f"refused before any outbound call: {why}")
        req = urllib.request.Request(f"{self.base}/mcp", payload.encode(), headers, method="POST")
        wait = timeout or self.timeout
        try:
            with _opener(self.base).open(req, timeout=_left(self.deadline, wait)) as response:
                self.session = response.headers.get("Mcp-Session-Id") or self.session
                ctype = response.headers.get("Content-Type", "")
                raw = _read_all(response, 32 * 1024 * 1024, self.deadline, wait).decode("utf-8", "replace")
        except net.OtherOrigin as e:
            raise WanGPError(f"WanGP: {e}") from e
        except (TimeoutError, urllib.error.URLError) as e:
            if _spent(self.deadline) and not isinstance(e, urllib.error.HTTPError):
                raise WanGPTimeout("the generation time budget (timeout_s) is spent") from e
            raise
        if not raw.strip():
            return None
        reply = self._message(raw, ctype, body)
        if reply is not None and not isinstance(reply, dict):
            raise WanGPError("the answer is no MCP message")
        return reply

    @staticmethod
    def _message(raw: str, ctype: str, body: dict[str, Any]) -> Any:
        if "text/event-stream" in ctype:
            messages = []
            for block in raw.replace("\r\n", "\n").split("\n\n"):
                data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
                if data:
                    messages.append(json.loads(data))
            replies = [m for m in messages if isinstance(m, dict) and m.get("id") == body.get("id")]
            return replies[-1] if replies else (messages[-1] if messages else None)
        return json.loads(raw)

    def initialize(self) -> dict[str, Any]:
        reply = self._post(
            {
                "jsonrpc": "2.0",
                "id": next(_IDS),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "rushes", "version": "1"},
                },
            }
        )
        if not reply or not isinstance(reply.get("result"), dict):
            raise WanGPError(f"WanGP did not accept the MCP handshake: {json.dumps(reply)[:200]}")
        server = reply["result"].get("serverInfo")
        self.server = server if isinstance(server, dict) else {}
        self.version = str(reply["result"].get("protocolVersion") or "2025-06-18")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply["result"]

    def call(self, tool: str, arguments: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        reply = self._post(
            {"jsonrpc": "2.0", "id": next(_IDS), "method": "tools/call", "params": {"name": tool, "arguments": arguments}},
            timeout,
        )
        if not reply:
            raise WanGPError(f"{tool}: empty reply")
        if "error" in reply:
            error = reply["error"]
            raise WanGPError(f"{tool}: {str((error.get('message') if isinstance(error, dict) else '') or error)[:300]}")
        result = reply.get("result")
        result = result if isinstance(result, dict) else {}
        content = result.get("structuredContent")
        if content is None:
            parts = result.get("content")
            texts = [str(c.get("text", "")) for c in _dicts(parts) if c.get("type") == "text"]
            try:
                content = json.loads(texts[0]) if texts else {}
            except ValueError:
                content = {"text": texts[0]}
        if result.get("isError"):  # a refused call; a job's own "error" status is read by the caller
            raise WanGPError(f"{tool}: {_error_text(content)}")
        return content if isinstance(content, dict) else {"value": content}


def _dicts(value: Any) -> list[dict[str, Any]]:
    """The dicts of a list a server sent, or nothing when it sent something else."""
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _error_text(content: Any) -> str:
    if isinstance(content, dict):
        for key in ("error", "message", "detail", "text"):
            if content.get(key):
                value = content[key]
                return (value.get("message") if isinstance(value, dict) else str(value))[:300] or json.dumps(value)[:300]
    return json.dumps(content)[:300]


def fit_resolution(size: tuple[int, int], max_area: int, block: int) -> str:
    """``WxH`` with the requested aspect ratio, at most ``max_area`` pixels, both sides multiples of ``block``."""
    width, height = max(1, int(size[0])), max(1, int(size[1]))
    scale = min(1.0, math.sqrt(max_area / (width * height)))
    w = max(block, int(width * scale) // block * block)
    h = max(block, int(height * scale) // block * block)
    return f"{w}x{h}"


def frame_count(seconds: float, fps: float) -> int:
    """Frames for ``seconds`` at ``fps`` in the 8k+1 form the video models want (WanGP adjusts other models)."""
    return 8 * max(1, round(seconds * fps / 8)) + 1


def split_safety(prompt: str) -> str:
    """The topic without Rushes' fixed safety sentence: diffusion models follow a negative prompt better than a
    negated sentence, so the provider sends that clause as ``negative_prompt`` instead."""
    if prompt.startswith("Safety and composition:") and "\n\n" in prompt:
        return prompt.split("\n\n", 1)[1]
    return prompt


def build_settings(request: Request) -> dict[str, Any]:
    """The WanGP settings object for one request (the ``settings`` argument of ``wangp_generate``)."""
    cap = request.capability
    templates = request.settings.get("templates") or {}
    name = str(templates.get(cap.value) or "").strip() if isinstance(templates, dict) else ""
    name = name or DEFAULT_TEMPLATES[cap]
    task = TASKS[cap]
    out: dict[str, Any] = {"template": f"{task}/{name}" if name else task}
    seed = request.seed if request.seed is not None else -1
    if cap in (Capability.IMAGE, Capability.VIDEO_CLIP):
        negative = NEGATIVE + (f", {request.negative}" if request.negative else "")
        out.update(prompt=split_safety(request.prompt), negative_prompt=negative, seed=seed)
        if cap is Capability.IMAGE:
            out["resolution"] = fit_resolution(request.size, IMAGE_AREA, 16)
        else:
            fps = float(request.settings.get("fps") or 24.0)
            out["resolution"] = fit_resolution(request.size, VIDEO_AREA, 64)
            # played at a rate that fits the video, so the clip needs that many pictures to last as long as asked
            rate = play_rate(fps, float(request.options.get("video_fps") or 0.0))
            out["video_length"] = frame_count(float(request.duration_s or 5.0), rate)
    elif cap is Capability.MUSIC:
        out.update(prompt="[Instrumental]", alt_prompt=request.prompt, seed=seed)
        out["duration_seconds"] = max(1, round(float(request.duration_s or 30.0)))
    else:
        voice = request.options.get("voice") or request.settings.get("voice") or DEFAULT_VOICE
        out.update(prompt=request.prompt, alt_prompt=str(voice), seed=seed)
    return out


def _finished(job: dict[str, Any]) -> bool:
    """WanGP's get_job reply: ``done`` (true once the job ended, with ``status`` "done"); older shapes only ``status``."""
    return job.get("done") is True or str(job.get("status") or "").lower() in TERMINAL


def _failure(job: dict[str, Any]) -> str | None:
    """Why an ended job produced nothing usable, or None. The outcome is ``result`` {success, cancelled, errors,
    gallery_items, ...}; ``status`` alone is "done" for a finished job, successful or not."""
    outcome = job.get("result") if isinstance(job.get("result"), dict) else {}
    errors = [e.get("message", e) if isinstance(e, dict) else e for e in outcome.get("errors") or []]
    detail = "; ".join(str(e) for e in errors)[:300]
    if outcome.get("cancelled"):
        return "was cancelled" + (f": {detail}" if detail else "")
    if outcome.get("success") is False or errors:
        return "failed: " + (detail or _error_text(job))
    status = str(job.get("status") or "").lower()
    if status and status not in OK_STATES:
        return f"ended {status}: {_error_text(job)}"
    return None


def _media_items(result: Any) -> list[dict[str, Any]]:
    """Every gallery record (a dict with a ``media_id``) in a job result, outermost first."""
    found: list[dict[str, Any]] = []
    stack = [result]
    while stack:
        node = stack.pop(0)
        if isinstance(node, dict):
            if node.get("media_id") and node not in found:
                found.append(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return found


def _kind(item: dict[str, Any]) -> str:
    kind = str(item.get("media_type") or item.get("type") or item.get("kind") or "").lower()
    if kind:
        return kind
    suffix = Path(str(item.get("filename") or item.get("name") or "")).suffix.lower()
    return {
        ".mp4": "video",
        ".mkv": "video",
        ".webm": "video",
        ".mov": "video",
        ".png": "image",
        ".jpg": "image",
        ".jpeg": "image",
        ".webp": "image",
        ".wav": "audio",
        ".mp3": "audio",
        ".flac": "audio",
        ".ogg": "audio",
    }.get(suffix, "")


def _download_url(base: str, descriptor: dict[str, Any]) -> str:
    url = str(descriptor.get("download_url") or descriptor.get("url") or "")
    if not url:
        for key, value in descriptor.items():
            if key.endswith("_url") and isinstance(value, str):
                url = value
                break
    if not url:
        raise WanGPError(f"create_gallery_download gave no URL: {json.dumps(descriptor)[:200]}")
    if url.startswith("/"):
        return base + url
    if not net.same_origin(url, base):
        # WanGP builds absolute URLs from its own listen address; behind a proxy or door only the path is meaningful.
        # Anything not on exactly our origin (another port, scheme or host, or user-info) is rebased, so the token
        # never leaves the configured endpoint.
        given = urllib.parse.urlsplit(url)
        return base + urllib.parse.urlunsplit(("", "", given.path, given.query, ""))
    return url


def _download(url: str, output: Path, deadline: float, token: str, base: str | None = None) -> None:
    """GET ``url`` into ``output``; every read is bounded by ``deadline`` (time.monotonic), so a slow or stalled
    transfer ends at the attempt's timeout. The token goes only to an exact origin match with ``base`` (the
    configured endpoint; ``url`` itself when not given)."""
    headers = {"Authorization": f"Bearer {token}"} if token and net.same_origin(url, base or url) else {}
    req = urllib.request.Request(url, headers=headers)
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with _opener(url).open(req, timeout=_left(deadline, 3600.0)) as response, output.open("wb") as sink:
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_DOWNLOAD_BYTES:
                raise WanGPError("output exceeds the 2 GB download limit")
            _read_all(response, MAX_DOWNLOAD_BYTES, deadline, 3600.0, sink=sink)
    except net.OtherOrigin as e:
        raise WanGPError(f"WanGP: {e}") from e
    except (TimeoutError, urllib.error.URLError) as e:
        if _spent(deadline) and not isinstance(e, urllib.error.HTTPError):
            raise WanGPTimeout("the generation time budget (timeout_s) is spent") from e
        raise


def probe(settings: dict[str, Any], *, fresh: bool = False, deadline: float | None = None) -> dict[str, Any]:
    """What the WanGP at the configured URL offers: ``{"url", "server", "tasks", "capabilities"}``. Raises when it
    cannot be reached. Cached for a few minutes per URL."""
    base = endpoint(settings)
    if not base:
        raise WanGPError("no WanGP URL configured (url or base_url_env)")
    now = time.time()
    with _LOCK:
        hit = _PROBES.get(base)
        if hit and not fresh and now - hit[0] < PROBE_TTL_S:
            return hit[1]
    client = McpClient(base, token=_token(settings), timeout=_connect_timeout(settings), deadline=deadline)
    client.initialize()
    listed = client.call("wangp_templates", {})
    if not isinstance(listed.get("tasks"), list):
        raise WanGPError("it does not say what it can make")
    tasks = {str(t.get("task")): t.get("default_template") for t in _dicts(listed["tasks"])}
    info = {
        "url": base,
        "server": client.server,
        "tasks": tasks,
        "capabilities": sorted(cap.value for cap, task in TASKS.items() if task in tasks),
    }
    with _LOCK:
        _PROBES[base] = (time.time(), info)
    return info


def _token(settings: dict[str, Any]) -> str:
    name = str(settings.get("api_key_env") or "")
    return os.environ.get(name, "") if name else ""


def _connect_timeout(settings: dict[str, Any]) -> float:
    # The first call may wait for a sleeping GPU host to wake and start WanGP; later calls are quick.
    return min(float(settings.get("timeout_s") or 300.0), 360.0)


def _why(e: Exception) -> str:
    """Why a server cannot be used, for a person."""
    if isinstance(e, Refused):
        return f"Nothing may be sent to it: {str(e).partition('call: ')[2]}."
    if isinstance(e, urllib.error.HTTPError):
        return "It wants a key, or another one." if e.code in (401, 403) else f"It answers with an error (HTTP {e.code})."
    if isinstance(e.__cause__, net.OtherOrigin):
        return "It points to another address. Rushes never follows that."
    if isinstance(e, WanGPTimeout) or _connection_failure(e):
        return "It does not answer. Start it, then look again."
    return "It answers in a way Rushes does not understand."


class WanGPProvider(Provider):
    name = "wangp"
    title = "WanGP"
    kind = ProviderKind.LOCAL
    capabilities = frozenset(TASKS)
    limits = Limits()
    quality_rank = 70

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        """A URL is configured and the server was not found unreachable in the last few minutes (no network I/O)."""
        base = endpoint(settings or {})
        if not base:
            return False
        with _LOCK:
            failed = _UNREACHABLE.get(base)
        return not (failed and time.time() - failed < UNREACHABLE_TTL_S)

    def model(self, settings: dict[str, Any], capability: Capability) -> str:
        templates = settings.get("templates")
        return str((templates.get(capability.value) if isinstance(templates, dict) else "") or DEFAULT_TEMPLATES[capability])

    def address(self, settings: dict[str, Any]) -> str:
        return endpoint(settings)

    def look(self, settings: dict[str, Any]) -> dict[str, Any]:
        if not endpoint(settings):
            return {"ready": False, "why": "It has no address yet."}
        got: list[dict[str, Any]] = []
        with _LOCK:
            before = _ASKING.get(endpoint(settings))
        if before is not None and before.is_alive():
            return {"ready": False, "why": SLOW}  # it never answered the last question: one is enough
        asking = threading.Thread(
            target=contextvars.copy_context().run, args=(lambda: got.append(self._ask(settings)),), daemon=True
        )
        with _LOCK:
            _ASKING[endpoint(settings)] = asking
        asking.start()
        asking.join(LOOK_S + 1.0)  # a person waits: no trick of a server makes this longer
        return got[0] if got else {"ready": False, "why": SLOW}

    @staticmethod
    def _ask(settings: dict[str, Any]) -> dict[str, Any]:
        try:
            info = probe({**settings, "timeout_s": LOOK_S}, deadline=time.monotonic() + LOOK_S)
        except Exception as e:  # noqa: BLE001 - what a server sends back has no limits
            return {"ready": False, "why": _why(e)}
        with _LOCK:
            _UNREACHABLE.pop(info["url"], None)  # it is back
        return {"ready": True, "why": "", "name": info["server"].get("name"), "capabilities": info["capabilities"]}

    def generate(self, request: Request) -> Generated:
        settings = request.settings
        base = endpoint(settings)
        token = _token(settings)
        timeout = float(settings.get("timeout_s") or 300.0)
        started = time.monotonic()
        deadline = started + timeout
        try:
            info = probe(settings, deadline=deadline)
        except WanGPTimeout as e:
            raise WanGPError(f"WanGP at {base} did not answer within {timeout:.0f}s") from e
        except Refused:
            raise  # it is there: another take may use it
        except (OSError, urllib.error.URLError, ValueError, WanGPError) as e:
            _mark_unreachable(base)
            raise WanGPError(f"WanGP at {base} is not reachable: {e}") from e
        task = TASKS[request.capability]
        if task not in info["tasks"]:
            raise WanGPError(f"this WanGP has no {task} task for {request.capability.value}")
        try:
            return self._session(request, base, token, timeout, deadline)
        except WanGPTimeout as e:
            raise WanGPError(f"WanGP did not deliver within {timeout:.0f}s: {e}") from e
        except OSError as e:
            if not _connection_failure(e):
                raise
            # The probe was cached: the server went away since. Remember it so later assets skip it too.
            _mark_unreachable(base)
            raise WanGPError(f"WanGP at {base} is not reachable: {e}") from e

    def _session(self, request: Request, base: str, token: str, timeout: float, deadline: float) -> Generated:
        settings = request.settings
        client = McpClient(base, token=token, timeout=_connect_timeout(settings), deadline=deadline)
        client.initialize()
        wanted = build_settings(request)
        known: list[str] = []
        try:
            reply = self._submit(client, {"settings": wanted, "wait": False}, known)
            job = known[0] if known else ""
            result = self._wait(client, job, reply, timeout, deadline, request.progress)
        except BaseException as e:  # stopped by a person, out of time or broken off: the graphics card stops too
            ended = [self._cancel(client, job) for job in known]
            if not all(ended) and isinstance(e, KeyboardInterrupt):
                raise StillWorking from e
            raise
        if problem := _failure(result):
            raise WanGPError(f"WanGP job {job or '?'} {problem}")
        want = MEDIA[request.capability]
        outcome = result.get("result") if isinstance(result.get("result"), dict) else result
        items = [item for item in _media_items(outcome) if _kind(item) in (want, "")]
        if not items:
            raise WanGPError(f"WanGP job {job or '?'} returned no {want}")
        item = next((i for i in items if _kind(i) == want), items[0])
        descriptor = client.call(
            "wangp_session", {"action": "create_gallery_download", "arguments": {"media_id": item["media_id"]}}
        )
        named = descriptor.get("filename") or item.get("filename") or item.get("path") or ""
        given = Path(str(named)).suffix.lower()
        suffix = given or request.output.suffix
        if (
            given and given not in SUFFIXES[want]
        ):  # the name comes from the server: it never decides what this computer does with it
            raise WanGPError(f"WanGP job {job or '?'} returned no {want}: a file of the kind {given[:12]!r}")
        target = request.output.with_suffix(suffix)
        _download(_download_url(base, descriptor), target, deadline, token, base)
        model = str(item.get("model_type") or result.get("model_type") or wanted["template"])
        return Generated(
            target,
            model=f"wangp:{model[:120]}",
            id=job or str(item["media_id"]),
            version=str(client.server.get("version") or "")[:80] or None,
        )

    @staticmethod
    def _submit(client: McpClient, wanted: dict[str, Any], known: list[str]) -> dict[str, Any]:
        """Ask for the job. ``known`` gets its id. The request runs beside the caller: a stop that comes while the server
        takes it still waits a moment for the answer, because only the answer says what to cancel."""
        got: dict[str, Any] = {}

        def ask() -> None:
            try:
                got["reply"] = reply = client.call("wangp_generate", wanted)
                inner = reply.get("job")
                if job := str(reply.get("job_id") or (inner.get("job_id") if isinstance(inner, dict) else "") or ""):
                    known.append(job)
            except BaseException as e:  # noqa: BLE001 - it belongs to the caller
                got["error"] = e

        thread = threading.Thread(target=contextvars.copy_context().run, args=(ask,), daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                thread.join(0.1)  # short waits: on Windows nothing interrupts a long one
        except BaseException:
            thread.join(NAME_GRACE_AGENT_S if origin.guarded() else NAME_GRACE_S)
            if thread.is_alive():
                raise StillWorking from None
            raise
        if "error" in got:
            raise got["error"]
        return got["reply"]

    @staticmethod
    def _cancel(client: McpClient, job: str) -> bool:
        """End a job at the service; whether it said that it does."""
        client.deadline = None  # the one call past the budget, bounded by its own grace
        try:
            said = client.call("wangp_session", {"action": "cancel_job", "arguments": {"job_id": job}}, timeout=CANCEL_GRACE_S)
        except (OSError, ValueError, WanGPError, http.client.HTTPException):
            return False
        return bool(said) and not said.get("error") and str(said.get("status") or "").lower() not in ("error", "failed")

    def _wait(
        self, client: McpClient, job: str, result: dict[str, Any], timeout: float, deadline: float, tell: Any
    ) -> dict[str, Any]:
        """The job as it ended. ``tell``: hears how far it is after every poll, and may raise to stop it."""
        while job and not _finished(result):
            left = deadline - time.monotonic()
            if left <= 0:
                raise WanGPError(f"WanGP job {job} did not finish within {timeout:.0f}s; cancelled")
            wait_s = max(1, min(WATCHED_S if tell else 20, int(left)))
            try:  # the HTTP wait is capped by the deadline too (the client clips it to what is left)
                result = client.call(
                    "wangp_session",
                    {"action": "get_job", "arguments": {"job_id": job, "wait_s": wait_s, "event_limit": 3}},
                    timeout=wait_s + 60,
                )
            except WanGPTimeout:
                result = {}  # out of time mid-poll: the loop ends
            if tell:
                tell({"share": _share(result)})
        return result


def _share(job: dict[str, Any]) -> float | None:
    """How far a running job is, 0 to 1, from its ``progress.progress`` (percent); None while it does not say."""
    row = job.get("progress")
    value = row.get("progress") if isinstance(row, dict) else None
    return min(1.0, max(0.0, float(value) / 100)) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def install_wangp_provider() -> None:
    register(WanGPProvider(), replace=True)
