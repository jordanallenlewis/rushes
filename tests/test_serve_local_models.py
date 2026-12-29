"""Advice and private model preferences are available only at the person's own studio."""

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import model_advice, model_choices, model_devices, profiles, settings  # noqa: E402

from .test_model_advice import device  # noqa: E402
from .test_serve_api import AUTH, make_client  # noqa: E402

URL = "/api/local-models"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("RUSHES_WHISPER_MODEL", raising=False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.setattr(model_devices, "readings", lambda profile: [device()])
    return make_client(tmp_path)


def speech(response):
    assert response.status_code == 200, response.text
    return next(row for row in response.json()["data"]["rows"] if row["job"] == "speech")


def test_one_suggested_set_for_the_studio(client, tmp_path):
    capabilities = client.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert capabilities["local_models"]
    result = client.get(URL, headers=AUTH)
    assert result.json()["data"] == {**model_advice.advise(profiles.load("talking-head"), [device()]), "copies": [], "work": []}
    assert speech(result)["suggested"]["model"] == "small.en"
    assert not model_choices.path().exists()
    place = tmp_path / "profiles"
    place.mkdir()
    (place / "interview.toml").write_text('[transcribe]\nmodel = "medium"\n')
    chosen = next(m for m in model_choices.catalogue() if m.model == "tiny.en")
    model_choices.save("speech", chosen, "local")
    assert speech(client.get(URL, headers=AUTH))["current"]["model"] == "tiny.en"
    result = client.get(URL, params={"profile": "interview"}, headers=AUTH)
    assert str(tmp_path) not in result.text
    assert speech(result)["current"]["model"] == "medium.en"
    assert speech(result)["saved"] == chosen.choice("local")
    assert speech(result)["origin"] == "profile"
    result = client.post(URL, json={"profile": "interview", "reset": "speech"}, headers=AUTH)
    assert not speech(result)["saved"] and speech(result)["current"]["model"] == "medium.en"
    assert speech(client.get(URL, headers=AUTH))["current"]["model"] == "small.en"
    assert not settings.exists()


def test_usual_languages_do_not_complete_setup(client):
    response = client.post(URL, json={"languages": ["en", "es"]}, headers=AUTH)
    assert speech(response)["current"]["model"] == "small"
    assert client.get(URL, headers=AUTH).json()["data"]["languages"] == ["en", "es"]
    assert speech(client.post(URL, json={"languages": []}, headers=AUTH))["current"]["model"] == "small.en"
    assert not settings.exists()


def test_only_the_owner_can_read_or_change_choices(client, tmp_path, monkeypatch):
    assert client.get(URL).status_code == 401
    monkeypatch.setattr(model_devices, "readings", lambda *_: pytest.fail("must refuse before probing"))

    def blocked(other, headers):
        capabilities = other.get("/api/contract", headers=headers).json()["data"]["serve"]["capabilities"]
        assert not capabilities["local_models"]
        assert other.get(URL, headers=headers).status_code == 403
        assert other.post(URL, headers=headers, json={"languages": ["es"]}).status_code == 403

    blocked(make_client(tmp_path, client=("192.0.2.1", 50000)), AUTH)
    blocked(client, {**AUTH, "X-Forwarded-For": "192.0.2.1"})
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    blocked(client, AUTH)
    assert not model_choices.path().exists()


@pytest.mark.parametrize(
    "sent",
    [
        {},
        {"profile": None, "reset": "speech"},
        {"profile": "../base", "reset": "speech"},
        {"profile": "unknown-interview-profile", "languages": ["es"]},
        {"reset": "unknown"},
        {"reset": []},
        {"languages": "es"},
        {"languages": ["English"]},
        {"languages": [{}]},
        {"languages": ["es"], "reset": "speech"},
        {"reset": "speech", "model": "tiny"},
        {"model": "tiny.en", "computer": "local"},
    ],
)
def test_invalid_choices_cannot_change_preferences(client, sent, monkeypatch):
    monkeypatch.setattr(model_devices, "readings", lambda *_: pytest.fail("invalid request reached devices"))
    model_choices.save(languages=["en"])
    response = client.post(URL, json=sent, headers=AUTH)
    assert response.status_code == 400 and response.json()["error"]["fix"]
    assert model_choices.read()["languages"] == ["en"]


def test_broken_preferences_are_kept_private(client, tmp_path):
    model_choices.path().write_text('version = 1\nprivate = "private-value"\n')
    response = client.get(URL, headers=AUTH)
    assert response.status_code == 400 and response.json()["error"]["fix"]
    assert "private-value" not in response.text and str(tmp_path) not in response.text


def test_activation_polling_and_reset_clear_the_old_message(client, monkeypatch):
    import time

    from rushes import model_tests

    model = next(m for m in model_choices.catalogue() if m.model == "base.en")
    here = device(installed={model.model: model.revision})
    monkeypatch.setattr(model_devices, "readings", lambda profile: [here])
    monkeypatch.setattr(model_tests, "check", lambda *a, **kw: {})
    picks = [dict(job=model.job, model=model.model, revision=model.revision, computer="local")]
    started = client.post(URL, json={"intent": "use", "picks": picks}, headers=AUTH)
    assert started.json()["data"]["work"][0]["active"]
    for _ in range(100):
        report = client.get(URL, headers=AUTH, params={"progress": "1"}).json()["data"]
        if not report[0]["active"]:
            break
        time.sleep(0.01)
    assert report[0]["state"] == "passed" and report[0]["intent"] == "use"
    assert speech(client.get(URL, headers=AUTH))["saved"] == model.choice("local")
    reset = client.post(URL, json={"reset": "speech"}, headers=AUTH)
    assert not reset.json()["data"]["work"] and not speech(reset)["saved"]
