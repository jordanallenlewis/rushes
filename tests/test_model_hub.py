"""The Hub is a source of data, never a source of engine selection or executable code."""

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from rushes import model_choices, model_devices, model_hub, model_tests, models, profiles
from rushes.serve.hub_models import HubModels, Refused

from .test_model_advice import GIB, device

REPO = "publisher/face"
REV = "1" * 40
NAME = "face_detection_yunet_2023mar.onnx"
PAYLOAD = b"tiny test graph"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.setenv("HF_TOKEN", "must-never-travel")
    registry = models.load()
    entry = next(e for e in registry if e["id"] == "yunet")
    entry["files"][0].update(size=len(PAYLOAD), sha256=hashlib.sha256(PAYLOAD).hexdigest())
    monkeypatch.setattr(models, "load", lambda: registry)
    info = dict(
        id=REPO,
        sha=REV,
        tags=["license:mit"],
        pipeline_tag="object-detection",
        gated=False,
        siblings=[dict(rfilename=NAME, size=len(PAYLOAD), lfs=dict(sha256=entry["files"][0]["sha256"]))],
    )
    seen = []
    h = SimpleNamespace(info=info, seen=seen, access=200, data=PAYLOAD, tested=[], oauth=None, files=[])

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            h.oauth(self)

        def do_GET(self):
            path = urlsplit(self.path).path
            bearer = self.headers.get("Authorization")
            seen.append((self.path, bearer))
            code = 200
            if path == "/api/models":
                data = json.dumps([{"id": REPO}]).encode()
            elif path.endswith("/auth-check"):
                code, data = h.access, b"{}"
            elif path.startswith("/api/models/"):
                data = json.dumps(info).encode()
            elif path.startswith(f"/{REPO}/resolve/{REV}/"):
                h.files.append(path)
                data = h.data
                if getattr(h, "redirect", False):
                    self.send_response(302)
                    self.send_header("Location", "/storage/fixture")
                    self.end_headers()
                    return
            elif path == "/storage/fixture":
                data = h.data
            else:
                data, code = b"", 404
            self.send_response(code)
            if path == "/api/models":
                self.send_header("Link", '</api/models?cursor=next>; rel="next"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    monkeypatch.setattr(model_hub, "SITE", f"http://127.0.0.1:{server.server_port}")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(model_devices, "readings", lambda _: [device()])
    monkeypatch.setattr(model_tests, "check", lambda m, *a, **kw: h.tested.append(models.model_path(m.model).read_bytes()))
    try:
        yield h
    finally:
        server.shutdown()
        server.server_close()


def offer():
    profile = profiles.load("base")
    result = model_hub.search(profile, [device()], "face", REPO)["results"][0]
    return dict(action="install", computer="local", **{k: result[k] for k in ("repo", "revision", "approval", "model", "job")})


def finished(studio):
    for _ in range(300):
        row = studio.task.view()
        if not row["active"]:
            return row
        time.sleep(0.01)
    pytest.fail("The test took too long.")


def test_anonymous_page_and_exact_search(hub):
    profile = profiles.load("base")
    page = model_hub.search(profile, [device()], "face", "@publisher", "again")
    assert page["cursor"] == "next"
    assert parse_qs(urlsplit(hub.seen[0][0]).query) == dict(
        author=["publisher"], filter=["onnx"], limit=["10"], pipeline_tag=["object-detection"], cursor=["again"]
    )
    row = page["results"][0]
    assert (row["author"], row["exporter"], row["licence"], row["revision"]) == ("OpenCV", "publisher", "MIT", REV)
    assert row["targets"][0]["mark"] == "Should fit, not tested"
    assert not model_hub.search(profile, [device(free=1)], "face", "face")["results"]
    bad = model_hub.search(profile, [device(free=1)], "face", REPO)["results"][0]["targets"][0]
    assert not bad["can_install"] and "memory" in bad["reason"]
    assert not any(a for _, a in hub.seen) and not hub.files


def test_fit_only_on_the_paired_computer(hub):
    profile = profiles.load("base", overrides=["matte.enabled=true"])
    m = next(m for m in model_choices.catalogue() if m.model == "birefnet-portrait")
    entry = models._entry(m.model, None)
    hub.info.update(
        pipeline_tag="image-segmentation",
        siblings=[dict(rfilename="portrait.onnx", size=m.size, lfs={"sha256": entry["files"][0]["sha256"]})],
    )
    peer = device("desk", hub_models=True)
    row = model_hub.search(profile, [device(free=GIB), peer], "matte", "portrait")["results"][0]
    assert [t["can_install"] for t in row["targets"]] == [False, True]
    assert row["targets"][1]["graphics"] == 9 * GIB
    pending = device("pending", online=False, checking=True)
    target = model_hub.search(profile, [peer, pending], "matte", "portrait")["results"][0]["targets"][1]
    assert not target["can_install"] and target["mark"] == "Not known yet" and "offline" not in target["reason"]
    peer["hub_models"] = False
    assert not model_hub.search(profile, [peer], "matte", "portrait")["results"]


@pytest.mark.parametrize(
    "change,reason",
    [
        (dict(pipeline_tag="text-generation"), "architecture"),
        (dict(config={"architectures": ["Unknown"]}), "architecture"),
        (dict(config={"auto_map": {"AutoModel": "remote"}}), "code"),
        (dict(tags=[]), "licence"),
        (dict(cardData={"license": "other"}), "licence"),
        (dict(sha="main"), "pinned"),
        (dict(siblings=[{"rfilename": "weights.pkl"}]), "pickle"),
        (dict(siblings=[{"rfilename": NAME, "size": len(PAYLOAD)}]), "hash"),
    ],
)
def test_clear_refusals(hub, change, reason):
    hub.info.update(change)
    result = model_hub.search(profiles.load("base"), [device()], "face", REPO)
    assert not result["results"] and reason in result["message"]
    assert not hub.files


def test_approved_files_only_and_trial_before_use(hub):
    studio = HubModels()
    action = offer()
    profile = profiles.load("base")
    for change in [dict(approval="other"), dict(revision="2" * 40), dict(model="other"), dict(repo="bad/../id")]:
        with pytest.raises(Refused):
            studio.answer(profile, action | change)
    assert not hub.files
    studio.answer(profile, action)
    assert finished(studio)["state"] == "passed"
    assert hub.tested == [PAYLOAD] and hub.files == [f"/{REPO}/resolve/{REV}/{NAME}"]
    assert not model_choices.path().exists()
    assert not any(a for _, a in hub.seen)


def test_corruption_and_failed_trial_preserve_old_choice(hub, monkeypatch):
    old = next(m for m in model_choices.catalogue() if m.model == "mediapipe-face-detector")
    model_choices.save("face", old, "local")
    studio = HubModels()
    profile = profiles.load("base")
    hub.data = b"x" * len(PAYLOAD)
    studio.answer(profile, offer())
    result = finished(studio)
    assert result["state"] == "failed" and not hub.tested
    hub.data = PAYLOAD
    monkeypatch.setattr(model_tests, "check", lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("private")))
    studio.answer(profile, dict(action="retry", id=result["id"]))
    assert finished(studio)["state"] == "failed" and "private" not in str(finished(studio))
    assert model_choices.read()["choices"]["face"] == old.choice("local")


