"""From several ideas to one strong storyboard: rounds with fresh eyes, never a worse version, and an honest end."""

import json
import time

import pytest

from rushes.storyboard import best, board, ideas, judge, rounds
from tests.storyboard_look import row, shot, spoken
from tests.test_storyboard_best import again, on_disk  # noqa: F401 - a fixture
from tests.test_storyboard_ideas import CRANE, LETTER, LONG, SISTER, run
from tests.test_storyboard_propose import answers, understood

STRONG = rounds.Means(at_once=1)
SMALL = rounds.Means(small=True, viewers=1, rounds=2)


class Model:
    """Answers by kind of question. ``likes``: words; of two videos the one that says them sooner wins. ``finds``: what the
    editor finds, round by round (the last one repeats)."""

    def __init__(self, likes="", finds=((),), stays=True, **replies):
        self.likes, self.finds, self.stays, self.replies = likes, [list(f) for f in finds], stays, replies

    def better(self, user):
        a, b = (x.split("Which one would you rather")[0] for x in user.split("VIDEO 1")[1].split("VIDEO 2"))
        x, y = (t.find(self.likes) if self.likes and self.likes in t else 10**6 for t in (a, b))
        return "same" if x == y else "1" if x < y else "2"

    def __call__(self, req):
        label = req["label"].removeprefix("storyboard ")
        if label in self.replies:
            got = self.replies[label]
            return got(req) if callable(got) else got
        props = req["schema"]["properties"]
        if label == "comparison":
            return {"difference": "d", "better": self.better(req["user"])}
        if label == "editor":
            return {"faults": self.finds.pop(0) if len(self.finds) > 1 else self.finds[0]}
        if label == "words":
            return {"misheard": [{"line": 1, "meant": "", "heard": "a", "write": "b", "sure": False}]}
        if label == "facts":
            return {"faults": []}
        if label == "stranger":
            return {"about": "a boat", "stays": self.stays, "why": "" if self.stays else "It begins with a greeting", "words": ""}
        if label == "ideas":
            return {"ideas": [LETTER, CRANE, SISTER]}
        if label == "promise":
            finds = [("The boat was under water for eleven years.", 2), (LETTER["point"], 5), (SISTER["point"], 7)]
            return {"finds": [{"what": w, "part": n} for w, n in finds], "best": 1}
        if label == "opening":
            first = props["best"]["enum"][0]
            return {"openings": [], "best": first, "best_start": first}
        if label == "story":
            return understood(ending=10)
        if label == "title":
            return {"titles": ["Eleven years under water", "The letter in the cabin", "The numbered planks"], "best": 1}
        if label in ("beats", "reasons"):
            row = props["beats"]["items"]["properties"]
            blank = {
                "title": "The boat",
                "why": "The oak kept its shape.",
                "picture": "filmed",
                "from_word": "",
                "starts": "",
                "move_in": False,
            }
            return {"beats": [{k: blank.get(k, i) for k in row} for i in row["beat"]["enum"]]}
        return None


@pytest.fixture
def make(again, monkeypatch):  # noqa: F811
    """One storyboard with this model; -> (maker, what it told, the questions, the document)."""

    def go(model, means=STRONG, texts=LONG, **values):
        monkeypatch.setattr(rounds, "means_of", lambda story: means)
        m, told = again(spoken(texts), **{"retakes.enabled": False} | values)
        asked = answers(monkeypatch, *[model] * 600)
        return m, told, asked, m.make()

    return go


def first_line(doc):
    return doc["beats"][0]["heard"]["text"]


def fault(beat=1, words="welcome back", check="order", **more):
    return {"beat": beat, "check": check, "words": words, "what": "Nobody knows yet which boat is meant", "matters": True} | more


def test_the_idea_that_wins_blind_goes_on(make):
    _, _, asked, doc = make(Model(likes="Nobody in the harbour"))
    assert first_line(doc).startswith("Nobody in the harbour")
    rows = doc["made"]["ideas"]
    assert (
        len(rows) >= 3
        and [r["won"] for r in rows].count(True) == 1
        and next(r for r in rows if r["won"])["wins"] == len(rows) - 1
    )
    assert len({r["point"] for r in rows}) == len({r["opens"] for r in rows}) == len(rows)
    pairs = [r for r in asked if r["label"].endswith("comparison")]
    assert len(pairs) >= 4 * len(rows) * (len(rows) - 1) / 2  # every pair, two viewers, both orders


def test_what_the_others_do_better_is_carried_over(make):
    carry = {
        "change": "It takes the letter to the front",
        "point": "The boat floats again.",
        "runs": run((5, 6), (2, 3), (7, 10)),
    }

    def liked(req):  # the plain one wins among the ideas; with the letter in front it is better still
        a, b = req["user"].split("VIDEO 1")[1].split("VIDEO 2")
        rank = [
            0
            if 'heard: "The cabin' in t[:260] and "under water" in t
            else 1
            if "1. " not in t and 'heard: "This boat' in t[:200]
            else 2
            for t in (a, b)
        ]
        return {"difference": "d", "better": "same" if rank[0] == rank[1] else "1" if rank[0] < rank[1] else "2"}

    _, _, asked, doc = make(Model(comparison=liked, **{"rework carry": carry}))
    assert first_line(doc).startswith("The cabin still held a letter")
    others = next(r["user"] for r in asked if r["label"].endswith("rework carry"))
    assert others.count("Another storyboard, which lost against it") == 2


def test_it_stops_when_a_fresh_round_finds_nothing(make):
    _, _, asked, doc = make(Model(finds=[[]]))
    assert doc["made"]["ended"] == "bar" and doc["made"]["rounds"] == 1 and doc["weak"] == []
    assert all(r["state"] == "met" for r in doc["made"]["bar"] if r["check"] != "pictures")
    assert next(r["state"] for r in doc["made"]["bar"] if r["check"] == "pictures") == "open"
    assert not any("rework" in r["label"] and "carry" not in r["label"] for r in asked)


def test_never_worse(make):
    """Every version that was written won against the one before it, or was the first one."""
    mend = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}
    m, told, asked, doc = make(
        Model(
            likes="Hello and welcome",
            finds=[[fault()]],
            **{"rework mend": mend, "rework order": mend, "rework opening": mend, "rework point": mend},
        )
    )
    assert first_line(doc).startswith("Hello and welcome")
    assert any("rework mend" in r["label"] for r in asked) and not any(k == "improved" for k, _ in told)
    lost = [r for r in doc["review"] if r.get("way")]
    assert lost and not any(r["kept"] for r in lost)
    assert on_disk(m)["beats"] == doc["beats"]


