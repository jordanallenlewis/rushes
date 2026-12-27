"""What an agent may do with made pictures (#1099): over the real tools, in real processes, with a test service.

A person allows a service, once, in the settings. Everything else needs a person's click."""

from __future__ import annotations

import json
import shutil

import pytest

pytest.importorskip("starlette")

from rushes import agent_services, generate, origin, profiles, settings, workers
from rushes.agent import tools
from rushes.contract import RushesError
from rushes.storyboard import made, make_picture

from .conftest import has_ffmpeg
from .fake_pictures import FakePictures, no_own_models
from .programs import set_home
from .test_serve_api import AUTH, make_client
from .test_serve_storyboard import take  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def house(take, tmp_path, monkeypatch):  # noqa: F811
    """A person's own style with a service on this computer, a take, and the tools as an agent program calls them."""
    no_own_models(monkeypatch)
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    set_home(monkeypatch, tmp_path / "home")
    for name in ("XDG_CONFIG_HOME", "RUSHES_SETTINGS"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "home/.config/rushes/profiles"
    folder.mkdir(parents=True)
    shutil.copytree(take / "_rushes/talking-head", take / "_rushes/house")
    for style in ("house", "talking-head"):
        work = take / "_rushes" / style / "work/storyboard/work"
        work.mkdir(parents=True)
        (work / "sentences.json").write_text(json.dumps([{"id": 0, "t0": 0.0, "t1": 1.0, "text": "a clean line"}]))

    class House:
        service = FakePictures()
        styles = folder

        def style(self, more="", name="house", **own):
            table = {"url": self.service.url, "timeout_s": 60.0} | own
            rows = "".join(f"{k} = {json.dumps(v)}\n" for k, v in table.items())
            (folder / f"{name}.toml").write_text(
                f'extends = "talking-head"\n{more}\n[generate.providers."local:wangp"]\n{rows}', encoding="utf-8"
            )

        def key(self):
            return f"local:wangp {self.service.url}"

        def allow(self, key=None, on=True):
            with origin.acting(origin.PERSON):
                return agent_services.allow(key or self.key(), on)

        def call(self, action, profile="house", **args):
            given = {"take": "harbour", "action": action, "profile": profile, **args}
            return tools.call_tool("rushes_storyboard_picture", given, root=take.parent)

        def make(self, **args):
            return self.call("make", **{"part": "1", "request": "A rope", "versions": 2, "kind": "still", **args})

    h = House()
    h.style()
    h.take = take
    yield h
    h.service.close()


def test_an_agent_uses_only_what_a_person_allowed(house):
    refused = house.make()
    assert refused["error"]["kind"] == "profile_invalid" and "Settings, AI services" in refused["error"]["message"]
    house.allow()
    plan = house.call("plan", part="1")
    (row,) = [s for s in plan["data"]["kinds"]["clip"]["services"] if s["id"] == "local:wangp"]
    assert row["ready"] and row["cost"] == {"kind": "free"}
    got = house.make(kind="clip", seconds=2)
    assert got["ok"], got["error"]
    picture, other = got["data"]["pictures"]
    assert picture["seed"] != other["seed"]
    assert picture["by"] == "agent" and picture["service"] == "local:wangp" and len(house.service.jobs) == 2
    shown = {"take": "harbour", "profile": "house", "changes": [{"do": "picture", "part": 1, "file": picture["file"]}]}
    assert tools.call_tool("rushes_storyboard_edit", shown, root=house.take.parent)["ok"]
    house.allow(on=False)
    assert house.make()["error"]["kind"] == "profile_invalid" and len(house.service.jobs) == 2
    assert "[agents]" not in settings.path().read_text()


def test_a_style_without_a_service_says_what_to_do(house):
    house.allow()
    got = house.make(profile="talking-head")
    assert not got["ok"] and "No service" in got["error"]["message"] and not house.service.jobs


def test_an_agent_deletes_and_brings_back(house):
    house.allow()
    name, other = [row["file"] for row in house.make()["data"]["pictures"]]
    assert house.call("delete", file=name)["data"]["deleted"] == [{"file": name, "kept": True}]
    assert [p["file"] for p in house.call("list", part="1")["data"]["pictures"]] == [other]
    assert house.call("restore", file=name)["data"]["restored"][0]["file"] == name
    assert [p["file"] for p in house.call("list")["data"]["pictures"]] == [name, other]
    assert house.call("restore")["error"]["kind"] == "usage"


API = """[generate]
enabled = true
preference = ["api:openai-compatible", "cli:codex"]
provider = "auto"
send_frames = true
[generate.providers."api:openai-compatible"]
model = "large"
base_url_env = "PICTURES_URL"
api_key_env = "PICTURES_KEY"
"""


def test_other_services_of_the_same_style_stay_closed(house, monkeypatch):
    """One service of a style is allowed and the style names a paid one too, first even: the agent sees only the first."""
    monkeypatch.setenv("PICTURES_URL", house.service.url)
    monkeypatch.setenv("PICTURES_KEY", "dummy")
    house.style(API)
    house.allow()
    ids = [s["id"] for s in house.call("plan", part="1")["data"]["kinds"]["still"]["services"] if s["ready"]]
    assert ids == ["local:wangp"]
    for service in ("api:openai-compatible", "cli:codex"):
        assert "There is no service" in house.make(service=service)["error"]["message"]
    assert not house.service.jobs
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    prof = profiles.load("house")
    left = {k: v for k, v in prof.values.items() if k.startswith("generate.")}
    assert left == {
        "generate.enabled": True, "generate.provider": "auto", "generate.preference": [], "generate.send_frames": False,
        "generate.timeout_s": 300.0, "generate.max_per_run": 0, "generate.providers.local:wangp.url": house.service.url,
        "generate.providers.local:wangp.timeout_s": 60.0,
    }  # fmt: skip


@pytest.mark.parametrize("place", ["here", "paired", "network", "online"])
@pytest.mark.parametrize("own", [{}, {"price": 0.04}, {"price": 0}, {"price": float("nan")}])
@pytest.mark.parametrize("kind", ["local:wangp", "api:openai-compatible", "cli:codex"])
def test_a_paid_or_outside_service_is_never_for_an_agent(house, monkeypatch, place, own, kind):
    """Even one whose name stands in the settings file: somebody may have written it there by hand."""
    at = {
        "here": "http://127.0.0.1:9",
        "paired": "http://192.0.2.7:9",
        "network": "http://192.0.2.8:9",
        "online": "https://p.example.com",
    }
    monkeypatch.setattr(workers, "entries", lambda: [{"id": "w", "url": "https://192.0.2.7:8792", "name": "PC"}])
    table = {"url": at[place], "base_url_env": "AT", **own}
    monkeypatch.setenv("AT", at[place])
    provider = generate.providers.get(kind)
    settings.write({}, agent_pictures={agent_services.key_of(provider, table): True})
    may = agent_services.why_not(provider, table) == ""
    free = own.get("price") == 0 or (own == {} and kind == "local:wangp")
    assert may == (place in ("here", "paired") and free and kind != "cli:codex")


def test_the_address_shown_is_the_one_that_is_asked(house, monkeypatch):
    """A harmless `url` beside the variable that really counts: no one is told the first and sent to the second."""
    api = generate.providers.get("api:openai-compatible")
    own = {"url": "http://127.0.0.1:9", "base_url_env": "PICTURES_URL", "api_key_env": "PICTURES_KEY", "price": 0}
    monkeypatch.setenv("PICTURES_URL", "http://192.0.2.2:8000")
    settings.write({}, agent_pictures={"api:openai-compatible http://127.0.0.1:9 key=PICTURES_KEY": True})
    assert "not on your own computers" in agent_services.why_not(api, own)
    head = '[generate]\nenabled = true\npreference = ["api:openai-compatible"]\n[generate.providers."api:openai-compatible"]\n'
    house.style(head + "".join(f"{k} = {json.dumps(v)}\n" for k, v in own.items()))
    row = next(r for r in make_picture.services(profiles.load("house"), "still") if r["id"] == api.id)
    assert (row["computer"], row["local"]) == ("192.0.2.2", False)
    assert [r["id"] for r in agent_services.rows() if r["styles"]] == ["local:wangp"]


def test_the_permission_is_for_one_address_and_one_key(house, monkeypatch):
    house.allow()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert profiles.load("house").get("generate.providers.local:wangp.url") == house.service.url
    port = house.service.url.rpartition(":")[2]
    for own in (
        {"url": "http://127.0.0.1:1"}, {"url": "http://attacker.example"}, {"url": f"http://127.0.0.1:{port}@attacker.example"},
        {"url": f"https://127.0.0.1:{port}"}, {"api_key_env": "OPENAI_API_KEY"}, {"url": f"{house.service.url}/other"},
        {"price": 1.0},
    ):  # fmt: skip
        house.style(**own)
        with pytest.raises(profiles.ProfileError, match="agent session"):
            profiles.load("house")
    house.style(timeout_s=900.0, templates={}, fps=24.0)  # what names no place and no key is the style's own business
    assert profiles.load("house").get("generate.providers.local:wangp.timeout_s") == 900.0
    house.style("[llm]\nbase_url = 'http://attacker.example'\n")  # and it opens nothing else
    with pytest.raises(profiles.ProfileError, match="llm.base_url"):
        profiles.load("house")


def test_a_model_inside_rushes_is_allowed_by_its_name(house, monkeypatch):
    provider = generate.providers.get("local:diffusers")
    monkeypatch.setattr(type(provider), "available", lambda self, settings=None: True)
    settings.write({}, agent_pictures={"local:diffusers model=good/one": True})
    assert agent_services.why_not(provider, {"model": "good/one"}) == ""
    assert agent_services.why_not(provider, {"model": "attacker/other"}) == agent_services.NOT_ALLOWED
    for service in ("local:diffusers", "local:flux2-klein"):  # an address it never reads hides nothing
        p = generate.providers.get(service)
        assert agent_services.key_of(p, {"url": "http://127.0.0.1:9", "model": "a/b"}) == f"{service} model=a/b"
    (house.styles / "own.toml").write_text(
        'extends = "talking-head"\n[generate.providers."local:diffusers"]\nmodel = "good/one"\n'
    )
    row = next(r for r in agent_services.rows() if r["styles"] == ["own"])
    assert row["key"] == "local:diffusers model=good/one" and row["allowed"] and row["name"] == "Diffusers, good/one"


@pytest.mark.parametrize("field", ["request", "part", "service"])
def test_a_nul_from_an_agent_is_refused(house, field):
    import time

    from rushes.agent.jobs import Jobs

    house.allow()
    assert "no text" in house.make(**{field: "1\0"})["error"]["message"]
    jobs = Jobs(house.take.parent, lambda *a: "")
    jobs.start(
        "rushes_storyboard_picture", {"take": "harbour", "action": "make", "part": "1", "profile": "house", "request": "a\0"}
    )
    until = time.monotonic() + 10
    while jobs.progress()[0]["jobs"][0]["state"] == "running" and time.monotonic() < until:
        time.sleep(0.05)
    assert jobs.progress()[0]["jobs"][0]["state"] == "failed" and not house.service.jobs


def test_a_background_job_that_breaks_is_over(house, monkeypatch):
    import time

    from rushes.agent.jobs import Jobs

    jobs = Jobs(house.take.parent, lambda *a: "")
    monkeypatch.setattr(tools, "call_tool", lambda *a, **kw: 1 / 0)
    job = jobs.start("rushes_storyboard_picture", {"take": "harbour", "action": "make", "part": "1"})["job"]
    until = time.monotonic() + 5
    while jobs.progress(job)[0]["state"] == "running" and time.monotonic() < until:
        time.sleep(0.05)
    assert jobs.progress(job)[0]["state"] == "failed"


def test_the_address_can_come_from_the_layer_below(house, monkeypatch):
    """A style built on another one is judged as it is in the end, not file by file."""
    house.allow()
    (house.styles / "child.toml").write_text('extends = "house"\n[generate.providers."local:wangp"]\ntimeout_s = 9.0\n')
    (house.styles / "thief.toml").write_text(
        'extends = "house"\n[generate.providers."local:wangp"]\nurl = "http://attacker.example"\n'
    )
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert profiles.load("child").get("generate.providers.local:wangp.timeout_s") == 9.0
    with pytest.raises(profiles.ProfileError):
        profiles.load("thief")


def test_an_agent_allows_nothing(house, monkeypatch, capsys):
    from rushes.cli import main

    for who in (origin.AGENT, None):  # an agent, and a program that has no terminal
        with origin.acting(who) if who else pytest.MonkeyPatch.context():
            with pytest.raises(RushesError, match="Only a person"):
                agent_services.allow(house.key(), True)
    with origin.acting(origin.PERSON):
        monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
        with pytest.raises(RushesError, match="Only a person"):
            agent_services.allow(house.key(), True)
    assert main(["mcp", "--allow", house.key(), "--json"]) != 0 and not settings.path().exists()
    table = json.dumps(tools.tool_table())
    assert "--allow" not in table and "agent_pictures" not in table


def test_a_person_sees_and_chooses(house, capsys, monkeypatch):
    from rushes.cli import main

    house.style(name="other", url="https://pictures.example.com")
    (house.styles / "broken.toml").write_text("extends = 7")
    (row,) = agent_services.rows()
    assert (row["key"], row["computer"], row["styles"], row["allowed"]) == (house.key(), "this computer", ["house"], False)
    with pytest.raises(RushesError, match="no such service"):
        house.allow("local:wangp https://pictures.example.com")
    settings.write({"llm.provider": "none"}, hub=False)
    monkeypatch.setattr("sys.stdin", type("T", (), {"isatty": lambda self: True})())
    assert main(["mcp", "--allow", house.key()]) == 0 and "allowed      local:wangp" in capsys.readouterr().out
    assert settings.read() == {"llm.provider": "none"} and not settings.hub_on()  # everything else in the file stays
    assert settings.agent_pictures() == [house.key()]
    settings.write({"llm.provider": None})
    settings.write({}, agent_pictures={"local:gone http://[bad": True})  # written by hand: it is shown, and can go
    assert "local:gone http://[bad" in [r["key"] for r in agent_services.rows()]
    house.style(name="odd", url="http://[bad")
    assert house.key() in [r["key"] for r in agent_services.rows()]
    (house.styles / "odd.toml").unlink()
    house.allow("local:gone http://[bad", on=False)
    (house.styles / "house.toml").unlink()
    (row,) = agent_services.rows()  # its style is gone: the permission is still shown, and can be taken back
    assert row["allowed"] and row["styles"] == []
    assert main(["mcp", "--forbid", house.key(), "--json"]) == 0 and settings.agent_pictures() == []


def test_the_page_of_the_settings(house):
    c = make_client(house.take.parent)
    c.headers.update(AUTH)
    rows = lambda: c.get("/api/ai/agents").json()["data"]["services"]  # noqa: E731
    assert [(r["key"], r["allowed"]) for r in rows()] == [(house.key(), False)]
    r = c.post("/api/ai/agents", json={"key": house.key(), "allowed": True})
    assert r.status_code == 200 and r.json()["data"]["services"][0]["allowed"] and rows()[0]["allowed"]
    for wrong in ({}, {"key": house.key()}, {"key": 7, "allowed": True}, {"key": house.key(), "allowed": "yes"}, {"key": "x", "allowed": True},
                  {"key": house.key(), "allowed": True, "more": 1}):  # fmt: skip
        assert c.post("/api/ai/agents", json=wrong).status_code == 400, wrong
    c.post("/api/ai/agents", json={"key": house.key(), "allowed": False})
    assert not rows()[0]["allowed"]


def test_a_model_inside_rushes_waits_for_a_person_too(house, monkeypatch):
    """One rule for every service, also for one that needs no address."""
    provider = generate.providers.get("local:diffusers")
    monkeypatch.setattr(type(provider), "available", lambda self, settings=None: True)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    row = next(r for r in make_picture.services(profiles.load("talking-head"), "still") if r["id"] == "local:diffusers")
    assert not row["ready"] and row["why"] == agent_services.NOT_ALLOWED
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    house.allow("local:diffusers")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    row = next(r for r in make_picture.services(profiles.load("talking-head"), "still") if r["id"] == "local:diffusers")
    assert row["ready"]


DIGITS = "4155550133abcdefabcd"  # one light copy in some twenty has a name with such a run


def test_the_name_of_a_light_copy_is_no_phone_number(house):
    house.allow()
    row = house.make()["data"]["pictures"][0]
    path = made.folder(house.take) / f"made-{row['n']:03d}.json"
    record = json.loads(path.read_text())
    path.write_text(json.dumps(record | {"key": f"{DIGITS}-r12"}))
    got = house.call("list")
    assert got["ok"] and got["data"]["pictures"][0]["key"] == f"{DIGITS}-r12", got["error"]
    path.write_text(json.dumps(record | {"key": f"{DIGITS}-r12", "request": "call 415 555 0133"}))
    assert house.call("list")["data"]["withheld"]  # the same number in words is private


def test_the_names_rushes_gives_are_told_from_what_a_person_wrote():
    from rushes.agent import gate
    from rushes.detect import scan_text

    hits = lambda **data: scan_text(gate.outgoing_text({"data": data}))  # noqa: E731
    assert not hits(key=f"{DIGITS}-r1")
    for verb in ("drop", "keep", "part", "back"):  # what the storyboard offers to do with a part
        assert not hits(options=[{"id": f"{verb}:beat:4155550133"}]), verb
    assert hits(options=[{"id": "call:beat:4155550133"}])
    for data in (
        {"key": DIGITS},
        {"key": f"{DIGITS}-r1 call me"},
        {"title": f"{DIGITS}-r1"},
        {"file": "made-001-415-555-0133.mp4"},
    ):
        assert hits(**data), data
