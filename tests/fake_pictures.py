"""A test service for made pictures: the interface of docs/how-to/wangp.md (MCP over HTTP, jobs, progress, downloads) with
real small clips and stills that ffmpeg draws for each seed. No model and no graphics card.

    python tests/fake_pictures.py [port]      # by hand, in front of a studio

The request says how it behaves: "slow" takes ``slow_s``, "broken" fails like a full graphics card, "garbage" sends a file
that is no picture, "jump" makes a clip with a cut in it, "sign" writes a word into the picture. ``refs`` are not taken.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def no_own_models(monkeypatch) -> None:  # noqa: ANN001
    """This computer has no model of its own that draws, whatever is installed on it: a test sees only the services it names."""
    from rushes.generate import providers

    monkeypatch.setattr(providers.get("local:flux2-klein"), "unavailable_reason", lambda settings=None: "It is not set up.")


def _ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True, capture_output=True)


def draw(prompt: str, seed: int, size: str, frames: int, dst: Path) -> None:
    """A moving picture (or one still) whose colours come from the seed."""
    hue = seed % 360
    w, h = (int(x) // 4 // 2 * 2 for x in size.split("x"))
    src = f"gradients=s={w}x{h}:r=24:seed={seed % 1000}:speed=0.03:nb_colors=5:type=spiral"
    look = f"hue=h={hue}:s=0.6"
    if "sign" in prompt:
        look += f",drawtext=text='WATERMARK':fontsize={h // 5}:fontcolor=white:box=1:boxcolor=black:x=(w-tw)/2:y=(h-th)/2"
    if dst.suffix == ".png":
        _ff("-f", "lavfi", "-i", src, "-vf", look, "-frames:v", 1, dst)
        return
    if "jump" in prompt:
        now = f"t=fill:enable='gte(n,{frames // 2})'"  # another picture, whatever the colours of the first are
        look += f",drawbox=w=iw/2:color=white:{now},drawbox=x=iw/2:w=iw/2:color=black:{now}"
    _ff(
        "-f",
        "lavfi",
        "-i",
        src,
        "-vf",
        f"{look},format=yuv420p",
        "-frames:v",
        frames,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        dst,
    )


class FakePictures:
    """``jobs``: every job asked for, with its settings, when it began and whether it was cancelled."""

    def __init__(self, port: int = 0, *, work_s: float = 0.0, slow_s: float = 30.0, host: str = "127.0.0.1"):
        self.work_s, self.slow_s = work_s, slow_s
        self.folder = Path(tempfile.mkdtemp(prefix="fake-pictures-"))
        self.jobs: dict[str, dict] = {}
        self.sends: tuple[str, bytes] | None = None  # a hostile service: this name and these bytes, whatever was asked
        self.take_s = 0.0  # how long it needs to say which job a request became
        self.says: dict[str, object] = {}  # nonsense instead of an answer, by method or tool
        self.tokens: dict[str, Path] = {}
        self.lock = threading.Lock()
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: object) -> None:
                pass

            def _send(self, raw: bytes, kind: str = "application/json", status: int = 200) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if "id" not in body:
                    return self._send(b"", status=202)
                try:
                    self._send(json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": me.answer(body)}).encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client was stopped while it waited

            def do_GET(self) -> None:  # noqa: N802
                path = me.tokens.pop(self.path.rsplit("/", 1)[-1], None)
                self._send(path.read_bytes() if path else b"", "application/octet-stream", 200 if path else 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://{host}:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def answer(self, body: dict) -> dict:
        what = body["params"].get("name", body["method"])
        if what in self.says:
            return self.says[what]  # type: ignore[return-value]
        if body["method"] == "initialize":
            info = {"name": "Test pictures", "version": "1.0"}
            return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": info}
        got = self.tool(body["params"]["name"], body["params"]["arguments"])
        return {"content": [{"type": "text", "text": json.dumps(got)}], "structuredContent": got, "isError": False}

    def tool(self, name: str, args: dict) -> dict:
        if name == "wangp_templates":
            return {"tasks": [{"task": t, "default_template": "Small"} for t in ("gen_video", "gen_image")]}
        if name == "wangp_generate":
            with self.lock:
                job = f"job-{len(self.jobs) + 1}"
                self.jobs[job] = {"settings": args["settings"], "began": time.monotonic(), "cancelled": False}
            time.sleep(self.take_s)
            return {"job_id": job, "done": False, "progress": None, "result": None}
        given = args["arguments"]
        if args["action"] == "create_gallery_download":
            token = f"token-{len(self.tokens)}-{time.monotonic_ns()}"
            self.tokens[token] = Path(given["media_id"])
            return {"download_url": f"/files/{token}", "filename": Path(given["media_id"]).name}
        job = self.jobs[given["job_id"]]
        if args["action"] == "cancel_job":
            job["cancelled"] = True
            return {"status": "cancelled"}
        return self.poll(given["job_id"], job, float(given.get("wait_s") or 0))

    def poll(self, name: str, job: dict, wait_s: float) -> dict:
        s = job["settings"]
        prompt = s["prompt"]
        needs = self.slow_s if "slow" in prompt else self.work_s
        until = time.monotonic() + wait_s
        while (gone := time.monotonic() - job["began"]) < needs and time.monotonic() < until and not job["cancelled"]:
            time.sleep(0.05)
        if gone < needs and not job["cancelled"]:
            share = int(100 * gone / needs)
            return {"job_id": name, "done": False, "progress": {"phase": "inference", "progress": share}, "result": None}
        done = {"job_id": name, "done": True, "status": "done"}
        if job["cancelled"] or "broken" in prompt:
            errors = [] if job["cancelled"] else ["CUDA out of memory"]
            return done | {"result": {"success": False, "cancelled": job["cancelled"], "errors": errors, "gallery_items": []}}
        video = s["template"].startswith("gen_video")
        dst = self.folder / f"{name}{'.mp4' if video else '.png'}"
        if self.sends:
            dst = self.folder / self.sends[0]
            dst.write_bytes(self.sends[1])
        elif "garbage" in prompt:
            dst.write_bytes(b"this is no picture")
        else:
            draw(prompt, int(s["seed"]), s["resolution"], int(s.get("video_length") or 1), dst)
        item = {"media_id": str(dst), "media_type": "video" if video else "image", "path": dst.name}
        return done | {"result": {"success": True, "cancelled": False, "errors": [], "gallery_items": [item]}}


if __name__ == "__main__":
    service = FakePictures(int(sys.argv[1]) if len(sys.argv) > 1 else 8000, work_s=4.0)
    print(service.url, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        service.close()