def test_a_version_that_wins_is_told_and_kept(make):
    better = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}
    m, told, _, doc = make(Model(likes="This boat was", finds=[[fault()], []], comparison=lambda r: Model(likes="The crane broke in the middle of the lift").__call__(r) if "Round" in r["user"] else {"difference": "d", "better": Model(likes='heard: "The crane').better(r["user"])}, **{"rework mend": better}))  # fmt: skip
    assert first_line(doc).startswith("The crane broke") and doc["made"]["ended"] == "bar"
    says = [v["say"] for v in best.versions(m.dir)]
    assert says[-1] == "The first version" and len(says) >= 2
    assert sum(k == "done" for k, _ in told) == 1


def test_after_a_miss_it_goes_another_way(make):
    _, _, asked, doc = make(Model(likes="Hello and welcome", finds=[[fault()]]))
    ways = [r["label"].split()[-1] for r in asked if "rework" in r["label"] and "carry" not in r["label"]]
    assert ways[:2] == ["mend", "order"] and set(ways[2:4]) == {"opening", "point"}
    ideas_asked = [r for r in asked if r["label"].endswith(" ideas")]
    assert len(ideas_asked) >= 2 and doc["made"]["ended"] == "tried"  # new ideas came last, and lost
    assert "nothing that was tried" in " ".join(rounds.told(doc)).lower()


def test_what_is_still_weak_is_told_with_at_most_two_questions(make):
    ask = {"questions": ["Do you have a picture of the boat under water?", "Which summer was it when you began?", "Why oak?"][:2]}
    _, _, _, doc = make(Model(finds=[[fault()]], questions=ask), rounds.Means(rounds=1))
    assert doc["made"]["ended"] == "rounds" and [w["what"] for w in doc["weak"]] == ["Nobody knows yet which boat is meant"]
    assert [q["ask"] for q in doc["questions"]] == ask["questions"]
    text = board.show(doc)
    assert "STILL WEAK" in text and "Part 1 at 0:00: Nobody knows yet" in text and "HOW IT WAS MADE" in text


def test_the_time_limit_ends_it_and_the_weak_places_are_told(make, monkeypatch):
    clock = [time.monotonic()]
    monkeypatch.setattr(rounds.time, "monotonic", lambda: clock[0])

    def slow(req):
        clock[0] += 5.0
        return Model(finds=[[fault()]])(req)

    began = clock[0]
    _, _, asked, doc = make(slow, **{"review.storyboard_minutes": 2.0})
    assert doc["made"]["ended"] == "time" and doc["title"] and doc["beats"]
    assert clock[0] - began < 120 + 60  # the last questions are short
    assert "the time for it was over" in " ".join(rounds.told(doc))
    assert len(asked) < 60


def test_a_model_that_goes_away_leaves_the_best_so_far_and_says_so(make):
    there = [True]

    def gone(req):
        there[0] = there[0] and "rework mend" not in req["label"]
        return Model(finds=[[fault()]])(req) if there[0] else None

    m, _, _, doc = make(gone)
    assert doc["made"]["by"] != "rules" and doc["made"]["ended"] == "model" and doc["title"]
    assert "no longer answered" in " ".join(rounds.told(doc)) and on_disk(m)["title"] == doc["title"]


def test_a_small_model_gets_smaller_questions(make):
    order = lambda r: {"order": [k for k in (4, 1, 2, 3, 5) if k <= r["user"].count('. "')]}  # noqa: E731
    _, _, asked, doc = make(Model(likes="This boat was", finds=[[]], **{"order of blocks": order}), SMALL)
    labels = {r["label"].removeprefix("storyboard ") for r in asked}
    assert "order of blocks" in labels and not labels & {"ideas", "rework mend", "rework carry"}
    assert doc["made"]["small"] and "small one" in " ".join(rounds.told(doc)) and len(doc["made"]["ideas"]) >= 2


def test_a_false_reason_is_written_anew_without_a_comparison(make):
    wrong = {
        "where": "reason",
        "beat": 1,
        "words": "kept its shape",
        "what": "Nobody says that",
        "true_is": "It floats",
        "matters": True,
    }
    looks = [{"faults": [wrong]}, {"faults": []}]
    _, _, asked, doc = make(Model(facts=lambda r: looks.pop(0) if len(looks) > 1 else looks[0]))
    assert doc["made"]["rounds"] == 2 and doc["made"]["ended"] == "bar"
    row = next(r for r in doc["review"] if r["what"] == "Nobody says that")
    assert row["kept"] and row["did"] == "wrote it anew"


def test_a_restart_meets_the_storyboard_from_before(make):
    m, _, _, one = make(Model(likes="Nobody in the harbour"))
    m, told, _, two = make(Model(likes="Nobody in the harbour"))
    assert two["beats"] == one["beats"] and any(r["way"] == "the one there was" and r["won"] for r in two["made"]["ideas"])
    assert all(first_line(d["board"]) == first_line(one) for k, d in told if "board" in d)  # never a sketch in between


def test_another_purpose_is_another_question(make, tmp_path):
    from rushes import edit_log

    make(Model(likes="Nobody in the harbour"))
    edit_log.append(tmp_path, {"schema": edit_log.SCHEMA, "op": "why", "by": "person", "at": "2026-01-01T00:00:00Z", "set": [{"entry": "brief", "to": "It is about the letter"}]})  # fmt: skip
    _, _, asked, doc = make(Model(likes="The cabin still held"))
    assert not any(r["way"] == "the one there was" for r in doc["made"]["ideas"])
    assert all("It is about the letter" in r["user"] for r in asked if r["label"].endswith("comparison"))


