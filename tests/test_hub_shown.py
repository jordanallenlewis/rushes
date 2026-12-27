"""What a person sees of a shared style is what they get (#826): the version that was shown, or nothing; and a list of its
settings that is the very difference the installed style makes."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import hub, hub_kept, hub_styles, share  # noqa: E402
from rushes import profiles as P  # noqa: E402
from rushes.profile_builder import user_profiles_dir  # noqa: E402
from rushes.serve.runs import Runs  # noqa: E402
from tests.test_serve_api import make_client  # noqa: E402
from tests.test_serve_hub import ONE, REF, _get, _post, _sign_in  # noqa: E402

NEW = "[cut]\nmax_pause = 1.8\n"


@pytest.fixture
def started():
    return []


@pytest.fixture
def api(fake_hub, tmp_path, monkeypatch, started):
    root = tmp_path / "root"
    (root / "take1").mkdir(parents=True)
    (root / "take1" / "take.mp4").write_bytes(b"\x00" * 10)
    runs = Runs(root)

    class View:
        def view(self):
            return {"run_id": "r"}

    monkeypatch.setattr(runs, "start", lambda _t, _p, _o, argv, _e: started.append(argv) or View())
    monkeypatch.setattr(
        "rushes.serve.looks.Looks.start", lambda _s, take, style, _p: started.append(style) or {"style": style, "take": take.name}
    )
    return make_client(root, runs=runs)


# ---- the version that was shown
def _kept_here():
    d = share.hub_file(f"hub:{REF}@1").parent
    return sorted(p.name for p in d.glob("*.toml")) if d.is_dir() else []


@pytest.mark.parametrize(
    ("path", "body"),
    [("get", {"name": "mine", "yes": True}), ("fork", {"name": "own", "yes": True}), ("try", {"take": "take1"}), ("look", {"take": "take1"})],
)  # fmt: skip
def test_a_version_that_moved_is_not_taken(api, fake_hub, started, path, body):
    shown = _get(api, ONE)["version"]
    fake_hub.add(f"{REF}@2", NEW)
    n = len(started)
    d = _post(api, f"{ONE}/{path}", body | {"seen": shown}, 409)
    assert (d["code"], d["latest"]) == ("changed", 2)
    assert not list(user_profiles_dir().iterdir()) and len(started) == n and _kept_here() == []
    done = _post(api, f"{ONE}/{path}", body | {"seen": 2}, 202 if path in ("try", "look") else 200)  # looked at again
    assert done.get("version") == 2 or done["style"] == f"{REF}@2"
    if path == "get":
        assert hub_styles.mine() == {"mine": f"{REF}@2"}


def test_without_the_version_that_was_shown_nothing_is_done(api, fake_hub, started):
    for path, body in (("get", {"name": "mine", "yes": True}), ("fork", {"name": "own", "yes": True}), ("try", {"take": "take1"}), ("look", {"take": "take1"})):  # fmt: skip
        _post(api, f"{ONE}/{path}", body, 400)
        for bad in (True, "1", 0, -1, 10**9):
            _post(api, f"{ONE}/{path}", body | {"seen": bad}, 400)
    assert not list(user_profiles_dir().iterdir()) and not started
    fake_hub.add(f"{REF}@2", NEW)
    _post(api, f"{ONE}/get", {"name": "old", "version": 1, "yes": True})  # one that is named on purpose is that one
    assert hub_styles.mine() == {"old": f"{REF}@1"}


def test_an_update_takes_the_version_whose_changes_were_shown(api, fake_hub):
    _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})
    fake_hub.add(f"{REF}@2", NEW)
    assert _post(api, "/api/profiles/mine/update")["to"] == 2
    fake_hub.add(f"{REF}@3", "[cut]\nmax_pause = 0.3\n")
    before = (user_profiles_dir() / "mine.toml").read_bytes()
    _post(api, "/api/profiles/mine/update", {"yes": True}, 400)
    d = _post(api, "/api/profiles/mine/update", {"yes": True, "seen": 2}, 409)
    assert (d["code"], d["latest"]) == ("changed", 3)
    assert (user_profiles_dir() / "mine.toml").read_bytes() == before and hub_styles.mine() == {"mine": f"{REF}@1"}
    assert _post(api, "/api/profiles/mine/update")["to"] == 3
    assert _post(api, "/api/profiles/mine/update", {"yes": True, "seen": 3})["done"]
    d = _post(api, "/api/profiles/mine/update", {"yes": True, "seen": 3})  # twice, as from two windows
    assert d["to"] is None and d["current"] and hub_styles.mine() == {"mine": f"{REF}@3"}


def test_a_newest_version_that_was_taken_back_has_moved_too(api, fake_hub):
    fake_hub.add(f"{REF}@2", NEW)
    assert _get(api, ONE)["version"] == 2
    del fake_hub.styles[REF][2]
    fake_hub.sequence += 1
    d = _post(api, f"{ONE}/get", {"name": "mine", "seen": 2, "yes": True}, 409)
    assert (d["code"], d["latest"]) == ("changed", 1) and not hub_styles.mine()


def test_with_the_site_gone_a_moment_later_it_is_still_the_version_shown(api, fake_hub):
    """The copy here may be older than what the page showed: then nothing, never the older one."""
    hub.search()  # keeps a copy with version 1
    fake_hub.add(f"{REF}@2", NEW)
    assert _get(api, ONE)["version"] == 2
    fake_hub.close()
    r = _post(api, f"{ONE}/get", {"name": "mine", "seen": 2, "yes": True}, 503)
    assert r["code"] == "unreachable" and not hub_styles.mine()
    assert _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})["done"]
    assert hub_styles.mine() == {"mine": f"{REF}@1"}


def test_what_it_does_is_told_of_the_version_on_the_page(api, fake_hub):
    fake_hub.add(f"{REF}@2", NEW)
    for version, pause in ((1, 1.5), (2, 1.8)):
        d = _post(api, f"{ONE}/compare", {"with": "short-vertical", "version": version})
        rows = {c["key"]: c["to"] for c in d["changes"]}
        assert d["version"] == version and rows["cut.max_pause"] == pause and d["facts"]["cut.max_pause"] == pause


def test_the_sample_is_the_one_of_the_version_on_the_page(api, fake_hub, monkeypatch):
    from tests.test_hub_client import _picture

    monkeypatch.setattr(hub, "POSTER_AGAIN_S", 0.0)
    pictures = {n: _picture(size=(64, 30 + n)) for n in (1, 2)}
    fake_hub.posters[REF] = pictures[1]
    fake_hub.sequence += 1
    one = api.get(f"{ONE}/poster.jpg?version=1", headers=_auth()).content
    fake_hub.add(f"{REF}@2", NEW)
    fake_hub.posters[REF] = pictures[2]
    two = api.get(f"{ONE}/poster.jpg?version=2", headers=_auth())
    assert two.status_code == 200 and _size(one) == (64, 31) and _size(two.content) == (64, 32)  # not the one remembered
    assert api.get(f"{ONE}/poster.jpg?version=3", headers=_auth()).status_code == 404  # none rather than another's
    for bad in ("x", "-1", "0", "1e3", "9" * 20):
        assert api.get(f"{ONE}/poster.jpg?version={bad}", headers=_auth()).status_code == 400, bad


def _auth():
    from tests.test_serve_api import AUTH

    return AUTH


def _size(raw):
    import io

    from PIL import Image

    return Image.open(io.BytesIO(raw)).size


def test_the_terminal_does_what_it_showed(fake_hub, monkeypatch):
    plan = hub_styles.get(REF, "mine")
    fake_hub.add(f"{REF}@2", NEW)
    plan.do()
    assert hub_styles.mine() == {"mine": f"{REF}@1"}
    plan = hub_styles.update("mine")
    fake_hub.add(f"{REF}@3", NEW)
    plan.do()
    assert hub_styles.mine() == {"mine": f"{REF}@2"} and plan.data["to"] == 2


# ---- a rating is about the version somebody used
def test_a_rating_is_about_the_version_that_was_tried(api, fake_hub):
    sam = "/api/hub/styles/sam/calm"
    fake_hub.add("sam/calm@1")
    _sign_in(api)
    hub_kept.note_tried("sam/calm", 1)
    fake_hub.add("sam/calm@2", NEW)
    d = _get(api, sam)
    assert d["version"] == 2 and d["used"]["version"] == 1  # the page can say so
    _post(api, f"{sam}/rating", {"stars": 5})
    assert _rated(fake_hub) == 1
    hub_styles.bring("sam/calm@2")
    hub_styles.get("sam/calm@2", "mine").do()
    assert _get(api, sam)["used"]["version"] == 2
    _post(api, f"{sam}/rating", {"stars": 5})
    assert _rated(fake_hub) == 2
    _post(api, f"{sam}/rating", {"stars": 5, "version": 1})
    assert _rated(fake_hub) == 1


def _rated(fake_hub):
    return [json.loads(b)["version"] for m, _p, _h, b in fake_hub.asked if m == "PUT"][-1]


# ---- the settings are the ones that would be installed
QUIET = {  # only the lock says these
    "render.width": 3840, "render.height": 2160, "render.fps": 60, "shorts.count": 10, "captions.burn": False,
    "bokeh.enabled": True, "graphics.type": {"accent": 3},
}  # fmt: skip


def _hide(fake_hub, ref=f"{REF}@1", quiet=QUIET, **more):
    """A style whose file says little, and whose lock says much more: every hash is right."""
    fake_hub.add(ref)
    name, _, n = ref.partition("@")
    raw, lock, changes = fake_hub.styles[name][int(n)]
    doc = json.loads(lock)
    for k, v in quiet.items():
        doc["shared"][k] = {**doc["shared"][k], **v} if isinstance(v, dict) else v
    doc["shared"] |= more
    text = json.dumps(doc, indent=1, sort_keys=True) + "\n"
    old = share.read(raw)
    old.share["values_sha256"] = share.sha256(text)
    fake_hub.styles[name][int(n)] = (old.text().encode(), text.encode(), changes)
    fake_hub.sequence += 1


def _really(name: str) -> dict:
    """What the installed style does differently from the built-in one it builds on, by the program that runs it."""
    rows = P.diff(P.load("builtin:talking-head"), P.load(name))
    return {k: b for k, _a, b in rows if k not in ("description", "brand")}


@pytest.mark.parametrize("hidden", [False, True])
def test_the_settings_shown_are_the_ones_really_installed(api, fake_hub, hidden):
    if hidden:
        _hide(fake_hub)
    d = _post(api, f"{ONE}/compare", {"with": "talking-head", "version": 1})
    plan = _post(api, f"{ONE}/get", {"name": "mine"})
    _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})
    really = _really("mine")
    assert {r["key"]: r["value"] for r in d["settings"]} == {r["key"]: r["value"] for r in plan["changes"]} == really
    assert all(r["label"] for r in d["settings"])
    assert {r["key"]: r["to"] for r in d["changes"]} == really  # compared with that built-in, it is the same list
    assert "qa.max_pause" in really  # a check that follows from the pauses is part of it
    if hidden:
        # captions.burn is off in that wide built-in too; what differs is that the style itself decides it
        assert (
            QUIET.keys() - {"captions.burn"} | {"captions.subtitles"} <= really.keys()
            and d["facts"]["render.width"] == 3840
            and d["facts"]["captions.burn"] is False
        )
        assert f"It changes {len(really)} settings:" in plan["lines"]


def test_a_setting_this_rushes_does_not_know_is_named(api, fake_hub):
    _hide(fake_hub, **{"captions.sparkle": 3})
    d = _post(api, f"{ONE}/compare", {"with": "talking-head", "version": 1})
    assert d["gone"] == ["captions.sparkle"]


def test_publishing_shows_what_the_lock_adds(api, fake_hub):
    """A profile of yours on top of somebody's style: what that style's lock says goes out with yours."""
    _hide(fake_hub)
    _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})
    _sign_in(api)
    plan = _post(api, "/api/profiles/mine/publish", {"name": "mine-too"})
    said = {r["key"]: r["value"] for r in plan["settings"]}
    assert said == _really("mine") and said["render.fps"] == 60
    text = "\n".join(plan["lines"])
    from rushes.style_notes import label

    assert not [k for k in said if f"  {label(k)}: {hub_styles.say(said[k])}" not in text]
    assert f"It changes {len(said)} settings" in text


def test_a_rating_after_a_finished_video_is_about_its_version(api, fake_hub, tmp_path):
    sam = "/api/hub/styles/sam/calm"
    fake_hub.add("sam/calm@1")
    fake_hub.add("sam/calm@2", NEW)
    run = tmp_path / "root" / "take1" / "_rushes" / "sam--calm"
    (run / "out").mkdir(parents=True)
    (run / "out" / "master.mp4").write_bytes(b"x")
    assert _get(api, sam)["used"] == {"videos": 1, "tried": False, "version": 0}  # which one is not written there
    (run / "state.json").write_text(json.dumps({"shared_styles": ["sam/calm@1"], "stages": {}}))
    _sign_in(api)
    assert _get(api, sam)["used"] == {"videos": 1, "tried": False, "version": 1}
    _post(api, f"{sam}/rating", {"stars": 5})
    assert _rated(fake_hub) == 1
    for bad in ("[" * 100_000, '{"shared_styles": [7, "sam/calm@x", "other/x@9", {}]}', "[]"):
        (run / "state.json").write_text(bad)
        assert _get(api, sam)["used"]["version"] == 0