def test_git_helper_needs_both_checks_even_on_reuse(hub):
    entry = models._entry("yunet", None)
    file = entry["files"][0]
    entry["files"].append(dict(file, name="labels.json"))
    blob = hashlib.sha1(f"blob {len(PAYLOAD)}\0".encode() + PAYLOAD, usedforsecurity=False).hexdigest()
    helper = dict(rfilename="labels.json", size=len(PAYLOAD), blobId="0" * 40)
    hub.info["siblings"].append(helper)
    studio = HubModels()
    profile = profiles.load("base")
    studio.answer(profile, offer())
    assert finished(studio)["state"] == "failed" and not hub.tested
    assert not (models.models_dir() / "yunet" / NAME).exists()
    helper["blobId"] = blob
    export = model_hub.inspect("face", REPO)
    models.fetch("yunet", registry=[export.entry()])
    helper["blobId"] = "0" * 40
    studio.answer(profile, offer())
    assert finished(studio)["state"] == "failed" and not hub.tested


def test_only_local_studio_asks_the_hub(hub, tmp_path):
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from .test_serve_api import AUTH, make_client

    path = "/api/local-models/hub"
    body = dict(action="search", job="face", query=REPO)
    client = make_client(tmp_path)
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json=body, headers={**AUTH, "X-Forwarded-For": "192.0.2.1"}).status_code == 403
    assert not hub.seen
    reply = client.post(path, json=body, headers=AUTH)
    assert reply.status_code == 200 and reply.json()["data"]["results"][0]["repo"] == REPO


def test_reviewed_depth_export_selects_only_the_pinned_graph(hub):
    entry = models._entry("video-depth-anything-small-onnx", None)
    file = entry["files"][0]
    repo = "looplj/video-depth-anything-small-onnx"
    hub.info.update(
        id=repo,
        sha=entry["pinned_version"],
        tags=["license:apache-2.0"],
        pipeline_tag="depth-estimation",
        siblings=[dict(rfilename="export.py"), dict(rfilename=file["name"], size=file["size"], lfs={"sha256": file["sha256"]})],
    )
    export = model_hub.inspect("depth", repo)
    assert export.reviewed and [f["name"] for f in export.entry()["files"]] == [file["name"]]
    hub.info["sha"] = REV
    with pytest.raises(Refused, match="code"):
        model_hub.inspect("depth", repo)


def test_hidden_gated_details_require_an_exact_pin_then_full_confirmation(hub):
    entry = models._entry("video-depth-anything-small-onnx", None)
    file = entry["files"][0]
    repo = "looplj/video-depth-anything-small-onnx"
    graph = {"rfilename": file["name"]}
    hub.info.update(
        id=repo,
        sha=entry["pinned_version"],
        tags=["license:apache-2.0"],
        pipeline_tag="depth-estimation",
        gated="manual",
        siblings=[graph],
    )
    preview = model_hub.inspect("depth", repo)
    assert preview.gated and preview.reviewed
    with pytest.raises(Refused, match="hashes"):
        model_hub.inspect("depth", repo, preview.revision, token="fixture-access")
    hub.info["sha"] = REV
    with pytest.raises(Refused, match="hashes"):
        model_hub.inspect("depth", repo)
    hub.info["sha"] = preview.revision
    graph.update(size=file["size"], lfs={"sha256": file["sha256"]})
    assert model_hub.inspect("depth", repo, preview.revision, token="fixture-access") == preview
    assert not hub.files
