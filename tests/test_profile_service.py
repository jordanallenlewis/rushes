"""One profile with an AI service of its own, chosen in the studio (#1031): saved in its file, used by the storyboard, the
assistant and every run with it, and never by another profile."""

from __future__ import annotations

import tomllib

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import conversation, llm, profile_builder, profile_history, profiles, settings  # noqa: E402
from rushes.pipeline import Ctx  # noqa: E402
from rushes.serve import ai  # noqa: E402

from .test_serve_api import AUTH  # noqa: E402
from .test_serve_api import make_client as studio  # noqa: E402

HAND = '# mine\ndescription = "private"  # keep this\nextends = "talking-head"\n\n[cut]\nmax_pause = 0.7\n'


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "home/settings.toml"))
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder-value-for-tests")
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    (tmp_path / "root/profiles").mkdir(parents=True)
    (tmp_path / "root/take1").mkdir()
    write(tmp_path / "root", "private", HAND)
    write(tmp_path / "root", "public", HAND)
    return tmp_path / "root"


def make_client(root):
    """The studio, started with --profile-path: a profiles folder that is only there may name no service."""
    return studio(root, profile_paths=[str(root / "profiles")])


def write(root, name, text):
    (root / f"profiles/{name}.toml").write_text(text, encoding="utf-8")


def llm_of(root, name):
    return profiles.load(name, [str(root / "profiles")]).section("llm")


def choose(root, name, service, model=None):
    body = {"profile": name, "service": service} | ({"model": model} if model else {})
    return make_client(root).post("/api/ai/choose", headers=AUTH, json=body)


def asked(root, name):
    """Who is asked with this profile, in order."""
    return [t.provider.cfg["provider"] for t in llm.tiers(llm_of(root, name))[0]]


def test_the_choice_is_saved_in_the_profile_and_nowhere_else(root):
    settings.write({"llm.provider": "none"})
    before = settings.path().read_bytes()
    r = choose(root, "public", "openai", "m1")
    assert r.status_code == 200 and r.json()["data"] == {"service": "openai", "profile": "public", "off_too": []}
    assert asked(root, "public") == ["openai"] and llm_of(root, "public")["model"] == "m1"
    assert asked(root, "private") == [] and settings.path().read_bytes() == before
    text = (root / "profiles/public.toml").read_text(encoding="utf-8")
    assert text.startswith(HAND.rstrip("\n")) and "placeholder-value" not in text
    assert (root / "profiles/private.toml").read_text(encoding="utf-8") == HAND


@pytest.mark.parametrize("service, who", [("none", []), ("local", []), ("cli:codex", ["cli:codex"]), ("openai", ["openai"])])
def test_nothing_of_the_choice_for_all_profiles_shows_through(root, service, who):
    """The jobs, services and pictures allowed for all profiles are not allowed for this one."""
    ai.choose_jobs({"mode": "best", "frames": True, "services": ["cli:claude-code"], "pins": {"plan": "cli:claude-code"}})
    assert choose(root, "public", service, "m1" if service == "openai" else None).status_code == 200
    for job in ("plan", "storyboard", "notes", "judge"):
        cfg = {**llm_of(root, "public"), "job": job}
        assert [t.provider.cfg["provider"] for t in llm.tiers(cfg)[0]] == who
    if service != "none":
        assert llm_of(root, "public")["frames"] is False and llm_of(root, "public")["routing"] == ""


def test_the_storyboard_and_assistant_use_the_choice_of_the_profile(root, monkeypatch):
    from rushes.storyboard import propose

    settings.write({"llm.provider": "openai", "llm.model": "everybody", "llm.api_key_env": "OPENAI_API_KEY"})
    choose(root, "private", "none")
    choose(root, "public", "openai", "mine")
    seen = []
    monkeypatch.setattr(
        llm.Provider, "complete", lambda self, *a, **k: seen.append((self.cfg["job"], self.cfg.get("model"))) or "{}"
    )
    for name in ("private", "public"):
        ctx = Ctx(root / "take1", root / f"take1/_rushes/{name}", profiles.load(name, [str(root / "profiles")]))
        ctx.work.mkdir(parents=True, exist_ok=True)
        propose.Story(ctx, {}, [], lambda *a, **k: None).ask("parts", "a line", {"type": "object"})
        conversation._answer(ctx, "why?", [], None, None)
        if name == "private":
            assert not seen
    assert set(seen) == {("storyboard", "mine"), ("notes", "mine")}