def test_somebody_elses_better_storyboard_is_not_written_over(make, monkeypatch):
    """Two of them at once: the other one finished a better version meanwhile."""
    model = Model(likes="Nobody in the harbour", finds=[[fault()], []])
    m, _, _, theirs = make(model)
    text = (m.dir / "proposal.json").read_text()
    (m.dir / "proposal.json").unlink()
    (m.dir / best.FILE).unlink()
    mend = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}

    def meanwhile(req):
        (m.dir / "proposal.json").write_text(text)
        return mend

    def judged(req):
        rank = lambda t: (
            0
            if 'heard: "Nobody' in t[:200]
            else 1
            if 'heard: "The crane' in t[:200]
            else 2
            if 'heard: "This boat' in t[:200]
            else 3
        )  # noqa: E731
        a, b = (rank(x) for x in req["user"].split("VIDEO 1")[1].split("VIDEO 2"))
        return {"difference": "d", "better": "same" if a == b else "1" if a < b else "2"}

    monkeypatch.setattr(ideas, "different", lambda *a, **k: [])
    make(Model(finds=[[fault()], []], comparison=judged, **{"rework mend": meanwhile}))
    assert json.loads((m.dir / "proposal.json").read_text())["beats"] == theirs["beats"]


def test_what_the_model_can_do_decides_how_it_is_asked(make, monkeypatch):
    from types import SimpleNamespace

    from rushes import reply_cache, skill_guides
    from tests.storyboard_look import profile

    prof = profile(**{"llm.frames": True})
    real = rounds.__dict__["means_of"]
    story = lambda *at: SimpleNamespace(at=at, prof=prof, units=[])  # noqa: E731
    monkeypatch.setattr(reply_cache, "_props", lambda url, t: {"total_slots": 3})
    monkeypatch.setattr(skill_guides, "context", lambda cfg: 8192)
    small = real(story("local", "openai-compatible", "http://127.0.0.1:1/v1", "m"))
    assert small.small and small.at_once == 3 and small.sees and small.rounds < rounds.ROUNDS
    monkeypatch.setattr(skill_guides, "context", lambda cfg: 65536)
    assert not real(story("local", "openai-compatible", "http://127.0.0.1:1/v1", "m")).small
    monkeypatch.setattr(skill_guides, "context", lambda cfg: 0)
    assert real(story("local", "openai-compatible", "http://127.0.0.1:1/v1", "m")).small  # it does not say how much it holds
    program = real(story("hosted", "cli:claude-code", None, "x"))
    assert not program.small and not program.sees and program.at_once > 1


def test_the_bar_is_written_in_plain_words():
    assert all(say[0].isupper() and len(say.split()) >= 6 for _, say in judge.BAR.values())


def test_most_wins_are_not_enough_against_the_one_on_the_page(make):
    """Three that go round in a circle: the letter has the most wins, and none against the plain one that is shown already."""
    begins = {"plain": 'heard: "Hello', "letter": 'heard: "Every plank', "crane": 'heard: "The crane', "sister": 'heard: "Nobody'}

    def judged(req):
        a, b = (
            next((k for k, x in begins.items() if x in t[:240]), "?") for t in req["user"].split("VIDEO 1")[1].split("VIDEO 2")
        )
        wins = {("letter", "crane"), ("letter", "sister"), ("plain", "crane")}
        return {"difference": "d", "better": "1" if (a, b) in wins else "2" if (b, a) in wins else "same"}

    _, _, _, doc = make(Model(comparison=judged))
    assert [(r["wins"], r["won"]) for r in doc["made"]["ideas"]] == [(1, True), (2, False), (0, False), (0, False)]
    assert first_line(doc).startswith("Hello and welcome")


def test_the_last_questions_do_not_wait_for_a_model_that_is_gone(make, monkeypatch):
    clock = [time.monotonic()]
    monkeypatch.setattr(rounds.time, "monotonic", lambda: clock[0])
    there = [True]

    def hangs(req):
        there[0] = there[0] and "stranger" not in req["label"]
        if not there[0]:
            clock[0] += req["cfg"]["timeout"]
            return None
        clock[0] += 1.0
        return Model()(req)

    began = clock[0]
    _, _, _, doc = make(hangs, **{"review.storyboard_minutes": 2.0, "llm.timeout": 300})
    assert doc["beats"] and doc["made"]["by"] != "rules" and clock[0] - began <= 120 + 60 + 20


def test_a_part_that_is_over_at_once_may_go(make):
    """Between two parts of another place nothing can join it: the video without it is one more to compare."""
    flash = [*LONG[:8], "So .", *LONG[8:]]
    order = {
        "change": "It begins on the crane",
        "point": "The boat floats again.",
        "runs": run((10, 10), (2, 5), (9, 9), (6, 8), (11, 11)),
    }
    likes = lambda r: (
        {"difference": "d", "better": "same"}
        if "crane broke" not in r["user"]
        else {"difference": "d", "better": judged(r["user"])}
    )  # noqa: E731

    def judged(user):
        rank = [(0 if 'heard: "The crane' in t[:240] else 2) + ('"So."' in t) for t in user.split("VIDEO 1")[1].split("VIDEO 2")]
        return "same" if rank[0] == rank[1] else "1" if rank[0] < rank[1] else "2"

    _, _, _, doc = make(Model(finds=[[fault()], []], comparison=likes, **{"rework mend": order}), texts=flash)
    assert first_line(doc).startswith("The crane broke") and not any(b["heard"]["text"] == "So." for b in doc["beats"])


def test_silent_clips_nobody_saw_keep_the_makers_order(again, monkeypatch, tmp_path):  # noqa: F811
    from tests.storyboard_look import silent
    from tests.test_storyboard_propose import ABOUT

    order = {"ideas": [{"first": n, "title": "The boat"} for n in (1, 2, 4)], "point": "It floats."}
    model = Model(story=understood(ending=4, **order), **{"second look": {"check": "order", "beat": 0, "what": "", "fix": "none", "first": 0,
                  "last": 0, "after": 0, "picture": "", "from_word": "", "say": ""}})  # fmt: skip

    def made(look):
        m, _ = again(look)
        m.prof.values["style.notes"], m.prof.source["style.notes"] = ABOUT, "--set"
        asked = answers(monkeypatch, *[model] * 300)
        return m.make(), {r["label"].removeprefix("storyboard ") for r in asked}

    doc, asked = made(silent())
    assert "ideas" not in asked and "second look" in asked and doc["made"]["note"].startswith("Nobody speaks")
    assert "HOW IT WAS MADE" in board.show(doc)
    look = silent()
    for r in look["files"]:
        for s in r["shots"]:
            s["shows"] = f"A boat in {r['name']} at {s['t0']}"
    for means, kind in ((STRONG, "ideas"), (SMALL, "order of blocks")):  # somebody has seen them
        monkeypatch.setattr(rounds, "means_of", lambda story, means=means: means)
        (tmp_path / "run/work/storyboard/proposal.json").unlink()
        _, asked = made(look)
        assert kind in asked


