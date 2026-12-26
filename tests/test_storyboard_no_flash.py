"""#994: two clips close together on a storyboard leave no flash of the speaker between them."""

import random

import pytest

from rushes import broll
from rushes.stages.cut import timeline
from rushes.storyboard import bind, board, edits, follow, run_on
from rushes.storyboard.propose import Story, rules_plan
from tests.storyboard_look import profile, row, shot, spoken

FPS = 30.0
# "harbour" ends 0.5 s before "bridge" begins when its clip is held for 1.2 s
CLOSE = ["We walked down to the harbour and then up over the old bridge again before the rain came in from the sea ."]


def clip(name, seconds):
    return row(name, "footage", shots=[shot(0, seconds, None)], duration=seconds)


def made(tmp_path, texts, inserts, clips, **values):
    look = spoken(texts, extra=clips)
    prof = profile(**{"broll.inserts": inserts, **values})
    from rushes.pipeline import Ctx

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=prof)
    board.number_shots(look)
    units = board.units_of(look, prof)
    st = Story(ctx, look, units, lambda *a, **k: None)
    plan = st.apply_house(st.settle(rules_plan(look, units, prof, "")))
    return look, board.lay_out(look, units, plan, prof, mend=run_on.mend)


def rows_of(look, doc):
    said = edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    return edits.resolve(doc, said, {})["parts"]


def shown(look, doc):
    return [(x["seen"]["file"], round(x["at"], 2), round(x["end"], 2)) for x in run_on.laid(doc["beats"], rows_of(look, doc))]


def built(look, doc):
    """The spans the build makes of the approved pictures, on the pieces of the parts."""
    beats, rows = {b["id"]: b for b in doc["beats"]}, [r for r in rows_of(look, doc) if r["keep"]]
    pieces = [{"src0": a, "src1": b, "sids": []} for r in rows for a, b in r["spans"]]
    timeline(pieces, FPS)
    asks = []
    for r in rows:
        shows = [
            {"file": s["file"], "still": s["kind"] == "still", "from": s.get("from") or 0.0, "hold": s.get("hold") or r["s"],
             "at": s["start"]["t"] if s.get("start") else None}
            for s in bind._shown(beats[r["id"]])
        ]  # fmt: skip
        if shows:
            ask = {"key": f"{r['id']}/picture", "id": r["id"], "words": [], "spans": r["spans"], "shows": shows}
            asks.append(ask | {"in": None, "out": None})
    frames = {f["name"]: round(f["duration"] * FPS) for f in look["files"]}
    return follow.pictures(asks, follow.Clock(pieces, [], FPS), frames, [], [], layout="full", floor_s=0.0)


def insert(file, phrase, seconds):
    return {"file": file, "phrases": [phrase], "max_s": seconds}


HARBOUR, BRIDGE = insert("harbour*", "the harbour", 1.2), insert("bridge*", "the old bridge", 2.0)


def test_two_phrases_half_a_second_apart_leave_no_flash(tmp_path):
    clips = [clip("harbour.mp4", 9.0), clip("bridge.mp4", 9.0)]
    look, doc = made(tmp_path, CLOSE, {"a": HARBOUR, "b": BRIDGE}, clips)
    got = shown(look, doc)
    assert [f for f, _, _ in got if f == "bridge.mp4"] and got[0][0] == "harbour.mp4"
    for (_, _, end), (_, at, _) in zip(got, got[1:]):
        assert at - end < 0.011, "the first clip runs on to the second"
    spans, odd = built(look, doc)
    assert broll.flashes(spans, FPS) == [] and not odd
    why = " ".join(b["why"] for b in doc["beats"])
    assert "harbour.mp4 runs on until bridge.mp4 comes" in why
    assert "harbour.mp4 runs on until bridge.mp4 comes" in " ".join(board.show(doc).split()), "the storyboard says so"


def test_the_second_clip_is_left_out_where_the_first_one_ends(tmp_path):
    clips = [clip("harbour.mp4", 1.2), clip("bridge.mp4", 9.0)]  # the file holds no more than is shown
    look, doc = made(tmp_path, CLOSE, {"a": HARBOUR, "b": BRIDGE}, clips)
    assert {f for f, _, _ in shown(look, doc)} == {"harbour.mp4"}
    text = " ".join(board.show(doc).split())
    assert 'bridge.mp4 is left out at "the old bridge"' in text and "too short to run on" in text


