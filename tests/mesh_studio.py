"""One device of `tests/test_mesh_projects.py` in a process of its own: a real studio with its own settings, projects,
certificate and address. ``python mesh_studio.py <json>``; it prints one line when it listens and ends with its stdin."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from pathlib import Path


def main() -> None:
    given = json.loads(sys.argv[1])
    import rushes
    from rushes import firewall, lan, members, mesh, workers
    from rushes.serve.app import Config, build_app
    from rushes.serve.guard import allowed_hosts

    if given.get("quick"):
        mesh.TICK_S, mesh.RETRY_S, members.TURN_S = 0.5, (1.0,), 1.0
    if version := given.get("version"):
        rushes.__version__ = version
    lan.is_this_computer = lambda addr: False  # every device of a test is on loopback
    workers.local_name = lambda gpu="": given["name"]
    firewall.check = lambda *a, **k: firewall.Answer("open", "", announce=False)
    if patience := given.get("patience"):
        lan.BODY_S = patience
    import uvicorn

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", given.get("port", 0)))
    port = sock.getsockname()[1]
    cfg = Config(
        root=Path(given["root"]),
        token=given["token"],
        hosts=allowed_hosts("127.0.0.1", port),
        port=port,
        share_host=given["share_host"],
        share_port=given.get("share_port", 0),
        share_again=given.get("share_again", False),
        ui_dir=Path(given["ui"]) if given.get("ui") else None,
    )
    app = build_app(cfg)
    if say := given.get("say"):
        app.state.runs.prefix = [sys.executable, say]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="websockets-sansio", timeout_graceful_shutdown=1))

    def ends() -> None:
        sys.stdin.read()
        server.should_exit = True

    threading.Thread(target=ends, daemon=True).start()
    print(json.dumps({"port": port, "pid": os.getpid()}), flush=True)
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