def gone_from(m):
    """Their storyboard, taken away again as if they were still at work on it."""
    text = (m.dir / "proposal.json").read_text()
    for name in ("proposal.json", best.FILE):
        (m.dir / name).unlink()
    return text


HARBOUR = 'heard: "Nobody in the harbour'


@pytest.mark.parametrize(
    ("when", "dies"), [("words", False), ("words", True), ("promise", False), ("story", False), ("editor", False)]
)
def test_one_that_was_finished_meanwhile_stays(make, when, dies):
    """Before the first version of this one was written, or while its model went away."""
    m, _, _, theirs = make(Model(likes=HARBOUR))
    text = gone_from(m)

    def meanwhile(req):
        if req["label"].endswith(when):
            (m.dir / "proposal.json").write_text(text)
            if dies:
                return None
        return None if dies else Model(likes=HARBOUR, ideas=None)(req)

    make(meanwhile)
    assert on_disk(m)["beats"] == theirs["beats"]


def test_a_small_model_does_not_write_over_one_that_was_finished_meanwhile(make):
    m, _, _, theirs = make(Model(likes=HARBOUR))
    text, looked = gone_from(m), []
    likes = Model(likes=HARBOUR, finds=[[fault()]])

    def meanwhile(req):
        label = req["label"].removeprefix("storyboard ")
        if label == "second look":
            looked.append(1)
            (m.dir / "proposal.json").write_text(text)
            return {"check": "repeats", "beat": 1, "what": "The greeting adds nothing", "fix": "drop", "first": 1, "last": 1, "after": 0,
                    "picture": "", "from_word": "", "say": ""} if len(looked) == 1 else None  # fmt: skip
        if label == "comparison" and "STORYBOARD A" in req["user"]:
            return {
                "difference": "d",
                "better": "B" if "Hello" in req["user"].split("STORYBOARD A")[1].split("STORYBOARD B")[0] else "A",
            }
        return likes(req)

    make(meanwhile, SMALL)
    assert looked and on_disk(m)["beats"] == theirs["beats"]


def test_a_slow_model_still_gives_its_first_storyboard(make, monkeypatch):
    """The time is for making it better. The first one takes what it takes, as before there were rounds."""
    clock = [time.monotonic()]
    monkeypatch.setattr(rounds.time, "monotonic", lambda: clock[0])

    def slow(req):
        clock[0] += min(130.0, req["cfg"]["timeout"])
        return Model()(req) if req["cfg"]["timeout"] >= 130 else None

    _, _, _, doc = make(slow, SMALL, **{"llm.timeout": 300})
    assert doc["made"]["by"] != "rules" and doc["title"] and doc["made"]["ended"] == "time"
    assert all(b["why"] for b in doc["beats"])


WRONG = {
    "where": "reason",
    "beat": 1,
    "words": "kept its shape",
    "what": "Nobody says that",
    "true_is": "It floats",
    "matters": True,
}


def test_a_reason_is_written_anew_and_the_video_stays(make, monkeypatch):
    looks, look = [{"faults": [WRONG]}, {"faults": []}], []

    def facts(req):
        look.append(1)
        return looks.pop(0) if len(looks) > 1 else looks[0]

    def pictures(req):  # asked about pictures again, it would choose others
        got = Model()(req | {"label": "storyboard reasons"})
        return {"beats": [b | {"move_in": bool(look)} for b in got["beats"]]}

    _, told, _, doc = make(Model(facts=facts, beats=pictures))
    assert doc["made"]["rounds"] == 2 and not any(b["camera"] for b in doc["beats"][:1])


def test_a_false_reason_nobody_can_write_anew_is_taken_out_and_told_so(make):
    there = [True]

    def model(req):
        if there[0] and req["label"].endswith("facts"):
            there[0] = False
            return {"faults": [WRONG]}
        return Model()(req) if there[0] else None

    _, _, _, doc = make(model)
    row = next(r for r in doc["review"] if r["what"] == "Nobody says that")
    assert doc["beats"][0]["why"] == "" and row["did"] == "took it out"


def test_a_first_proposal_alone_does_not_replace_a_better_one(make, again, monkeypatch):  # noqa: F811
    _, _, _, one = make(Model(likes=HARBOUR))
    m, _ = again(spoken(LONG), **{"retakes.enabled": False})
    answers(monkeypatch, *[Model(likes=HARBOUR)] * 200)
    assert first_line(m.make(improve=False)) == first_line(one) == first_line(on_disk(m))


def test_an_old_note_does_not_stay_when_a_model_answers_again(make):
    m, _, _, _ = make(Model(likes=HARBOUR))
    make(lambda req: None)
    doc = on_disk(m)
    assert doc["made"]["note"].startswith("No model answered")
    doc["beats"][0]["at"]["t0"] = round(doc["beats"][0]["at"]["t0"] - 0.3, 2)  # the parts fall in another way now
    (m.dir / "proposal.json").write_text(json.dumps(doc))
    _, _, _, two = make(Model(likes=HARBOUR))
    assert "note" not in two["made"] and two["made"]["ended"] == "kept"


def test_silent_clips_somebody_saw_are_not_ordered_blind_later(again, monkeypatch):  # noqa: F811
    from tests.storyboard_look import silent
    from tests.test_storyboard_propose import ABOUT

    monkeypatch.setattr(rounds, "means_of", lambda story: STRONG)

    def made(look, order):
        m, _ = again(look)
        m.prof.values["style.notes"], m.prof.source["style.notes"] = ABOUT, "--set"
        ideas_ = [{"first": n, "title": "The boat"} for n in order]
        answers(monkeypatch, *[Model(story=understood(ending=4, ideas=ideas_, point="It floats."), ideas=None)] * 300)
        return [(b["at"]["file"], b["at"]["t0"]) for b in m.make()["beats"]]

    look = silent()
    for r in look["files"]:
        for s in r["shots"]:
            s["shows"] = f"A boat in {r['name']} at {s['t0']}"
    assert made(look, (4, 1, 2)) == made(silent(), (1, 2, 4))


