"""A setup draft belongs to the installation. Neither an upload nor an update is a reason to replay it."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from rushes import first_setup as setup
from rushes import settings
from rushes.contract import RushesError


def patch(step="projects", revision=0, **updates):
    return dict(revision=revision, step=step, choices={"language": "saved"}, defaults={"language": "es"}) | updates


@pytest.mark.parametrize(
    "legacy", ["settings.toml", "workers.json", "local-models.toml", "settings.plugins.json", "profiles/mine.toml"]
)
def test_upgrade(legacy):
    assert setup.status(False, True)["first"]
    assert not setup.status(True, True)["first"]
    path = settings.path().parent / legacy
    path.parent.mkdir(exist_ok=True)
    path.touch()
    assert not setup.status(False, True)["first"]
    assert not setup.path().exists() and not path.read_bytes()


def test_two_windows():
    def save(language):
        try:
            setup.save(patch(defaults={"language": language}))
        except setup.Stale:
            return None
        return language

    with ThreadPoolExecutor(2) as pool:
        winners = list(filter(None, pool.map(save, ["es", "fr"])))
    assert winners == [setup.read_state()["defaults"]["language"]]
    assert setup.read_state()["revision"] == 1


def test_interrupted(monkeypatch):
    state = setup.save(patch())

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", full)
    with pytest.raises(OSError):
        setup.save(patch(revision=1, leave=True))
    assert setup.read_state() == state


def test_proof():
    setup.save(patch())
    rows = [dict(step=step, state="ok", text="do not store") for step in ["computers", "speech", "taste"]]
    setup.save_proof(1, rows)
    assert "do not store" not in setup.path().read_text()
    assert setup.read_state()["proof"]["speech"]["at"]
    setup.save(patch(revision=1, leave=True))
    setup.save_proof(1, rows)
    assert set(setup.read_state()["proof"]) == {"computers"}
    assert not setup.status(False, True)["first"] and not setup.status(False, True)["done"]


def test_model_references(monkeypatch):
    from rushes import model_choices, workers

    model = next(m for m in model_choices.catalogue() if m.job == "speech")
    ref = dict(job=model.job, computer="local", model=model.model, revision=model.revision, picked=True)
    save = dict(step="extras", revision=0, choices={"speech": "saved"}, jobs=[ref], skipped=["face"])
    monkeypatch.setattr(workers, "find", lambda computer: {"id": "helper"} if computer == "helper" else None)
    for change in [
        {"jobs": [ref | {"extra": 1}]},
        {"jobs": [ref | {"token": "no"}]},
        {"jobs": [ref | {"revision": "different"}]},
        {"jobs": [ref | {"computer": "unpaired"}]},
        {"jobs": [ref | {"picked": 1}]},
        {"jobs": [ref, ref]},
        {"skipped": ["speech"]},
        {"skipped": ["face", "face"]},
        {"choices": {"speech": "deferred"}},
    ]:
        with pytest.raises(RushesError):
            setup.save(save | change)
    assert not setup.path().exists()
    setup.save(save)
    assert setup.status(False, True)["jobs"] == [ref]
    assert setup.status(False, True)["skipped"] == ["face"]
    assert "jobs" not in setup.status(False, False)
    assert "skipped" not in setup.status(False, False)
    remote = ref | {"computer": "helper"}
    setup.save(save | {"revision": 1, "jobs": [remote]})
    assert setup.read_state()["jobs"] == [remote]
    setup.save(dict(step="extras", revision=2, choices={"speech": "deferred"}))
    assert setup.read_state()["jobs"] == [] and setup.read_state()["skipped"] == []


def test_approved_plugin_checks_survive_reopen_without_granting_use():
    request = dict(revision=0, step="privacy", choices={"extras": "saved"})
    for bad in ("unexpected", ["script"], ["graphics/bloodshot"] * 2, [None], {}):
        with pytest.raises(RushesError):
            setup.save(request | {"features": bad})
    setup.save(request | {"features": ["graphics/hyperframes"]})
    assert setup.status(False, True)["features"] == ["graphics/hyperframes"]
    assert "features" not in setup.status(False, False)
    setup.save(request | {"revision": 1, "choices": {"extras": "deferred"}})
    assert setup.read_state()["features"] == []


def test_builtin_suggestion_is_conditional():
    request = dict(revision=0, step="extras", choices={"speech": "saved"}, builtin_writer=True)
    with pytest.raises(setup.Stale):
        setup.save(request | {"revision": 1})
    assert not settings.exists()
    setup.save(request)
    assert settings.read()["llm.provider"] == "none"
    settings.write({"llm.provider": "auto"})
    setup.save(request | {"revision": 1})
    assert settings.read()["llm.provider"] == "auto"


def test_finish_keeps_proof_and_incomplete_records_are_protected():
    setup.save(patch())
    setup.save_proof(1, [dict(step="video", state="ok")])
    state = setup.save(dict(step="video", choices={"video": "saved"}, finish=True, revision=1))
    assert state["proof"]["video"]["checks"] == ["ok"]
    assert state["done"]
    del state["dismissed"]
    setup.util.jsave(setup.path(), state)
    assert setup.status(False, True)["unreadable"]


def test_unknown_record():
    setup.path().write_text('{"version":99}')
    assert not setup.status(False, True)["first"]
    with pytest.raises(RushesError):
        setup.save(patch())
    assert setup.path().read_text() == '{"version":99}'


@pytest.mark.parametrize(
    "new", [{"token": "no"}, {"profile": "../elsewhere"}, {"language": "not a language"}, {"review": "quiet"}]
)
def test_only_preferences(new):
    with pytest.raises(RushesError):
        setup.save(patch(defaults=new))
    assert not setup.path().exists()


def test_hardware_and_reports_are_independent():
    setup.save(patch())
    settings.write({"hardware.accel": "cpu"})
    assert setup.status(False, True)["first"]
    assert not setup.status(False, True)["done"]
    saved = setup.save(dict(revision=1, choices={"privacy": "declined"}, step="privacy", leave=True))
    assert saved["choices"]["language"]["revision"] == 1
    assert saved["defaults"] == {"language": "es"} and not saved["done"]


def test_storage_and_read_only(tmp_path, monkeypatch):
    target = tmp_path / "Videos"
    result = setup.storage(target)
    disk = result["disks"][0]
    assert disk["ok"] and disk["reserve"] <= 10_000_000_000
    assert not list(target.iterdir())

    def denied(*a, **kw):
        raise PermissionError

    monkeypatch.setattr(setup.tempfile, "TemporaryDirectory", denied)
    assert not setup._disk("Projects", target)["ok"]


def test_owner_and_versioned_client(tmp_path):
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from .test_serve_api import AUTH, make_client

    with make_client(tmp_path) as c:
        c.headers.update(AUTH)
        assert c.get("/api/setup?version=1").json()["data"]["first"]
        assert c.post("/api/setup", json=patch()).status_code == 200
        assert c.post("/api/setup", json=patch()).status_code == 409
        assert c.get("/api/setup?version=1").json()["data"]["defaults"] == {"language": "es"}
        assert c.post("/api/setup/storage", json={"path": "anything"}).status_code == 400
        assert c.post("/api/setup/storage", json={}).json()["data"]["disks"][0]["ok"]
        c.headers.update({"X-Forwarded-For": "example.invalid"})
        assert c.post("/api/setup", json=patch(revision=1)).status_code == 403
        assert c.post("/api/setup/storage", json={}).status_code == 403
        assert "defaults" not in c.get("/api/setup?version=1").json()["data"]
