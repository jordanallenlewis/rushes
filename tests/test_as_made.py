"""What is approved can be made: storyboards changed by ``as_made`` against the real steps' placing (#1326)."""

import copy
import json
import math
import random

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.stages import graphics, scenes
from rushes.stages.cut import build_edl
from rushes.storyboard import approve, bind, check, edits, follow, numbers, pins
from rushes.storyboard.as_made import as_made

from . import number_scenes as N
from .test_edges import _cut_ctx

CLIPS = {"short.mp4": 1.1, "three.mp4": 3.0, "long.mp4": 40.0, "map.png": None}
FIRST = {"width": 1920, "height": 1080, "fps": 30.0}
LONG = "A good long title for a card that goes on and on and on for more than a hundred characters, which nobody could read"


def spoken(rnd, parts=6):
    """``(words of a recording, start and end of each stretch)``; some are long enough for a chapter, in some nobody speaks."""
    out, at, t = [], [], 1.0
    for n in range(parts):
        begin, count = t, rnd.choice([3, 5, 12, 28, 34])
        if n and rnd.random() < 0.15:
            at.append((round(t, 3), round(t + 4.0, 3)))
            t += 5.0
            continue
        for k in range(count):
            end = t + rnd.uniform(0.15, 0.45)
            out.append(
                (f"word{chr(97 + n)}{chr(97 + k // 26)}{chr(97 + k % 26)}{'.' * (k == count - 1)}", round(t, 3), round(end, 3))
            )
            t = end + rnd.uniform(0.02, 0.18)
        at.append((round(begin, 3), out[-1][2]))  # its words stand inside it
        t += rnd.choice([0.1, 0.5, 1.0])
    return out, at


def heard_again(rnd, words):
    """The full recognition hears the same words at slightly other times, still one after the other."""
    out, last = [], 0.0
    for w, a, b in words:
        a = max(last, a + rnd.uniform(-0.04, 0.04))
        last = max(a + 0.05, b + rnd.uniform(-0.04, 0.04))
        out.append((w, round(a, 3), round(last, 3)))
    return out


def picture(rnd, own, first):
    name = rnd.choice(list(CLIPS))
    row = {
        "kind": "still" if name.endswith("png") else "clip",
        "file": name,
        "hold": rnd.choice([0.4, 0.5, 0.6, 1.0, 2.0, 5.0, 30.0]),
    }
    row["from"] = 0.0 if name.endswith("png") else rnd.choice([0.0, 0.5, 2.5, 7.0])
    return row if not own or first and rnd.random() < 0.6 else row | {"start": dict(zip(("word", "t"), rnd.choice(own)[:2]))}


def board(seed):
    """A storyboard as somebody may leave it: whatever pictures, joins, cards, chapters and edits."""
    rnd = random.Random(seed)
    words, at = spoken(rnd)
    beats, order = [], rnd.sample(range(len(at)), rnd.randint(2, len(at))) if seed % 3 else list(range(len(at)))
    for rank, n in enumerate(order):
        own = [w for w in words if at[n][0] <= w[1] < at[n][1]]
        b = {
            "id": f"beat:{n:010x}",
            "keep": True,
            "rank": float(rank),
            "why": "",
            "title": f"Part {n}",
            "seen": {"kind": "speaker"},
        }
        b |= {"at": {"file": "take.mp4", "t0": at[n][0], "t1": at[n][1]}, "camera": None}
        b["heard"] = {"text": "said" if own else "", "trims": []}
        if rnd.random() < 0.6:
            rows = [picture(rnd, own, k == 0) for k in range(rnd.choice([1, 1, 2, 3]))]
            rows = sorted(rows, key=lambda s: s.get("start", {}).get("t", 0.0))
            b["seen"] = {**rows[0], "otherwise": {"kind": "speaker"}, **({"more": rows[1:]} if rows[1:] else {})}
        if rnd.random() < 0.4:
            b["camera"] = {"kind": "push-in"}
        kinds = [k for k, there in (("title-card", rank == 0), ("callout", own), ("end-card", rank == len(order) - 1)) if there]
        b["cards"] = [{"kind": k, "text": LONG[: rnd.choice([5, 13, 30, 36, 60, 115])].strip(), "sub": rnd.choice(["", LONG])}
                      | ({"t": rnd.choice(own)[1]} if k == "callout" else {}) for k in kinds if rnd.random() < 0.4]  # fmt: skip
        b["next"] = {"join": rnd.choice(["none", "cut", "dissolve", "dip", "slide"])}
        beats.append(b)
    if (last := beats[-1])["heard"]["text"] and rnd.random() < 0.4:  # the video opens with a line that comes again
        beats.insert(0, {**copy.deepcopy(last), "id": "beat:00000000ff", "rank": -1.0, "again": last["id"], "cards": []})
    chapters = [{"id": b["id"], "beat": b["id"], "title": rnd.choice(["One", "Two", b["title"], b["title"]])} for b in beats]
    chapters = rnd.sample(chapters, rnd.randint(0, len(chapters)))
    entries = {}
    for b in beats[1:-1] if "again" in beats[0] else beats[1:]:
        own = [w for w in words if b["at"]["t0"] <= w[1] < b["at"]["t1"]]
        what = rnd.random()
        if what < 0.15:
            entries[f"beats/{b['id']}/keep"] = {"keep": False}
        elif what < 0.35 and len(own) > 6:
            entries[f"beats/{b['id']}/end"] = {"t1": own[rnd.randint(2, 5)][2]}
        elif what < 0.45:
            entries[f"beats/{b['id']}/camera"] = {"camera": "push-in"}
    if rnd.random() < 0.3:
        entries["title"] = LONG
    doc = {
        "title": "A film",
        "beats": beats,
        "left_out": [],
        "chapters": chapters,
        "spelling": [],
        "music": None,
        "thumbnail": None,
    }
    doc["thumbnail"] = {"file": "take.mp4", "time": 1.0, "idea": "x"} if rnd.random() < 0.3 else None
    return doc, entries, words, at