def test_a_detour_the_editor_names_may_go(make):
    """However much was kept when the ideas were made: a repair may take out a third of what plays, if that wins."""
    detours = [fault(k, w, check="one point") for k, w in ((4, "numbered by my sister"),)]
    shorter = lambda t: t.split("Which one would")[0].count("heard:")  # noqa: E731

    def judged(req):
        a, b = req["user"].split("VIDEO 1")[1].split("VIDEO 2")
        x, y = ((0 if 'heard: "Hello' in t[:240] else 1, shorter(t)) for t in (a, b))
        return {"difference": "d", "better": "same" if x == y else "1" if x < y else "2"}

    title = {"titles": ["The boat and the letter in its cabin", "The boat and its cabin", "The boat and a letter"], "best": 1}
    _, _, asked, doc = make(Model(finds=[detours, []], comparison=judged, title=title))
    text = " ".join(b["heard"]["text"] for b in doc["beats"])
    assert "numbered by my sister" not in text and "Hello and welcome" in text and doc["made"]["ended"] == "bar"
    row = next(r for r in doc["review"] if r["check"] == "one point" and r["kept"])
    assert row["did"] == "without what leads away from it"


def test_a_tie_leaves_the_best_one_in_place(make):
    mend = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}
    reworks = {f"rework {w}": mend for w in ("mend", "order", "opening", "point")}
    _, told, asked, doc = make(Model(finds=[[fault()]], comparison={"difference": "d", "better": "same"}, **reworks))
    assert any("rework" in r["label"] for r in asked) and first_line(doc).startswith("Hello and welcome")
    assert not any(k == "improved" for k, _ in told) and [r["won"] for r in doc["made"]["ideas"]][0]


def test_the_page_hears_in_one_line_what_is_being_done(make):
    mend = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}
    _, told, _, _ = make(Model(finds=[[fault(what="Nobody knows yet which boat is meant " * 8)], []], **{"rework mend": mend}))
    lines = [(d["round"], d["say"]) for k, d in told if k == "doing"]
    assert [r for r, _ in lines] == sorted(r for r, _ in lines) and len({s for _, s in lines}) >= 6
    text = " | ".join(s for _, s in lines)
    for part in ("Thinking of different ways", "Comparing 4 versions", "Choosing the pictures", "Round 1: reading it with fresh eyes",
                 "Round 1: mending what readers stumbled over", "Round 1: comparing"):  # fmt: skip
        assert part in text
    assert all(len(s) <= rounds.LINE_MOST and "\n" not in s for _, s in lines)


def test_the_plain_story_and_the_others_are_asked_for_at_the_same_time(make):
    """Each waits until the other one has been asked as well: one after the other, neither would ever be answered."""
    import threading

    both, met = threading.Barrier(2, timeout=5), []

    def model(req):
        if req["label"].endswith((" ideas", " promise")) and len(met) < 2:
            both.wait()
            met.append(req["label"])
        return Model()(req)

    make(model, rounds.Means(at_once=2))
    assert len(met) == 2


def test_a_picture_that_hurts_is_changed_when_the_video_with_the_other_one_wins(make, monkeypatch):
    from tests import test_storyboard_rounds as here
    from tests.storyboard_look import row, shot

    look = spoken(LONG, [row("crane.mp4", "footage", shots=[shot(0, 8, None)], duration=8.0)])
    monkeypatch.setattr(here, "spoken", lambda texts: look)
    monkeypatch.setattr(judge, "_still", lambda story, seen: "a.jpg")
    monkeypatch.setattr(judge, "_jpeg", lambda path: "x")
    checks = [{"faults": [{"beat": 2, "what": "Nobody sees the boat here", "better": "P2", "matters": True}]}, {"faults": []}]

    def go(likes):
        left = list(checks)
        found = {"picture check": lambda r: left.pop(0) if len(left) > 1 else left[0]}
        _, _, asked, doc = make(Model(likes=likes, **found), rounds.Means(at_once=1, sees=True))
        assert any(r["cfg"].get("images") for r in asked) and doc["made"]["saw_pictures"]
        return doc["beats"][1]["seen"].get("file")

    assert go("crane (crane.mp4)") == "crane.mp4"


def test_a_false_title_is_changed_and_the_judges_know_what_is_true(make):
    wrong = {
        "where": "title",
        "beat": 0,
        "words": "Eleven years",
        "what": "It was ten years",
        "true_is": "It was ten years and a day",
        "matters": True,
    }
    looks = [{"faults": [wrong]}, {"faults": []}]
    titles = [
        ["Eleven years under water", "A boat under water", "Under water"],
        ["The boat that was under water", "The boat from under water", "A boat again"],
    ]

    def named(req):
        late = any("fresh eyes" in x for x in said)
        return {"titles": titles[late], "best": 1}

    said = []
    better = lambda r: {"difference": "d", "better": Model(likes="Title: The boat that").better(r["user"])}  # noqa: E731
    model = Model(
        facts=lambda r: said.append("fresh eyes") or (looks.pop(0) if len(looks) > 1 else looks[0]),
        title=named,
        comparison=better,
    )
    _, _, asked, doc = make(model)
    assert doc["title"] == "The boat that was under water"
    assert any("It was ten years and a day" in r["user"] for r in asked if r["label"].endswith("comparison"))


def test_a_small_model_judges_a_repair_as_somebody_who_only_sees_the_video(make):
    drop = {"check": "repeats", "beat": 1, "what": "The greeting adds nothing", "fix": "drop", "first": 1, "last": 1, "after": 0, "picture": "",
            "from_word": "", "say": ""}  # fmt: skip
    _, _, asked, doc = make(Model(likes='heard: "This boat', finds=[[fault()], []], **{"second look": drop}), SMALL)
    assert first_line(doc).startswith("This boat")
    pairs = [r["user"] for r in asked if r["label"].endswith("comparison")]
    assert pairs and not any("Everything that was recorded" in u or "part 1" in u for u in pairs)


def test_a_small_repair_that_does_not_win_is_not_kept(make):
    drop = {"check": "repeats", "beat": 1, "what": "The greeting adds nothing", "fix": "drop", "first": 1, "last": 1, "after": 0, "picture": "",
            "from_word": "", "say": ""}  # fmt: skip
    _, _, _, doc = make(Model(likes='heard: "Hello', finds=[[fault()]], **{"second look": drop}), SMALL)
    assert first_line(doc).startswith("Hello") and not any(
        r["kept"] for r in doc["review"] if r["what"].startswith("The greeting")
    )


