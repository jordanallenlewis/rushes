"""Anonymous usage and speed reports (rushes.telemetry): what a report may hold, when one is sent, and that sending
never gets in the way of an edit. Every server here is a socket of this test on loopback."""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import telemetry
from rushes.cli import call, main
from rushes.contract import ERROR_KINDS

from .conftest import atomic_ffmpeg, has_ffmpeg

ROOT = Path(__file__).resolve().parents[1]
CI_NAMES = telemetry.CI
SECRET = "sk-" + "hostile-0123456789"  # split so secret scanners do not flag the fixture
HOSTILE = (
    "C:\\Users\\someone\\Videos\\wedding.mp4",
    "/srv/someone/wedding.mp4",
    "someone@example.com",
    "192.0.2.17",
    "studio-pc.local",
    "https://example.com/?token=abc",
    SECRET,
    "Someone's Holiday Film",
    "done\n",
    "2026-12-23\nx",
    "\u202eexe.4pm",
    "a" * 5000,
)


@pytest.fixture(autouse=True)
def _open(monkeypatch):
    """The suite itself runs in CI and under DO_NOT_TRACK: each test says for itself what is set."""
    for name in (*CI_NAMES, "DO_NOT_TRACK", telemetry.URL_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(telemetry, "_processor_name", lambda caps: caps.get("cpu_name"))  # the made-up one, on Windows too


def handed_over() -> None:
    """The run waits `telemetry.WAIT_S` at most for its report; a slow computer may still write it down after that."""
    for t in threading.enumerate():
        if t.name == "rushes-telemetry":
            t.join(60)


def senders_end(seconds: float) -> bool:
    """Every process that sends has ended by itself."""
    end = time.monotonic() + seconds
    while any(p.poll() is None for p in telemetry._SENDERS) and time.monotonic() < end:
        time.sleep(0.02)
    return all(p.poll() is not None for p in telemetry._SENDERS)


# ------------------------------------------------------------------------------------------------ a server that behaves badly
class Server:
    """Accepts connections on loopback, keeps what it got and answers with ``answer`` (None: never answers)."""

    def __init__(self, answer: bytes | None = b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n", drip: bool = False):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/report"
        self.answer, self.drip, self.got, self.held = answer, drip, [], []
        self.hits, self.stop = 0, threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with contextlib.suppress(OSError):
            data = b""
            while b"\r\n\r\n" not in data:
                data += conn.recv(65536)
            head, _, body = data.partition(b"\r\n\r\n")
            size = int(re.search(rb"(?i)content-length: (\d+)", head)[1])
            while len(body) < size:
                body += conn.recv(65536)
            if self.answer is None:
                self.held.append(conn)  # kept open, silent
            self.got.append((head, body))
            if self.answer is None:
                return
            if self.drip:  # a byte now and then: no single wait is ever long
                for b in self.answer * 1000:
                    if self.stop.wait(0.2):
                        break
                    conn.sendall(bytes([b]))
            else:
                conn.sendall(self.answer)
            conn.close()

    def wait(self, n: int = 1, seconds: float = 20.0) -> list[tuple[bytes, bytes]]:
        end = time.monotonic() + seconds
        while len(self.got) < n and time.monotonic() < end:
            time.sleep(0.02)
        return self.got

    def close(self) -> None:
        self.stop.set()
        self.sock.close()
        for c in self.held:
            c.close()


@pytest.fixture
def serve(monkeypatch):
    made: list[Server] = []

    def start(*a, **k) -> Server:
        s = Server(*a, **k)
        made.append(s)
        monkeypatch.setenv(telemetry.URL_ENV, s.url)
        return s

    yield start
    senders_end(15)
    for s in made:
        s.close()


# ------------------------------------------------------------------------------------------------ a finished run, made up
CAPS = {
    "os": "Linux",
    "cpu_name": "AMD Ryzen 9 5950X 16-Core Processor",
    "gpus": {"nvidia": {"devices": ["NVIDIA GeForce RTX 4090, 580.10, 24564 MiB"]}},
}


def a_run(folder: Path, *, step: dict | None = None, state: dict | None = None, plan: dict | None = None) -> Path:
    """The files a run leaves behind that a report is made from."""
    (folder / "work").mkdir(parents=True, exist_ok=True)
    (folder / "out").mkdir(exist_ok=True)
    stages = {
        "transcribe": {"state": "done", "lane": "gpu:cuda", "start": 1000.0, "end": 1031.0, "engine": "asr/faster-whisper"},
        "matte": {"state": "done", "lane": "gpu:cuda", "start": 1031.0, "end": 1431.0, "engine": "matte/birefnet"},
        "cut": {"state": "done", "lane": "cpu", "start": 1031.0, "end": 1033.0, "engine": None},
        "scan": {"state": "done", "lane": "cpu", "start": 1033.0, "end": 1033.1, "engine": None},
        "qa": {"state": "done", "lane": "cpu", "start": 1431.0, "end": 1431.1, "engine": None},
        **(step or {}),
    }
    steps = {
        "transcribe": {"expected_s": 30.0, "devices": ["here"]},
        "matte": {"expected_s": 900.0, "devices": ["here", "w1"]},
        "cut": {"expected_s": 2.0, "devices": ["here"]},
        "scan": {"expected_s": 90.0, "devices": ["here"]},
    }
    doc = {
        "expected_s": 1033.0,
        "actual_s": 433.0,
        "steps": steps,
        "devices": [
            {"id": "here", "name": "This device", "state": "ok"},
            {"id": "w1", "name": "Editing desk", "state": "ok", "gpu_memory_gb": {"cuda": 16.0}},
            {"id": "w2", "name": "Old laptop", "state": "unavailable"},
        ],
        **(plan or {}),
    }
    at = "1970-01-01T00:17:11Z"  # second 1031
    records = {
        "transcribe": {
            "status": "done",
            "at": at,
            "secs": 31.0,
            "engines": [{"engine": "asr/faster-whisper", "backend": "cuda"}],
        },
        "matte": {
            "status": "done",
            "at": "1970-01-01T00:23:51Z",
            "secs": 400.0,
            "engines": [{"engine": "matte/birefnet", "backend": "cuda"}, {"engine": "matte/birefnet", "backend": "remote:cuda"}],
        },
        "cut": {"status": "done", "at": "1970-01-01T00:17:13Z", "secs": 2.0},
        "scan": {"status": "done", "at": "1970-01-01T00:00:00Z", "secs": 80.0},  # older than the run: it was cached
        "qa": {"status": "done", "at": "1970-01-01T00:00:00Z", "secs": 60.0},
        **(state or {}),
    }
    (folder / "work" / "schedule.json").write_text(json.dumps({"stages": stages, "plan": doc}))
    (folder / "work" / "ingest.json").write_text(json.dumps({"duration": 640.0, "width": 3840, "height": 2160, "fps": 29.97}))
    (folder / "work" / "broll.json").write_text(json.dumps({"spans": [{"generated": {"provider": "local:lumen"}}]}))
    (folder / "out" / "features.json").write_text(
        json.dumps({"captions": {"mode": "running", "cues": 9}, "shorts": 0, "music": {}})
    )
    (folder / "state.json").write_text(json.dumps({"stages": records}))
    return folder


def build(folder: Path, caps: dict | None = None, failed: str | None = None) -> dict:
    return telemetry.build(folder, CAPS if caps is None else caps, failed=failed, ident="0" * 32)


def test_a_finished_run_becomes_one_small_report(tmp_path):
    doc = build(a_run(tmp_path / "run"))
    body = telemetry.encode(doc)
    assert body is not None and len(body) < 4096
    assert doc["outcome"] == "finished" and doc["failed_step"] == "none" and doc["error"] == "none"
    assert doc["processor"] == "amd-ryzen-9-5950x" and doc["graphics"] == ["nvidia-rtx-4090"]
    assert doc["paired"] == ["cuda", "silent"]
    assert doc["footage"] == {"length": "5-15-min", "resolution": "4k", "rate": "26-30"}
    assert (doc["planned_s"], doc["actual_s"]) == (1000, 430)  # two digits, no more
    assert doc["features"] == ["captions"] and doc["generators"] == ["local:lumen"]
    rows = {r["step"]: r for r in doc["steps"]}
    assert set(rows) == {"transcribe", "matte", "cut"}  # scan came from the cache
    assert rows["matte"] == {
        "step": "matte",
        "device": "together",
        "makers": ["matte/birefnet"],
        "planned_s": 900,
        "actual_s": 400,
    }
    assert rows["cut"]["device"] == "cpu" and rows["cut"]["makers"] == []


def test_a_failed_step_sends_the_kind_of_error_and_not_its_message(tmp_path):
    bad = {"status": "failed", "kind": "missing_tool", "error": HOSTILE[0], "fix": HOSTILE[1], "at": "1970-01-01T00:17:13Z"}
    doc = build(a_run(tmp_path / "run", state={"cut": bad}), failed="cut")
    assert (doc["outcome"], doc["failed_step"], doc["error"]) == ("failed", "cut", "missing_tool")
    assert doc["features"] == []  # out/features.json is from an earlier, finished run
    assert telemetry.encode(doc) is not None


def test_a_repaired_run_leaves_out_the_total_it_cannot_know(tmp_path):
    """QA may run the end of the graph again, and the plan on disk is then only that second part."""
    run = a_run(tmp_path / "run")
    state = json.loads((run / "state.json").read_text())
    state["stages"]["audio"] = {"status": "done", "at": "1970-01-01T00:16:00Z", "secs": 12.0}
    (run / "state.json").write_text(json.dumps(state))
    doc = telemetry.build(run, CAPS, failed=None, ident="0" * 32, ran={"audio", "cut", "matte", "transcribe"})
    assert doc["planned_s"] is None and doc["actual_s"] is None
    assert {"step": "audio", "device": "other", "makers": [], "planned_s": None, "actual_s": 12} in doc["steps"]


@pytest.mark.parametrize(
    ("name", "wanted"),
    [
        ("AMD Ryzen 9 5950X 16-Core Processor", "amd-ryzen-9-5950x"),
        ("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics", "amd-ryzen-7-7840hs"),
        ("AMD Ryzen 7 9800X3D 8-Core Processor", "amd-ryzen-7-9800x3d"),
        ("AMD Ryzen AI 9 HX 370 w/ Radeon 890M", "amd-ryzen-ai-9-370"),
        ("AMD Ryzen 5 PRO 5650U with Radeon Graphics", "amd-ryzen-5-5650u"),
        ("AMD Ryzen Threadripper 3970X 32-Core Processor", "amd-ryzen-threadripper-3970x"),
        ("AMD EPYC 7763 64-Core Processor", "amd-epyc"),
        ("Intel(R) Core(TM) i7-12700K CPU @ 3.60GHz", "intel-core-i7-12700k"),
        ("12th Gen Intel(R) Core(TM) i5-1240P", "intel-core-i5-1240p"),
        ("Intel(R) Core(TM) Ultra 7 155H", "intel-core-ultra-7-155h"),
        ("Intel(R) Xeon(R) Gold 6338 CPU @ 2.00GHz", "intel-xeon"),
        ("Intel(R) N100", "intel-n100"),
        ("Apple M4 Max", "apple-m4-max"),
        ("Snapdragon(R) X Elite - X1E78100 - Qualcomm(R) Oryon(TM) CPU", "qualcomm-snapdragon-x"),
        ("AMD64 Family 25 Model 33 Stepping 2, AuthenticAMD", "other"),
        ("studio-pc AMD Ryzen 9 5950X", "other"),
        ("AMD Ryzen 9 5950X-someone@example.com", "other"),
        ("", "other"),
        (None, "other"),
        *((x, "other") for x in HOSTILE),
    ],
)
def test_a_processor_is_a_known_model_or_other(name, wanted):
    assert telemetry.processor(name) == wanted


@pytest.mark.parametrize(
    ("name", "wanted"),
    [
        ("NVIDIA GeForce RTX 4090", "nvidia-rtx-4090"),
        ("NVIDIA GeForce RTX 4070 Ti SUPER", "nvidia-rtx-4070-ti-super"),
        ("NVIDIA GeForce RTX 3080 Laptop GPU", "nvidia-rtx-3080-laptop"),
        ("NVIDIA RTX A2000 12GB", "nvidia-rtx-a2000-workstation"),
        ("NVIDIA A100-SXM4-80GB", "nvidia-a100"),
        ("AMD Radeon RX 7900 XTX", "amd-rx-7900-xtx"),
        ("AMD Radeon 780M Graphics", "amd-radeon-780m"),
        ("Radeon RX 6800 XT", "amd-rx-6800-xt"),
        ("Intel(R) Arc(TM) A770 Graphics", "intel-arc-a770"),
        ("Intel(R) UHD Graphics 770", "intel-uhd"),
        ("Intel(R) Iris(R) Xe Graphics", "intel-iris-xe"),
        ("Apple M3 Pro", "apple-m3-pro"),
        ("NVIDIA GPU (driver tools not found)", "other"),
        *((x, "other") for x in HOSTILE),
    ],
)
def test_a_graphics_chip_is_a_known_model_or_other(name, wanted):
    assert telemetry.graphics(name) == wanted


@pytest.mark.parametrize(
    ("asked", "wanted"),
    [
        (("Windows", "10.0.22631", None, None), "windows-11"),
        (("Windows", "10.0.19045", None, None), "windows-10"),
        (("Windows", "6.1.7601", None, None), "other"),
        (("Darwin", "", "15.3.1", None), "macos-15"),
        (("Darwin", "", "99.1", None), "other"),
        (("Linux", "", None, {"ID": "ubuntu", "ID_LIKE": "debian"}), "linux-ubuntu"),
        (("Linux", "", None, {"ID": "linuxmint", "ID_LIKE": "ubuntu debian"}), "linux-ubuntu"),
        (("Linux", "", None, {"ID": HOSTILE[1]}), "linux-other"),
        ((HOSTILE[4], "", None, None), "other"),
    ],
)
def test_the_system_is_a_family_and_never_a_build(asked, wanted):
    assert telemetry.system(*asked) == wanted


# ------------------------------------------------------------------------------------------------ nothing outside the schema
def leaves(node: dict, path: str = ""):
    if node.get("type") == "object":
        yield path, node
        for k, v in node["properties"].items():
            yield from leaves(v, f"{path}.{k}".lstrip("."))
    elif node.get("type") == "array":
        yield path, node
        yield from leaves({"description": node.get("description"), **node["items"]}, path + "[]")
    else:
        yield path, node


def test_no_field_of_the_schema_can_hold_free_text():
    """Closed objects, bounded lists, fixed sets, number ranges; a pattern only for the id, the version and the chips."""
    patterns = set()
    for path, node in leaves(telemetry.schema()):
        assert str(node.get("description") or "").strip(), f"{path}: which question does it answer?"
        kind = node.get("type")
        if kind == "object":
            assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"]), path
        elif kind == "array":
            assert 0 < node["maxItems"] <= 32, path
        elif "enum" in node:
            assert all(isinstance(v, int) or telemetry.PLAIN.fullmatch(v) for v in node["enum"]), path
        elif "const" in node:
            assert node["const"] == "rushes.telemetry/1"
        elif kind == ["integer", "null"]:
            assert node["minimum"] == 0 and node["maximum"] <= 604800, path
        else:
            assert kind == "string" and node["maxLength"] <= 40, path
            assert node["pattern"].startswith("^(") or path == "id", path
            assert not re.search(r"[.](?![0-9])[*+]|\\[wWSD]|[*+]\)?\$", node["pattern"].replace("\\.", "")), path
            patterns.add(path)
    assert patterns == {"id", "version", "processor", "graphics[]"}
    assert all("?" in node["description"] for path, node in leaves(telemetry.schema()) if path)


def test_the_fixed_names_are_the_ones_of_this_repository():
    """A new stage, engine, generator, feature or error kind is added to telemetry.schema.json (and to the page that
    lists the fields), or it is reported as `other` or `own`. In a process of its own: other tests register engines."""
    code = (
        "import json; from rushes.engines import builtin_ports; from rushes.generate import builtin;"
        "from rushes.generate.providers import all_providers;"
        "print(json.dumps([[e for p in builtin_ports() for e in p.engines()], [p.id for p in all_providers()]]))"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    engines, generators = json.loads(r.stdout)
    from rushes.features import SECTIONS
    from rushes.hardware import MODEL_BACKENDS
    from rushes.pipeline import STAGE_NAMES

    props = telemetry.schema()["properties"]
    row = props["steps"]["items"]["properties"]
    assert row["step"]["enum"] == [*STAGE_NAMES, "other"]
    assert props["steps"]["maxItems"] >= len(STAGE_NAMES)  # a run may do every step
    assert props["failed_step"]["enum"] == ["none", *STAGE_NAMES, "other"]
    assert set(row["makers"]["items"]["enum"]) == {*engines, "own"}
    assert set(props["generators"]["items"]["enum"]) == {*generators, "own"} - {"none"}
    assert set(props["features"]["items"]["enum"]) == set(SECTIONS)
    assert set(props["error"]["enum"]) == {"none", *ERROR_KINDS}
    assert set(MODEL_BACKENDS) <= set(row["device"]["enum"]) and set(MODEL_BACKENDS) < set(props["paired"]["items"]["enum"])


def places(doc: dict, path=()):
    """Every place in a report where a value could be put, as a path."""
    for k, v in doc.items() if isinstance(doc, dict) else enumerate(doc):
        yield (*path, k)
        if isinstance(v, (dict, list)):
            yield from places(v, (*path, k))


def test_a_report_with_anything_outside_the_schema_is_not_encoded(tmp_path):
    good = build(a_run(tmp_path / "run"))
    assert telemetry.encode(good) is not None
    for where in list(places(good)):
        for bad in (*HOSTILE, 1.5, -1, 10**9, float("nan"), True, {"x": 1}, ["x"]):
            doc = json.loads(json.dumps(good))
            at = doc
            for k in where[:-1]:
                at = at[k]
            at[where[-1]] = bad
            assert telemetry.encode(doc) is None, (where, bad)
    for where in [(), ("footage",), ("steps", 0)]:
        doc = json.loads(json.dumps(good))
        at = doc
        for k in where:
            at = at[k]
        at["note"] = "x"
        assert telemetry.encode(doc) is None, where


def test_hostile_values_in_every_source_reach_no_report(tmp_path, monkeypatch):
    """Paths, names, addresses and keys, put in every place a report is made from: none gets through."""
    for name in ("HOSTNAME", "COMPUTERNAME", "USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(name, "hostile-computer")
    for bad in HOSTILE:
        monkeypatch.setattr(telemetry, "__version__", bad)
        run = a_run(
            tmp_path / "Someone's Holiday Film",
            step={bad: {"state": "done", "lane": bad, "start": 1031.0, "end": 1040.0, "engine": bad}},
            state={
                bad: {"status": "done", "at": "1970-01-01T00:18:00Z", "secs": 9.0, "engines": [{"engine": bad, "backend": bad}]},
                "cut": {"status": "failed", "kind": bad, "error": bad, "fix": bad, "title": bad, "detail": bad},
                "matte": {
                    "status": "done",
                    "at": "1970-01-01T00:23:51Z",
                    "secs": 9.0,
                    "engines": [{"engine": bad, "backend": "remote:" + bad}, {"engine": [bad], "backend": {bad: bad}}],
                    "mesh": {bad: {"name": bad}},
                },
            },
            plan={
                "expected_s": bad,
                "actual_s": bad,
                "devices": [{"id": bad, "name": bad}, {"id": bad, "name": bad, "state": bad, "gpu_memory_gb": {bad: 1}}],
                "steps": {bad: {"expected_s": bad, "devices": [bad]}},
            },
        )
        (run / "work" / "ingest.json").write_text(
            json.dumps({"main": bad, "duration": bad, "width": bad, "height": bad, "fps": bad, "clips": [{"file": bad}]})
        )
        (run / "work" / "broll.json").write_text(json.dumps({"spans": [{"generated": {"provider": bad, "prompt": bad}}, bad]}))
        (run / "out" / "features.json").write_text(json.dumps({bad: bad, "music": {"bed": bad}, "captions": bad}))
        caps = {
            "os": bad,
            "cpu_name": bad,
            "machine": bad,
            "gpus": {bad: {"devices": [bad]}, "nvidia": {"devices": [bad + ", 1, 8 MiB"]}},
        }
        monkeypatch.setattr(telemetry, "_system", lambda bad=bad: telemetry.system(bad, bad, bad, {"ID": bad, "ID_LIKE": bad}))
        monkeypatch.setattr(telemetry, "_processor_name", lambda caps, bad=bad: bad)
        for failed in (None, "cut", bad):
            doc = build(run, caps, failed=failed)
            body = telemetry.encode(doc)
            assert body is not None, bad  # reported as `other` and `own`, not dropped
            text = body.decode("ascii")
            for word in (
                "omeone",
                "wedding",
                "example",
                "192.0",
                "studio-pc",
                "hostile",
                "sk-",
                "Holiday",
                "token",
                "aaaaaa",
                "\\",
            ):
                assert word not in text, (bad, word)
            assert doc["version"] == "other" and doc["processor"] == "other" and set(doc["graphics"]) == {"other"}
            assert {m for r in doc["steps"] for m in r["makers"]} <= {"own", "asr/faster-whisper"}


ANY = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20) | st.sampled_from(HOSTILE),
    lambda x: (
        st.lists(x, max_size=3)
        | st.dictionaries(st.text(max_size=8) | st.sampled_from(["engines", "secs", "at", "state"]), x, max_size=4)
    ),
    max_leaves=12,
)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.fixed_dictionaries({n: ANY for n in ("schedule", "state", "ingest", "broll", "features", "caps")}))
def test_any_file_content_gives_a_valid_report(tmp_path, given_):
    run = tmp_path / "run"
    (run / "work").mkdir(parents=True, exist_ok=True)
    (run / "out").mkdir(exist_ok=True)
    for name, rel in {"schedule": "work/schedule.json", "state": "state.json", "ingest": "work/ingest.json", "broll": "work/broll.json", "features": "out/features.json"}.items():  # fmt: skip
        (run / rel).write_text(json.dumps(given_[name]))
    caps = given_["caps"] if isinstance(given_["caps"], dict) else {}
    assert telemetry.encode(build(run, caps)) is not None
    assert telemetry.encode(build(run, caps, failed="cut")) is not None


# ------------------------------------------------------------------------------------------------ when a report may go
def test_the_address_is_empty_and_nothing_happens(tmp_path, monkeypatch, capsys):
    """No address yet: no notice, no file, no connection, and `status` says so."""
    assert telemetry.ADDRESS == "" and telemetry.address() == ""
    monkeypatch.setattr(telemetry, "_post", lambda *a: pytest.fail("sent without an address"))
    monkeypatch.setattr(telemetry, "_start_sender", lambda: pytest.fail("started a sender without an address"))
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    telemetry.after_run(a_run(tmp_path / "run"), CAPS, person=True)
    assert capsys.readouterr().err == "" and not telemetry.folder().exists()
    assert main(["telemetry", "status"]) == 0
    assert "not being collected yet" in capsys.readouterr().out
    assert telemetry.status()["notice_due"] is False


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/x",
        "http://192.0.2.1/x",
        "http://127.0.0.1@example.com/",
        "file:///etc/passwd",
        "127.0.0.1:80",
        "http://[",
    ],
)
def test_the_test_address_may_only_be_this_computer(monkeypatch, url):
    monkeypatch.setenv(telemetry.URL_ENV, url)
    assert telemetry.address() == ""


