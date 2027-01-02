"""A temporary signing key, an offline publisher and tiny files in place of models. No real weights are loaded."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import urllib.request
import zipfile
from copy import deepcopy
from types import SimpleNamespace

import pytest

from rushes import __version__, cli, deps, models, newest, plugin_inventory, plugin_render, tools, updates, util, versions
from rushes import update_catalogue as catalogue
from rushes.contract import RushesError

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PLUGIN = "graphics/cinetic"
MODEL = "model/yunet"
URL = "/api/updates/catalogue"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file(name, data):
    return {"name": name, "size": len(data), "sha256": sha(data), "url": "https://example.org/" + name}


@pytest.fixture
def hub(monkeypatch, tmp_path):
    key = Ed25519PrivateKey.generate()
    key_id = b"test-key"
    monkeypatch.setattr(catalogue, "PUBLIC_KEY", base64.b64encode(b"Ed" + key_id + key.public_key().public_bytes_raw()).decode())
    clock = SimpleNamespace(now=1_800_000_000)
    monkeypatch.setattr(catalogue, "time", SimpleNamespace(time=lambda: clock.now))
    monkeypatch.setattr(newest, "testing", lambda: False)
    monkeypatch.setattr(newest, "_path", lambda: tmp_path / "prefs.json")
    monkeypatch.setattr(newest, "method", lambda: "pip")
    monkeypatch.setattr(tools, "_platform", lambda: "linux-x64")
    monkeypatch.setattr(plugin_inventory, "_why", lambda *_: "")
    monkeypatch.setattr(plugin_inventory, "_helpers", lambda *_: {"python": "test"})
    monkeypatch.setattr(plugin_inventory, "_personal", lambda _: False)
    calls = []
    payloads = {}

    def sign(serial=1, releases=None, **extra):
        doc = {
            "schema": "rushes.catalogue/1",
            "serial": serial,
            "expires": clock.now + 3 * 86400,
            "releases": releases or [],
            "withdrawn": [],
            **extra,
        }
        packet = b"ED" + key_id + key.sign(hashlib.blake2b(catalogue.canonical(doc)).digest())
        payloads[catalogue.URL] = {"catalogue": doc, "signature": base64.b64encode(packet).decode()}
        return payloads[catalogue.URL]

    class Publisher:
        def open(self, req, timeout):
            calls.append(req.full_url)
            assert req.data is None and req.get_method() == "GET" and timeout > 0
            if req.full_url == catalogue.URL:
                assert "?" not in req.full_url and req.headers == {"User-agent": "rushes", "Accept": "application/json"}
                if not payloads.get(req.full_url):
                    raise OSError
                return io.BytesIO(json.dumps(payloads[req.full_url]).encode())
            return io.BytesIO(payloads[req.full_url])

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: Publisher())
    return SimpleNamespace(sign=sign, clock=clock, calls=calls, payloads=payloads)


def test_signed_history(hub):
    before = hub.sign(3)
    catalogue.check()
    assert catalogue.trusted(catalogue.saved()) == before["catalogue"]
    for bad in (
        hub.sign(2),
        hub.sign(3, expires=hub.clock.now + 100),
        hub.sign(4, expires=hub.clock.now),
        hub.sign(4, withdrawn=[{"id": "bad"}]),
        {**before, "signature": "bad"},
        {**before, "catalogue": dict(before["catalogue"], serial=5)},
    ):
        hub.payloads[catalogue.URL] = bad
        catalogue.check()
        record = catalogue.saved()
        assert record["verified"] == before and record["why"]
    hub.sign(4)
    catalogue.check()
    assert catalogue.saved()["serial"] == 4 and not catalogue.saved()["why"]


def test_schedule(hub, monkeypatch, tmp_path):
    assert not updates.state()["checked"] and not hub.calls
    assert catalogue.automatic()
    newest.set_auto(False)
    catalogue.check(auto=True)
    assert not hub.calls
    newest.set_auto(True)
    catalogue.check(auto=True, offline=True)
    catalogue.check(auto=True, metered=True)
    assert not hub.calls
    catalogue.check(auto=True)  # no response
    assert hub.calls == [catalogue.URL] and not updates.state()["checked"]
    hub.sign()
    hub.clock.now += 86399
    catalogue.check(auto=True)
    assert len(hub.calls) == 1
    hub.clock.now += 1
    catalogue.check(auto=True)
    assert len(hub.calls) == 2 and updates.state()["checked"] == hub.clock.now
    hub.clock.now += 86401
    newest.set_auto(False)
    catalogue.check(auto=True)
    assert len(hub.calls) == 2
    catalogue.check()
    assert len(hub.calls) == 3
    hub.clock.now += 86400
    monkeypatch.setenv("RUSHES_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    util.jsave(tmp_path / "desktop.json", {"auto_update": False})
    newest.set_auto(True)
    catalogue.check(auto=True)
    assert len(hub.calls) == 3


@pytest.fixture
def installed(hub, monkeypatch):
    # A previously tested installation in the original (pre-catalogue) layout.
    root = plugin_inventory.managed_dir(PLUGIN)
    original = plugin_inventory.plugin(PLUGIN)
    (root / "scripts").mkdir(parents=True)
    for key in original["files"]:
        (root / "scripts" / key).write_bytes(b"old")
        original["files"][key] = sha(b"old")
    get = plugin_inventory.plugin
    monkeypatch.setattr(plugin_inventory, "plugin", lambda eid: deepcopy(original) if eid == PLUGIN else get(eid))
    monkeypatch.setattr(plugin_inventory, "catalogue", lambda: [deepcopy(original)])
    plugin_inventory.record_test(PLUGIN, root / "scripts/kinetic.py")

    def sample(eid, req, scratch):
        assert req.template.name == "clean" and eid == PLUGIN
        path = scratch / "clip.mov"
        path.write_bytes(b"real sample replaced by fixture")
        return path

    monkeypatch.setattr(plugin_render, "sample", sample)
    raw = io.BytesIO()
    files = {"scripts/kinetic.py": b"new", "scripts/lettering.py": b"drawing", "LICENSE": b"MIT"}
    with zipfile.ZipFile(raw, "w") as archive:
        for k, data in files.items():
            archive.writestr(k, data)
    package = file("plugin.zip", raw.getvalue())
    hub.payloads[package["url"]] = raw.getvalue()
    common = {"system": "linux-x64", "rushes": __version__, "notes": "Improved edges."}
    plug = {
        **common,
        "id": PLUGIN,
        "from": original["version"],
        "version": "3.1.0",
        "files": [package],
        "adapter": 1,
        "licence": original["licence"],
        "terms": original["terms"],
        "tree_sha256": catalogue.fingerprint({k: sha(v) for k, v in files.items()}),
        "unpacked_bytes": sum(map(len, files.values())),
    }
    old = file("test.onnx", b"old fixture")
    model = {"name": "Test face model", "id": "yunet", "licence": "MIT", "tier": "core", "files": [old]}
    monkeypatch.setattr(deps, "load_models", lambda path=None: [deepcopy(model)])
    path = models._files(model)[0]
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old fixture")
    models._stamp(path).write_text(old["sha256"])
    updated = file("test.onnx", b"new fixture")
    hub.payloads[updated["url"]] = b"new fixture"
    weights = {
        **common,
        "id": MODEL,
        "from": old["sha256"],
        "version": updated["sha256"],
        "licence": "MIT",
        "terms": "",
        "files": [updated],
    }
    hub.sign(1, [plug, weights])
    catalogue.check()
    return plug, weights


def items():
    return {r["id"]: r for r in updates.state()["items"]}


def test_inventory(hub, installed, monkeypatch):
    plug, weights = installed
    assert items()[PLUGIN]["update"] and items()[MODEL]["update"]
    assert hub.calls == [catalogue.URL]
    assert cli.call(["updates", "update", "all"])[1] == 2
    updates.preference(PLUGIN, "keep")
    updates.preference(MODEL, "later")
    assert items()[PLUGIN]["pinned"] and items()[MODEL]["later"]
    with pytest.raises(RushesError, match="no eligible"):
        updates.apply("all")
    updates.preference(PLUGIN, "resume")
    assert not items()[PLUGIN]["pinned"]
    for i, change in enumerate(
        (
            {"terms": "New terms."},
            {"licence": "Other"},
            {"system": "win-x64"},
            {"rushes": "99.0.0"},
            {"adapter": 2},
            {"id": "graphics/unknown"},
        ),
        start=2,
    ):
        hub.sign(i, [plug | change])
        catalogue.check()
        assert not any(r["update"] for r in items().values())
    monkeypatch.setattr(
        plugin_inventory,
        "inventory",
        lambda: [dict(plugin_inventory.status(PLUGIN), managed=False, personal=True, installed_version="")],
    )
    hub.sign(12, [plug, weights])
    catalogue.check()
    assert not items()[PLUGIN]["update"] and "own copy" in items()[PLUGIN]["reason"]


@pytest.mark.parametrize("broken", ["archive", "tree", "size", "model"])
def test_broken_package(hub, installed, broken, monkeypatch):
    plug, weights = installed
    if broken == "tree":
        plug["tree_sha256"] = "a" * 64
    elif broken == "size":
        plug["unpacked_bytes"] += 1
    else:
        f = (weights if broken == "model" else plug)["files"][0]
        hub.payloads[f["url"]] = b"changed"
    hub.sign(2, [plug, weights])
    catalogue.check()
    monkeypatch.setattr(updates, "_test", lambda *_: pytest.fail("untested bytes reached a sample"))
    with pytest.raises(RushesError, match="verify"):
        updates.apply("all")
    assert not versions.active() and plugin_inventory.status(PLUGIN)["ready"]


@pytest.mark.parametrize("broken", ["plugin", "model", "interrupted"])
def test_rollback(hub, installed, monkeypatch, broken):
    def reject(*a, **kw):
        raise RushesError("stage_failed", "blank")

    monkeypatch.setattr(updates.subprocess, "run", reject if broken == "model" else lambda *a, **kw: None)
    if broken == "plugin":
        monkeypatch.setattr(plugin_render, "sample", reject)
    if broken == "interrupted":
        monkeypatch.setattr(versions, "publish", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt if broken == "interrupted" else RushesError):
        updates.apply("all")
    assert not versions.active()
    assert plugin_inventory.status(PLUGIN)["installed_version"] == "3.0.0"
    assert models.model_path("yunet").read_bytes() == b"old fixture"
    if broken != "interrupted":
        assert not items()[MODEL if broken == "model" else PLUGIN]["update"]


def test_approved(hub, installed, tmp_path, monkeypatch):
    before = plugin_inventory.status(PLUGIN)
    run = tmp_path / "take"
    util.jsave(run / "storyboard.json", {"versions": versions.snapshot(), "parts": [{"plugin": before}]})
    original = (run / "storyboard.json").read_bytes()
    calls = []
    monkeypatch.setattr(updates.subprocess, "run", lambda args, **kw: calls.append(args))
    updates.apply("all")
    assert calls[0][4:6] == ["rushes.update_sample", MODEL]
    assert models.model_path("yunet").read_bytes() == b"new fixture"
    assert plugin_inventory.status(PLUGIN)["ready"]
    assert plugin_render.ManagedGraphics(PLUGIN).manifest.version == "3.1.0"
    assert plugin_inventory.for_choice(before, run) == before
    with versions.using(versions.for_run(run)):
        assert models.model_path("yunet").read_bytes() == b"old fixture"
        assert plugin_render.ManagedGraphics(PLUGIN).manifest.version == "3.0.0"
    assert (run / "storyboard.json").read_bytes() == original
    new = versions.snapshot()
    updates.apply(PLUGIN, undo=True)
    updates.apply(MODEL, undo=True)
    assert plugin_inventory.status(PLUGIN)["version"] == "3.0.0"
    assert models.model_path("yunet").read_bytes() == b"old fixture"
    with versions.using(new):
        assert plugin_inventory.status(PLUGIN)["version"] == "3.1.0"
        assert models.model_path("yunet").read_bytes() == b"new fixture"


def test_withdrawal(hub, installed):
    updates.apply(PLUGIN)
    hub.sign(2, withdrawn=[{"id": PLUGIN, "version": "3.0.0", "reason": "Use 3.1.0."}])
    catalogue.check()
    hub.clock.now += 4 * 86400
    assert updates.state()["why"] and not items()[PLUGIN]["previous"]
    with pytest.raises(RushesError):
        updates.apply(PLUGIN, undo=True)
    assert plugin_inventory.status(PLUGIN)["ready"]
    with versions.using({PLUGIN: ""}):
        assert not plugin_inventory.status(PLUGIN)["ready"]


def test_busy(hub, installed, monkeypatch):
    with versions.job(), versions.job(), pytest.raises(RushesError, match="current job"):
        updates.apply(PLUGIN)
    monkeypatch.setattr(updates.copies, "disk_room", lambda _: (1, 1))
    with pytest.raises(RushesError, match="Free another"):
        updates.apply(PLUGIN)
    assert not versions.active() and hub.calls == [catalogue.URL]


def test_owner_api(hub, installed, tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from rushes.serve.runs import Run, Runs

    from .test_serve_api import AUTH, make_client

    client = make_client(tmp_path)
    client.headers.update(AUTH)
    assert client.get(URL).json()["data"]["owner"]
    one = {"id": PLUGIN, "action": "update", "revision": client.get(URL).json()["data"]["revision"]}
    for path, data in [(URL, one), (URL + "/check", {})]:
        assert client.post(path, json=data, headers={"X-Forwarded-For": "elsewhere"}).status_code == 403
        assert client.post(path, json=data | {"url": "https://example.org"}).status_code == 400
    assert client.post(URL + "/check", json={"offline": True}).status_code == 200
    assert client.post(URL, json={"id": "graphics/unknown", "action": "update"}).status_code == 400
    assert client.post(URL, json=one | {"revision": "0" * 64}).status_code == 400

    def start(self, take, profile, outdir, argv, events):
        assert not events and argv[:3] == ["updates", "update", PLUGIN] and argv[-1] == "--yes"
        return Run("one", take, profile, outdir, argv)

    monkeypatch.setattr(Runs, "start", start)
    response = client.post(URL, json=one)
    assert response.status_code == 202 and response.json()["data"]["catalogue"] == one
    assert hub.calls == [catalogue.URL]


@pytest.mark.parametrize("eid", ["speech/tiny", "tool/deepfilternet3"])
def test_helper_timeout_leaves_original_selected(hub, monkeypatch, eid):
    from rushes.engines.asr import MODEL_REVISIONS

    if eid == "speech/tiny":
        names = ["model.bin", "tokenizer.json", "config.json", "vocabulary.txt", "check.wav"]
        monkeypatch.setattr(updates.speech_model, "original_cached", lambda name: name == "tiny")
        initial, new, licence = MODEL_REVISIONS["tiny"], "e" * 40, "MIT"
    else:
        exe = util.deep_filter_path()
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"original")
        names = [exe.name]
        pins = deps.load()
        entry = next(r for r in pins if r["id"] == "deepfilternet3")
        entry["files"]["linux-x64"] = {"sha256": sha(b"original")}
        monkeypatch.setattr(deps, "load", lambda *_: pins)
        initial, new, licence = entry["pinned_version"], "v0.6.0", entry["licence"]
    files = [file(name, b"fixture") for name in names]
    hub.payloads.update({f["url"]: b"fixture" for f in files})
    row = {
        "system": "linux-x64",
        "rushes": __version__,
        "notes": "Test.",
        "id": eid,
        "from": initial,
        "version": new,
        "licence": licence,
        "terms": "",
        "files": files,
    }
    hub.sign(1, [row])
    catalogue.check()
    assert items()[eid]["update"]
    calls = []

    def timeout(args, **kw):
        assert args[4:6] == ["rushes.update_sample", eid] and kw["timeout"] > 0
        calls.append(eid)
        raise updates.subprocess.TimeoutExpired(args, kw["timeout"])

    monkeypatch.setattr(updates.subprocess, "run", timeout)
    with pytest.raises(RushesError, match="failed its test"):
        updates.apply(eid)
    assert calls == [eid] and not versions.active()
    assert items()[eid]["installed"] == initial and not items()[eid]["update"]


def test_approval_cannot_select_untested_bytes(hub, installed, tmp_path):
    _, weights = installed
    slot = updates._prepare(weights, catalogue.saved()["verified"])
    util.jsave(tmp_path / "storyboard.json", {"versions": {MODEL: slot}})
    with pytest.raises(RushesError, match="approved version"):
        versions.for_run(tmp_path)


def test_new_list_during_download(hub, installed, monkeypatch):
    prepare = updates._prepare

    def replaced(*args, **kwargs):
        slot = prepare(*args, **kwargs)
        hub.sign(2, withdrawn=[{"id": PLUGIN, "version": "3.1.0", "reason": "Withdrawn."}])
        catalogue.check()
        return slot

    monkeypatch.setattr(updates, "_prepare", replaced)
    monkeypatch.setattr(updates, "_test", lambda *_: pytest.fail("withdrawn version reached test"))
    with pytest.raises(RushesError):
        updates.apply(PLUGIN)
    assert not versions.active()


def test_withdrawn_copy_can_be_replaced_and_removed(hub, installed):
    plug, _ = installed
    hub.sign(2, [plug], withdrawn=[{"id": PLUGIN, "version": "3.0.0", "reason": "Use 3.1.0."}])
    catalogue.check()
    assert not plugin_inventory.status(PLUGIN)["ready"] and items()[PLUGIN]["update"]
    updates.apply(PLUGIN)
    assert not items()[PLUGIN]["previous"] and plugin_inventory.status(PLUGIN)["ready"]
    current = plugin_inventory.managed_dir(PLUGIN)
    updates.plugin_install.remove(PLUGIN)
    assert not current.exists() and not versions.active()
    assert not plugin_inventory.status(PLUGIN)["managed"]


def test_wait_for_active_edit(hub, installed):
    from concurrent.futures import ThreadPoolExecutor

    expected = updates.confirm(PLUGIN, False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with versions.job():
            result = pool.submit(updates.apply, PLUGIN, expected=expected)
            assert not result.done() and not versions.active()
        result.result(timeout=10)
    assert versions.current(PLUGIN)


def test_release_tool(hub, tmp_path):
    from scripts.update_catalogue import prepare

    envelope = hub.sign()
    draft, payload = tmp_path / "draft.json", tmp_path / "payload"
    sig, result = tmp_path / "payload.minisig", tmp_path / "catalog.json"
    util.jsave(draft, envelope["catalogue"])
    prepare(draft, payload)
    assert payload.read_bytes() == catalogue.canonical(envelope["catalogue"])
    sig.write_text(f"untrusted comment: test\n{envelope['signature']}\ntrusted comment: test\nunused\n")
    prepare(payload, result, sig)
    assert json.loads(result.read_bytes()) == envelope
    payload.write_bytes(catalogue.canonical(envelope["catalogue"] | {"serial": 2}))
    with pytest.raises(RushesError, match="verify"):
        prepare(payload, result, sig)
    assert json.loads(result.read_bytes()) == envelope


def test_readonly_legacy_edit(monkeypatch):
    import errno

    def readonly(*_):
        raise OSError(errno.EROFS, "read-only")

    monkeypatch.setattr(versions.cache, "file_lock", readonly)
    with versions.job():
        assert not versions.active()
    with pytest.raises(OSError, match="edit failed"), versions.job():
        raise OSError(errno.EROFS, "edit failed")


def test_offline_requires_complete_cache(hub, installed):
    plug, _ = installed
    with pytest.raises(RushesError, match="incomplete"):
        updates.apply(PLUGIN, offline=True)
    archive = versions.directory(catalogue.fingerprint(plug)) / "plugin.zip"
    archive.write_bytes(hub.payloads[plug["files"][0]["url"]])
    updates.apply(PLUGIN, offline=True)
    assert plugin_inventory.status(PLUGIN)["version"] == plug["version"]
    assert hub.calls == [catalogue.URL]


def test_changed_model_and_stale_offer(hub, installed, monkeypatch):
    plug, weights = installed
    revision = updates.state()["revision"]
    hub.sign(2, [plug | {"version": "3.2.0"}, weights])
    catalogue.check()
    with pytest.raises(RushesError, match="list changed"):
        updates.confirm("all", False, revision)
    monkeypatch.setattr(updates.subprocess, "run", lambda *args, **kw: None)
    updates.apply(MODEL)
    path = models.model_path("yunet")
    path.write_bytes(b"x" * path.stat().st_size)
    with pytest.raises(RushesError, match="files have changed"):
        models.model_path("yunet")


def test_an_external_engine_is_listed_without_running_it(hub, monkeypatch):
    monkeypatch.setattr(updates.shutil, "which", lambda key: "external" if key == "rushes-engine-matanyone2" else None)
    monkeypatch.setattr(updates.subprocess, "run", lambda *_a, **_kw: pytest.fail("ran a personal plugin"))
    external = items()["matte/matanyone2"]
    assert external["kind"] == "plugin" and external["installed"] is None
    assert not external["update"] and "Cannot verify" in external["reason"]


def test_failed_bytes_stay_blocked_after_a_note_change(hub, installed, monkeypatch):
    monkeypatch.setattr(plugin_render, "sample", lambda *_: (_ for _ in ()).throw(ValueError("blank")))
    with pytest.raises(RushesError, match="failed its test"):
        updates.apply(PLUGIN)
    hub.sign(2, [installed[0] | {"notes": "Updated description."}])
    catalogue.check()
    assert not items()[PLUGIN]["update"]


def test_publish_catalogue(hub, monkeypatch, tmp_path):
    from scripts import publish_catalogue as publisher

    monkeypatch.chdir(tmp_path)
    archive, signed = tmp_path / "bloodshot-scenes-linux-x64.zip", tmp_path / "catalog.json"
    envelope = hub.sign()
    util.jsave(tmp_path / "components" / "update-list.json", envelope["catalogue"])
    other = tmp_path / "bloodshot-scenes-macos-arm64.zip"
    linux = {"name": archive.name, "reviewed": True, "download_bytes": 4, "archive_sha256": sha(b"film")}
    mac = {**linux, "name": other.name, "archive_sha256": sha(b"draw")}
    pending = {**linux, "name": "bloodshot-scenes-windows-x64.zip", "reviewed": False}
    monkeypatch.setattr(publisher, "bloodshot_packages", lambda: {"linux-x64": linux, "darwin-arm64": mac, "win-x64": pending})
    calls = []
    existing = {}

    def gh(cmd, **kwargs):
        calls.append(cmd)
        missing = cmd[2] == "view" and cmd[3] not in existing
        if cmd[2] == "create":
            existing[cmd[3]] = {"isPrerelease": True, "isDraft": False, "assets": []}
        return SimpleNamespace(returncode=int(missing), stdout=json.dumps(existing.get(cmd[3])))

    monkeypatch.setattr(publisher, "run", gh)
    for size, data in ((3, b"film"), (4, b"fake")):
        linux["download_bytes"] = size
        archive.write_bytes(data)
        with pytest.raises(SystemExit, match=archive.name):
            publisher.publish(archive, signed)
    archive.write_bytes(b"film")
    # Even a bad second ZIP must stop publication before the first network request.
    util.jsave(signed, envelope)
    for data in (None, b"film"):
        if data:
            other.write_bytes(data)
        with pytest.raises(SystemExit, match=other.name):
            publisher.publish(tmp_path, signed)
    other.write_bytes(b"draw")
    util.jsave(signed, envelope | {"signature": "bad"})
    with pytest.raises(RushesError, match="verify"):
        publisher.publish(archive, signed)
    assert not calls
    util.jsave(signed, envelope)
    publisher.publish(tmp_path, signed)
    created = [cmd for cmd in calls if cmd[2] == "create"]
    assert [cmd[4] for cmd in calls if cmd[2] != "view"] == [str(archive), str(other), str(signed)]
    assert [cmd[3] for cmd in created] == ["bloodshot-0.1.0", "catalog-v1"]
    assert all("--prerelease" in cmd and "--latest=false" in cmd for cmd in created)

    existing["bloodshot-0.1.0"] = {"isPrerelease": True, "isDraft": False, "assets": [{"name": "layers.zip"}]}
    publisher.upload("bloodshot-0.1.0", archive)
    assert calls[-1][2] == "upload" and "--clobber" not in calls[-1]
    existing["bloodshot-0.1.0"]["isPrerelease"] = False
    with pytest.raises(SystemExit, match="pre-release"):
        publisher.upload("bloodshot-0.1.0", archive)
