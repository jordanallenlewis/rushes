"""A model server as ``kind`` answers, for the tests of ``rushes.llm_release``: ollama, router, router-by-hand (no
autoload), vllm, or plain (one model, no way to free it).

It counts who is asking the way the real ones do. Ollama moves ``expires_at`` when the last open request of a model ends,
and only then. The router lists its slots with the number of the last request in each. A question to a model that is out of
memory loads it, or fails where the real one needs a word first.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "fake-35b"
ASK = "/v1/chat/completions"


class Server:
    def __init__(self, kind: str, *, loaded: bool = False):
        self.kind, self.loaded, self.posts, self.block = kind, loaded, [], None
        self.model = f"{MODEL}:latest" if kind == "ollama" else MODEL
        self.open = self.tasks = self.loads = 0  # requests being answered, requests so far, times it was loaded
        self.expires: float | None = time.time() + 300 if loaded else None
        self.last_task = -1
        self.shows = True  # False: it tells nobody who is asking (no slots, no metrics, no expiry)
        self.lock = threading.RLock()
        fake = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code: int, doc) -> None:
                body = doc.encode() if isinstance(doc, str) else json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                with contextlib.suppress(OSError):  # who asked is gone
                    self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                doc = fake.get(self.path)
                self._send(404 if doc is None else 200, {} if doc is None else doc)

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                fake.posts.append((self.path, body))
                self._send(*fake.post(self.path, body))

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.root = f"http://127.0.0.1:{self.http.server_address[1]}"
        self.url = f"{self.root}/v1"
        threading.Thread(target=lambda: self.http.serve_forever(poll_interval=0.02), daemon=True).start()

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()

    # ---------------------------------------------------------------------------------------- what it answers
    def get(self, path: str) -> dict | list | str | None:
        router = self.kind.startswith("router")
        if path in ("/v1/models", "/models" if router else "/v1/models"):
            status = {"value": "loaded" if self.loaded else "unloaded", "args": ["--port", str(40_000 + self.loads)]}
            return {"data": [{"id": self.model, "status": status}]}
        if self.kind == "ollama":
            if path == "/api/version":
                return {"version": "1"}
            row = {"name": self.model, "digest": "d", "context_length": 4096}
            if self.shows:  # until a request has ended there is none: it is reckoned anew for every answer
                row["expires_at"] = str(self.expires or time.time() + 300)
            return {"models": [row] if self.loaded else []} if path == "/api/ps" else None
        if router and path == "/props":
            return {"role": "router", "models_autoload": self.kind == "router"}
        if router and path == f"/slots?model={MODEL}&autoload=false" and self.loaded and self.shows:
            return [{"id": 0, "is_processing": self.open > 0, "id_task": self.last_task}]
        if self.kind == "vllm" and path == "/is_sleeping":
            return {"is_sleeping": not self.loaded}
        if self.kind == "vllm" and path == "/metrics" and self.shows:
            return (
                f'# HELP x\nvllm:num_requests_running{{model_name="m"}} {self.open}.0\nvllm:num_requests_waiting{{a="b"}} 0.0\n'
            )
        if self.kind == "plain" and path == "/props":
            return {"model_path": "x.gguf"}
        if self.kind == "plain" and path == "/slots" and self.shows:
            return [{"id": 0, "is_processing": self.open > 0, "id_task": self.last_task}]
        return None

    def _load(self) -> None:
        if not self.loaded:
            self.loaded, self.expires, self.loads = True, None, self.loads + 1
            self.tasks, self.last_task = 0, -1  # a router starts a new program for it, at a new port, that counts anew

    @contextlib.contextmanager
    def request(self):
        """A request to the model that is going on: by whoever."""
        with self.lock:
            self._load()
            self.open += 1
            self.tasks += 1
            self.last_task = self.tasks
        try:
            yield
        finally:
            with self.lock:
                self.open -= 1
                if not self.open:
                    self.expires = time.time() + 300

    def somebody_asks(self) -> None:
        """Another program's question, from its start to its end."""
        with self.request():
            pass

    def expire(self) -> None:
        """Nobody asked for a while: the server drops the model by itself."""
        self.loaded = False

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        router = self.kind.startswith("router")
        if path == ASK:
            if not self.loaded and self.kind in ("vllm", "router-by-hand"):
                return 400, {"error": "asleep"}
            with self.request():
                if self.block is not None:
                    self.block.wait(20)
            return 200, {"choices": [{"message": {"content": json.dumps({"topic": "t"})}}]}
        if path == "/api/generate" and self.kind == "ollama" and "prompt" not in body:
            if body.get("keep_alive") == 0:
                self.loaded = False
            else:
                self.somebody_asks()  # an empty request: over at once
        elif path == "/models/unload" and router and body == {"model": MODEL} and self.loaded:
            self.loaded = False
        elif path == "/models/load" and router and body == {"model": MODEL}:
            self._load()
        elif path == "/sleep?level=1" and self.kind == "vllm":
            self.loaded = False
        elif path == "/wake_up" and self.kind == "vllm":
            self.loaded = True
        elif path != "/unload":
            return 404, {}
        return 200, {"success": True}

    # ------------------------------------------------------------------------------------------ what was asked
    @property
    def asked(self) -> list[str]:
        """The requests that change what is in memory, in order."""
        return [p for p, body in self.posts if p != ASK and (p != "/api/generate" or "keep_alive" in body)]

    @property
    def order(self) -> list[str]:
        """Questions and frees, in order."""
        kept = [(p, b) for p, b in self.posts if p != "/api/generate" or "keep_alive" in b]
        return ["ask" if p == ASK else "free" if p in FREES else p for p, _ in kept]


FREES = ("/api/generate", "/models/unload", "/sleep?level=1", "/unload")


def ask_over_http(url: str) -> int:
    """Another program's real request to ``url`` (…/v1): the HTTP status."""
    body = json.dumps({"model": MODEL, "messages": []}).encode()
    request = urllib.request.Request(f"{url}/chat/completions", data=body, headers={"content-type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