def test_the_notice_comes_first_and_its_own_run_is_not_reported(tmp_path, serve, capsys):
    server = serve()
    run = a_run(tmp_path / "run")
    telemetry.after_run(run, CAPS, person=False)  # a script, or the studio before its notice: nobody saw anything
    assert capsys.readouterr().err == "" and telemetry.status()["notice_due"] and telemetry.waiting() == []
    telemetry.after_run(run, CAPS, person=True)
    said = capsys.readouterr().err
    assert "rushes telemetry off" in said and "rushes telemetry show" in said
    assert "deleted after 90 days" in said and "backups up to 30 days later" in said
    assert telemetry.waiting() == [] and server.hits == 0 and not telemetry.status()["notice_due"]
    telemetry.after_run(run, CAPS, person=True)
    assert capsys.readouterr().err == ""  # said once
    head, body = server.wait()[0]
    assert json.loads(body)["id"] == telemetry.status()["id"]


def test_an_older_version_or_a_new_list_of_fields_shows_the_notice_again(serve, monkeypatch):
    serve()
    telemetry.seen()
    assert not telemetry.status()["notice_due"]
    monkeypatch.setattr(telemetry, "NOTICE", telemetry.NOTICE + 1)
    assert telemetry.status()["notice_due"]


@pytest.mark.parametrize("name", ["DO_NOT_TRACK", *CI_NAMES])
def test_do_not_track_and_ci_keep_it_off(tmp_path, serve, monkeypatch, name, capsys):
    server = serve()
    telemetry.seen()
    monkeypatch.setenv(name, "1")
    telemetry.after_run(a_run(tmp_path / "run"), CAPS, person=True)
    telemetry.send_waiting()
    assert server.hits == 0 and telemetry.waiting() == [] and not telemetry.status()["sending"]
    assert name in telemetry.status()["why"]
    monkeypatch.setenv(name, "0" if name == "DO_NOT_TRACK" else "false")
    assert telemetry.status()["sending"]


