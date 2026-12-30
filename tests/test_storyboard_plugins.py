"""Deterministic plugin suggestions, project edits and the approved jobs, without a renderer."""

import json
from copy import deepcopy

import pytest

from rushes import edit_log, first_setup, origin, plugin_catalogue, plugin_inventory, plugin_preferences
from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.serve import start
from rushes.storyboard import approve, bind, edits, plugins, propose

from .storyboard_look import TEXT, profile, spoken

NOTES = "Add a title card. Show “the hull” as I say it."
CINETIC = "graphics/cinetic"
HYPERFRAMES = "graphics/hyperframes"
BLOODSHOT = "graphics/bloodshot"


@pytest.fixture(autouse=True)
def inventory(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_preferences, "_path", lambda: tmp_path / "prefs.json")
    rows = {
        row["id"]: row | {"ready": True, "installable": False, "reason": "", "files_sha256": "f" * 64}
        for row in plugin_catalogue.catalogue()
    }
    monkeypatch.setattr(plugin_inventory, "status", lambda eid, *, work=None: rows[eid])
    return rows


def sketch(take, notes=NOTES, *, text=TEXT, **overrides):
    p = profile(
        **{
            "style.notes": notes,
            "graphics.enabled": True,
            "graphics.title_card": {"template": "title-card/clean", "title": "Restoring an oak boat", "hold": 2.5},
            "brand_values.accent_color": "#ffaa22",
            **overrides,
        }
    )
    look = spoken(text)
    look["files"][0]["kind"] = "video"
    maker = propose.Maker(take, p, take / "run", threads=1)
    doc = maker.sketch(look)[-1]
    maker.write(doc)
    doc = read_artifact(maker.dir / "proposal.json", "storyboard")
    heard = {"talk.mp4": look["files"][0]["words"]}
    return doc, edits.words_of(doc, heard), heard


def operation(beat, decision="use", **value):
    return {
        "schema": edit_log.SCHEMA,
        "op": beat["id"].split(":")[1],
        "by": "person",
        "at": "2026-01-01T00:00:00Z",
        "set": [
            {
                "entry": f"beats/{beat['id']}/plugin",
                "to": {"id": beat["plugin_offer"]["id"], "decision": decision, "fallback": "recording", **value},
            }
        ],
    }


@pytest.mark.parametrize(
    "notes",
    [
        "",
        "Just cuts. " + NOTES,
        NOTES + " Only simple cuts.",
        "No title card.",
        "Show the total as I say it.",
        "Show “a missing fact” as I say it.",
        "Don't show “the hull” as I say it.",
        "The hull is oak.",
    ],
)
def test_no_request_or_no_evidence(tmp_path, notes):
    doc, _, _ = sketch(tmp_path, notes, text=[*TEXT, "Add a title card . Show “the hull” as I say it ."])
    assert all("plugin_offer" not in b and b["plugin_reason"] for b in doc["beats"])


def test_title_and_evidence(tmp_path):
    doc, _, _ = sketch(tmp_path)
    offers = [b["plugin_offer"] for b in doc["beats"] if "plugin_offer" in b]
    assert [o["id"] for o in offers] == [CINETIC, HYPERFRAMES]
    for o in offers:
        assert o["reason"].count(".") == 1 and o["alternative"] == "Keep the recording."
        assert o["estimate"] == "No estimate yet" and o["preview_id"] is None
        assert str(tmp_path) not in json.dumps(o) and "hidden" not in o
        assert o["params"]["colors"]["accent"] == "#ffaa22"
    assert offers[1]["params"]["onsets"] == "0.0,0.3"
    assert offers[1]["anchors"] == [["The", 12.0, 12.25], ["hull", 12.3, 12.55]]
    doc, _, _ = sketch(tmp_path, "Show the total as I say it.", text=["The total was 42 after two seasons ."])
    assert doc["beats"][0]["plugin_offer"]["params"]["title"] == "42"


@pytest.mark.parametrize(
    "overrides",
    [
        {"graphics.enabled": False},
        {"stages.skip": ["graphics"]},
        {"graphics.engine": "local-unreviewed"},
        {"graphics.type": {"entrance": "none"}, "graphics.title_card": {"title": "東京", "template": "title-card/clean"}},
    ],
)
def test_settings_and_unsupported_script(tmp_path, overrides):
    doc, _, _ = sketch(tmp_path, **overrides)
    assert not plugins.visible(doc, {}, tmp_path)


