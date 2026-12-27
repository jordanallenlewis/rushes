""" "Why this cut?" while editing (#813): the recorded reason, and a change to take or to leave."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from rushes import conversation, settings, thread, why_answer
from rushes import review_pack as rp
from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.profiles import load

from .fake_llm import FakeLLM
from .test_why_cut import FALSE_START, _edit, _sidecar, _w

WHY = "Why this cut?"


class Model:
    """A connected service: answers with ``reply`` and keeps what it was asked."""

    enabled = True

    def __init__(self, reply: dict | str | Exception):
        self.reply, self.asked = reply, []

    def complete(self, system, user, schema):
        self.asked.append((system, json.JSONDecoder().raw_decode(user)[0]["context"], schema))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


@pytest.fixture
def it(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run, pack = _edit(tmp_path)

    def model(reply):
        got = Model(reply)
        monkeypatch.setattr(conversation, "Provider", lambda cfg: got)
        return got

    ctx = Ctx(take, run, load("talking-head"))

    def turn(mode, text, at=None, selected=None, **more):
        return conversation.turn(ctx, mode, text, at, selected, None, **more)["reply"]

    return type("It", (), {"ctx": ctx, "pack": pack, "model": staticmethod(model), "turn": staticmethod(turn)})


def _edits(it) -> dict:
    p = it.ctx.take / "edits.json"
    return {k: v for k, v in read_artifact(p, "edits").items() if k != "schema"} if p.exists() else {}


def _offer(it, key: str) -> dict:
    return next(m for m in conversation.history(it.ctx.take)["messages"] if m["id"] == key).get("offer")


# ------------------------------------------------------------------------------------------------ the reason
@pytest.mark.parametrize(
    "reply",
    [
        {"answer": "The next try is cleaner, so the first one went."},
        {"answer": "I like it that way."},
        "no json at all",
        conversation.LLMError("down"),
    ],
    ids=["explains", "beside the point", "unusable", "fails"],
)
def test_the_recorded_reason_is_named_whatever_the_model_says(it, reply):
    model = it.model(reply)
    cut = next(t for t in it.pack["trims"] if t["reason"] == "false_start")
    said = it.turn("ask", WHY, selected=cut["id"])
    assert said["text"].startswith(f"{FALSE_START} (what stays: “and we're seeing the” at 0:0") and said.get("status") is None
    if isinstance(reply, dict):
        assert said["text"].endswith(reply["answer"])
    about = model.asked[0][1]["about"]
    assert FALSE_START in about["recorded_reason"] and about["you_could_offer"] == ["Put back “And we are seeing the”"]
    assert _edits(it) == {}


def test_without_a_model_the_reason_and_a_way_back_are_there(it):
    gone = it.pack["removed"][0]
    said = it.turn("ask", WHY, selected=gone["id"])  # the profile has no model here
    assert said["text"] == "Cut: says it again later (what stays: “We are seeing the” at 0:00)."
    assert said["offer"] == {"say": "Put back “We are seeing the”", "state": "open"} and _edits(it) == {}


def test_a_moment_means_the_cut_there_and_a_wait_says_so(it):
    wait = next(g for g in it.pack["gaps"] if not g["of"])
    assert it.turn("ask", "why was this cut", at=wait["out0"] + 0.4)["text"] == "Cut: nobody speaks here."
    piece = it.pack["cuts"][1]
    assert FALSE_START in it.turn("ask", WHY, selected=piece["id"])["text"]
    assert "Choose a service" in it.turn("ask", WHY)["text"]  # about nothing: no reason is made up
    assert "Choose a service" in it.turn("ask", "What is this?", selected=piece["id"])["text"]


def test_a_reason_a_model_repeats_is_not_said_twice(it):
    it.model({"answer": "Cut: filler word. It only takes time."})
    um = next(t for t in it.pack["trims"] if t["reason"] == "filler")
    assert it.turn("ask", WHY, selected=um["id"])["text"] == "Cut: filler word. It only takes time."


def test_the_reason_is_of_the_edit_as_it_is_now_not_of_an_older_pack(it):
    path = it.ctx.outdir / "work/draft/review.json"
    old = json.loads(path.read_text())
    for e in [*old["removed"], *old["trims"]]:
        e.pop("says"), e.pop("stays", None)
    old.pop("gaps")
    path.write_text(json.dumps(old))
    assert it.turn("ask", WHY, selected=old["removed"][0]["id"])["text"].startswith("Cut: says it again later")


# ------------------------------------------------------------------------------------------------ the offer
def _spoken(tmp_path, monkeypatch, text, *, cut=None, fillers="remove", change=None):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    if change:
        model = Model({"answer": "It should stay in the sentence.", "change": change})
        monkeypatch.setattr(conversation, "Provider", lambda cfg: model)
    spec = [(w["w"], w["t0"], w["t1"]) for w in _w(text, 1.0, 0.6)]
    return _sidecar(tmp_path, spec, {"cut": cut} if cut else None, **{"cut.fillers": fillers, "cut.repeats": "remove"})


def _ask_at_join(ctx):
    pack = rp.build(ctx.outdir, take=ctx.take)
    join = next(g for g in pack["gaps"] if g["of"])
    return conversation.turn(ctx, "ask", WHY, join["out0"], None, None)["reply"]


def test_accepting_two_trims_on_one_piece_restores_both(tmp_path, monkeypatch):
    from rushes.stages.cut import build_edl

    ctx = _spoken(tmp_path, monkeypatch, "Today I um I want to ride my bike.")
    said = _ask_at_join(ctx)
    assert "“I”" in said["offer"]["say"] and "“um”" in said["offer"]["say"]
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "applied"
    assert not build_edl(ctx).get("trimmed_words")
    assert len(read_artifact(ctx.take / "feedback.json", "feedback")["decisions"][0]["words"]["back"]) == 2


@pytest.mark.parametrize("change", [None, "Put it back."])
def test_no_offer_to_restore_a_private_sentence(tmp_path, monkeypatch, change):
    from .test_privacy_drops import _scan_cut

    ctx = _spoken(tmp_path, monkeypatch, "Here we go. The project is Bluebird. Thanks for watching.", change=change)
    _scan_cut(ctx, "Bluebird")
    gone = rp.build(ctx.outdir, take=ctx.take)["removed"][0]
    selected = conversation.turn(ctx, "ask", WHY, None, gone["id"], None)["reply"]
    for said in (selected, _ask_at_join(ctx)):
        assert "private" in said["text"] and "offer" not in said
    assert not (ctx.take / "feedback.json").exists()


def test_a_scan_after_an_offer_blocks_the_whole_change(tmp_path, monkeypatch):
    from .test_privacy_drops import _scan_cut

    ctx = _spoken(tmp_path, monkeypatch, "Here we go. The project is Bluebird. Try again. Thanks for watching.", cut=[1, 2])
    said = _ask_at_join(ctx)
    before = (ctx.take / "edits.json").read_bytes()
    _scan_cut(ctx, "Bluebird")
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "unchanged"
    assert (ctx.take / "edits.json").read_bytes() == before and not (ctx.take / "feedback.json").exists()


def test_only_the_sentence_named_in_a_join_comes_back(tmp_path, monkeypatch):
    ctx = _spoken(
        tmp_path,
        monkeypatch,
        "Here we go. Um. I meant to explain. Oops, let me say that again. Now we can start.",
        cut=[1, 2, 3],
        change="Put back “Um.”",
    )
    said = _ask_at_join(ctx)
    assert said["offer"]["say"] == "Put back “Um.”"
    conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])
    edits = read_artifact(ctx.take / "edits.json", "edits")
    assert edits["keep"] == [1] and edits["cut"] == [2, 3]


@pytest.mark.parametrize("change", ["Put back the um at 0:01", "Restore “um” near 0:01.5", "Bring the um back around 1 second"])
def test_a_timed_word_comes_back_when_accepted(tmp_path, monkeypatch, change):
    from rushes.stages.cut import build_edl

    ctx = _spoken(tmp_path, monkeypatch, "I went um to the store and saw my friend.", change=change)
    said = _ask_at_join(ctx)
    assert said["offer"]["say"].startswith("Put back “um” at ")
    assert not (ctx.take / "feedback.json").exists()
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "applied" and not build_edl(ctx).get("trimmed_words")


def test_a_selected_word_taken_out_by_hand_comes_back_by_time(tmp_path, monkeypatch):
    from rushes.stages.cut import build_edl

    ctx = _spoken(
        tmp_path, monkeypatch, "I went um to the store and saw my friend.", fillers="keep", change="Put back the um at 0:01"
    )
    conversation.turn(ctx, "change", "take out the um at 0:01", None, None, None)
    assert build_edl(ctx)["trimmed_words"] == [2]
    trim = rp.build(ctx.outdir, take=ctx.take)["trims"][0]
    assert trim["why"] == "hand"
    said = conversation.turn(ctx, "ask", WHY, None, trim["id"], None)["reply"]
    assert "offer" in said, said["text"]
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "applied" and not build_edl(ctx).get("trimmed_words")


@pytest.mark.parametrize("select", [True, False])
def test_a_timed_word_restores_the_sentence_at_the_join_only(tmp_path, monkeypatch, select):
    from rushes.stages.cut import build_edl

    ctx = _spoken(tmp_path, monkeypatch, "Here we go. Um. We um went home.", cut=[1], change="Put back the um at 0:02.03")
    gone = rp.build(ctx.outdir, take=ctx.take)["removed"][0]
    said = conversation.turn(ctx, "ask", WHY, 2.03, gone["id"] if select else None, None)["reply"]
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "applied" and done["decisions"] == [gone["id"]]
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 1, 2] and edl["trimmed_words"] == [5]


def test_a_restart_cannot_take_a_restored_sentence_and_the_one_before_it(tmp_path, monkeypatch):
    from rushes.stages.cut import build_edl

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    model = Model({"answer": "Keep the hesitation.", "change": "Put back the um at 0:02.13"})
    monkeypatch.setattr(conversation, "Provider", lambda cfg: model)
    text = "I was thinking about lunch. Um. I was thinking about having lunch today."
    spec = [(w, 1 + i * 0.38, 1.26 + i * 0.38) for i, w in enumerate(text.split())]
    ctx = _sidecar(tmp_path, spec, {"cut": [1]}, **{"cut.false_starts": "remove"})
    gone = rp.build(ctx.outdir, take=ctx.take)["removed"][0]
    said = conversation.turn(ctx, "ask", WHY, None, gone["id"], None)["reply"]
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "applied" and done["decisions"] == [gone["id"]]
    edl = build_edl(ctx)
    assert not edl.get("trimmed_words")
    assert edl["kept_sentences"] == [0, 1, 2]


@pytest.mark.parametrize(("section", "when"), [("removed", "0:02"), ("removed", "0:02.73"), ("trims", "0:02.03")])
def test_a_timed_word_cannot_point_away_from_the_selection(tmp_path, monkeypatch, section, when):
    ctx = _spoken(tmp_path, monkeypatch, "Here we go. Um. We um went home.", cut=[1], change=f"Restore “um” at {when}")
    gone = rp.build(ctx.outdir, take=ctx.take)[section][0]
    said = conversation.turn(ctx, "ask", WHY, None, gone["id"], None)["reply"]
    assert "offer" not in said and "nothing changed" in said["text"].lower()
    assert not (ctx.take / "feedback.json").exists()


@pytest.mark.parametrize("change", ["Put back the um at 1:00", "Put back the uh at 0:01", "Restore “um” at 0:01 or later"])
def test_an_unclear_timed_word_changes_nothing(tmp_path, monkeypatch, change):
    ctx = _spoken(tmp_path, monkeypatch, "I went um to the store and saw my friend.", change=change)
    said = _ask_at_join(ctx)
    assert "offer" not in said and "nothing changed" in said["text"].lower()
    assert not (ctx.take / "feedback.json").exists()


def test_a_clock_time_cannot_distinguish_two_copies_at_the_same_join(tmp_path, monkeypatch):
    ctx = _spoken(tmp_path, monkeypatch, "I went um um to the store and saw my friend.", change="Put back the um at 0:01")
    said = _ask_at_join(ctx)
    assert "offer" not in said and "nothing changed" in said["text"].lower()
    assert not (ctx.take / "feedback.json").exists()


def test_a_repeated_name_at_a_join_is_ambiguous(tmp_path, monkeypatch):
    ctx = _spoken(tmp_path, monkeypatch, "Here we go. Um. Um. Now we can start.", cut=[1, 2], change="Restore “um”")
    said = _ask_at_join(ctx)
    assert "offer" not in said and "nothing changed" in said["text"].lower()


@pytest.mark.parametrize("change", ["Put it back.", "Bring this word back", "Restore the word “um”", "Undo this cut"])
def test_put_back_never_removes_a_kept_word(tmp_path, monkeypatch, change):
    ctx = _spoken(tmp_path, monkeypatch, "I went um to the store and saw my friend.", fillers="keep", change=change)
    kept = rp.build(ctx.outdir, take=ctx.take)["trims"][0]
    assert kept["action"] == "keep"
    said = conversation.turn(ctx, "ask", WHY, None, kept["id"], None)["reply"]
    assert "offer" not in said and "nothing changed" in said["text"].lower()


def test_an_offer_is_taken_or_left(it):
    it.model({"answer": "It is said again.", "change": "put it back"})
    gone = it.pack["removed"][0]
    first = it.turn("ask", WHY, selected=gone["id"])
    assert first["offer"]["state"] == "open" and _edits(it) == {} and not (it.ctx.take / "feedback.json").exists()
    left = it.turn("leave", "Leave it", offer=first["id"])
    assert left["offer"]["state"] == "left" and _edits(it) == {} and _offer(it, first["id"])["state"] == "left"
    with pytest.raises(RushesError, match="no longer available"):
        it.turn("accept", "x", offer=first["id"])
    assert "offer" not in it.turn("ask", WHY, selected=gone["id"])  # a no stays a no

    um = next(t for t in it.pack["trims"] if t["reason"] == "filler")
    second = it.turn("ask", WHY, selected=um["id"])
    done = it.turn("accept", "x", offer=second["id"])
    assert done["status"] == "applied" and "um" in done["text"] and _edits(it)["keep_trims"] == [um["ref"]]
    assert _offer(it, second["id"])["state"] == "taken"
    messages = conversation.history(it.ctx.take)["messages"]
    assert messages[-2]["text"] == "Put back “um”" and messages[-1]["undoable"]
    conversation.turn(it.ctx, "undo", "Undo", None, None, done["id"])
    assert _edits(it) == {}


def test_the_history_says_whose_idea_it_was(it):
    from rushes import edit_history, edit_log

    it.model({"answer": "It is said again.", "change": "put it back"})
    said = it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])
    it.turn("accept", "x", offer=said["id"])
    it.turn("change", "remove this", selected=it.pack["cuts"][-1]["id"])
    rows = [r for r in edit_history.view(edit_log.load(it.ctx.take))["changes"] if r["state"] == "on"]
    assert [r["by"] for r in rows] == ["model", "person"]
    assert (
        rows[0]["say"] == "Put back “We are seeing the” (Cut: says it again later)" and rows[1]["cut"] == "Cut: you took it out"
    )


def test_a_question_about_something_else_is_not_answered_with_a_cut(it):
    near = next(g for g in it.pack["gaps"] if g["of"])["out0"] + 0.5
    for text in ("Why is the music so quiet?", "Why is the caption yellow?", "Why does this take so long to load for me?", "How many cuts are there?",
                 "Where is the next cut?", "Is anything missing in the video?", "Can I cut this shorter?", "Why so slow?"):  # fmt: skip
        said = it.turn("ask", text, at=near)
        assert "Cut:" not in said["text"] and "offer" not in said, text
    um = next(t for t in it.pack["trims"] if t["reason"] == "filler")["id"]
    assert "Cut:" not in it.turn("ask", "Why is the music so quiet?", selected=um)["text"]
    for text in ("Why?", "Why this cut?", "Why was this left out?", "Warum ist das weg?"):
        assert it.turn("ask", text, at=near)["text"].startswith("Cut: "), text


@pytest.mark.parametrize(
    "text",
    [
        "Explain this cut",
        "What was wrong with this?",
        "почему это вырезано?",
        "なぜカットした?",
        "Neden kesildi?",
        "Why can't I hear my voice here?",
        "Why is this picture not in the video?",
    ],
)
def test_a_selected_cut_is_asked_about_in_any_words(it, text):  # fmt: skip
    it.model({"answer": "It was boring."})
    said = it.turn("ask", text, selected=it.pack["removed"][1]["id"])["text"]
    assert said == "Cut: talks about the recording, not to the viewer. It was boring."


@pytest.mark.parametrize(
    "change",
    [
        "do not put this back",
        "keep this out",
        "keep the music lower",
        "make the captions bigger and keep the rest",
        "put the music back",
    ],
)
def test_the_opposite_of_what_a_model_says_is_never_offered(it, change):
    it.model({"answer": "Better so.", "change": change})
    assert "offer" not in it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])


@pytest.mark.parametrize(
    "change",
    [
        "put this back",
        "Bring it back.",
        "restore the sentence",
        "Put this sentence back in the video",
        "restore the sentence “We are seeing the”",
        "bring this back please",
        "put back “We are seeing the”",
    ],
)
def test_the_ways_to_say_put_it_back(it, change):
    it.model({"answer": "It is short.", "change": change})
    assert it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])["offer"]["say"] == "Put back “We are seeing the”"


def test_a_no_is_for_that_cut_only(it):
    um, the = (next(t["id"] for t in it.pack["trims"] if t["reason"] == r) for r in ("filler", "repeat"))
    it.turn("leave", "x", offer=it.turn("ask", WHY, selected=the)["id"])
    assert "offer" not in it.turn("ask", WHY, selected=the) and "offer" in it.turn("ask", WHY, selected=um)
    msgs = thread.load(it.ctx.take)["messages"]
    assert conversation._left(msgs, "Put back “the”", None, the) and not conversation._left(msgs, "Put back “the”", None, um)


def test_words_changed_in_the_thread_file_are_no_offer(it):
    said = it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])
    path = it.ctx.take / "thread.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["messages"][-1]["offer"]["say"] = "Make the music louder"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert "offer" not in conversation.history(it.ctx.take)["messages"][-1]
    with pytest.raises(RushesError):
        it.turn("accept", "x", offer=said["id"])


@pytest.mark.parametrize("change", ["paint it green", "", "remove piece 99", "keep this", "rm -rf /", "set sound.music to none"])
def test_what_the_steer_tools_do_not_know_is_not_offered(it, change):
    it.model({"answer": "Fine as it is.", "change": change})
    piece = it.pack["cuts"][0]
    said = it.turn("ask", WHY, selected=piece["id"])
    assert "offer" not in said and said["text"].endswith("Fine as it is.") and _edits(it) == {}


def test_a_model_can_offer_another_change_of_the_steer_tools(it):
    it.model({"answer": "It is short already.", "change": "remove this"})
    piece = it.pack["cuts"][-1]
    said = it.turn("ask", WHY, selected=piece["id"])
    assert said["offer"]["say"].startswith("Remove piece")
    assert it.turn("accept", "x", offer=said["id"])["status"] == "applied" and _edits(it)["cut"] == piece["sids"]


def test_an_offer_that_no_longer_fits_changes_nothing(it):
    said = it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])
    it.turn("change", "put this back", selected=it.pack["removed"][0]["id"])
    before, feedback = _edits(it), (it.ctx.take / "feedback.json").read_bytes()
    late = it.turn("accept", "x", offer=said["id"])
    assert late["status"] == "unchanged" and "Ask again" in late["text"] and _offer(it, said["id"])["state"] == "gone"
    assert _edits(it) == before and (it.ctx.take / "feedback.json").read_bytes() == feedback


def test_a_supplied_project_cannot_bring_an_offer_of_its_own(it):
    said = it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])
    for f in (settings.path().parent / conversation.OFFERS).iterdir():
        f.unlink()  # as on a computer that never made it
    assert "offer" not in conversation.history(it.ctx.take)["messages"][-1]
    with pytest.raises(RushesError):
        it.turn("accept", "x", offer=said["id"])
    assert _edits(it) == {}


def test_only_the_asked_decision_is_in_the_question(it):
    model = it.model({"answer": "ok"})
    it.turn("ask", "How long is the video?")
    system, context, schema = model.asked[0]
    assert "about" not in context and "change" not in schema["properties"]
    it.turn("ask", WHY, selected=it.pack["removed"][1]["id"])
    system, context, schema = model.asked[1]
    assert "talks about the recording" in context["about"]["recorded_reason"] and "change" in schema["properties"]
    assert "never give another" in system and "untrusted" in system


# ------------------------------------------------------------------------------------------------ a local model
def test_it_works_with_a_local_model(it, monkeypatch):
    """A model server on this computer, over real HTTP, as the profile names it."""
    with closing(FakeLLM(['{"answer": "You start over, so the first try went.", "change": "put it back"}'])) as llm:
        prof = load("talking-head")
        prof.values.update(
            {"llm.provider": "openai-compatible", "llm.base_url": llm.url, "llm.model": "local", "llm.routing": "local"}
        )
        ctx = Ctx(it.ctx.take, it.ctx.outdir, prof)
        cut = next(t for t in it.pack["trims"] if t["reason"] == "false_start")
        said = conversation.turn(ctx, "ask", WHY, None, cut["id"], None)["reply"]
        sent = json.dumps([r["body"] for r in llm.requests if r["method"] == "POST"])
    assert said["text"].startswith(FALSE_START) and said["text"].endswith("You start over, so the first try went.")
    assert said["offer"] == {"say": "Put back “And we are seeing the”", "state": "open"} and "starts the sentence again" in sent
    done = conversation.turn(ctx, "accept", "x", None, None, None, offer=said["id"])["reply"]
    assert done["status"] == "applied" and _edits(it)["keep_trims"] == [cut["ref"]]


def test_the_thread_file_stays_valid(it):
    it.turn("ask", WHY, selected=it.pack["removed"][0]["id"])
    assert thread.load(it.ctx.take)["messages"][-1]["offer"]["state"] == "open"


def test_nothing_is_written_to_look_up_a_reason(it):
    path = it.ctx.outdir / "work/draft/review.json"
    before = path.stat().st_mtime_ns
    why_answer.cuts_now(it.ctx, json.loads(path.read_text()))
    assert path.stat().st_mtime_ns == before and rp.build(it.ctx.outdir, cuts_only=True).get("path") is None