def test_no_report_keeps_it_off_for_that_run(tmp_path, serve):
    server = serve()
    telemetry.seen()
    telemetry.after_run(a_run(tmp_path / "run"), CAPS, unreported=True, person=True)
    assert telemetry.waiting() == [] and server.hits == 0


def test_off_takes_effect_at_once_and_deletes_what_waits(tmp_path, serve, monkeypatch, capsys):
    server = serve()
    telemetry.seen()
    monkeypatch.setattr(telemetry, "_start_sender", lambda: None)
    telemetry.after_run(a_run(tmp_path / "run"), CAPS)
    assert len(telemetry.waiting()) == 1
    assert main(["telemetry", "off"]) == 0
    assert telemetry.waiting() == [] and telemetry.status()["id"] is None
    assert SECRET not in capsys.readouterr().out
    telemetry.after_run(a_run(tmp_path / "run"), CAPS)
    telemetry.send_waiting()
    assert telemetry.waiting() == [] and server.hits == 0
    assert not list(telemetry.folder().rglob("*.json*")) or json.loads(telemetry.choice_path().read_text())["enabled"] is False


def test_off_during_a_sending_stops_the_next_report(tmp_path, serve, monkeypatch):
    serve()
    telemetry.seen()
    monkeypatch.setattr(telemetry, "_start_sender", lambda: None)
    for _ in range(3):
        telemetry.after_run(a_run(tmp_path / "run"), CAPS)
    sent = []

    def post(url, body):
        sent.append(body)
        telemetry.choose(False)
        return True

    monkeypatch.setattr(telemetry, "_post", post)
    telemetry.send_waiting()
    assert len(sent) == 1 and telemetry.waiting() == []