def test_install_does_not_accept(tmp_path, inventory):
    inventory[CINETIC].update(ready=False, installable=True, files_sha256="")
    inventory[HYPERFRAMES].update(ready=False, installable=False, files_sha256="", reason="This system is unsupported.")
    doc, said, _ = sketch(tmp_path)
    b = doc["beats"][0]
    assert b["plugin_offer"]["installable"] and b["plugin_offer"]["download_bytes"] > 0
    assert doc["beats"][-1]["plugin_reason"] == "This system is unsupported."
    op = operation(b)
    with pytest.raises(RushesError, match="Install"):
        plugins.stamp(doc, {}, op, tmp_path)
    inventory[CINETIC].update(ready=True, installable=False, files_sha256="a" * 64)
    assert plugins.visible(doc, {}, tmp_path)[b["id"]]["ready"]
    assert "plugin" not in approve.parts_of(doc, {}, said)[0]
    plugins.stamp(doc, {}, op, tmp_path)
    entries = edit_log.add_up({}, [op])["entries"]
    choice = approve.parts_of(doc, entries, said)[0]["plugin"]
    assert choice["files_sha256"] == "a" * 64
    inventory[CINETIC].update(ready=False)
    shown = plugins.visible(doc, entries, tmp_path)[b["id"]]
    assert not shown["ready"] and shown["accepted"]
    with pytest.raises(RushesError, match="unavailable"):
        plugins.verify(choice, tmp_path)


@pytest.mark.parametrize(
    "extra",
    [
        {"id": "graphics/unknown"},
        {"id": HYPERFRAMES},
        {"decision": "run"},
        {"fallback": "another"},
        {"files_sha256": "0" * 64},
        {"params": {}},
        {"program": "run"},
    ],
)
def test_unsupported_edits(tmp_path, extra):
    doc, said, _ = sketch(tmp_path)
    op = operation(doc["beats"][0], **extra)
    with pytest.raises(RushesError):
        edits.check(doc, said, op)
    with pytest.raises(RushesError):
        plugins.stamp(doc, {}, op, tmp_path)


@pytest.mark.parametrize("scope", ["scene", "video", "always"])
def test_refusal_and_undo(tmp_path, scope):
    notes = NOTES + ' Show "two summers" as I say it.'
    doc, _, _ = sketch(tmp_path, notes)
    first, second, third = doc["beats"]
    op = operation(second, scope)
    plugins.stamp(doc, {}, op, tmp_path)
    entries, _ = edit_log.record(tmp_path, [op])
    assert plugin_preferences.preference(HYPERFRAMES)["hidden"] == (scope == "always")
    expected = {first["id"], third["id"]} if scope == "scene" else {first["id"]}
    assert set(plugins.visible(doc, entries["entries"], tmp_path)) == expected
    fresh, _, _ = sketch(tmp_path, notes)
    assert {b["id"] for b in fresh["beats"] if b.get("plugin_offer")} == expected
    undo = {k: v for k, v in op.items() if k not in ("set", "op")} | {"op": "undo", "undo": op["op"]}
    edit_log.record(tmp_path, [undo])
    assert not plugin_preferences.preference(HYPERFRAMES)["hidden"]
    assert len(plugins.visible(doc, edit_log.snapshot(tmp_path), tmp_path)) == 3
    assert len(plugins.visible(fresh, edit_log.snapshot(tmp_path), tmp_path)) == 3


