"""The destination reviews and fetches the model itself. A sender cannot approve, supply a URL or sign in for it."""

import hashlib
import threading
import time
from types import SimpleNamespace

import pytest

from rushes import (
    hf_access,
    lan,
    model_choices,
    model_devices,
    model_hub,
    model_tests,
    models,
    paired_hub,
    profiles,
    readiness,
    worker,
    workers,
)
from rushes.engines import remote
from rushes.engines.ports import EngineError
from rushes.model_devices import readings
from rushes.serve.hub_models import HubModels, answer

from .test_hf_oauth import issuer as issuer
from .test_model_advice import device
from .test_model_hub import PAYLOAD, REPO, REV
from .test_model_hub import hub as hub

REFERENCE = dict(job="depth", repo=REPO, revision=REV, model="video-depth-anything-small-onnx")
PROGRESS = dict(id="b" * 16, state="review", done=0, size=12)
ENGINE = "depth/vda-small"


@pytest.fixture(autouse=True)
def studio(monkeypatch):
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.delenv(remote.SERVING_ENV, raising=False)


def test_only_a_public_reference_crosses_the_pair(monkeypatch):
    peer = dict(url="https://paired", token="pair", pin="test")
    sent = []

    def post(url, path, body, pin, token):
        assert url == "https://checked" and path == "/v1/hub-model"
        assert pin == peer["pin"] and token == peer["token"]
        sent.append(body)
        return PROGRESS

    monkeypatch.setattr(workers, "find", lambda key: peer if key == "desktop" else None)
    monkeypatch.setattr(workers, "_checked", lambda url: ["https://checked"] if url == peer["url"] else [])
    monkeypatch.setattr(workers, "_post", post)
    assert paired_hub.post("desktop", REFERENCE) == PROGRESS
    status = dict(action="status", id=PROGRESS["id"])
    assert paired_hub.post("desktop", status) == PROGRESS
    for fields in (
        {"token": "private"},
        {"url": "https://paired"},
        {"approval": "yes"},
        {"revision": "main"},
        {"job": "speech"},
        {"model": "other"},
        {"repo": "team/hf_private"},
        {"repo": "team/../file"},
    ):
        with pytest.raises(workers.PairError):
            paired_hub.post("desktop", REFERENCE | fields)
    with pytest.raises(workers.PairError):
        paired_hub.post("desktop", status | {"action": "allow"})
    for key, value in (("sharing", False), ("pin", ""), ("token", ""), ("url", "http://paired")):
        with monkeypatch.context() as mp:
            mp.setitem(peer, key, value)
            with pytest.raises(workers.PairError):
                paired_hub.post("desktop", REFERENCE)
    for key in ("env", "local", "unknown"):
        with pytest.raises(workers.PairError):
            paired_hub.post(key, REFERENCE)
    for flag in ("RUSHES_AGENT_GUARD", remote.SERVING_ENV):
        with monkeypatch.context() as mp:
            mp.setenv(flag, "1")
            with pytest.raises(workers.PairError):
                paired_hub.post("desktop", REFERENCE)
    assert sent == [REFERENCE, status]
    for change in (dict(url="private"), dict(state="private"), dict(size=-1), dict(done=True), dict(id="f" * 16)):
        with pytest.raises(ValueError):
            paired_hub.reply(status, PROGRESS | change)


def test_device_confirmation():
    action = dict(action="device", id=PROGRESS["id"])
    assert paired_hub.request(action) == action
    with pytest.raises(ValueError):
        paired_hub.request(dict(action, device_code="private"))
    signin = dict(PROGRESS, state="signin", browser=False)
    assert paired_hub.reply(action, signin) == signin
    with pytest.raises(ValueError):
        paired_hub.reply(action, dict(signin, browser="yes"))
    display = dict(PROGRESS, state="device", user_code="K9T2-V6HT", verification_uri="https://huggingface.co/oauth/device")
    assert paired_hub.reply(action, display) == display
    for change in (
        dict(device_code="private"),
        dict(verification_uri="https://huggingface.co/device"),
        dict(verification_uri=paired_hub.VERIFY + "?next=other"),
        dict(user_code="ABC"),
        dict(user_code="A-BC"),
        dict(user_code="A" * 13),
        dict(user_code="K9-T2-V6HT"),
        dict(user_code="private"),
        dict(user_code="A0B1/C2D3"),
        dict(state="checking"),
    ):
        with pytest.raises(ValueError):
            paired_hub.reply(action, display | change)