def test_the_screen_shows_what_holds_for_this_profile(root):
    c = make_client(root)
    get = lambda name: c.get(f"/api/ai?profile={name}", headers=AUTH).json()["data"]  # noqa: E731
    assert [get("public")[k] for k in ("own", "here", "can_choose")] == [False, False, True]
    assert [get("talking-head")[k] for k in ("own", "here", "can_choose")] == [False, False, False]
    choose(root, "public", "none")
    assert [get("public")[k] for k in ("own", "here", "provider")] == [True, True, "none"]
    choose(root, "public", "inherit")
    assert [get("public")[k] for k in ("own", "here", "provider")] == [False, False, "auto"]


def test_the_page_for_all_profiles_never_shows_one_profile(root):
    """A person's own profile may be called like the one a new project starts with."""
    write(root, "talking-head", 'extends = "builtin:talking-head"\n')
    choose(root, "talking-head", "openai", "m1")
    d = make_client(root).get("/api/ai", headers=AUTH).json()["data"]
    assert d["provider"] == "auto" and d["own"] is False
    assert ai.check_row()["state"] == "skipped"


# ------------------------------------------------------------------------------------- profiles built on one another
def test_a_service_stays_with_its_profile_and_no_ai_holds_for_what_is_built_on_it(root):
    write(root, "child", 'extends = "public"\n')
    choose(root, "public", "openai", "m1")
    assert asked(root, "public") == ["openai"] and asked(root, "child") == []
    assert llm_of(root, "child")["provider"] == "auto" and llm_of(root, "child")["model"] == ""
    r = choose(root, "public", "none")
    assert r.json()["data"]["off_too"] == ["child"] and llm_of(root, "child")["provider"] == "none"


@pytest.mark.parametrize("first", ["hand", "studio"])
def test_a_service_after_no_ai_leaves_what_is_built_on_it_off(root, first):
    settings.write({"llm.provider": "openai", "llm.model": "everybody", "llm.api_key_env": "OPENAI_API_KEY"})
    write(root, "child", 'extends = "private"\n')
    if first == "hand":
        write(root, "private", HAND + '\n[llm]\nprovider = "none"\n')
    else:
        choose(root, "private", "none")
    for _ in range(2):  # also when it is chosen again
        assert choose(root, "private", "cli:codex").status_code == 200
        assert asked(root, "private") == ["cli:codex"] and asked(root, "child") == []


def test_follow_the_settings_is_refused_when_it_would_turn_a_service_on_elsewhere(root):
    settings.write({"llm.provider": "openai", "llm.model": "everybody", "llm.api_key_env": "OPENAI_API_KEY"})
    write(root, "child", 'extends = "private"\n')
    choose(root, "private", "none")
    before = (root / "profiles/private.toml").read_bytes()
    r = choose(root, "private", "inherit")
    assert r.status_code == 400 and "child builds on private" in r.text and "choose for child first" in r.text
    assert (root / "profiles/private.toml").read_bytes() == before
    choose(root, "child", "none")
    assert choose(root, "private", "inherit").status_code == 200
    assert asked(root, "private") == ["openai"] and asked(root, "child") == []


def test_job_choices_count_as_a_service_too(root):
    """The provider stays "auto" and still the words would go somewhere else."""
    ai.choose_jobs({"mode": "best", "frames": False, "services": ["cli:codex"], "pins": {}})
    write(root, "child", 'extends = "private"\n')
    write(root, "private", HAND + '\n[llm]\nprovider = "auto"\nrouting = ""\nservices = []\n')
    assert choose(root, "private", "inherit").status_code == 400


# ------------------------------------------------------------------------------------------------ keeping the choice
@pytest.mark.parametrize("service", ["none", "cli:codex"])
def test_the_choice_stays_when_the_questions_are_saved_again(root, service):
    answers = {"name": "Family Show", "base_profile": "talking-head"}
    profile_builder.save_profile(answers)
    assert choose(root, "family-show", service).status_code == 200
    c = make_client(root)
    r = c.post("/api/profile/save", headers=AUTH, json={"answers": answers | {"pacing": "tight"}, "overwrite": True})
    assert r.status_code == 200, r.text
    assert llm_of(root, "family-show")["provider"] == service
    r = c.post("/api/profile/save", headers=AUTH, json={"answers": answers | {"name": "Other"}, "copy_of": "family-show"})
    assert r.status_code == 200, r.text
    assert llm_of(root, "other")["provider"] == ("none" if service == "none" else "auto"), "nobody chose a service for it"


def test_a_broken_file_that_speaks_of_ai_is_not_replaced(root):
    """Nobody can tell what it said, and the new file would follow the settings."""
    answers = {"name": "Family Show", "base_profile": "talking-head"}
    path = profile_builder.save_profile(answers)
    path.write_text('[llm]\nprovider = "none\n', encoding="utf-8")
    with pytest.raises(profile_builder.ProfileBuilderError, match="save under another name"):
        profile_builder.save_profile(answers, overwrite=True)
    path.write_text("[cut]\nmax_pause = = 1\n", encoding="utf-8")
    assert profile_builder.save_profile(answers, overwrite=True) == path


