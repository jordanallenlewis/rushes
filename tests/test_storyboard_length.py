"""The length somebody chose is the length of the storyboard, with and without a model, and it is cut only once."""

import pytest

from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.profiles import load, with_take_values
from rushes.setkeys import is_safe_set_key
from rushes.stages.cut import build_edl
from rushes.storyboard import bind, board, edits, fit_length, pins, promise, strategy
from rushes.storyboard.propose import Story, rules_plan
from tests.storyboard_look import profile, row, shot, silent, spoken
from tests.test_storyboard_propose import by_kind, last, understood

from .test_edges import _cut_ctx
from .test_storyboard_bind import approved, part, script
from .test_storyboard_strategy import WALK

TALK = [
    "Welcome back to the workshop by the river .",
    "The engine came out of a tractor from the next village .",
    "It still had the old number plate on it .",
    "We painted the hull with three coats of green paint .",
    "The brush was older than the boat itself , and it lost its hair in every single coat that we put on the wood .",
    "Why did we choose oak for the keel ?",
    "Oak bends for a long time before it breaks .",
    "The sails were made by hand in a small loft .",
    "But that took them four weeks longer than planned .",
    "The rope for the anchor is ninety metres long .",
    "Every winter the river freezes near the bridge .",
    "Then nobody can work outside for two months .",
    "The cabin has room for six people and a stove .",
    "Our neighbour built the stove from an old boiler .",
    "In spring we carry the mast down to the water .",
    "Paint needs a dry day , so we wait for the wind .",
    "Thank you for watching and see you in summer .",
]


def planned(target=0.0, about="", texts=TALK, look=None, **values):
    look = look or spoken(texts)
    if target:
        values |= {"cut.selector": "earned-value", "cut.selector_target_s": target}
    prof = profile(**values)
    board.number_shots(look)
    units = board.units_of(look, prof)
    plan = rules_plan(look, units, prof, about)
    return look, units, plan, prof


def sentences(units, plan):
    """Per sentence, in order: (its words, how many of its parts are in, how many it has)."""
    out = {}
    for u in units:
        said, kept, all_ = out.get(u["sentence"], ("", 0, 0))
        out[u["sentence"]] = (f"{said} {u['text']}".strip(), kept + (u["n"] not in plan.drop), all_ + 1)
    return list(out.values())


def kept_text(units, plan):
    return " ".join(u["text"] for u in units if u["n"] not in plan.drop)


@pytest.mark.parametrize("target", [15.0, 20.0, 30.0, 40.0])
def test_the_sketch_has_the_wanted_length(target):
    look, units, plan, prof = planned(target)
    doc = board.lay_out(look, units, plan, prof)
    assert abs(doc["seconds"] - target) <= 0.15 * target
    assert {r["why"] for r in doc["left_out"]} == {"left out for the length you chose"}
    kept = [n for n in plan.order if n not in plan.drop]
    assert kept == sorted(kept)
    assert doc["beats"][0]["heard"]["text"].startswith("Welcome") and doc["beats"][-1]["heard"]["text"].endswith("summer.")


def test_only_whole_sentences_go_and_none_is_left_hanging():
    for target in (12.0, 18.0, 25.0, 35.0, 40.0):
        _, units, plan, _ = planned(target)
        rows = sentences(units, plan)
        assert any(all_ > 1 for _, _, all_ in rows)
        assert all(kept in (0, all_) for _, kept, all_ in rows), target
        for (before, a, _), (text, b, _) in zip(rows, rows[1:]):
            assert not (b and promise.leans(text)) or a, f"{target}: {text!r} without {before!r}"
            assert not before.endswith("?") or bool(a) == bool(b), f"{target}: a question without its answer"


def test_the_words_about_the_video_decide_what_stays():
    told = {}
    for about in ("How we painted the hull, about 20 seconds.", "The stove in the cabin, please!"):
        _, units, plan, _ = planned(20.0, about)
        told[about] = kept_text(units, plan)
    paint, stove = told.values()
    assert "painted the hull" in paint and "Paint needs a dry day" in paint and "stove" not in paint
    assert "The cabin has room" in stove and "built the stove" in stove and "painted" not in stove
    _, units, plan, _ = planned(35.0, "Our boat. Leave out the stove and don't show the painted hull, the paint.")
    assert "stove" not in kept_text(units, plan) and "paint" not in kept_text(units, plan).lower()


def test_what_a_wish_says_of_the_boat_is_not_taken_for_a_wish():
    yes, no = fit_length.about_words("A 30 second video about the keel, which is not original. No jokes")
    assert yes == {"keel"} and no == [{"jokes"}]