def test_a_choice_that_cannot_be_read_means_off(tmp_path, serve):
    server = serve()
    telemetry.seen()
    telemetry.choice_path().write_text("{not json")
    telemetry.after_run(a_run(tmp_path / "run"), CAPS, person=True)
    assert server.hits == 0 and not telemetry.status()["sending"] and "read" in telemetry.status()["why"]
    telemetry.choose(True)
    assert telemetry.status()["enabled"]


def test_the_id_is_random_and_reset_makes_another(serve, monkeypatch, capsys):
    serve()
    telemetry.seen()
    first = telemetry.status()["id"]
    assert re.fullmatch("[0-9a-f]{32}", first)
    monkeypatch.setattr(telemetry, "_start_sender", lambda: None)
    assert main(["telemetry", "reset"]) == 0
    second = telemetry.status()["id"]
    assert second != first and re.fullmatch("[0-9a-f]{32}", second)
    telemetry.choose(False)
    telemetry.choose(True)
    assert telemetry.status()["id"] not in (first, second)  # off forgets it
    capsys.readouterr()
    telemetry.choose(False)
    assert main(["telemetry", "reset"]) == 0
    assert telemetry.status()["id"] is None and "replaced" not in capsys.readouterr().out


def test_show_prints_exactly_the_bytes_that_are_sent(tmp_path, serve, monkeypatch, capfdbinary):
    server = serve()
    telemetry.seen()
    start = telemetry._start_sender
    monkeypatch.setattr(telemetry, "_start_sender", lambda: None)
    telemetry.after_run(a_run(tmp_path / "run"), CAPS)
    assert main(["telemetry", "show"]) == 0
    shown = capfdbinary.readouterr().out
    start()
    head, body = server.wait()[0]
    assert shown == body
    senders_end(15)
    assert main(["telemetry", "show"]) == 0
    assert capfdbinary.readouterr().out == body  # sent: it stays to look at, until the next one
    names = {line.split(b":")[0].lower() for line in head.split(b"\r\n")[1:]}
    assert names == {b"host", b"content-type", b"content-length", b"user-agent", b"accept-encoding", b"connection"}
    assert b"user-agent: rushes\r\n" in head.lower() + b"\r\n"


