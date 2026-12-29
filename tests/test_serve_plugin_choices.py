"""A choice made in the storyboard is the same choice the terminal sees."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import edit_log, origin, plugin_preferences
from rushes.contract import RushesError
from rushes.profiles import load
from rushes.storyboard import plugin_draw, plugins, steer

from .test_plugin_proof import drawing  # noqa: F401
from .test_serve_storyboard import URL, A, change, client, send, show, take  # noqa: F401
from .test_storyboard_plugins import CINETIC, inventory, sketch  # noqa: F401

ENTRY = f"beats/{A}/plugin"


@pytest.fixture
def project(take, tmp_path):  # noqa: F811
    doc, _, _ = sketch(tmp_path)
    run = take / "_rushes" / "talking-head"
    path = run / "work/storyboard/proposal.json"
    proposal = json.loads(path.read_text())
    beat = proposal["beats"][0]
    beat["cards"] = doc["beats"][0]["cards"]
    offer = doc["beats"][0]["plugin_offer"] | {"t": beat["at"]["t0"]}
    beat["plugin_offer"] = offer | {"input_sha256": plugins._input(offer)}
    path.write_text(json.dumps(proposal))
    return take, run, load("talking-head")


def test_decide_and_preview(project, client, monkeypatch):  # noqa: F811
    first = show(client)
    offer = first["plugins"][A]
    assert offer["ready"] and not offer["accepted"] and first["plugin_owner"]
    assert steer.view(*project)["parts"][0]["plugin_offer"] == offer
    assert f"{CINETIC} {offer['version']}" in steer.text_of(steer.view(*project))
    url = f"{URL}/plugin/{A}"
    assert client.get(url).status_code == 400
    assert send(client, change("bad", ENTRY, {"id": "graphics/unlisted", "decision": "use"})).status_code == 400
    decision = {"do": "plugin", "part": 1, "to": "use", "id": CINETIC, "fallback": "recording"}
    with origin.acting(origin.AGENT), pytest.raises(RushesError, match="Choose plugins"):
        steer.change(*project, [decision])
    with origin.acting(origin.PERSON):
        steer.change(*project, [decision])
    assert show(client, stamp=first["stamp"])["plugins"][A]["accepted"]
    got = []
    monkeypatch.setattr(plugin_draw, "still", lambda choice, _: got.append(choice) or b"preview")
    image = client.get(url)
    assert image.headers["content-type"] == "image/png" and image.content == b"preview"
    assert got[0]["fallback"] == "recording" and got[0]["files_sha256"] == offer["files_sha256"]
    with origin.acting(origin.PERSON):
        steer.change(*project, [{"do": "plugin", "part": 1, "to": "undo"}])
    assert ENTRY not in edit_log.snapshot(project[0])
    assert client.get(url).status_code == 400


def test_private_refusal_and_undo(project, client):  # noqa: F811
    row = change("never", ENTRY, {"id": CINETIC, "decision": "always"})
    assert send(client, row).status_code == 200
    assert plugin_preferences.preference(CINETIC)["hidden"] and A not in show(client)["plugins"]
    assert send(client, {"op": "back", "undo": "never"}).status_code == 200
    assert not plugin_preferences.preference(CINETIC)["hidden"] and A in show(client)["plugins"]
    assert send(client, {"op": "redo", "undo": "back"}).status_code == 200
    hidden = show(client)
    assert A not in hidden["plugins"]
    assert client.post("/api/plugins", json={"id": CINETIC, "action": "reset"}).status_code == 200
    assert A in show(client, stamp=hidden["stamp"])["plugins"]


def test_allow_in_my_taste(client, tmp_path, monkeypatch, inventory):  # noqa: F811
    from rushes.profile_builder import user_profiles_dir

    monkeypatch.setenv("HOME", str(tmp_path))
    folder = user_profiles_dir()
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "mine.toml"
    original = 'name = "mine"\nextends = "talking-head"\n# Keep this note.\n[plugins]\nallow = ["graphics/hyperframes"]\n'
    file.write_text(original)
    request = {"action": "allow", "profile": "mine", "id": CINETIC}
    assert client.post("/api/plugins", json=request | {"profile": "talking-head"}).status_code == 400
    inventory[CINETIC]["ready"] = False
    assert client.post("/api/plugins", json=request).status_code == 400
    assert file.read_text() == original
    inventory[CINETIC]["ready"] = True
    for _ in range(2):
        res = client.post("/api/plugins", json=request)
        assert res.status_code == 200, res.text
    assert "# Keep this note." in file.read_text()
    assert load("mine").get("plugins.allow") == ["graphics/hyperframes", CINETIC]
    assert any(p.read_text() == original for p in (folder / ".history").rglob("*.toml"))


def test_result_version(drawing):  # noqa: F811
    from rushes.serve.storyboard import plugin_results

    run = drawing.ctx.outdir
    assert plugin_results(run)["scene"]["version"] == drawing.ran["version"]
    drawing.result["used"] = "recording"
    (run / "work/graphics.json").write_text(json.dumps(drawing.doc))
    assert "version" not in plugin_results(run)["scene"]


@pytest.mark.parametrize("file", ["active.json", "catalogue.json"])
def test_refresh_on_update(project, client, inventory, file):  # noqa: F811
    from rushes import update_catalogue

    first = show(client)
    assert first["plugins"][A]["ready"]
    inventory[CINETIC].update(ready=False, installable=False)
    folder = update_catalogue.folder()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / file).write_text("{}")
    assert A not in show(client, stamp=first["stamp"])["plugins"]