@pytest.mark.parametrize(
    ("about", "gone"),
    [
        ("Skip the engine.", ["engine"]),
        ("Can you leave out the engine please?", ["engine"]),
        ("Leave the engine out", ["engine"]),
        ("I don't want the engine in it", ["engine"]),
        ("Please don't mention the engine", ["engine"]),
        ("Show everything except the engine", ["engine"]),
        ("30 seconds without the engine", ["engine"]),
        ("Skip the welcome, the engine and the river. Keep the bike", ["welco", "engine", "river"]),
        ("Skip the welcome, the engine is what matters", ["welco"]),
        ("Avoid the part where I drop the engine", ["drop engine"]),
        ("Skip the welcome but keep the engine", ["welco"]),
    ],
)
def test_what_is_named_is_left_out(about, gone):
    from rushes.storyboard.promise import stems

    assert fit_length.about_words(about)[1] == [stems(g) for g in gone]


@pytest.mark.parametrize(
    "about",
    ["Don't cut the engine", "Do not leave out the engine", "Never skip the engine", "Don't forget the engine"]
    + ["without losing the engine", "Not only the engine"],
)
def test_do_not_cut_it_wants_it_in(about):
    assert fit_length.about_words(about) == ({"engin"}, [])


@pytest.mark.parametrize(
    "about",
    ["Not too long please", "Make it 30 seconds, not too fast", "Don't make it boring", "No music please", "no captions"]
    + ["Please don't use loud music", "no jump cuts", "Remove the pauses", "Skip the boring parts", "Don't start with the engine"]
    + ["I don't want it to feel rushed", "Not a sales video", "My dad used to skip the engine check", "cut out the ums"],
)
def test_words_about_the_making_take_nothing_out(about):
    assert fit_length.about_words(about)[1] == []


def test_no_wanted_length_changes_nothing():
    _, units, plan, _ = planned()
    assert plan.drop == {} and plan.order == [u["n"] for u in units]
    for values in ({"cut.selector": "earned-value"}, {"cut.selector_target_s": 20.0}, {"cut.target_s": 20.0}):
        assert planned(**values, about="The stove.")[2] == plan


def test_material_no_longer_than_wanted_is_left_alone():
    for target in (70.0, 180.0):
        assert planned(target)[2] == planned()[2]


def test_it_is_never_empty_and_starts_and_ends_clean():
    long = " ".join(["the boat went down the river and"] * 20)
    look = spoken([long + " stopped .", "But nobody saw it .", "We found it there in the morning .", long + " sank ."])
    _, units, plan, _ = planned(10.0, look=look)
    kept = [u for u in units if u["n"] not in plan.drop]
    assert kept and kept[0]["first"] and kept[-1]["last"] and not kept[0]["text"].startswith("But")
    _, units, plan, _ = planned(10.0, texts=[long + " stopped ."])
    assert not plan.drop


def test_a_loud_moment_stays_while_there_is_room_for_it():
    look = spoken(TALK)
    t = next(w["t1"] for w in look["files"][0]["words"] if w["w"] == "it.")  # the pause after the number plate
    look["files"][0]["loud"] = [{"kept": [t + 0.1, t + 0.8], "rest": []}]
    _, units, plan, _ = planned(20.0, look=look)
    loud = [u for u in units if u.get("loud")]
    assert loud and all(u["n"] not in plan.drop for u in loud)


def test_without_speech_both_use_the_same_length():
    shots = lambda n, s: [shot(k * s, (k + 1) * s, None) for k in range(n)]  # noqa: E731
    look = {"files": [row("a.mp4", "footage", shots=shots(3, 40.0), duration=120.0)], "library": []}
    assert planned(look=look)[3].get("cut.target_s") == 60.0
    asked = profile(**{"cut.target_s": 30.0})
    asked.source["cut.target_s"] = "edits.json"
    board.number_shots(look)
    units = board.units_of(look, asked)
    doc = board.lay_out(look, units, rules_plan(look, units, asked), asked)
    assert abs(doc["seconds"] - 30.0) <= 4.5  # two moments of a shot, as there is nothing else to fill it with
    asked.values["cut.target_s"] = 10.0
    plan = rules_plan(look, units, asked)
    doc = board.lay_out(look, units, plan, asked)
    assert abs(doc["seconds"] - 10.0) <= 4.5 and fit_length.WHY in plan.drop.values()
    look = silent()  # nobody chose a length: as before
    _, units, plan, _ = planned(look=look)
    assert fit_length.WHY not in plan.drop.values()


def _story(tmp_path, target):
    look, _, _, prof = planned(target)
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=prof)
    units = board.units_of(look, prof)
    return Story(ctx, look, units, lambda *a, **k: None), rules_plan(look, units, prof)