def test_show_makes_the_report_of_a_run_folder_before_anything_is_collected(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr("rushes.hardware.detect", lambda **k: CAPS)
    take = tmp_path / "take"
    a_run(take / "_rushes" / "talking-head")
    assert main(["telemetry", "show", str(take)]) == 0
    got = capfd.readouterr()
    assert json.loads(got.out)["steps"] and "Nothing is sent" in got.err
    env, rc = call(["telemetry", "show", str(take)])
    assert rc == 0 and env["data"]["reports"] == [got.out] and env["data"]["kind"] == "example"
    env, rc = call(["telemetry", "show", str(tmp_path / "nowhere")])
    assert rc == 2
    assert not telemetry.folder().exists()


# ------------------------------------------------------------------------------------------------ servers that misbehave
BAD = {
    "hangs": {"answer": None},
    "drips": {"answer": b"HTTP/1.1 200 OK\r\nX: y\r\n", "drip": True},
    "garbage": {"answer": b"\x00\xff\x13 not http \r\n\r\n" * 50},
    "error": {"answer": b"HTTP/1.1 500 Oops\r\nContent-Length: 0\r\n\r\n"},
    "huge": {"answer": b"HTTP/1.1 200 OK\r\nContent-Length: 99999999999\r\n\r\n" + b"x" * 100_000},
}


@pytest.mark.parametrize("how", [*BAD, "refuses"])
def test_a_bad_server_costs_the_run_nothing_and_the_report_is_dropped(tmp_path, serve, monkeypatch, how):
    """The run hands the report over and goes on; the sender ends by itself, and nothing piles up."""
    server = serve(**BAD.get(how, {}))
    if how == "refuses":
        server.close()
    telemetry.seen()
    here = []
    monkeypatch.setattr(telemetry, "_SENDERS", [])
    monkeypatch.setattr(telemetry, "_post", lambda url, body: here.append(url))
    telemetry.after_run(a_run(tmp_path / "run"), CAPS)
    handed_over()
    assert here == [] and len(telemetry._SENDERS) == 1  # another process talks to the server, never the run itself
    assert senders_end(60), "the sender must end by itself"
    assert telemetry.waiting() == []


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_a_redirect_is_never_followed(serve, monkeypatch, code):
    other = Server()
    try:
        serve(f"HTTP/1.1 {code} Go\r\nLocation: {other.url}\r\nContent-Length: 0\r\n\r\n".encode())
        assert telemetry._post(telemetry.address(), b"{}") is False
        time.sleep(0.1)
        assert other.hits == 0
    finally:
        other.close()


def test_a_proxy_of_the_environment_is_not_used(serve, monkeypatch):
    server, proxy = serve(), Server()
    try:
        monkeypatch.setenv("http_proxy", proxy.url)
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        assert telemetry._post(telemetry.address(), b"{}") is True
        assert server.hits == 1 and proxy.hits == 0
    finally:
        proxy.close()


def test_what_waits_is_bounded_and_checked_again_before_it_goes(tmp_path, serve, monkeypatch):
    server = serve()
    telemetry.seen()
    monkeypatch.setattr(telemetry, "_start_sender", lambda: None)
    run = a_run(tmp_path / "run")
    for _ in range(telemetry.KEEP + 3):
        telemetry.after_run(run, CAPS)
    files = telemetry.waiting()
    assert len(files) == telemetry.KEEP
    changed = json.loads(files[0].read_bytes()) | {"note": HOSTILE[0]}
    files[0].write_text(json.dumps(changed))  # something else wrote into the folder
    files[1].write_bytes(b"x" * 1_000_000)
    old = time.time() - telemetry.KEEP_S - 60
    os.utime(files[2], (old, old))
    telemetry.send_waiting()
    assert telemetry.waiting() == []
    assert len(server.got) == telemetry.KEEP - 3 and not any(b"note" in b for _, b in server.got)


def test_a_failed_sending_ends_that_attempt(tmp_path, serve, monkeypatch):
    serve()
    telemetry.seen()
    monkeypatch.setattr(telemetry, "_start_sender", lambda: None)
    for _ in range(3):
        telemetry.after_run(a_run(tmp_path / "run"), CAPS)
    tried = []
    monkeypatch.setattr(telemetry, "_post", lambda url, body: bool(tried.append(1)))
    telemetry.send_waiting()
    assert len(tried) == 1 and len(telemetry.waiting()) == 2  # that one is dropped, the rest wait for the next run


def test_no_failure_of_a_report_reaches_the_run(tmp_path, serve, monkeypatch):
    serve()
    telemetry.seen()
    for name in ("build", "encode", "_keep", "_start_sender", "status", "why_off"):
        with monkeypatch.context() as m:
            m.setattr(telemetry, name, lambda *a, **k: 1 / 0)
            telemetry.after_run(a_run(tmp_path / "run"), CAPS, person=True)
    go, ended = threading.Event(), []

    def stuck(*a, **k):
        go.wait(60)
        ended.append(1)
        raise OSError

    with monkeypatch.context() as m:
        m.setattr(telemetry, "WAIT_S", 0.2)
        m.setattr(telemetry, "build", stuck)
        telemetry.after_run(a_run(tmp_path / "run"), CAPS)
        assert not ended  # the run went on while its report was still being made
        go.set()
        handed_over()


def test_the_sender_starts_without_the_whole_program():
    """The sender is a process of its own on every run's end: it loads neither the pipeline nor numpy."""
    code = (
        "import sys, rushes.telemetry; print([m for m in ('numpy', 'rushes.pipeline', 'cv2', 'rushes.cli') if m in sys.modules])"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"


# In the process that sends, nothing ends by the clock: it stays with a silent server for as long as the test needs.
PATIENT = """
import sys
if "rushes.telemetry" in sys.orig_argv:
    import threading, urllib.request
    threading.Timer.start = lambda self: None
    real = urllib.request.OpenerDirector.open
    urllib.request.OpenerDirector.open = lambda self, request, timeout: real(self, request, timeout=60)
"""


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("how", ["hangs", "refuses", "redirects"])
def test_the_command_ends_the_same_with_a_bad_server(tmp_path, serve, how):
    """`rushes run` itself, as a program, on a made-up clip: same exit code and output, and it does not wait."""
    redirect = b"HTTP/1.1 302 Go\r\nLocation: http://127.0.0.1:9/\r\nContent-Length: 0\r\n\r\n"
    server = serve(None if how == "hangs" else redirect)
    if how == "refuses":
        server.close()
    telemetry.seen()
    take = tmp_path / "take"
    take.mkdir()
    atomic_ffmpeg(
        take / "take.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2", "-shortest"
    )
    cmd = [sys.executable, "-m", "rushes", "run", str(take), "--hardware", "cpu", "--to", "ingest", "--json"]
    (tmp_path / "patient").mkdir()
    (tmp_path / "patient" / "sitecustomize.py").write_text(PATIENT)
    env = {**os.environ, "PYTHONPATH": str(tmp_path / "patient")}
    for extra in ({"DO_NOT_TRACK": "1"}, {}):
        r = subprocess.run([*cmd, "--force"], capture_output=True, env={**env, **extra}, timeout=120)
        assert r.returncode == 0 and json.loads(r.stdout)["ok"], r.stderr.decode()[-800:]
    if how != "refuses":
        assert len(server.wait(seconds=60)) == 1
    if how == "hangs":  # the command has ended, and the report is still under way
        server.held[0].setblocking(False)
        with pytest.raises(BlockingIOError):
            server.held[0].recv(1)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_run_command_shows_the_notice_then_reports_and_no_report_does_not(tmp_path, serve, monkeypatch, capsys):
    serve()
    made = []
    monkeypatch.setattr(telemetry, "_start_sender", lambda: made.append(1))
    take = tmp_path / "take"
    take.mkdir()
    atomic_ffmpeg(
        take / "take.mp4", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2", "-shortest"
    )
    cmd = ["run", str(take), "--hardware", "cpu", "--to", "ingest", "--force"]
    assert main(cmd) == 0  # nobody reads this terminal: no notice, no report
    assert telemetry.status()["notice_due"] and "telemetry off" not in capsys.readouterr().err
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert main(cmd) == 0
    assert "Nothing was sent about this run" in capsys.readouterr().err and not made and not telemetry.waiting()
    assert main([*cmd, "--no-report"]) == 0 and not made
    assert main(cmd) == 0 and len(made) == 1
    doc = json.loads(telemetry.waiting()[0].read_bytes())
    assert [r["step"] for r in doc["steps"]] == ["ingest"] and doc["footage"]["length"] == "under-1-min"
    assert "telemetry off" not in capsys.readouterr().err  # the notice comes once


# ------------------------------------------------------------------------------------------------ setup and the studio
def test_the_terminal_setup_asks_only_when_reports_are_collected(serve, monkeypatch, capsys):
    from rushes import firstrun

    monkeypatch.setattr(firstrun, "STEPS", (("One", lambda ask: None), ("Footage", firstrun._footage)))
    firstrun.run(lambda text: pytest.fail("asked about reports that nobody collects"))
    assert "Usage reports" not in capsys.readouterr().out
    serve()
    firstrun.run(lambda text: "s")
    assert telemetry.status()["notice_due"]  # skipped: nothing is decided and nothing is sent
    firstrun.run(lambda text: "")
    assert not telemetry.status()["notice_due"] and telemetry.status()["enabled"]
    firstrun.run(lambda text: "no")
    assert not telemetry.status()["enabled"] and telemetry.status()["id"] is None


def test_every_place_says_how_long_a_report_really_lasts():
    """90 days, and the backups of the database after that: "deleted after 90 days" alone would not be true."""
    for place in ("src/rushes/telemetry.py", "ui/src/components/UsageReports.svelte", "docs/reference/telemetry.md"):
        text = " ".join((ROOT / place).read_text(encoding="utf-8").split())
        assert re.search(r"[Dd]eleted after 90 days, and from backups up to 30 days later", text), place
    page = " ".join((ROOT / "docs" / "reference" / "telemetry.md").read_text(encoding="utf-8").split())
    assert "Cloudflare" in page and "sees the network address" in page  # who sees the address, by name


def test_the_page_lists_every_field_with_its_reason():
    page = (ROOT / "docs" / "reference" / "telemetry.md").read_text(encoding="utf-8")
    assert "not switched on yet" in page
    rows = dict(re.findall(r"^\| `([^`]+)` \| ([^|]+) \|", page, re.M))
    wanted = {p.replace("[]", ""): n["description"] for p, n in leaves(telemetry.schema()) if p and n.get("type") != "object"}
    for path, node in leaves(telemetry.schema()):  # a list's own question, not its items'
        if node.get("type") == "array":
            wanted[path.replace("[]", "")] = node["description"]
    assert {k: v.strip() for k, v in rows.items() if k in wanted} == wanted
    assert set(rows) == set(wanted)


def test_the_studio_reads_and_decides_the_same(tmp_path, serve, monkeypatch):
    pytest.importorskip("starlette")
    from .test_serve_api import AUTH, make_client

    monkeypatch.setattr("rushes.hardware.detect", lambda **k: CAPS)
    client = make_client(tmp_path)

    def post(body):
        return client.post("/api/telemetry", json=body, headers=AUTH)

    got = client.get("/api/telemetry", headers=AUTH).json()["data"]
    assert got == call(["telemetry", "status"])[0]["data"] and not got["collecting"] and not got["notice_due"]
    assert post({"seen": True}).json()["data"]["id"] is None and not telemetry.folder().exists()
    serve()
    assert client.get("/api/telemetry", headers=AUTH).json()["data"]["notice_due"]
    on = post({"seen": True}).json()["data"]
    assert on["sending"] and not on["notice_due"]
    assert post({"reset": True}).json()["data"]["id"] not in (None, on["id"])
    report = client.get("/api/telemetry/report", headers=AUTH).json()["data"]
    assert report["kind"] == "example" and telemetry.encode(json.loads(report["reports"][0])) == report["reports"][0].encode()
    off = post({"enabled": False}).json()["data"]
    assert not off["enabled"] and off["id"] is None
    for bad in ({"enabled": "no"}, {"url": "http://127.0.0.1/"}, {"seen": 1}):
        assert post(bad).status_code == 400
    assert client.post("/api/telemetry", json={"enabled": True}).status_code == 401
