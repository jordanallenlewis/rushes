"""Whole-story proposals, fresh eyes, the hand-off and restart (#1142)."""

import base64
import json
from itertools import combinations
from threading import Barrier

import pytest

from rushes.llm import TierAnswer
from rushes.storyboard import board, eyes, ideas, propose, review
from tests.storyboard_look import TEXT, row, shot, spoken
from tests.test_storyboard_propose import answers, by_kind, maker, open_on, story, understood  # noqa: F401
from tests.test_storyboard_review import by_label, fault, new_one, setup  # noqa: F401


def test_three_different_ideas(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    st.settle(plan)
    same = {"point": "The boat floats again.", "order": [1, 2, 4, 5]}
    answers(monkeypatch, same | {"title": "The old boat"}, same | {"title": "The boat floats"})
    plans = ideas.drafts(st, plan, plan, model=True)
    assert len(plans) >= 3
    assert len({p.point for p in plans}) == len(plans)
    assert len({board.group(st.by_n, p)[0][0] for p in plans}) == len(plans)
    assert len({tuple(n for n in p.order if n not in p.drop) for p in plans}) == len(plans)
    assert plan.order == list(st.by_n) and not plan.drop


def test_hosted_drafts_are_independent_and_concurrent(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    st.parallel = True
    both, tasks = Barrier(2, timeout=5), []

    def reply(cfg, system, user, schema, **kw):
        tasks.append(user)
        both.wait()
        return TierAnswer(None, None, "no usable outline")

    monkeypatch.setattr(propose, "ask_tiers", reply)
    assert len(ideas.drafts(st, st.settle(plan), plan, model=True)) == 3
    assert len(set(tasks)) == st.calls == 2


def test_rebuild_keeps_passages_whole(tmp_path):
    st, plan = story(tmp_path)
    st.settle(plan)
    got = {"point": "The hull is oak, except for the keel.", "title": "The oak hull", "order": [4, 2, 5]}
    rebuilt = ideas.build(st, plan, got)
    assert rebuilt and rebuilt.point != plan.point
    assert [n for n in rebuilt.order if n not in rebuilt.drop] == [4, 2, 3, 5, 6]
    for order in ([2, 2, 4], [2, 3, 4], [3, 2, 4], [2, 4, 99], [4]):
        assert ideas.build(st, plan, got | {"order": order}) is None
    assert ideas.build(st, plan, got | {"point": "The keel is from Bergen."}) is None
    st.by_n[1]["loud"] = True
    assert ideas.build(st, plan, got) is None
    assert not plan.drop


def test_blind_even_after_a_first_loss(setup, monkeypatch):  # noqa: F811
    st, plan, _, document, _ = setup
    plan.drop[1] = "secret reason"
    plan.point = "secret point"
    st.maker_words = "secret brief"
    other = plan.copy()
    other.drop.pop(1)
    other.notes[1] = {"why": "secret"}
    old, new = document(plan), document(other)
    left = {"better": "A", "difference": "First has a clearer opening."}
    asked = answers(monkeypatch, left, left)
    assert eyes.compare(st, old, new, True) is None
    assert len(asked) == 2
    for req, a, b in zip(asked, (old, new), (new, old)):
        assert req["user"].endswith(f"STORYBOARD A\n{eyes.movie(a)}\n\nSTORYBOARD B\n{eyes.movie(b)}")
        assert not any(k in req["user"] for k in ("secret", "part 2", "talk.mp4", "recorded", "left out"))


def test_all_pairs_play_both_ways_and_only_a_direct_win_advances(setup, monkeypatch):  # noqa: F811
    st, plan, m, document, _ = setup
    st.who = "connected"
    plans = ideas.drafts(st, plan, plan, model=False)
    monkeypatch.setattr(ideas, "drafts", lambda *a, **kw: plans[:])
    seen = []
    labels = [eyes.movie(document(p)) for p in plans]

    def judge(label, user, *args, **kwargs):
        if label == "comparison":
            a, b = user.split("STORYBOARD A\n")[1].split("\n\nSTORYBOARD B\n")
            pair = labels.index(a), labels.index(b)
            seen.append(pair)
            # The third wins against the second but always ties against the incumbent.
            return {"better": "same" if 0 in pair else "A" if pair[0] == 2 else "B", "difference": "Clearer opening."}
        return None

    monkeypatch.setattr(st, "ask", judge)
    doc = review.choose(st, plan, plan, document, m, document(plan))
    assert len(seen) == 6
    assert all((a, b) in seen and (b, a) in seen for a, b in combinations(range(3), 2))
    assert doc["opening"] == 1 and not doc["made"]["ready"]


def test_rules_compare_every_pair_even_with_different_openings(maker, monkeypatch):  # noqa: F811
    m, _ = maker
    answers(monkeypatch)
    look = spoken(
        [
            "The pump passed the test.",
            "The motor ran for another hour.",
            "We measured the pressure at both valves.",
            "We then turned off the power.",
        ]
    )
    m.reader.read = lambda _: look
    m.reader.seconds["read"] = 1
    seen = []
    faults = eyes.visible_faults

    def watch(doc):
        seen.append(eyes.movie(doc))
        return faults(doc)

    monkeypatch.setattr(eyes, "visible_faults", watch)
    doc = m.make()
    assert doc["made"]["ideas"] == 3
    assert len(seen) == 6
    pairs = {frozenset(pair) for pair in zip(seen[::2], seen[1::2])}
    assert len(set(seen)) == len(pairs) == 3
    assert all(len(pair) == 2 for pair in pairs)
    assert doc["opening"] == 1


def test_the_blind_vote_can_prefer_a_different_opening(setup):  # noqa: F811
    st, plan, _, document, _ = setup
    _, without_greeting, moved_greeting = ideas.drafts(st, plan, plan, model=False)
    assert eyes.compare(st, document(moved_greeting), document(without_greeting), False)


def test_frames_follow_the_edit(tmp_path, monkeypatch):
    stills = tmp_path / "stills"
    stills.mkdir()
    for name in ("speaker", "cutaway"):
        (stills / name).write_bytes(name.encode())
    look = spoken(extra=[row("other.mp4", "footage", shots=[shot(0, 9, None, still=str(stills / "cutaway"))])])
    look["files"][0]["shots"][0]["still"] = str(stills / "speaker")
    st, plan = story(tmp_path, look)
    groups = board.group(st.by_n, st.settle(plan))
    filmed = board.lay_out(st.look, st.units, plan, st.prof)
    assert st.set_picture(plan, groups[0], "P2", "", "", st.options(), st.source())
    doc = board.lay_out(st.look, st.units, plan, st.prof)

    def clean(req):
        if "first lines" in req["label"]:
            return {"about": "The boat", "stay": True, "why": "I want to see it float."}
        return {"faults": []}

    asked = answers(monkeypatch, *[clean] * 20)
    eyes.read(st, doc)
    assert all("images" not in r["cfg"] for r in asked)
    st.prof.values["llm.frames"] = True
    assert eyes.read(st, doc) == ([], [])
    images = [base64.b64decode(img) for r in asked for img in r["cfg"].get("images", [])]
    assert images == [b"cutaway"] + [b"speaker"] * (len(groups) - 1)
    votes = answers(monkeypatch, *[{"better": k, "difference": "The cutaway shows the boat."} for k in ("B", "A")])
    assert eyes.compare(st, filmed, doc, True)
    assert [[base64.b64decode(i) for i in req["cfg"]["images"]] for req in votes] == [
        [b"speaker", b"cutaway"],
        [b"cutaway", b"speaker"],
    ]


def test_last_win_needs_another_round(setup, monkeypatch):  # noqa: F811
    st, plan, m, document, _ = setup
    plan.title, plan.point = "Eleven years under water", "The boat floats again."
    asked = by_label(monkeypatch, [fault(), fault(fix="none")], new_one)
    doc = review.improve(st, plan, document, m)
    assert doc["made"]["ready"] and not doc["made"]["weak"]
    for role in ("first lines", "review stranger", "review editor", "review truth"):
        first, last = [r["user"] for r in asked if r["label"] == f"storyboard {role}"]
        if role != "review truth":
            assert "welcome back" in first and "welcome back" not in last
        else:
            assert "welcome back" in first and "welcome back" in last
    assert all("harbour" not in r["user"] for r in asked if "first lines" in r["label"])


def test_time_runs_out_immediately_after_an_improvement(setup, monkeypatch):  # noqa: F811
    st, plan, m, document, _ = setup
    by_label(monkeypatch, [fault()], new_one)

    def stop(kind, **kw):
        if kind == "improved":
            st.deadline = 0

    m.tell = stop
    doc = review.improve(st, plan, document, m)
    assert doc["opening"] == 2 and not doc["made"]["ready"]
    assert "Time ran out" in board.show(doc)


def test_small_questions_cover_the_whole_board_and_an_unanswered_one_is_reported(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken(TEXT * 3), **{"retakes.enabled": False})
    doc = board.lay_out(st.look, st.units, st.settle(plan), st.prof)
    asked = []

    def reply(cfg, system, user, schema, *, label, **kw):
        if label.endswith("first lines"):
            data = {"about": "The boat", "stay": True, "why": "The boat may float."}
        else:
            ids = schema["properties"]["faults"]["items"]["properties"]["beat"]["enum"]
            if len(ids) > 2:
                return TierAnswer(None, None, "too long", no_room=True)
            asked.append((label, ids))
            data = None if "truth" in label and 2 in ids else {"faults": []}
        return TierAnswer(data, "local", "missing", model="small")

    monkeypatch.setattr(propose, "ask_tiers", reply)
    _, gaps = eyes.read(st, doc)
    for role in ("stranger", "editor", "truth"):
        assert [i for label, ns in asked if role in label for i in ns] == list(range(1, len(doc["beats"]) + 1))
    assert st.small and any("truth" in g for g in gaps)


def test_stop_restart_and_update_preserve_the_best(maker, monkeypatch):  # noqa: F811
    m, told = maker
    answers(monkeypatch)
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    best = m.make()
    assert best["opening"] != 1
    assert len(best["made"]["versions"]) >= 2
    for v in best["made"]["versions"]:
        doc = json.loads((m.dir / "boards" / f"{v['rev']}.json").read_text())
        assert board.revision(doc) == v["rev"]
    path = m.dir / "proposal.json"
    before = path.read_bytes()
    m2 = propose.Maker(m.ctx.take, m.prof, m.run_dir, threads=1)
    m2.reader = m.reader

    def interrupt(kind, **kw):
        if kind == "reviewing":
            raise InterruptedError
        told.append((kind, kw))

    m2.tell = interrupt
    with pytest.raises(InterruptedError):
        m2.make()
    assert path.read_bytes() == before
    m2.tell = m.tell
    monkeypatch.setattr(eyes, "compare", lambda *a: None)
    assert m2.make()["beats"] == best["beats"]


def test_a_rebuild_can_borrow_a_whole_passage_then_faces_fresh_eyes(setup, monkeypatch):  # noqa: F811
    st, plan, m, document, _ = setup
    plan.title, plan.point = "Eleven years under water", "The boat floats again."
    other = plan.copy()
    other.point = "The keel is not original."
    outline = {"point": "The hull is oak, except for the keel.", "title": "The oak hull", "order": [4, 2, 5]}
    asked = by_label(monkeypatch, [fault(fix="rebuild"), fault(fix="none")], new_one)
    ask = st.ask

    def borrowing(label, user, *a, **kw):
        if label == "outline":
            assert other.point in user and "The greeting says nothing" in user
            return outline
        return ask(label, user, *a, **kw)

    monkeypatch.setattr(st, "ask", borrowing)
    doc = review.improve(st, plan, document, m, alternatives=[other], sketch=plan)
    assert [n for b in doc["beats"] for n in b["units"]] == [4, 2, 3, 5, 6]
    assert doc["point"] == outline["point"] and doc["made"]["rounds"] == 2
    assert sum(r["label"].endswith("review truth") for r in asked) == 2
    assert sum(r["label"].endswith("comparison") for r in asked) == 2


def test_a_missing_vote_or_a_score_never_passes(setup, monkeypatch):  # noqa: F811
    st, plan, m, document, _ = setup
    plan.title, plan.point = "Eleven years under water", "The boat floats again."
    plan.drop[1] = "greeting"
    answers(monkeypatch, {"better": "B", "difference": "The ending fits."}, None)
    assert eyes.compare(st, document(plan), document(plan), True) is None
    by_label(monkeypatch, [fault(fix="none")], new_one)
    doc = review.improve(st, plan, document, m)
    assert not doc["made"]["ready"] and "both orders" in board.show(doc)
    st.incomplete = False
    by_label(monkeypatch, [fault(what="9 / 10")], new_one)
    doc = review.improve(st, plan, document, m)
    assert not doc["made"]["ready"] and "did not explain" in board.show(doc)


def test_an_explanation_can_give_a_time_or_quantity():
    assert eyes.explains("The speaker repeats the opening at 1:30.")
    assert eyes.explains("The label reads 10 gallons but the speaker says 2.")
    assert eyes.explains("The first line repeats.")
    assert eyes.explains("The second point contradicts the first.")
    assert eyes.explains("The frame rate drops to 12 frames per second.")
    assert eyes.explains("The frame rate drops from 30 to 12.")
    assert eyes.explains("The speaker repeats two points from the opening.")
    assert eyes.explains("The label shows 1/2 litre instead of 2.")
    assert eyes.explains("The figure changes from 15% to 20%.")


def test_the_only_cut_after_a_goodbye_is_a_real_signoff(tmp_path):
    for ending in (["That's it .", "The boat still needs a new keel ."], ["That's it for the oak hull ."]):
        st, plan = story(tmp_path, spoken([*TEXT, *ending]))
        new, _ = review._rules(st, st.settle(plan))
        assert new is None or new.drop == plan.drop
    st, plan = story(tmp_path, spoken([*TEXT, "Thanks for watching .", "Bye ."]))
    new, _ = review._rules(st, st.settle(plan))
    assert new and set(new.drop) - set(plan.drop) == {7, 8}


def test_an_update_from_the_previous_format_and_a_lost_connection(maker, monkeypatch):  # noqa: F811
    m, _ = maker
    answers(monkeypatch)
    best = m.make()
    path = m.dir / "proposal.json"
    del best["made"]["source"]
    best["made"]["by"] = "connected"
    best["title"] = "Eleven years under water"
    path.write_text(json.dumps(best))
    monkeypatch.setattr(eyes, "compare", lambda *args: True)
    doc = m.make()
    assert (doc["title"], doc["beats"]) == (best["title"], best["beats"])
    assert not doc["made"]["ready"] and "previous version" in board.show(doc)
    m.prof.values["style.notes"] = "Open with the keel."
    assert m.make()["made"]["by"] == "rules"


def test_the_full_proposal_can_reach_a_clean_review(maker, monkeypatch):  # noqa: F811
    m, told = maker
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")

    def prefer_title(req):
        a, b = req["user"].split("STORYBOARD B")
        name = "Eleven years under water"
        return {
            "better": "A" if name in a else "B" if name in b else "same",
            "difference": "The opening tells how long the boat was under water.",
        }

    asked = by_kind(
        monkeypatch,
        story=understood(ending=6),
        opening=open_on(story(m.ctx.take)[0], 2),
        comparison=prefer_title,
        **{
            "first lines": {"stay": True, "about": "The boat", "why": "Will it float again?"},
            "review editor": {"faults": []},
            "review truth": {"faults": []},
            "review stranger": {"faults": []},
        },
    )
    doc = m.make()
    assert doc["made"]["ready"], doc["made"]["weak"]
    assert doc["opening"] == 2 and doc["made"]["ideas"] >= 3
    assert sum(r["label"].endswith("comparison") for r in asked) >= 6
    assert [k for k, ev in told if ev.get("board", {}).get("made", {}).get("ready")] == ["done"]


def test_short_material_reports_why_it_cannot_supply_three_ideas(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken(["The boat sank yesterday ."]))
    assert len(ideas.drafts(st, plan, plan, model=False)) == 1
    st.deadline = 0
    asked = answers(monkeypatch)
    assert st.ask("outline", "choose", {}) is None and not asked


@pytest.mark.parametrize("intro", ["This is a paid ad.", "This is sponsored.", "This is a simulation.", "Hi, we were paid."])
def test_a_short_first_sentence_can_change_the_meaning(maker, monkeypatch, intro):  # noqa: F811
    m, _ = maker
    answers(monkeypatch)
    look = spoken(
        [
            intro,
            "The new camera lasted six hours on a single charge.",
            "Pictures stayed sharp in the dark.",
            "The screen was easy to read in sunlight.",
            "I took the camera on a trip to the beach.",
        ]
    )
    m.reader.read = lambda _: look
    m.reader.seconds["read"] = 1
    doc = m.make()
    assert doc["beats"][0]["heard"]["text"].startswith(intro)
    assert not doc["left_out"]
    assert any("meaning" in note for note in doc["made"]["refused"])


@pytest.mark.parametrize("before,after", [("summers", "winters"), ("workshop.", "shipyard.")])
def test_an_upgrade_checks_kept_and_omitted_words(maker, monkeypatch, before, after):  # noqa: F811
    m, told = maker
    answers(monkeypatch)
    old = m.make()
    del old["made"]["source"]
    (m.dir / "proposal.json").write_text(json.dumps(old))
    words = m.reader.rows[0]["words"]
    next(w for w in words if w["w"] == before)["w"] = after
    told.clear()
    doc = m.make()
    for version in [doc, *(data["board"] for _, data in told if "board" in data)]:
        text = " ".join(b["heard"]["text"] for b in version["beats"] + version["left_out"])
        assert after in text and before not in text


@pytest.mark.parametrize(
    "score",
    [
        "9 out of 10",
        "Score: 9 / 10",
        "Nine out of ten.",
        "Rating: 4.5 stars",
        "Pacing: 7 out of 10",
        "Beat 2: 8/10",
        "Pace and flow: 7 / 10",
        "Pace and flow 7 / 10",
        "Pace and flow – 7 / 10",
        "I’d rate the pacing 3 out of 10.",
        "The opening scene gets four out of five.",
        "Sound and picture quality 4.5 stars.",
        "Story and structure 70%",
        "Overall tone 80 per cent.",
        "Story structure 7 on a scale of 10.",
        "Flow and delivery 7 on 10.",
        "8/10 for the opening sequence.",
        "7/10 pacing and flow.",
        "The opening scene 4/5 overall.",
        "I would give the pacing a 7.",
    ],
)
def test_a_score_cannot_authorise_a_cut(setup, monkeypatch, score):  # noqa: F811
    st, plan, m, document, _ = setup
    plan.title, plan.point = "Eleven years under water", "The boat floats again."
    plan.drop[1] = "greeting"
    problem = fault(beat=2, what=score, first=3, last=3)
    by_label(monkeypatch, [problem, fault(fix="none")], lambda u: "B" if "two summers" in u.split("STORYBOARD B")[0] else "A")
    doc = review.improve(st, plan, document, m)
    assert "two summers" in eyes.movie(doc)
    assert not doc["made"]["ready"] and "did not explain" in board.show(doc)