def test_approval_and_pins(tmp_path, monkeypatch, inventory):
    doc, said, heard = sketch(tmp_path)
    ops = [operation(b) for b in doc["beats"] if b.get("plugin_offer")]
    for op in ops:
        edits.check(doc, said, op)
        plugins.stamp(doc, {}, op, tmp_path)
    entries = edit_log.add_up({}, ops)["entries"]
    monkeypatch.setattr(approve, "current", lambda *_, **__: (doc, "aabbccdd", entries, said, heard))
    run = tmp_path / "run"
    with origin.acting(origin.PERSON):
        inventory[CINETIC]["files_sha256"] = "b" * 64
        with pytest.raises(RushesError, match="changed"):
            approve.approve(tmp_path, run, "talking-head")
        inventory[CINETIC]["files_sha256"] = "f" * 64
        approve.approve(tmp_path, run, "talking-head")
    approved = approve.load(run)
    title, _, phrase = approved["parts"]
    assert title["cards"] == []
    assert phrase["plugin"]["fallback"] == "recording"
    assert "ready" not in title["plugin"]
    for part in [title, phrase]:
        plugins.verify(part["plugin"], tmp_path)
    words = [w | {"t0": w["t0"] + 0.1, "t1": w["t1"] + 0.1} for w in heard["talk.mp4"]]
    rows = bind.fit(approved, words, {"main": "talk.mp4", "duration": 60})
    only, a, b = bind.pins_of(approved, rows)["graphics"]
    assert only["key"] == "only" and a["plugin"] == title["plugin"] and b["plugin"] == phrase["plugin"]
    assert only["plugin_phrases"] and not any(r["why"] for r in rows)
    assert b["at"] == 12.1 and b["key"] == phrase["id"] + "/plugin"
    assert b["word_times"] == pytest.approx([12.1, 12.4])
    assert b["text"] == "The hull" and b["kind"] == "phrase-card"
    next(w for w in words if w["w"] == "hull")["w"] = "deck"
    changed_rows = bind.fit(approved, words, {"main": "talk.mp4", "duration": 60})
    assert "does not confirm" in changed_rows[-1]["why"]
    # Declining the title reopens just this one part and keeps the recording.
    entries[ops[0]["set"][0]["entry"]] = operation(doc["beats"][0], "scene")["set"][0]["to"]
    state = approve.state(run, doc, entries, said)
    assert [x["id"] for x in state["changes"]] == [title["id"]]
    now = approve.parts_of(doc, entries, said)[0]
    assert "plugin" not in now and now["cards"] == []
    changed = deepcopy(phrase["plugin"])
    changed["params"]["title"] = "Other words"
    with pytest.raises(RushesError, match="request has changed"):
        plugins.verify(changed, tmp_path)


def test_brief_and_changed_picture(tmp_path):
    brief = {
        "schema": edit_log.SCHEMA,
        "op": "brief",
        "by": "person",
        "at": "2026-01-01T00:00:00Z",
        "set": [{"entry": "brief", "to": 'Add a title card saying "Boats that float".'}],
    }
    edit_log.record(tmp_path, [brief])
    doc, _, _ = sketch(tmp_path, "", **{"graphics.title_card": {}})
    first = doc["beats"][0]
    assert first["plugin_offer"]["params"]["title"] == "Boats that float"
    assert not plugins.visible(doc, {f"beats/{first['id']}/start": {"t0": 0.2}}, tmp_path)
    first["seen"] = {"kind": "clip", "file": "boat.mp4"}
    assert not plugins.visible(doc, {}, tmp_path)
    malformed = operation(first) | {"set": [None, {"entry": 1}]}
    plugins.stamp(doc, {}, malformed, tmp_path)
    with pytest.raises(RushesError):
        edit_log.add_up({}, [malformed])


def test_reset_does_not_replay_private_preference(tmp_path):
    doc, _, _ = sketch(tmp_path)
    last = doc["beats"][-1]
    op = operation(last, "always")
    plugins.stamp(doc, {}, op, tmp_path)
    edit_log.record(tmp_path, [op])
    regenerated, said, _ = sketch(tmp_path)
    assert last["id"] not in plugins.visible(regenerated, edit_log.snapshot(tmp_path), tmp_path)
    plugin_preferences.change(HYPERFRAMES, "reset")
    entries = edit_log.snapshot(tmp_path)
    assert last["id"] in plugins.visible(regenerated, entries, tmp_path)
    use = operation(last)
    plugins.stamp(regenerated, entries, use, tmp_path)
    edits.check(regenerated, said, use)
    assert plugins.chosen(regenerated["beats"][-1], edit_log.add_up(entries, [use])["entries"])["id"] == HYPERFRAMES


def test_no_total_if_negated(tmp_path):
    doc, _, _ = sketch(tmp_path, "Show the total as I say it.", text=["The total was not 42 after two seasons ."])
    assert not plugins.visible(doc, {}, tmp_path)


def test_checked_brand_colours_in_the_choice(tmp_path):
    doc, _, _ = sketch(tmp_path, **{"brand_values.card_color": "#001122"})
    beat = doc["beats"][0]
    op = operation(beat)
    plugins.stamp(doc, {}, op, tmp_path)
    picked = plugins.chosen(beat, edit_log.add_up({}, [op])["entries"])
    colors = picked["params"]["colors"]
    assert colors["accent"] == "#ffaa22" and colors["surface"].startswith("#001122")
    doc, _, _ = sketch(tmp_path, **{"brand_values.card_color": "#ffffff"})
    assert "surface" not in doc["beats"][0]["plugin_offer"]["params"]["colors"]