def chart(rnd, take, doc, words):
    """Numbers over one of the parts somebody speaks in, as the page writes them."""
    N.folder(take)
    data = {k: v for k, v in N.CASES["record"]["data"].items()}
    own = [[w for w in words if b["at"]["t0"] <= w[1] < b["at"]["t1"]] for b in doc["beats"]]
    return dict([numbers.compose(take, "take.mp4", rnd.choice([w for w in own if w]), data)])


def faces(rnd, ctx, seconds):
    """A face that is small, in the middle or everywhere: some cards have no room beside it."""
    box = rnd.choice([[0.4, 0.2, 0.2, 0.3], [0.05, 0.05, 0.9, 0.9], [0.6, 0.1, 0.35, 0.8]])
    rows = [
        {"t": float(t), "box": box, "score": 0.9, "yaw": 0.0, "pitch": 0.0, "frontal": True, "n": 1} for t in range(int(seconds))
    ]
    ctx.w("analysis.json").write_text(json.dumps({"fps": 1.0, "rushes": {"main": {"faces": rows}}}))


def made_of(ctx, doc, entries, words):
    said = edits.words_of(doc, {"take.mp4": [{"w": w, "t0": a, "t1": b} for w, a, b in words]})
    doc = edits.pictured(doc, entries)
    asked = approve.asked_of(doc, entries, said)
    return as_made(doc, entries, said, ctx.profile, CLIPS.get, FIRST, ctx.take) | {"asked": asked}, said


def other_settings(ctx):
    """The same video with the settings of another run: upright, small, no thumbnail, few chapters."""
    own = {"render.width": 480, "render.height": 854, "thumbnails.count": 0, "plan.chapter_min_gap": 30, "package.title_max": 60}
    out = Ctx(take=ctx.take, outdir=ctx.outdir, profile=copy.deepcopy(ctx.profile))
    out.profile.values.update(own)
    return out


def freeze(made, entries, said, words):
    head = {"at": "now", "by": "person", "profile": "t", "proposal": "0" * 16, "unsupported": []}
    parts = [p | {"approved": {"at": "now", "by": "person"}} for p in approve.parts_of(made, entries, said)]
    return {**head, "parts": parts, **approve.whole(made, entries), "heard": {"take.mp4": [list(w) for w in words]}}