# ---- what a second pair of fresh eyes broke


def with_clip():
    return spoken(LONG, [row("crane.mp4", "footage", shots=[shot(0, 8, None)], duration=8.0)])


def videos(user):
    return user.split("VIDEO 1")[1].split("Which one would you rather")[0].split("VIDEO 2")


def by_score(score):
    def judged(req):
        a, b = (score(v) for v in videos(req["user"]))
        return {"difference": "d", "better": "same" if a == b else "1" if a > b else "2"}

    return judged


def test_pictures_that_spoil_the_winner_do_not_replace_the_storyboard_from_before(again, monkeypatch):  # noqa: F811
    """The new idea wins with its words alone; with the pictures laid over it, it is worse than what there was."""
    monkeypatch.setattr(rounds, "means_of", lambda story: STRONG)
    score = lambda v: ('0:00  heard: "Nobody in the harbour' in v) - 5 * v.count("crane (crane.mp4)")  # noqa: E731

    def pictures(req):
        got = Model()(req | {"label": "storyboard reasons"})
        names = req["schema"]["properties"]["beats"]["items"]["properties"]["picture"]["enum"]
        return {"beats": [b | {"picture": next(x for x in names if x not in ("filmed", "missing"))} for b in got["beats"]]}

    def made(**more):
        m, _ = again(with_clip(), **{"retakes.enabled": False})
        answers(monkeypatch, *[Model(comparison=by_score(score), **{"pictures by name": {"faults": []}}, **more)] * 600)
        m.make()
        return judge.watched(on_disk(m))

    before, after = made(ideas=None), made(beats=pictures)
    assert score(before) == 0 and score(after) == 1


def test_a_small_model_changes_the_title_only_when_the_new_one_wins(make):
    asked = []

    def title(req):
        asked.append(1)
        return {"titles": ["The crane that broke" if len(asked) <= 3 else "Eleven years under water"], "best": 1}

    likes = by_score(lambda v: "Title: The crane that broke" in v)
    _, _, _, doc = make(Model(finds=[[fault()]], title=title, comparison=likes, **{"second look": None}), SMALL)
    assert len(asked) > 3 and doc["title"] == "The crane that broke"


def test_one_finished_while_the_scenes_were_drawn_is_not_written_over(make, monkeypatch):
    m, _, _, theirs = make(Model(likes=HARBOUR))
    text, real = gone_from(m), type(m)._scenes

    def drawing(self, doc, look):
        (self.dir / "proposal.json").write_text(text)
        return real(self, doc, look)

    monkeypatch.setattr(type(m), "_scenes", drawing)
    make(Model(likes=HARBOUR, ideas=None))
    assert on_disk(m)["beats"] == theirs["beats"]


def test_an_old_storyboard_that_stays_keeps_what_is_weak_in_it(make):
    model = Model(likes=HARBOUR, finds=[[fault()]])
    m, _, _, one = make(model)
    assert one["weak"]
    doc = on_disk(m)
    doc["beats"][1]["at"]["t0"] = round(doc["beats"][1]["at"]["t0"] - 0.3, 2)  # the parts fall in another way now
    (m.dir / "proposal.json").write_text(json.dumps(doc))
    _, _, _, two = make(model)
    assert two["made"]["ended"] == "kept" and two["weak"] == one["weak"]


def test_it_never_says_compared_when_nothing_was(make):
    _, _, _, doc = make(Model(comparison=None))
    told = " ".join(rounds.told(doc))
    assert "were compared" not in told and "could not be compared" in told
    _, _, _, doc = make(Model(stranger=None, editor=None, facts=None, **{"pictures by name": None}))
    assert doc["made"]["rounds"] == 0
    assert "Nobody read it anew" in " ".join(rounds.told(doc))


def test_pairs_nobody_had_time_for_are_told(make):
    answered = []

    def some(req):
        answered.append(1)
        return {"difference": "d", "better": "same"} if len(answered) <= 8 else None

    _, _, _, doc = make(Model(comparison=some))
    assert "Only 2 of the 6 pairs could be compared." in rounds.told(doc)


def test_a_picture_finding_without_words_ends_nothing(make, again, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rounds, "means_of", lambda story: STRONG)
    m, _ = again(with_clip(), **{"retakes.enabled": False})
    bare = lambda r: {"faults": [{"beat": 2, "better": r["schema"]["properties"]["faults"]["items"]["properties"]["better"]["enum"][0], "what": ""}]}  # noqa: E731  # fmt: skip
    asked = answers(monkeypatch, *[Model(**{"pictures by name": bare})] * 600)
    doc = m.make()
    assert any(r["label"].endswith("pictures by name") for r in asked)
    assert doc["made"]["ended"] and all(r["what"] for r in doc["review"])


def test_a_model_with_little_room_for_a_long_recording_is_a_small_one(monkeypatch):
    from types import SimpleNamespace

    from rushes import reply_cache, skill_guides
    from tests.storyboard_look import profile

    monkeypatch.setattr(reply_cache, "_props", lambda url, t: {})
    monkeypatch.setattr(skill_guides, "context", lambda cfg: 32768)
    at = ("local", "openai-compatible", "http://127.0.0.1:1/v1", "m")
    of = lambda chars: rounds.means_of(SimpleNamespace(at=at, prof=profile(), units=[{"text": "x" * chars}]))  # noqa: E731
    assert not of(3000).small and of(22000).small
    chinese = SimpleNamespace(at=at, prof=profile(), units=[{"text": "船" * 9000}])
    assert rounds.means_of(chinese).small  # each letter is about a word there