def test_what_was_in_the_file_before_can_be_restored(root):
    choose(root, "public", "none")
    versions = profile_history.versions(root / "profiles/public.toml")
    assert versions and "AI service" in str(versions[0])


# ----------------------------------------------------------------------------------------------------------- refused
@pytest.mark.parametrize(
    "body, said",
    [
        ({"profile": "talking-head", "service": "none"}, "comes with Rushes"),
        ({"profile": "../private", "service": "none"}, "not a profile name"),
        ({"profile": "", "service": "none"}, "not a profile name"),
        ({"profile": None, "service": "none"}, "must be a string"),
        ({"profile": "nobody", "service": "none"}, "no profile named"),
        ({"profile": "public", "service": "openai"}, "needs a model name"),
        ({"profile": "public", "service": "anthropic", "model": "m"}, "ANTHROPIC_API_KEY is not set"),
        ({"service": "inherit"}, "service 'inherit'"),
        ({"profile": "public", "service": "jobs", "jobs": {}}, "unknown field 'jobs'"),
    ],
)
def test_a_choice_that_cannot_be_saved_is_refused_and_changes_nothing(root, monkeypatch, body, said):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    before = {p.name: p.read_bytes() for p in (root / "profiles").glob("*.toml")}
    r = make_client(root).post("/api/ai/choose", headers=AUTH, json=body)
    assert r.status_code in (400, 404) and said in r.text
    assert {p.name: p.read_bytes() for p in (root / "profiles").glob("*.toml")} == before and not settings.exists()


def test_a_shared_style_is_refused(root, monkeypatch):
    """It came from somebody else and is updated from there: a choice in it would be lost, or travel on."""
    path = root / "profiles/private.toml"
    before = path.read_bytes()
    monkeypatch.setattr(profiles, "shared_file", lambda p: p.name == "private.toml")
    r = choose(root, "private", "none")
    assert r.status_code == 400 and "make a copy" in r.text and path.read_bytes() == before
    assert not ai.can_choose("private", [str(root / "profiles")])


def test_an_agent_session_chooses_no_service(root, monkeypatch):
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    r = choose(root, "public", "local")
    assert r.status_code == 400 and "agent session" in r.text
    assert (root / "profiles/public.toml").read_text(encoding="utf-8") == HAND


def test_a_file_the_line_editor_cannot_follow_is_left_alone(root):
    text = 'llm = { provider = "none" }\n' + HAND
    write(root, "public", text)
    r = choose(root, "public", "cli:codex")
    assert r.status_code == 400 and (root / "profiles/public.toml").read_text(encoding="utf-8") == text


def test_the_file_names_every_setting_that_says_who_is_asked():
    from rushes.schema import SPEC

    assert set(profiles.SERVICE_KEYS) <= set(SPEC["llm"]) and set(ai._UNSET) == set(profiles.SERVICE_KEYS) - {"provider"}
    # a new key of this section that decides who gets the words belongs in SERVICE_KEYS
    assert set(SPEC["llm"]) - set(profiles.SERVICE_KEYS) == {
        *("base_url", "local_urls", "local_model", "thinking", "detect_timeout", "timeout", "max_tokens", "seed"),
        "structured_output",
    }


def test_a_file_with_a_choice_is_plain_toml(root):
    choose(root, "public", "cli:codex")
    doc = tomllib.loads((root / "profiles/public.toml").read_text(encoding="utf-8"))
    assert doc["llm"] == {
        **{"provider": "cli:codex", "model": "", "api_key_env": "", "detect": False},
        **{"routing": "", "services": [], "pins": [], "frames": False},
    }


@pytest.mark.parametrize("own", ["", "[llm]\nseed = 3\n", "llm.seed = 3\n", "llm = {timeout = 50}\n"])
def test_no_ai_that_came_from_below_stays_when_the_questions_are_saved_again(root, own):
    """The file that is replaced said nothing itself; the profile it was built on said No AI."""
    write(root, "quiet", 'extends = "talking-head"\n\n[llm]\nprovider = "none"\n')
    write(root, "kid", 'extends = "quiet"\n' + own)
    settings.write({"llm.provider": "openai", "llm.model": "everybody", "llm.api_key_env": "OPENAI_API_KEY"})
    folder = root / "profiles"
    profile_builder.save_profile({"name": "kid"}, overwrite=True, directory=folder, search=[str(folder)])
    assert llm_of(root, "kid")["provider"] == "none" and asked(root, "kid") == []