def test_three_layers(tmp_path, monkeypatch, inventory):
    edit_log.record(
        tmp_path,
        [
            {
                "schema": edit_log.SCHEMA,
                "op": "brief",
                "by": "person",
                "at": "2026-01-01T00:00:00Z",
                "set": [
                    {"entry": "brief", "to": "Show how the three layers of the filter fit together in 3D. Front to back 3, 1, 2."}
                ],
            }
        ],
    )
    doc, said, heard = sketch(tmp_path, "", text=[*TEXT[:3], "Here is the filter with three layers .", *TEXT[4:]])
    (beat,) = [b for b in doc["beats"] if b.get("plugin_offer")]
    assert "filter" in beat["heard"]["text"]
    offer = beat["plugin_offer"]
    assert offer["id"] == BLOODSHOT and offer["job"] == "3d-scene"
    assert offer["reason"].count(".") == 1 and "3D" in offer["reason"] and "recording" in offer["alternative"]
    assert offer["params"] == {"order": "312", "spacing": 0.45, "colors": {"accent": "#ffaa22"}}
    assert offer["version"] == inventory[BLOODSHOT]["version"] and offer["licence"] == "MIT"
    op = operation(beat)
    edits.check(doc, said, op)
    plugins.stamp(doc, {}, op, tmp_path)
    entries = edit_log.add_up({}, [op])["entries"]
    monkeypatch.setattr(approve, "current", lambda *_, **__: (doc, "aabbccdd", entries, said, heard))
    run = tmp_path / "run"
    with origin.acting(origin.PERSON):
        approve.approve(tmp_path, run, "talking-head")
    approved = approve.load(run)
    rows = bind.fit(approved, heard["talk.mp4"], {"main": "talk.mp4", "duration": 60})
    _, pin = bind.pins_of(approved, rows)["graphics"]
    choice = pin["plugin"]
    assert pin["text"] == "" and pin["kind"] == "three-layers" and pin["at"] == beat["at"]["t0"]
    assert choice["fallback"] == "recording" and choice["params"] == offer["params"]
    for key in ("id", "version", "files_sha256", "template_sha256", "input_sha256"):
        assert choice[key] == offer[key]
    for extra in ({"order": "111"}, {"spacing": 5}, {"script": "run"}, {"title": "A title"}):
        changed = choice | {"params": {**choice["params"], **extra}}
        changed["input_sha256"] = plugins._input(changed)
        with pytest.raises(RushesError, match="request has changed"):
            plugins.verify(changed, tmp_path)


@pytest.mark.parametrize("scope", ["scene", "video", "always"])
def test_three_d_is_optional(tmp_path, inventory, scope):
    inventory[BLOODSHOT].update(ready=False, installable=True, files_sha256="")
    doc, _, _ = sketch(tmp_path, "Add 3D animations.")
    beat = doc["beats"][0]
    assert beat["plugin_offer"]["params"]["order"] == "123"
    with pytest.raises(RushesError, match="Install"):
        plugins.stamp(doc, {}, operation(beat), tmp_path)
    op = operation(beat, scope)
    plugins.stamp(doc, {}, op, tmp_path)
    edit_log.record(tmp_path, [op])
    inventory[BLOODSHOT].update(ready=True, installable=False, files_sha256="f" * 64)
    fresh, _, _ = sketch(tmp_path, "Add 3D animations.")
    assert not plugins.visible(fresh, edit_log.snapshot(tmp_path), tmp_path)
    undo = {k: v for k, v in op.items() if k not in ("set", "op")} | {"op": "undo", "undo": op["op"]}
    edit_log.record(tmp_path, [undo])
    assert plugins.visible(fresh, edit_log.snapshot(tmp_path), tmp_path)[beat["id"]]["ready"]


@pytest.mark.parametrize(
    "notes",
    [
        "",
        "No 3D animations.",
        "Don't show the filter in 3-D.",
        "Only simple cuts. Add 3D.",
        "A 3D animation without Bloodshot.",
        "A 3D printer.",
        "A talk about 3D.",
        "Show four layers in 3D.",
        "Show the layers in 3D. Layer order unknown.",
        "3D animation. Layer order 1, 1, 2.",
        "3D animation. Front to back 1, 2, 3, 4.",
        "Show a single layer in 3D.",
        'Add a title card saying "3D".',
    ],
)
def test_no_unsupported_three_d(tmp_path, notes):
    doc, _, _ = sketch(tmp_path, notes, text=[*TEXT, "Add a 3D animation here ."])
    assert not any(o["id"] == BLOODSHOT for o in plugins.visible(doc, {}, tmp_path).values())