def test_a_second_of_the_speaker_between_two_clips_stays(tmp_path):
    clips = [clip("harbour.mp4", 9.0), clip("rain.mp4", 9.0)]
    rain = insert("rain*", "the rain", 1.5)
    look, doc = made(tmp_path, CLOSE, {"a": HARBOUR, "b": rain}, clips)
    (_, _, end), (_, at, _) = shown(look, doc)
    assert at - end > 1.0 and not any(b["why"] and "runs on" in b["why"] for b in doc["beats"])


def test_the_plan_a_board_is_made_from_is_not_touched(tmp_path):
    """The same plan is laid out again for every improvement: what was mended must not be mended twice."""
    clips = [clip("harbour.mp4", 9.0), clip("bridge.mp4", 9.0)]
    look = spoken(CLOSE, extra=clips)
    prof = profile(**{"broll.inserts": {"a": HARBOUR, "b": BRIDGE}})
    from rushes.pipeline import Ctx

    board.number_shots(look)
    units = board.units_of(look, prof)
    st = Story(Ctx(take=tmp_path, outdir=tmp_path / "o", profile=prof), look, units, lambda *a, **k: None)
    plan = st.apply_house(st.settle(rules_plan(look, units, prof, "")))
    first = board.lay_out(look, units, plan, prof, mend=run_on.mend)
    assert board.lay_out(look, units, plan, prof, mend=run_on.mend) == first


@pytest.mark.parametrize("seed", range(40))
def test_no_storyboard_holds_a_gap_the_last_check_fails(tmp_path, seed):
    """Random clips on random words of random sentences: neither the board nor what the build makes of it has a flash."""
    rnd = random.Random(seed)
    texts, names, k = [], [], 0
    for _ in range(rnd.randint(2, 7)):
        words = []
        for _ in range(rnd.randint(3, 26)):
            k += 1
            words.append(f"word{k}x")
        texts.append(" ".join(words) + " .")
        names += words
    clips, inserts = [], {}
    for n in range(rnd.randint(2, 9)):
        seconds = rnd.choice([1.0, 1.4, 2.0, 3.0, 5.0, 12.0])
        clips.append(clip(f"clip{n}.mp4", seconds) | ({"role": "still"} if rnd.random() < 0.2 else {}))
        inserts[f"i{n}"] = insert(f"clip{n}.*", rnd.choice(names), rnd.choice([0.8, 1.2, 2.0, 4.0]))
    look, doc = made(tmp_path, texts, inserts, clips)
    got = shown(look, doc)
    for (f, _, end), (g, at, _) in zip(got, got[1:]):
        assert at - end < 0.011 or at - end >= broll.FLASH_S, (f, g, at - end)
    spans, _ = built(look, doc)
    assert broll.flashes(spans, FPS) == []
    lengths = {c["name"]: c["duration"] for c in clips}
    for b in doc["beats"]:
        for s in bind._shown(b):
            assert s["from"] + s["hold"] <= lengths[s["file"]] + 0.02 or s["kind"] == "still"


@pytest.mark.parametrize("seed", range(12))
def test_no_picture_runs_on_for_a_moment_only(tmp_path, seed):
    """Less than the build shows would be left of it in the next part: the storyboard then said there is no time to show it."""
    from rushes.storyboard import steer

    rnd = random.Random(seed)
    words = [[f"w{n}x{k}" for k in range(rnd.randint(8, 14))] for n in range(4)]
    # each time a clip near the end of one sentence, and one a little after the start of the next
    inserts, clips = {}, []
    for n in range(3):
        for name, phrase, seconds in (
            (f"a{n}", words[n][-2], 0.8),
            (f"b{n}", words[n + 1][rnd.randint(0, 1)], rnd.choice([0.8, 2.0])),
        ):
            clips.append(clip(f"{name}.mp4", rnd.choice([2.0, 9.0])))
            inserts[name] = insert(f"{name}.*", phrase, seconds)
    look, doc = made(tmp_path, [" ".join(w) + " ." for w in words], inserts, clips)
    length, beats = {c["name"]: c["duration"] for c in clips}, {b["id"]: b for b in doc["beats"]}
    for r in rows_of(look, doc):
        for pic, seen in zip(steer._laid(beats[r["id"]], r, length), bind._shown(beats[r["id"]])):
            assert not (seen.get("runs_on") and "no time" in pic.get("note", "")), pic
    spans, odd = built(look, doc)
    assert broll.flashes(spans, FPS) == [] and not any("no time" in why for _, why in odd.values())