@pytest.fixture
def mute(again, monkeypatch):  # noqa: F811
    """Clips without speech and a model that cannot see them. ``stop``: the kind of question at which it is killed."""
    from tests.storyboard_look import silent

    class Killed(BaseException):
        pass

    def go(about, point="It floats.", order=(1, 2, 4), stop=None, reasons=True):
        m, _ = again(silent())
        m.prof.values["style.notes"], m.prof.source["style.notes"] = about, "--set"
        none = {"check": "order", "beat": 0, "what": "", "fix": "none", "first": 0, "last": 0, "after": 0, "picture": "", "from_word": "", "say": ""}  # noqa: E501  # fmt: skip
        model = Model(story=understood(ending=4, ideas=[{"first": n, "title": "The boat"} for n in order], point=point),
                      **{"second look": none} | ({} if reasons else {"beats": None, "reasons": None}))  # fmt: skip

        def answer(req):
            if stop and req["label"].endswith(stop):
                raise Killed
            return model(req)

        asked = answers(monkeypatch, *[answer] * 300)
        try:
            m.make()
        except Killed:
            pass
        return on_disk(m), asked

    return go


def test_silent_clips_stopped_half_way_are_finished_the_next_time(mute):
    from tests.test_storyboard_propose import ABOUT

    one, _ = mute(ABOUT, stop="second look", reasons=False)
    assert not all(b["why"] for b in one["beats"])
    two, _ = mute(ABOUT)
    assert all(b["why"] for b in two["beats"]) and [b["at"] for b in two["beats"]] == [b["at"] for b in one["beats"]]
    _, asked = mute(ABOUT)
    assert not asked  # it is finished: another order would only be a guess


def test_silent_clips_of_an_old_project_follow_what_the_maker_says_now(mute, tmp_path):
    from tests.test_storyboard_propose import ABOUT

    one, _ = mute(ABOUT)
    path = tmp_path / "run/work/storyboard/proposal.json"
    one["made"].pop("task")
    path.write_text(json.dumps(one))
    two, _ = mute("A sad film about the harbour that is closing, told from the end.", "The harbour closes.", (4, 2, 1))
    assert two["point"] == "The harbour closes."


def test_a_picture_nothing_better_was_found_for_stays_a_fault(make, again, monkeypatch):  # noqa: F811
    """Its replacement lost, so it was called fine: "nothing more that matters", with the fault still there."""
    monkeypatch.setattr(rounds, "means_of", lambda story: STRONG)
    m, _ = again(with_clip(), **{"retakes.enabled": False})
    hurts = lambda r: {"faults": [{"beat": 2, "better": r["schema"]["properties"]["faults"]["items"]["properties"]["better"]["enum"][0], "what": "The crane is told and never seen"}]}  # noqa: E731  # fmt: skip
    answers(monkeypatch, *[Model(**{"pictures by name": hurts})] * 600)
    doc = m.make()
    assert doc["made"]["ended"] == "tried" and [w["what"] for w in doc["weak"]] == ["The crane is told and never seen"]
    assert next(r["state"] for r in doc["made"]["bar"] if r["check"] == "pictures") == "weak"


def test_a_fresh_reader_hears_nothing_of_the_round_before(make):
    _, _, asked, doc = make(Model(finds=[[fault()], [fault(beat=2, words="under water", what="A second fault")]]))
    readers = [r["user"] for r in asked if r["label"].split()[-1] in ("stranger", "editor", "facts")]
    assert doc["made"]["rounds"] > 1 and len(readers) >= 6
    assert not any("Nobody knows yet which boat" in u or "A second fault" in u for u in readers)


def test_without_an_answer_the_better_known_one_stays(make):
    """A comparison nobody answered is no win."""
    mend = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}
    _, _, asked, doc = make(Model(finds=[[fault()]], comparison=None, **{f"rework {w}": mend for w in ("mend", "order", "opening", "point")}))  # fmt: skip
    assert any("rework mend" in r["label"] for r in asked)
    assert first_line(doc).startswith("Hello and welcome") and not any(r["kept"] and r.get("way") for r in doc["review"])


def test_what_was_not_done_is_told():
    made = {"by": "m", "ideas": [{"way": "a", "won": True}, {"way": "b", "won": False}], "pairs": 1, "near": True, "rounds": 1, "ended": "bar",
            "small": True, "saw_pictures": False, "bar": [{"check": "one point", "say": judge.BAR["one point"][1], "state": "open"}]}  # fmt: skip
    text = " ".join(rounds.told({"made": made}))
    for part in ("share the point", "one viewer", "nothing was taken over", "Nobody could check this: It makes one point", "pictures themselves were not looked at"):  # fmt: skip
        assert part in text
    text = " ".join(rounds.told({"made": made | {"near": False, "small": False, "saw_pictures": True, "bar": []}}))
    assert "share" not in text and "small" not in text and "Nobody could check" not in text and "not looked at" not in text


@pytest.mark.parametrize("means", [STRONG, SMALL], ids=["strong", "small"])
@pytest.mark.parametrize("seed", [0, 1, 2, 4, 5, 6])  # with 3 the first answers are missing: the sketch stays
def test_whatever_a_model_answers_no_version_is_worse_than_the_one_before(again, monkeypatch, seed, means):  # noqa: F811
    """Answers by chance that fit the schema, some missing; the judge likes some videos better than others, always the same."""
    import hashlib
    import random

    dice = random.Random(seed)
    words = [
        "",
        "The boat floats again.",
        "The crane broke in the middle of the lift.",
        "welcome back",
        "kept its shape",
        "ünï çødé 水",
    ]
    score = lambda video: int(hashlib.sha256("\n".join(x.strip() for x in video.strip().splitlines()).encode()).hexdigest()[:8], 16)  # noqa: E731  # fmt: skip

    def some(s):
        if "enum" in s:
            return dice.choice(s["enum"])
        if s["type"] == "object":
            return {k: some(v) for k, v in s["properties"].items()}
        if s["type"] == "array":
            least = s.get("minItems", 0)
            return [some(s["items"]) for _ in range(dice.randint(least, min(s.get("maxItems", 4), least + 6)))]
        if s["type"] == "integer":
            return dice.randint(s.get("minimum", 0), s.get("maximum", 12))
        return dice.random() < 0.5 if s["type"] == "boolean" else dice.choice(words)[: s.get("maxLength", 200)]

    def model(req):
        kind = req["label"].removeprefix("storyboard ")
        if kind == "comparison":
            return by_score(score)(req)
        if dice.random() < 0.1:
            return None
        usual = kind in ("words", "promise", "opening", "story", "title", "beats", "reasons", "ideas") and dice.random() < 0.75
        return Model()(req) if usual else some(req["schema"])

    monkeypatch.setattr(rounds, "means_of", lambda story: means)
    seen = []
    for _ in range(2):
        m, _ = again(with_clip(), **{"retakes.enabled": False})
        answers(monkeypatch, *[model] * 900)
        real = m.write
        m.write = lambda doc, real=real, m=m: (real(doc), seen.append(on_disk(m)))[0]
        m.make()
    ranks = [score(judge.watched(d)) for d in seen if d["made"]["by"] != "rules"]
    assert len(ranks) > 2 and ranks == sorted(ranks)