@pytest.fixture
def shared(monkeypatch, tmp_path):
    pytest.importorskip("cryptography")
    pem, pin, _ = lan.ensure_cert(tmp_path / "keys")
    pairing = SimpleNamespace(
        check=lambda bearer: bearer if bearer in ("sender", "other") else None,
        unknown=lambda _: True,
        pairs=lambda: [{"id": "sender"}, {"id": "other"}],
    )
    w = worker.Worker(token="test-worker-placeholder", root=tmp_path / "worker", engines=[ENGINE], pairing=pairing, lan_only=True)
    eng = w.engines()[ENGINE]
    offered = {ENGINE: {"version": eng.manifest.version, "backends": ["cuda"]}}
    w._whole = dict(engines=offered, device_memory_gb={"cuda": 16}, checking=[], machine="worker")
    w._probed = time.monotonic(), w._whole
    srv = worker.make_server(w, "127.0.0.1", 0, lan.server_context(pem))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    peer = dict(url=f"https://127.0.0.1:{srv.server_port}", token="sender", pin=pin, sharing=True)
    monkeypatch.setattr(workers, "find", lambda key: peer if key == "desktop" else None)
    try:
        yield w, peer
    finally:
        srv.shutdown()
        srv.server_close()
        w.close()


def test_paired_tls_route(shared, monkeypatch):
    w, peer = shared
    seen = []

    def work(pid, body):
        seen.append((pid, body))
        if body != REFERENCE:
            raise ValueError("private")
        return PROGRESS

    monkeypatch.setattr(w.model_hub, "paired", work)
    client = remote.Client(remote.RemoteConfig(peer["url"], peer["token"], worker_id="desktop", pin=peer["pin"]))
    assert "hub_models" not in client.live_health()
    assert client.model_health()["hub_models"]
    assert paired_hub.post("desktop", REFERENCE) == PROGRESS
    for token, data in ((w.token, REFERENCE), ("", REFERENCE), ("sender", dict(REFERENCE, approval="yes"))):
        with pytest.raises(workers.PairError):
            workers._post(peer["url"], paired_hub.PATH, data, peer["pin"], token)
    assert seen == [("sender", REFERENCE)]
    with pytest.raises(workers.PairError) as exc:
        workers._post(peer["url"], paired_hub.PATH, dict(id=PROGRESS["id"], action="status"), peer["pin"], "sender")
    assert "private" not in str(exc.value)


@pytest.fixture
def mock_hub(hub, shared, monkeypatch):
    """A worker-capable job on the loopback Hub, with the receiver's real TLS health response."""
    _, peer = shared
    f = models._entry(REFERENCE["model"], None)["files"][0]
    f.update(size=len(PAYLOAD), sha256=hashlib.sha256(PAYLOAD).hexdigest())
    hub.info.update(
        pipeline_tag="depth-estimation",
        tags=["license:apache-2.0"],
        siblings=[dict(rfilename="depth.onnx", size=len(PAYLOAD), lfs=dict(sha256=f["sha256"]))],
    )

    def reading(offered):
        return device("desktop", at=int(time.time()), engines={ENGINE: offered[ENGINE]["backends"]})

    cfg = remote.RemoteConfig(peer["url"], peer["token"], worker_id="desktop", pin=peer["pin"])
    monkeypatch.setattr(remote, "configs_from_env", lambda *a, **kw: [cfg])
    monkeypatch.setattr(model_devices, "worker_reading", reading)
    monkeypatch.setattr(model_devices, "local", lambda _: dict(at=int(time.time()), engines={}, installed={}, cards={}))
    monkeypatch.setattr(model_devices, "readings", readings)
    return hub


def test_review_belongs_to_one_pair_and_expires(shared, mock_hub):
    w, _ = shared
    task = paired_hub.post("desktop", REFERENCE)
    assert task == paired_hub.post("desktop", REFERENCE)
    assert w.model_hub.owners() == {"sender"}
    with pytest.raises(model_hub.Refused):
        w.model_hub.paired("other", {"id": task["id"], "action": "cancel"})
    w.model_hub.task.expires = 0
    assert not w.model_hub.owners()
    assert paired_hub.post("desktop", {"id": task["id"], "action": "status"})["state"] == "cancelled"
    task = paired_hub.post("desktop", REFERENCE)
    w.cancel_pair("sender", "removed")
    assert w.model_hub.task.state == "cancelled" and not w.model_hub.owners()
    assert not mock_hub.files