def test_the_second_clip_starts_with_its_part_where_only_a_moment_of_it_is_left():
    first = {"kind": "clip", "file": "a.mp4", "from": 0.0, "hold": 1.0}
    then = {"kind": "clip", "file": "b.mp4", "from": 1.0, "hold": 2.0, "start": {"t": 5.08, "word": "bridge"}}
    for seconds, hold in ((9.0, 2.08), (3.0, 2.0)):  # its file has the rest, or not
        beats = [{"id": "a", "why": "", "seen": dict(first)}, {"id": "b", "why": "", "seen": dict(then)}]
        rows = [{"id": "a", "keep": True, "s": 2.0, "from": 0.0, "spans": [[0.0, 2.0]]},
                {"id": "b", "keep": True, "s": 4.0, "from": 2.0, "spans": [[5.0, 9.0]]}]  # fmt: skip
        ((a, b),) = run_on.flashes([{**x, "seen": {**x["seen"], "otherwise": {"kind": "speaker"}}} for x in beats], rows)
        a["seen"], b["seen"] = beats[0]["seen"], beats[1]["seen"]
        assert run_on._run_on(beats, rows, a, b, {"a.mp4": 9.0, "b.mp4": seconds}) == ""
        assert beats[0]["seen"] == first | {"hold": 2.0}
        assert beats[1]["seen"] == {"kind": "clip", "file": "b.mp4", "from": 1.0, "hold": hold}


def test_a_picture_runs_on_for_one_frame_short_of_half_a_second():
    first = {"kind": "still", "file": "a.png", "hold": 1.8, "otherwise": {"kind": "speaker"}}
    then = first | {"file": "b.png", "start": {"t": 2.48, "word": "bridge"}}
    beats = [
        {"id": key, "at": {"file": "film", "t0": t, "t1": t + 2}, "rank": t, "keep": True,
         "heard": {"trims": []}, "next": None, "why": "", "seen": seen}
        for key, t, seen in [("a", 0, first), ("b", 2, then)]
    ]  # fmt: skip
    run_on.mend(beats, [])
    assert beats[1]["seen"]["hold"] == 0.48
    assert beats[1]["seen"]["more"][0]["start"] == then["start"]


def test_pictures_chosen_by_hand_run_up_to_each_other():
    """The agent's view shows what the build makes of them; ``ui/tests/unit/storyboard.test.ts`` has the page's."""
    pics = [
        {"file": "a", "still": False, "from": 0.0, "at": 1.0, "end": 3.0},
        {"file": "b", "still": False, "from": 0.0, "at": 3.6, "end": 6.0},
    ]
    pics += [{"file": "c", "still": True, "from": 0.0, "at": 7.5, "end": 9.0}]
    got = run_on.close([dict(p) for p in pics], {"a": 9.0, "b": 9.0})
    assert [(p["at"], p["end"]) for p in got] == [(1.0, 3.6), (3.6, 6.0), (7.5, 9.0)]
    got = run_on.close([dict(p) for p in pics], {"a": 2.2, "b": 9.0})
    assert [(p["at"], round(p["end"], 3)) for p in got][:2] == [(1.0, 3.2), (3.2, 6.0)], "the next one starts early for the rest"


def test_a_storyboard_from_before_is_checked_too(tmp_path):
    """A board made by an older version still holds the gap: the rule finds it, and the build closes it."""
    clips = [clip("harbour.mp4", 9.0), clip("bridge.mp4", 9.0)]
    look, doc = made(tmp_path, CLOSE, {"a": HARBOUR}, clips)
    (beat,) = [b for b in doc["beats"] if b["seen"].get("file") == "harbour.mp4"]
    words = {w["w"]: w["t0"] for w in look["files"][0]["words"]}
    at = words["harbour"] + 1.7
    beat["seen"]["more"] = [{"kind": "clip", "file": "bridge.mp4", "from": 0.0, "hold": 2.0, "start": {"word": "x", "t": at}}]
    assert len(run_on.flashes(doc["beats"], rows_of(look, doc))) == 1
    spans, _ = built(look, doc)
    assert len(spans) == 2 and broll.flashes(spans, FPS) == []