def test_a_long_take_and_many_clips_go_the_same_way(make, again, monkeypatch):  # noqa: F811
    _, _, _, doc = make(Model(likes="Nobody in the harbour"), texts=LONG * 12)
    assert doc["made"]["ended"] and doc["made"]["rounds"] and len(doc["beats"]) > 20
    look = {"files": [r | {"name": f"{k}-{r['name']}"} for k in range(4) for r in spoken(LONG[k * 2 : k * 2 + 3])["files"]]}
    monkeypatch.setattr(rounds, "means_of", lambda story: STRONG)
    m, _ = again(look, **{"retakes.enabled": False})
    answers(monkeypatch, *[Model()] * 600)
    doc = m.make()
    assert doc["made"]["ended"] and len({b["at"]["file"] for b in doc["beats"]}) >= 3


def test_ideas_that_are_new_in_two_of_three_are_better_than_none_and_it_says_so(make):
    near = CRANE | {"point": LETTER["point"]}
    _, _, _, doc = make(Model(ideas={"ideas": [LETTER, near]}))
    assert len(doc["made"]["ideas"]) == 3 and "Some of them share the point, the opening or the order." in rounds.told(doc)
    _, _, _, doc = make(Model(ideas={"ideas": [LETTER, CRANE, SISTER]}))
    assert "Some of them share" not in " ".join(rounds.told(doc))


def test_a_spoken_storyboard_of_an_older_rushes_is_met_and_not_lost(make):
    """None of the fields that came with the rounds: it is one more version, and it can be opened again."""
    m, _, _, one = make(Model(likes="Nobody in the harbour"))
    old = on_disk(m)
    old.pop("weak")
    for k in ("task", "prints", "ideas", "pairs", "near", "rounds", "bar", "ended", "small", "saw_pictures"):
        old["made"].pop(k, None)
    (m.dir / best.FILE).unlink()
    (m.dir / "proposal.json").write_text(json.dumps(old))
    _, _, _, two = make(Model(likes="The crane broke"))
    assert any(r["way"] == "the one there was" for r in two["made"]["ideas"]) and first_line(two).startswith("The crane broke")
    assert best.versions(m.dir)[-1]["say"] == "From before"


def test_what_somebody_points_at_and_nobody_knows_is_asked_and_not_guessed(again, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rounds, "means_of", lambda story: STRONG)
    slides = [row(f"Slide{k}.png", "still", shots=[shot(0, 0, None)], duration=0.0) for k in (1, 2)]
    m, _ = again(spoken(LONG, slides), **{"retakes.enabled": False})
    points = {"faults": [{"beat": 2, "better": "ask", "what": "Here is the plan, and nobody sees it"}]}
    ask = {"questions": ["Which of your slides shows the plan of the boat?"]}
    asked = answers(monkeypatch, *[Model(questions=ask, **{"pictures by name": points})] * 600)
    doc = m.make()
    question = next(r["user"] for r in asked if r["label"].endswith("questions"))
    assert "nobody knows what is on them: Slide1.png, Slide2.png" in question
    assert (
        doc["made"]["ended"] == "tried"
        and doc["weak"][0]["what"] == "What is told here is not seen: Here is the plan, and nobody sees it"
    )
    assert doc["questions"][0]["ask"] == ask["questions"][0] and not any(b["seen"].get("file") for b in doc["beats"])


LONGER = [*LONG, "We paid for the mast in cash .", "Why did the keel split ?", "Because nobody oiled it .", "Then the tide came back .", "And the whole harbour stood there ."]  # fmt: skip


@pytest.mark.parametrize(("wins", "stays"), [(True, False), (False, True)])
def test_a_small_detour_goes_when_the_video_wins_by_it(make, wins, stays):
    """The bar was met, so a detour that everybody named as a small one was never tried without."""
    small = fault(5, "The crane broke", "earns its place", matters=False, what="The crane leads nowhere")
    score = by_score(lambda v: wins and "The crane broke" not in v)
    _, _, _, doc = make(Model(ideas={"ideas": []}, finds=[[small], []], comparison=score), texts=LONGER)
    assert any("The crane broke" in b["heard"]["text"] for b in doc["beats"]) is stays
    assert doc["made"]["ended"] == "bar" and not doc["weak"]
    assert doc["made"]["rounds"] == (1 if stays else 2)  # what changed is read once more
    assert next(r["kept"] for r in doc["review"] if r["what"] == "The crane leads nowhere") is not stays


def test_a_small_detour_stays_when_a_new_fault_would_come_of_it(make):
    small = fault(1, "welcome back", "earns its place", matters=False, what="The greeting leads nowhere")
    score = by_score(lambda v: "Hello and welcome" not in v)  # the next line would open the video with "this boat"
    _, _, _, doc = make(Model(ideas={"ideas": []}, finds=[[small], []], comparison=score))
    assert first_line(doc).startswith("Hello") and doc["made"]["ended"] == "bar"


@pytest.mark.parametrize(("matters", "keeps"), [(False, 0.8), (True, 0.5)])
def test_many_cuts_together_leave_most_of_the_video(make, matters, keeps):
    """Each cut alone was small enough. Together, and round after round, they took three quarters."""
    named = [fault(b, w, "earns its place", matters=matters, what=f"The part on {w} leads nowhere") for b, w in
             ((2, "under water"), (3, "The cabin"), (4, "The hull"), (5, "The crane"))]  # fmt: skip
    seconds = lambda doc: doc["seconds"]  # noqa: E731
    _, _, _, whole = make(Model(ideas={"ideas": []}, comparison=by_score(lambda v: 0)), texts=LONG * 2)
    _, _, _, doc = make(
        Model(ideas={"ideas": []}, finds=[named], comparison=by_score(lambda v: -v.count("heard:"))), texts=LONG * 2
    )
    assert keeps * seconds(whole) - 0.5 <= seconds(doc) <= seconds(whole)