def test_no_ai_stays_two_steps_up_when_the_questions_are_saved_again(root):
    """quiet says No AI, kid is built on it with a service of its own, grand on kid. Saving kid again takes quiet away from grand."""
    settings.write({"llm.provider": "openai", "llm.model": "everybody", "llm.api_key_env": "OPENAI_API_KEY"})
    write(root, "quiet", 'extends = "talking-head"\n\n[llm]\nprovider = "none"\n')
    write(root, "kid", 'extends = "quiet"\n')
    write(root, "grand", 'extends = "kid"\n')
    got = choose(root, "kid", "openai", "mine")
    assert got.status_code == 200, got.text
    assert asked(root, "kid") == ["openai"] and asked(root, "grand") == []
    folder = root / "profiles"
    profile_builder.save_profile({"name": "kid"}, overwrite=True, directory=folder, search=[str(folder)])
    assert asked(root, "kid") == ["openai"] and asked(root, "grand") == []


@pytest.mark.parametrize("job", ["creative", "concept", "judge"])
@pytest.mark.parametrize("previous", ["auto", "cli:codex", "none"])
@pytest.mark.parametrize("chosen", ["cli:claude-code", "none", "local"])
def test_thumbnail_requests_use_only_the_chosen_service_and_text(root, monkeypatch, job, previous, chosen):
    from rushes.disclosure import FRAMES_KEY
    from rushes.thumbs import concept, creative, judge

    from .test_thumbs_judge import _card

    judge_provider = "none" if previous == "none" else "auto"
    write(
        root,
        "public",
        HAND
        + f"""
[thumbnails.creative]
provider = "{previous}"
send_frames = true
[thumbnails.judge]
provider = "{judge_provider}"
send_frames = true
""",
    )
    assert choose(root, "public", chosen).status_code == 200
    profile = profiles.load("public", [str(root / "profiles")])
    sent = []

    def capture(self, system, user, *args, **kwargs):
        sent.append((self.cfg["provider"], self.cfg.get("images"), user))
        return "{}"

    monkeypatch.setattr(llm.Provider, "complete", capture)
    for cfg in (profile.tree(), profile.values):
        sent.clear()
        if job == "judge":
            judge.judge([_card(root, "a"), _card(root, "b")], cfg)
        else:
            request = creative.CreativeRequest("Title", "line", [], "", (1280, 720), send_frames=True, frames=[b"picture"])
            (concept.write_concepts if job == "concept" else creative.write_creative)(cfg, request)
        assert bool(sent) == (previous != "none" and chosen == "cli:claude-code")
        for provider, images, user in sent:
            assert provider == "cli:claude-code"
            assert not images and FRAMES_KEY not in user


@pytest.mark.parametrize("source, destination", [("none", "cli:codex"), ("cli:codex", "none")])
@pytest.mark.parametrize("by_path", [True, False], ids=["windows", "posix"])
def test_no_ai_wins_on_replace(root, monkeypatch, source, destination, by_path):
    if by_path:
        monkeypatch.setattr(profile_builder, "_supports_profile_dir_fd", lambda: False)
    for name, service in (("one", source), ("two", destination)):
        profile_builder.save_profile({"name": name})
        assert choose(root, name, service).status_code == 200
    body = {"answers": {"name": "two"}, "overwrite": True, "copy_of": "one"}
    response = make_client(root).post("/api/profile/save", headers=AUTH, json=body)
    assert response.status_code == 200, response.text
    assert llm_of(root, "two")["provider"] == "none"
    assert llm_of(root, "one")["provider"] == source


@pytest.mark.parametrize("platform, encoding", [("win32", "utf-8-sig"), ("win32", "cp1252"), ("darwin", "utf-8-sig")])
def test_choice_reads_existing_profile_text(root, monkeypatch, platform, encoding):
    from types import SimpleNamespace

    from rushes import cache

    monkeypatch.setattr(profiles, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(cache, "_on_windows", lambda: platform == "win32")
    monkeypatch.setattr(cache.locale, "getencoding", lambda: "cp1252")
    path = root / "profiles/private.toml"
    path.write_bytes(("# café\r\n" + HAND).encode(encoding))
    assert llm_of(root, "private")["provider"] == "auto"
    ai.choose_for("private", [str(path.parent)], "none")
    assert llm_of(root, "private")["provider"] == "none"
    saved = cache.read_text_shared(path)
    assert "café" in saved
    with profiles.as_if({path: saved}):
        assert profiles._read(path.with_name("Private.toml"))["llm"]["provider"] == "none"


def test_a_profile_found_beside_the_videos_gets_no_service(root):
    """Nobody named the folder, so it may be somebody else's. The answer says how to use the profile."""
    before = (root / "profiles/public.toml").read_text(encoding="utf-8")
    r = studio(root).post("/api/ai/choose", headers=AUTH, json={"profile": "public", "service": "openai", "model": "m1"})
    assert r.status_code == 400 and "--profile-path" in r.text
    assert (root / "profiles/public.toml").read_text(encoding="utf-8") == before