def test_download_needs_separate_approval_and_runs_a_sample(shared, mock_hub, monkeypatch):
    w, _ = shared
    data, downloads = PAYLOAD, mock_hub.files
    m = next(m for m in model_choices.catalogue() if m.job == "depth")
    testing, finish = threading.Event(), threading.Event()

    def check(model, d, backend, *, timed, cancel):
        assert models.model_path(model.model).read_bytes() == data
        assert model == m and d["id"] == "local" and backend == "cuda"
        assert not timed and not cancel.is_set()
        testing.set()
        assert finish.wait(5)

    monkeypatch.setattr(model_tests, "check", check)
    w.preparation.automatic = True
    profile = profiles.load("base", overrides=["bokeh.enabled=true", "depth.engine=depth/vda-small"])
    src, dst = HubModels(), w.model_hub
    initial = model_choices.read()
    result = src.answer(profile, dict(action="search", job=m.job, query=REFERENCE["repo"]))["results"][0]
    sent = src.answer(profile, dict(REFERENCE, action="install", computer="desktop", approval=result["approval"]))
    assert sent["state"] == "waiting" and not downloads
    review = dst.answer(profile, {"action": "status"})
    assert review["state"] == "review" and review["review"]["files"] == result["files"]
    allow = dict(action="allow", id=review["id"], approval=review["review"]["approval"])
    with pytest.raises(model_hub.Refused):
        dst.answer(profile, dict(allow, approval="stale"))
    with monkeypatch.context() as mp:
        mp.setattr(w.trials, "busy", lambda: True)
        with pytest.raises(model_hub.Refused, match="busy"):
            dst.answer(profile, allow)
    assert not downloads
    dst.answer(profile, allow)
    try:
        assert testing.wait(5), dst.answer(profile, {"action": "status"})
        assert src.answer(profile, {"action": "status"})["state"] == "testing"
        assert w.health()["busy"]
        with pytest.raises(EngineError, match="Installing"):
            w._start_job(dict(job="1" * 32, lease_s=15))
        with pytest.raises(ValueError, match="busy"):
            w.trials.answer(
                "sender", dict(id="2" * 32, model=m.model, revision=m.revision, job=m.job, backend="cuda", timed=False)
            )
        prep = readiness.Preparation(w)
        prep.job = {"pair": "sender"}
        with pytest.raises(readiness.Busy):
            prep._check()
    finally:
        finish.set()
    for _ in range(200):
        if not dst.busy():
            break
        time.sleep(0.01)
    status = src.answer(profile, {"action": "status"})
    assert status["state"] == "passed" and status["done"] == len(data)
    assert answer(HubModels(), SimpleNamespace(worker=w), "base", [], {"action": "status"})["state"] == "passed"
    assert downloads == [f"/{REPO}/resolve/{REV}/depth.onnx"]
    assert not any(a for _, a in mock_hub.seen)
    assert model_choices.read() == initial
    assert w.health()["engines"][ENGINE]["model_digests"][m.model] == [m.revision, m.revision]


def _status(src, profile, state):
    for _ in range(100):
        row = src.answer(profile, {"action": "status"})
        if row["state"] == state:
            return row
        time.sleep(0.025)
    pytest.fail(f"Expected {state}, last state was {row['state']}")


@pytest.mark.parametrize("browser", [False, True])
def test_gated_install_signs_in_on_the_destination_only(shared, mock_hub, issuer, monkeypatch, capsys, fake_store, browser):
    w, peer = shared
    sent = []
    post = workers._post

    def capture(url, path, body, pin, token):
        assert token == peer["token"]
        result = post(url, path, body, pin, token)
        sent.append((body, result))
        return result

    monkeypatch.setattr(workers, "_post", capture)
    if not browser:
        monkeypatch.setattr(hf_access, "CLIENT_ID", "")
    grant = dict(
        device_code="mock-device-secret", user_code="K9T2-V6HT", verification_uri=paired_hub.VERIFY, interval=1, expires_in=50
    )
    issuer.answers.append(grant)
    profile = profiles.load("base", overrides=["bokeh.enabled=true", "depth.engine=depth/vda-small"])
    src, dst = HubModels(), w.model_hub
    review = src.answer(profile, dict(action="search", job="depth", query=REPO))["results"][0]
    started = src.answer(profile, dict(REFERENCE, action="install", computer="desktop", approval=review["approval"]))
    assert started["state"] == "waiting"
    action = dict(id=started["id"], action="device")
    with pytest.raises(workers.PairError):
        paired_hub.post("desktop", action)
    assert not issuer.posts
    decision = dst.answer(profile, dict(action="status"))
    dst.answer(profile, dict(id=started["id"], action="allow", approval=decision["review"]["approval"]))
    assert _status(src, profile, "signin")["browser"] is browser
    with pytest.raises(model_hub.Refused):
        src.answer(profile, dict(id=started["id"], action="token", token="local-only", save=False))
    if browser:
        src.answer(profile, action)
        display = _status(src, profile, "device")
        assert display["user_code"] == grant["user_code"] and display["verification_uri"] == paired_hub.VERIFY
    else:
        with pytest.raises(model_hub.Refused):
            src.answer(profile, action)
        with pytest.raises(workers.PairError):
            paired_hub.post("desktop", action)
        display = dst.answer(profile, dict(id=started["id"], action="token", token=issuer.grant["access_token"], save=False))
    done = _status(src, profile, "passed")
    assert done["done"] == len(PAYLOAD)
    assert [path for path, _ in issuer.posts][:2] == (["/oauth/device", "/oauth/token"] if browser else [])
    assert issuer.files == [f"/{REPO}/resolve/{REV}/depth.onnx"] and issuer.tested == [PAYLOAD]
    assert any(a == "Bearer " + issuer.grant["access_token"] for path, a in issuer.seen if path in issuer.files)
    assert sent[0][0] == REFERENCE and all(set(body) == {"id", "action"} for body, _ in sent[1:])
    exposed = str((sent, display, done, capsys.readouterr()))
    for private in (grant["device_code"], issuer.grant["access_token"], issuer.grant["refresh_token"], "local-only"):
        assert private not in exposed
    assert not hf_access.saved() and not fake_store