def test_three_jobs_in_one_board(tmp_path):
    doc, _, _ = sketch(tmp_path, NOTES + " I would like a three-dimensional animation.")
    assert [b["plugin_offer"]["id"] for b in doc["beats"]] == [CINETIC, BLOODSHOT, HYPERFRAMES]


def test_setup_suggestions(tmp_path, inventory):
    def begin(name):
        take = tmp_path / start.create(tmp_path, name)["take"]
        start.save(take, {"about": 'Title card "Oak boat". Show “the hull” as I say it. Add a 3D animation.'})
        start.apply(take, profile())
        return take

    def offered(take, **settings):
        look = spoken()
        look["files"][0]["kind"] = "video"
        taste = profile(**settings)
        grants = list(taste.get("plugins.allow"))
        maker = propose.Maker(take, taste, take / "run", threads=1)
        doc = maker.sketch(look)[-1]
        said = edits.words_of(doc, {"talk.mp4": look["files"][0]["words"]})
        offers = plugins.visible(doc, {}, take)
        assert not any(o["accepted"] for o in offers.values())
        assert not any("plugin" in p for p in approve.parts_of(doc, {}, said))
        assert "profile/plugins.allow" not in edit_log.snapshot(take)
        assert taste.get("plugins.allow") == grants
        return [o["id"] for o in offers.values()]

    original = begin("Original.mp4")
    assert offered(original) == [BLOODSHOT]
    save = dict(step="privacy", choices={"extras": "saved"}, source="suggestion")
    first_setup.save(save | {"revision": 0, "features": [CINETIC, HYPERFRAMES, BLOODSHOT]})
    selected = begin("Selected.mp4")
    first_setup.save(save | {"revision": 1, "features": [CINETIC]})
    one = begin("One.mp4")
    first_setup.save(save | {"revision": 2, "features": []})
    unticked = begin("Unticked.mp4")
    assert offered(unticked) == []
    assert offered(one) == [CINETIC]
    assert offered(selected) == [CINETIC, BLOODSHOT, HYPERFRAMES]
    assert offered(selected, **{"stages.skip": ["graphics"]}) == []
    assert offered(selected, locks=["graphics"]) == []
    graphics = {"graphics.enabled": True}
    assert offered(unticked, **graphics) == []
    assert offered(unticked, **graphics, **{"plugins.allow": [CINETIC]}) == []
    assert offered(one, **graphics) == [CINETIC]
    assert offered(selected, **graphics, locks=["graphics"]) == [CINETIC, BLOODSHOT, HYPERFRAMES]
    assert offered(original, **graphics) == [CINETIC, BLOODSHOT, HYPERFRAMES]
    assert offered(original) == [BLOODSHOT]
    assert "plugin_suggestions" not in start.read(original)
    # A failed install leaves this project on the built-in path. Later success applies only to new projects.
    first_setup.save(save | {"revision": 3, "features": [HYPERFRAMES]})
    inventory[HYPERFRAMES].update(ready=False, installable=True)
    offline = begin("Offline.mp4")
    inventory[HYPERFRAMES].update(ready=True, installable=False)
    assert offered(offline) == []
    assert offered(begin("Online.mp4")) == [HYPERFRAMES]


def test_direct_request(tmp_path):
    # The default taste leaves automatic cards off, even when notes mention 3D.
    doc, _, _ = sketch(tmp_path, "Add 3D animation.", **{"graphics.enabled": False})
    assert not plugins.visible(doc, {}, tmp_path)
    edit_log.record(
        tmp_path,
        [
            {
                "schema": edit_log.SCHEMA,
                "op": "brief",
                "by": "person",
                "at": "2026-01-01T00:00:00Z",
                "set": [{"entry": "brief", "to": "Add 3D animation."}],
            }
        ],
    )
    doc, said, _ = sketch(tmp_path, **{"graphics.enabled": False})
    (offer,) = plugins.visible(doc, {}, tmp_path).values()
    assert offer["id"] == BLOODSHOT and not offer["accepted"]
    assert not any("plugin" in part for part in approve.parts_of(doc, {}, said))
    doc, _, _ = sketch(tmp_path, **{"graphics.enabled": False, "stages.skip": ["graphics"]})
    assert not plugins.visible(doc, {}, tmp_path)


