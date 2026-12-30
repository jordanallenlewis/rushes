"""Studio meters and profile samples on the real serve routes."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import utilization
from rushes.profile_builder import defaults

from .test_serve_api import AUTH, make_client


def test_live_only_on_request(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(utilization, "meters", lambda: calls.append(1) or {"cpu": {"util": 0}})
    run = tmp_path / "take" / "_rushes" / "demo"
    (run / "work").mkdir(parents=True)
    stages = {"cut": {"state": "done", "start": 10, "end": 13, "lane": "cpu"}}
    (run / "work/schedule.json").write_text(json.dumps({"stages": stages}))
    record = {"status": "done", "at": "1970-01-01T00:00:13Z", "secs": 3}
    (run / "state.json").write_text(json.dumps({"stages": {"cut": record}}))
    c = make_client(tmp_path)
    caps = c.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert caps["hardware_live"] and caps["profile_preview"]
    assert c.get("/api/hardware/live").status_code == 401
    assert not calls
    live = c.get("/api/hardware/live", headers=AUTH).json()["data"]
    assert calls == [1]
    cpu = next(d for d in live["devices"] if d["id"] == "cpu")
    assert cpu["util"] == 0 and cpu["temp_c"] is None
    assert live["jobs"]["cpu"] == [{"what": "cut", "project": "take", "seconds": 3, "ended": 13}]


def test_mixed_gpu_meters(tmp_path, monkeypatch):
    for i, vendor in enumerate(("0x8086", "0x1002")):
        p = tmp_path / f"card{i}/device"
        (p / "hwmon/hwmon2").mkdir(parents=True)
        (p / "vendor").write_text(vendor)
        (p / "gpu_busy_percent").write_text(str(i))
    (p / "hwmon/hwmon2/temp1_input").write_text("52000")
    (p / "mem_info_vram_used").write_text(str(23 << 20))
    (p / "mem_info_vram_total").write_text(str(512 << 20))
    monkeypatch.setattr(utilization, "_output", lambda cmd: "100, 2048, 42, N/A\n")
    sample = utilization.meters(tmp_path)
    assert sample["amd-0"] == dict(util=1, temp_c=52, used_mib=23, total_mib=512)
    assert sample["intel-0"]["util"] == 0
    assert sample["nvidia-0"] == dict(util=42, temp_c=None, used_mib=100, total_mib=2048)


def test_apple_meter(tmp_path, monkeypatch):
    outputs = {
        "ioreg": '"Device Utilization %"=37',
        "sysctl": "8589934592",
        "vm_stat": "page size of 16384 bytes\nPages free: 65536.",
    }
    monkeypatch.setattr(utilization, "_output", lambda cmd: outputs.get(cmd[0], ""))
    monkeypatch.setattr(utilization.platform, "system", lambda: "Darwin")
    sample = utilization.meters(tmp_path)
    assert sample["apple-0"]["util"] == 37
    assert sample["cpu"]["total_mib"] == 8192 and sample["cpu"]["used_mib"] == 7168


def test_sample_saved_and_draft(tmp_path):
    c = make_client(tmp_path)
    url = "/api/profile/preview"
    assert c.post(url, json={"profile": "vlog"}).status_code == 401
    assert c.get(url + "/unknown", headers=AUTH).status_code == 404
    assert c.post(url, headers=AUTH, json={"profile": "../x"}).status_code == 400
    draft = {"answers": defaults() | {"name": "Example"}}
    assert c.post(url, headers=AUTH, json=draft | {"set": {"unknown": 1}}).status_code == 400

    def preview(body):
        r = c.post(url, headers=AUTH, json=body)
        assert r.status_code == 200, r.text
        state = c.get(url + "/" + r.json()["data"]["id"], headers=AUTH).json()["data"]
        assert state["state"] == "done"
        path = "/media/{take}/{profile}/beforeafter/{stage}?at={at}&view=".format(**state["picture"])
        assert c.get(path + "before", headers=AUTH).content.startswith(b"\x89PNG")
        after = c.get(path + "after", headers=AUTH)
        assert after.content.startswith(b"\x89PNG")
        return after.content

    preview({"profile": "vlog"})
    assert preview(draft | {"set": {"moves.style": "off"}}) != preview(draft | {"set": {"moves.style": "energetic"}})
    assert not list(tmp_path.iterdir())


def test_remote_meters(tmp_path, monkeypatch):
    from rushes.engines import remote

    cfg = remote.RemoteConfig("https://worker.example", worker_id="abc")
    monkeypatch.setattr(remote, "configs_from_env", lambda *_, **__: [cfg])
    reply = {
        "machine": "GPU",
        "engines": {"test": {"backends": ["cuda", "cpu"]}},
        "meters": {"cuda": {"util": 21, "secret": "hidden"}},
    }
    monkeypatch.setattr(remote.Client, "live_health", lambda self: reply)
    c = make_client(tmp_path)
    live = c.get("/api/hardware/live", headers=AUTH).json()["data"]
    device = next(d for d in live["devices"] if d["id"] == "paired-abc-cuda")
    assert device["util"] == 21 and "secret" not in device


def test_paired_cpu_meters_are_addressed_by_device_even_beside_a_gpu(monkeypatch):
    from rushes.engines import remote
    from rushes.serve import live

    configs = [remote.RemoteConfig("https://worker.example", worker_id=name) for name in ("quiet", "mixed")]
    monkeypatch.setattr(remote, "configs_from_env", lambda: configs)

    def health(client):
        mixed = client.cfg.worker_id == "mixed"
        return {
            "machine": client.cfg.worker_id,
            "busy": mixed,
            "engines": {"matte_finish/tiles": {"backends": ["cpu", "cuda"] if mixed else ["cpu"]}},
            "meters": {"cpu": {"util": 35 if mixed else 0, "used_mib": 512, "total_mib": 2048}, "cuda": {"util": 68}},
        }

    monkeypatch.setattr(remote.Client, "live_health", health)
    rows = []
    assert live._workers(rows) == {"quiet": "paired-quiet-cpu", "mixed": "paired-mixed-cuda"}
    assert [(row["id"], row["util"], row["state"]) for row in rows] == [
        ("paired-quiet-cpu", 0, "ready"),
        ("paired-mixed-cuda", 68, "busy"),
        ("paired-mixed-cpu", 35, "busy"),
    ]
    assert rows[0]["used_mib"] == 512 and rows[0]["total_mib"] == 2048


def test_worker_only_samples_for_live_health(monkeypatch):
    import io
    from types import SimpleNamespace

    from rushes import worker
    from rushes.engines import remote

    calls = []
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
    monkeypatch.setattr(utilization, "meters", lambda: calls.append(1) or {"nvidia-1": {"util": 31}})
    monkeypatch.setattr(worker, "ThreadingHTTPServer", lambda addr, handler: SimpleNamespace(handler=handler))

    def health(wait_s):
        return {"busy": False, "rushes_worker": remote.PROTOCOL, "engines": {"test": {"backends": ["cuda"]}}}

    server = worker.make_server(SimpleNamespace(pairing=None, health=health, running=1), "", 0)

    def request(self, method, path, **kwargs):
        handler = object.__new__(server.handler)
        handler.path = path
        handler._gate = lambda: True
        response = io.BytesIO()
        handler._json = lambda code, data: response.write(json.dumps(data).encode())
        handler.do_GET()
        response.seek(0)
        return response

    monkeypatch.setattr(remote.Client, "_req", request)
    monkeypatch.setattr(remote.Client, "_remember", lambda self, h: None)
    client = remote.Client(remote.RemoteConfig("https://worker.example"))
    assert "meters" not in client.health()
    assert not calls
    answer = client.live_health()
    assert answer["busy"] and answer["meters"]["cuda"]["util"] == 31
    assert "meters" not in client.health()
    assert calls == [1]


def test_rocm_without_sysfs(tmp_path, monkeypatch):
    doc = {
        "card0": {
            "GPU use (%)": "12",
            "VRAM Total Memory (B)": str(1024 << 20),
            "VRAM Total Used Memory (B)": str(10 << 20),
            "Temperature (Sensor edge) (C)": "40.5",
        }
    }
    monkeypatch.setattr(utilization, "_output", lambda cmd: json.dumps(doc) if cmd[0] == "rocm-smi" else "")
    assert utilization.meters(tmp_path)["amd-0"] == dict(util=12, temp_c=40.5, used_mib=10, total_mib=1024)


def test_job_devices_and_cache(tmp_path, monkeypatch):
    from rushes import hardware
    from rushes.serve import live

    from .test_device_roles import _run_folder

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1")
    monkeypatch.setattr(hardware, "render_node_vendor", lambda: "intel")
    run = tmp_path / "demo" / "_rushes" / "vlog"
    run.mkdir(parents=True)
    _run_folder(run, {"matte": ("gpu:cuda", 1, 2), "render": ("cpu", 2, 4), "skin": ("remote:GPU", 4, 5)})
    jobs = live._jobs(tmp_path, {"GPU": "paired-abc-rocm"})
    assert {key: rows[0]["what"] for key, rows in jobs.items()} == {
        "nvidia-1": "matte",
        "intel-0": "render",
        "paired-abc-rocm": "skin",
    }


def test_existing_worker_routes_with_live_readings(tmp_path, monkeypatch):
    from rushes import workers
    from rushes.engines import remote

    cfg = remote.RemoteConfig("https://worker.example", worker_id="abc")
    monkeypatch.setattr(workers, "pair", lambda address, code, **kw: {"id": "abc"})
    monkeypatch.setattr(remote, "configs_from_env", lambda *_, **__: [cfg])
    monkeypatch.setattr(
        remote,
        "doctor_probe_config",
        lambda cfg, *, wake=False, once=False: remote.RemoteStatus("ok", engines={"test": {"backends": ["rocm"]}}),
    )
    monkeypatch.setattr(
        remote.Client, "live_health", lambda self: {"engines": {"test": {"backends": ["rocm"]}}, "meters": {"rocm": {"util": 11}}}
    )
    c = make_client(tmp_path)
    paired = c.post("/api/workers", headers=AUTH, json={"address": cfg.url, "code": "123456"}).json()["data"]["worker"]
    assert paired["id"] == "abc"
    tested = c.post("/api/workers/abc/test", headers=AUTH, json={}).json()["data"]
    assert tested["ok"] and tested["worker"] == paired
    rows = c.get("/api/hardware/live", headers=AUTH).json()["data"]["devices"]
    assert next(r for r in rows if r["id"] == "paired-abc-rocm")["util"] == 11


def test_preview_missing_profile_and_expired_picture(tmp_path):
    c = make_client(tmp_path)
    r = c.post("/api/profile/preview", json={"profile": "no-such-visual-profile"}, headers=AUTH)
    assert r.status_code == 404
    assert c.get("/media/%40preview/gone/beforeafter/render?at=0&view=after", headers=AUTH).status_code == 404