def placed(ctx, approved, words):
    """What the steps could not place: the cut, the pictures, the cards and the numbers, each by its own code. A card without
    room beside the face is asked about, a dissolve and a camera move are noted: neither is a fault."""
    ing, full = read_artifact(ctx.w("ingest.json"), "ingest"), read_artifact(ctx.w("words.json"), "words")
    asks = bind.pins_of(approved, bind.fit(approved, full, ing), ing)
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", approved)
    pins.write(ctx.work, asks, approved)
    ctx.stage, ctx.approved = "cut", approved
    build_edl(ctx)
    questions = []
    wrong = check.missing(ctx, "cut", approved, open_=questions) + [f"{q['name']}: {q['why']}" for q in questions]
    questions.clear()
    edl = read_artifact(ctx.w("edl.json"), "edl")
    clock = follow.Clock(edl["pieces"], full, 30.0)
    frames = {n: math.inf if s is None else int(s * 30) for n, s in CLIPS.items()}
    shown = [a for a in asks["broll"] if a["key"] != "only"]
    spans, odd, _ = follow.pictures(shown, clock, frames, [], clock.gaps(), layout="screen", floor_s=0)
    wrong += [f"{k}: {why}" for k, why in odd.items()] + ["a picture is lost"] * (len(shown) - len(spans))
    ctx.stage = "graphics"
    cues, skipped = graphics._cues(ctx)
    for a in asks["graphics"][1:]:
        mine = [c["params"] for c in cues if c.get("ask") == a["key"]]
        text = [(p.get("title") or "", p.get("subtitle") or "") for p in mine]
        why = [s["reason"] for s in skipped if s.get("ask") == a["key"]]
        if text != [(a["text"], a["sub"])] and not (not mine and why and "it comes under" in why[0]):  # that is asked, below
            wrong.append(f"card {a['text']!r} is {text}: {why}")
    track, pieces, full_ones = read_artifact(ctx.w("analysis.json"), "analysis"), graphics.from_dicts(edl["pieces"], 30.0), []
    for c in [c for c in cues if c.get("ask")]:
        if graphics.place(c, graphics._faces(track, pieces, c["out0"], c["out1"]), [], 1920, 1080):
            full_ones.append(c)
        else:
            skipped.append({"ask": c["ask"], "kind": c["kind"], "t": c["out0"], "reason": graphics.NO_PLACE})
    graphics._follow_board(ctx, {"engine": "x", "reason": "", "cues": full_ones, "skipped": skipped})
    ctx.w("graphics.json").write_text(json.dumps({"engine": "x", "reason": None, "cues": full_ones, "skipped": skipped}))
    faults = check.missing(ctx, "graphics", approved, open_=questions)  # nothing is drawn here
    wrong += [f for f in faults if "drawing could not be read" not in f]
    ruled = (graphics.NO_PLACE, "it comes under")
    wrong += [f"{q['name']}: {q['why']}" for q in questions if not q["why"].startswith(ruled)]
    lost = {a["key"] for a in asks["graphics"][1:]} - {c["ask"] for c in full_ones}
    assert {q["key"] for q in questions} == lost, "nothing is lost without a question"
    ctx.stage = "scenes"
    front = max((p["f1"] / 30.0 for p in edl["pieces"] if p.get("cold_open")), default=0)
    rows = [r | {"opening_end": front} for r in scenes.in_take_time(ctx, scenes._rows(ctx))[0]]
    left = scenes.M.plans(*scenes.spoken(ctx), rows, [], False, 3, 20.0, ctx.take)[1]
    return wrong + [f"numbers: {r['why']}" for r in left], len(questions), len(asks.get("scenes", []))


@pytest.mark.parametrize("batch", range(8))
def test_the_steps_place_every_board(tmp_path, monkeypatch, batch):
    """200 storyboards: each one that comes out of ``as_made`` is placed by the cut, the pictures, the cards and the numbers,
    and approving it on a page with other settings than the run's changes nothing."""
    monkeypatch.setattr("os.fsync", lambda _fd: None)  # nothing here has to survive a power cut
    changed, asked, drawn, wrong = 0, 0, 0, {}
    for seed in range(batch * 25, batch * 25 + 25):
        doc, entries, words, at = board(seed)
        there = tmp_path / str(seed)
        there.mkdir()
        later = heard_again(random.Random(seed), words)
        ctx = _cut_ctx(there, later, at, at[-1][1] + 1.0)
        faces(random.Random(seed), ctx, at[-1][1] + 1.0)
        if seed % 2:
            entries |= chart(random.Random(seed), there, doc, words)
        made, said = made_of(ctx, doc, entries, words)
        changed += bool(made.get("adapted"))
        approved = freeze(made, entries, said, words)
        run, _ = made_of(other_settings(ctx), doc, entries, words)
        assert approve.changes(approved, approve.parts_of(run, entries, said), approve.whole(run, entries)) == [], seed
        odd, questions, numbers_ = placed(ctx, approved, later)
        asked, drawn = asked + questions, drawn + numbers_
        if odd:
            wrong[seed] = odd
    assert not wrong, json.dumps(wrong, indent=1)
    assert asked and drawn
    assert changed > 10, "the storyboards hold what no step can make"