def test_the_maker_mends_every_storyboard_it_writes(tmp_path):
    from rushes.storyboard.propose import Maker

    look = spoken(CLOSE, extra=[clip("harbour.mp4", 9.0), clip("bridge.mp4", 9.0)])
    prof = profile(**{"broll.inserts": {"a": HARBOUR, "b": BRIDGE}})
    m = Maker(tmp_path, prof, tmp_path / "run", threads=1)
    board.number_shots(look)
    units = board.units_of(look, prof)
    st = Story(m.ctx, look, units, m.tell)
    doc = m.document(look, units, st.apply_house(st.settle(rules_plan(look, units, prof, ""))))
    assert run_on.flashes(doc["beats"], rows_of(look, doc)) == []
    assert "runs on until bridge.mp4" in " ".join(b["why"] for b in doc["beats"])
    m.write(doc)  # it fits the schema of the file


def test_a_gap_the_build_may_round_below_the_limit_is_closed_too():
    """The build counts in frames, so a gap a hair over the limit is not safe; a clear gap is left alone."""

    def beats(hold):
        seen = {"kind": "clip", "from": 0.0, "otherwise": {"kind": "speaker"}}
        first = {"id": "a", "why": "", "seen": seen | {"file": "a.mp4", "hold": hold}}
        return [first, {"id": "b", "why": "", "seen": seen | {"file": "b.mp4", "hold": 2.0}}]

    rows = [{"id": "a", "keep": True, "s": 4.0, "from": 0.0, "spans": [[0.0, 4.0]]},
            {"id": "b", "keep": True, "s": 2.0, "from": 4.0, "spans": [[4.0, 6.0]]}]  # fmt: skip
    assert run_on.flashes(beats(4.0 - 1.05), rows), "0.05 s over what the last check takes"
    assert not run_on.flashes(beats(4.0 - 1.2), rows)


def test_a_clip_does_not_run_on_over_a_shot_that_is_still_to_be_filmed():
    """The hole stays visible on the storyboard: the picture after it goes instead."""
    clip_a = {"kind": "clip", "file": "a.mp4", "from": 0.0, "hold": 2.0}
    clip_b = {"kind": "clip", "file": "b.mp4", "from": 0.0, "hold": 2.0, "start": {"t": 4.8, "word": "bridge"}}
    beats = [{"id": "a", "why": "", "seen": clip_a}, {"id": "b", "why": "", "seen": {"kind": "missing", "shows": "a bridge"}}]
    rows = [{"id": "a", "keep": True, "s": 2.0, "from": 0.0, "spans": [[0.0, 2.0]]},
            {"id": "b", "keep": True, "s": 3.0, "from": 2.0, "spans": [[4.4, 7.4]]}]  # fmt: skip
    a = {"beat": 0, "seen": clip_a, "at": 0.0, "end": 2.0}
    b = {"beat": 1, "seen": clip_b, "at": 2.4, "end": 4.4}
    assert "still to be filmed" in run_on._run_on(beats, rows, a, b, {"a.mp4": 60.0})
    assert beats[1]["seen"]["kind"] == "missing" and beats[0]["seen"] == clip_a


def test_a_clip_does_not_run_on_over_a_part_too_short_for_a_picture():
    """The build shows no picture there and would say so; the reason on the storyboard is the real one."""
    seen = {"kind": "clip", "from": 0.0, "otherwise": {"kind": "speaker"}}
    beats = [
        {"id": "a", "why": "", "seen": seen | {"file": "a.mp4", "hold": 2.0}},
        {"id": "m", "why": "", "seen": {"kind": "speaker"}},
        {"id": "b", "why": "", "seen": seen | {"file": "b.mp4", "hold": 2.0}},
    ]
    rows = [
        {"id": i, "keep": True, "s": s, "from": f, "spans": [[f, f + s]]}
        for i, f, s in (("a", 0.0, 2.0), ("m", 2.0, 0.4), ("b", 2.4, 3.0))
    ]
    ((a, b),) = run_on.flashes(beats, rows)
    why = run_on._run_on(beats, rows, a, b, {"a.mp4": 60.0, "b.mp4": 60.0})
    assert "too short to show a picture" in why and beats[1]["seen"] == {"kind": "speaker"}
    run_on._leave_out(beats, a, b, why)
    assert beats[2]["seen"] == {"kind": "speaker"} and why in beats[2]["why"] and "clip is too short" not in beats[2]["why"]