def test_scene_templates(tmp_path):
    notes = "Add a title card with waves. Show “the hull” as I say it over a moonlit landscape. Add a 3D orbit."
    doc, said, _ = sketch(tmp_path, notes)
    waves, orbit, night = doc["beats"]
    offers = plugins.visible(doc, {}, tmp_path)
    assert [o["template"] for o in offers.values()] == ["title-card/waves", "orbit/clean", "phrase-card/night"]
    assert offers[waves["id"]]["params"]["title"] == "Restoring an oak boat"
    assert offers[night["id"]]["params"]["title"] == "The hull"
    assert offers[night["id"]]["params"]["onsets"] == "0.0,0.3"
    assert offers[orbit["id"]]["duration"] <= min(5, orbit["plays"]["s"])
    assert not any(o["accepted"] for o in offers.values())
    assert not any("plugin" in part for part in approve.parts_of(doc, {}, said))
    for beat in doc["beats"]:
        op = operation(beat)
        plugins.stamp(doc, {}, op, tmp_path)
        picked = plugins.chosen(beat, edit_log.add_up({}, [op])["entries"])
        plugins.verify(picked, tmp_path)
        other = next(t for t in plugin_catalogue.JOBS[picked["id"].split("/")[1]].values() if t != picked["template"])
        changed = picked | {"template": other, "template_sha256": plugin_catalogue.manifest(picked["id"]).templates[other]}
        changed["input_sha256"] = plugins._input(changed)
        with pytest.raises(RushesError, match="request has changed"):
            plugins.verify(changed, tmp_path)
        declined = operation(beat, "scene")
        plugins.stamp(doc, {}, declined, tmp_path)
        entries = edit_log.add_up({}, [declined])["entries"]
        assert beat["id"] not in plugins.visible(doc, entries, tmp_path)
        assert not plugins.chosen(beat, entries)
    plain, _, _ = sketch(tmp_path, "Just cuts. " + notes)
    assert not plugins.visible(plain, {}, tmp_path)


def test_scene_needs_direction_and_a_matching_part(tmp_path):
    for notes in (
        "A talk about orbits.",
        "A talk about satellites in orbit.",
        "No 3D orbit.",
        "Show “missing” as I say it over a night landscape.",
        "Waves of light.",
    ):
        doc, _, _ = sketch(tmp_path, notes, text=[*TEXT, "Add a 3D orbit ."])
        assert not plugins.visible(doc, {}, tmp_path)
    doc, _, _ = sketch(tmp_path, NOTES + " No waves of light. Skip the night landscape.")
    assert [o["template"] for o in plugins.visible(doc, {}, tmp_path).values()] == ["title-card/clean", "phrase-card/clean"]
    doc, _, _ = sketch(tmp_path, "3D orbit.", text=[*TEXT[:3], "The planet has two moons .", *TEXT[4:]])
    (beat,) = [b for b in doc["beats"] if b.get("plugin_offer")]
    assert "planet" in beat["heard"]["text"] and beat["plugin_offer"]["template"] == "orbit/clean"
    doc, _, _ = sketch(tmp_path, "A talk about orbital mechanics. Show three layers in 3D.")
    (offer,) = plugins.visible(doc, {}, tmp_path).values()
    assert offer["template"] == "three-layers/clean"
    doc, _, _ = sketch(tmp_path, "Show ‘night sky’ as I say it.", text=["Look up at the night sky ."])
    (offer,) = plugins.visible(doc, {}, tmp_path).values()
    assert offer["template"] == "phrase-card/clean"


@pytest.mark.parametrize(
    "brief", ["Title card “Bay” with waves.", "Add a title card with waves saying ‘Bay’.", "Opening title 'Bay' over waves."]
)
def test_waves_from_the_brief(tmp_path, brief):
    first_setup.save(dict(step="privacy", choices={"extras": "saved"}, source="suggestion", revision=0, features=[CINETIC]))
    take = tmp_path / start.create(tmp_path, "Bay.mp4")["take"]
    start.save(take, {"about": brief})
    start.apply(take, profile())
    doc, _, _ = sketch(take, "", **{"graphics.enabled": False})
    (offer,) = plugins.visible(doc, {}, take).values()
    assert offer["template"] == "title-card/waves" and offer["params"]["title"] == "Bay"
    assert not offer["accepted"]