def test_every_change_is_said_once(tmp_path):
    """A second look at what came out finds nothing more to change."""
    ctx = _cut_ctx(tmp_path, [("Hi.", 1.0, 1.3)], [(1.0, 1.3)], 3.0)
    for seed in range(300):
        doc, entries, words, _ = board(seed)
        before = copy.deepcopy((doc, entries))
        made, said = made_of(ctx, doc, entries, words)
        told = [(r["id"], r["what"]) for r in made.get("adapted", [])]
        assert len(told) == len(set(told)) and all(what.endswith(".") and ".." not in what for _, what in told), told
        if approve.parts_of(edits.pictured(doc, entries), entries, said) != approve.parts_of(made, entries, said):
            assert told, seed
        look = {k: v for k, v in made.items() if k != "adapted"}
        again = as_made(look, entries, said, ctx.profile, CLIPS.get, FIRST, ctx.take)
        assert {r["what"] for r in again.get("adapted", [])} <= {what for _, what in told if "The title has" in what}, seed
        assert (doc, entries) == before


def _two(join, one, two, said_s=4.0):
    beats = [{"id": f"beat:{n:010x}", "keep": True, "rank": float(n), "title": f"Part {n}", "seen": seen, "cards": [], "camera": None,
              "at": {"file": "take.mp4", "t0": 5.0 * n, "t1": 5.0 * n + said_s}, "heard": {"text": "said", "trims": []},
              "next": {"join": join}} for n, seen in enumerate((one, two))]  # fmt: skip
    return {"title": "A film", "beats": beats, "left_out": []}


SPEAKER = {"kind": "speaker"}


@pytest.mark.parametrize(
    ("one", "two", "join"),
    [
        ({"hold": 30.0}, SPEAKER, "dissolve"),
        (SPEAKER, {"hold": 30.0}, "dissolve"),
        ({"hold": 1.5}, {"hold": 30.0}, "dissolve"),  # the speaker is seen between them
        ({"hold": 30.0}, {"hold": 30.0}, "cut"),
        (SPEAKER, SPEAKER, "dissolve"),  # the camera step fades from one part to the next
    ],
)
def test_a_picture_over_the_speaker_keeps_its_fade(tmp_path, one, two, join):
    lay = lambda s: s if s is SPEAKER else {"kind": "clip", "file": "long.mp4", "from": 0.0, "otherwise": SPEAKER, **s}  # noqa: E731
    ctx = _cut_ctx(tmp_path, [("Hi.", 1.0, 1.3)], [(1.0, 1.3)], 3.0)
    made, _ = made_of(ctx, _two("dissolve", lay(one), lay(two)), {}, [])
    assert made["beats"][0]["next"]["join"] == join
    assert [("with a cut" in r["what"]) for r in made.get("adapted", [])] == [True] * (join == "cut")


def test_two_chapters_are_none_and_one_sentence_says_so(tmp_path):
    ctx = _cut_ctx(tmp_path, [("Hi.", 1.0, 1.3)], [(1.0, 1.3)], 3.0)
    doc = _two("cut", SPEAKER, SPEAKER)
    doc["chapters"] = [{"id": b["id"], "beat": b["id"], "title": b["title"]} for b in doc["beats"]]
    made, _ = made_of(ctx, doc, {}, [])
    assert made["chapters"] == []
    assert [r["what"] for r in made["adapted"]] == [
        "The video has no chapters: it needs at least 3, each at least 10 seconds long."
    ]


def test_a_part_without_speech_is_no_chapter_and_says_so(tmp_path):
    ctx = _cut_ctx(tmp_path, [("Hi.", 1.0, 1.3)], [(1.0, 1.3)], 3.0)
    doc = _two("cut", SPEAKER, SPEAKER)
    for b in doc["beats"]:
        b["heard"]["text"] = ""
    doc["chapters"] = [{"id": b["id"], "beat": b["id"], "title": b["title"]} for b in doc["beats"]]
    made, _ = made_of(ctx, doc, {}, [])
    assert made["chapters"] == []
    assert [r["what"] for r in made["adapted"]] == [
        f"Part {n + 1}: “Part {n}” is no chapter, because nobody speaks in this part." for n in (0, 1)
    ]