def test_a_model_chooses_from_everything_and_its_story_has_the_length_too(tmp_path, monkeypatch):
    st, plan = _story(tmp_path, 25.0)
    whole = sum(u["s"] for u in st.units)
    find = {"finds": [{"part": 2, "what": "The engine came out of a tractor."}], "best": 1}
    asked = by_kind(monkeypatch, promise=find, story=understood(point="The boat has a tractor engine.", ending=last(st)))
    new = st.understand(plan)
    told = next(r["user"] for r in asked if r["label"].endswith("story"))
    assert new.by == "model" and f"add up to {whole:.0f} s. The finished video should be about 25 s" in told
    assert abs(fit_length.seconds(new, st.by_n) - 25.0) <= 3.75
    assert new.starts and new.starts.isdisjoint(new.drop)


def test_the_second_look_does_not_leave_the_length(tmp_path):
    st, plan = _story(tmp_path, 25.0)
    more = plan.copy()
    more.drop = {}
    assert fit_length.leaves(plan, more, st.by_n, 25.0) and not fit_length.leaves(plan, plan, st.by_n, 25.0)
    assert not fit_length.leaves(plan, more, st.by_n, 0.0) and not fit_length.leaves(more, plan, st.by_n, 25.0)


def test_a_length_that_was_chosen_is_not_asked_again():
    look, units, plan, prof = planned(60.0, texts=WALK * 3)
    doc = board.lay_out(look, units, plan, prof)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    history = {"start": {}, "operations": []}
    why = lambda: next(r for r in strategy.decisions(doc, said, history, prof) if r["id"] == "length")["why"]  # noqa: E731
    prof.source["cut.selector_target_s"] = "edits.json"
    assert why() == "this video was set to about 1:00"
    prof.source["cut.selector_target_s"] = "mine.toml"
    assert why() == "your taste asks for about 1:00"


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda path: None)


def test_the_selector_does_not_cut_an_approved_storyboard_again(tmp_path, quiet):
    said = [" ".join(t.replace(" ,", ",").replace(" .", ".").replace(" ?", "?").split()) for t in TALK]
    spec, at = script(said)
    end = at[-1][1] + 1.5
    ctx = _cut_ctx(tmp_path, spec, at, end)
    ctx.profile.values |= {"cut.selector": "earned-value", "cut.selector_target_s": 15.0, "cut.target_s": 15.0}
    alone = build_edl(ctx)
    assert ctx.w("selection.json").is_file() and alone["runtime"] < 25.0
    chosen = [0, 3, 4, 7, 9, 12, 16]
    doc = approved([part(k + 1, *at[i]) for k, i in enumerate(chosen)], spec)
    words = read_artifact(ctx.w("words.json"), "words")
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, ing), ing))
    edl = build_edl(ctx)
    plays = {w["w"] for w in words if any(p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"] for p in edl["pieces"])}
    assert {w for i in chosen for w in said[i].split()} <= plays and "tractor" not in plays
    assert not ctx.w("selection.json").exists()


def test_a_take_may_set_its_length_within_bounds():
    prof = load("talking-head", hardware="cpu")
    chosen = {"cut.selector": "earned-value", "cut.selector_target_s": 30.0, "cut.target_s": 30.0}
    chosen |= {"render.width": 1080, "render.height": 1920}
    assert all(is_safe_set_key(k) for k in chosen)
    got = with_take_values(prof, chosen, "edits.json")
    assert fit_length.wanted(got, True) == fit_length.wanted(got, False) == 30.0
    for key, value in (("render.width", 100000), ("render.height", 100000), ("cut.target_s", 0), ("cut.selector_target_s", -1)):
        with pytest.raises(RushesError):
            with_take_values(prof, {key: value}, "edits.json")


def test_a_rejected_subject_stays_out():
    _, units, plan, _ = planned(20, "Skip the engine.")
    assert "engine" not in kept_text(units, plan)


@pytest.mark.parametrize("target", [0, 15, 20, 45, 180])
@pytest.mark.parametrize("subject", ["welcome and thanks", "engine", "oak", "sails"])
def test_exclusions_come_before_length(subject, target):
    look, units, plan, prof = planned(target, f"Skip the {subject}.")
    text = kept_text(units, plan).lower()
    assert text and not any(w[:5] in text for w in subject.replace(" and ", " ").split())
    if subject == "engine":
        assert "number plate" not in text
    if subject == "sails":
        assert "four weeks" not in text
    assert not board.lay_out(look, units, plan, prof)["problems"]


def test_rejecting_everything_leaves_the_story_alone_and_says_why():
    look, units, plan, prof = planned(10, "Skip the river.", texts=[TALK[0], TALK[10]])
    assert not plan.drop
    assert board.lay_out(look, units, plan, prof)["problems"] == [
        "Rushes kept the parts you asked to skip because nothing else would be left."
    ]


def test_a_request_to_keep_something_ends_an_exclusion():
    _, units, plan, _ = planned(20, "Skip the welcome and keep the engine.")
    text = kept_text(units, plan)
    assert "Welcome" not in text and "engine" in text
