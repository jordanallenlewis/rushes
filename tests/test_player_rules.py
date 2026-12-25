"""The player and the video follow one set of rules (#1069, #1104). The cases in tests/fixtures/player_rules.json are made
here, by the steps themselves, round after round on the edit the round before left; ui/tests/unit/player-rules.test.ts lays
the same changes in the browser and must show the same frames. ``RUSHES_WRITE_PLAYER_RULES=1`` writes the file again."""

import json
import os
import random
import tempfile
from pathlib import Path

import pytest

from rushes.caption_edits import pair_words, text_left
from rushes.exposure_match import recording, timeline
from rushes.picture import moves as M
from rushes.render.camera import rect, transform_at
from rushes.serve import live_plan
from rushes.stages.captions import lit_steps, word_steps
from rushes.timeline import Piece

from .player_cases import FPS, LOOKS, TALK, Camera, Captions, ask, camera_for_page, camera_rounds, caption_rounds, for_page, some

FILE = Path(__file__).parent / "fixtures/player_rules.json"
SHORT = TALK[3:]


@pytest.fixture(autouse=True)
def _validate(monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")


def caption(state: dict, says: str) -> dict:
    return next(c for c in state["pack"]["captions"] if says in c["text"])


def cut_with(state: dict, says: str) -> dict:
    return next(c for c in state["pack"]["cuts"] if says in c["text"])


def snapped(t: float) -> float:
    return round(round(t * FPS) / FPS, 3)


def moved(says: str, *by: float):
    """Round after round this caption starts so many seconds from when its first word is said."""

    def choose(s, n):
        e = caption(s, says)
        return [ask(e, time=snapped(max(0.0, e["word_t0"] + by[n])))]

    return choose, len(by)


def then(*rounds):
    return lambda s, n: rounds[n](s), len(rounds)


def out(says: str, word: int):
    """A word of a kept piece is taken out of the edit."""

    def choose(s):
        e = cut_with(s, says)
        return [ask(e, words={"out": [e["words"][word]["ref"]]})]

    return choose


def named() -> dict[str, tuple]:
    """name -> (what is asked, how many rounds, the sentences that are in at first, the look)"""
    every = set(range(len(SHORT)))
    c = caption
    return {
        "earlier, and back again": (*moved("but it never", -0.6, 0.0), every, 0),
        "there, here, there, here": (*moved("but it never", -0.5, 0.4, -0.5, 0.4), every, 0),
        "gone before its first word": (*moved("We fixed", -2.0, -1.0), every, 0),
        "one word at a time, before its first word": (*moved("We fixed", -2.0), every, 4),
        "other words without the first one, then another time": (
            *then(
                lambda s: [ask(c(s, "Would we"), text="we do it again?")],
                lambda s: [ask(c(s, "we do it"), time=snapped(c(s, "we do it")["t0"] + 0.5))],
                lambda s: [ask(c(s, "we do it"), text="Would we do it again?")],
            ), every, 0,
        ),
        "into the place of one that was moved away": (
            *then(
                lambda s: [ask(c(s, "Would we"), time=snapped(c(s, "Would we")["t0"] + 3.0))],
                lambda s: [ask(c(s, "We fixed"), time=snapped(c(s, "We fixed")["t0"] + 1.2), hold=2.5)],
                lambda s: [ask(c(s, "Would we"), time=snapped(c(s, "Would we")["word_t0"]))],
            ), every, 1,
        ),
        "shortened by its neighbour, then moved as it is seen": (
            *then(
                lambda s: [ask(c(s, "but it never"), time=snapped(c(s, "but it never")["t0"] - 1.0))],
                lambda s: [ask(c(s, "The first"), time=snapped(c(s, "The first")["t0"] + 0.1))],
                lambda s: [ask(c(s, "but it never"), hold=0.6), ask(c(s, "Then came"), hold=5.0)],
            ), every, 2,
        ),
        "a long correction is set narrower": (
            *then(
                lambda s: [ask(c(s, "We fixed"), text="We really did fix all twenty four of those old machines by hand and nobody helped")],
                lambda s: [ask(c(s, "We really"), text="We fixed them.")],
            ), every, 0,
        ),
        "in other letters": (
            *then(
                lambda s: [ask(c(s, "We fixed"), text="Это заняло три года и очень много помощи")],
                lambda s: [ask(c(s, "Это"), text="Χρειάστηκαν τρία χρόνια — didn’t…")],
            ), every, 0,
        ),
        "one left out, others in two rows": (
            *then(
                lambda s: [ask(c(s, "We fixed"), "reject")],
                lambda s: [ask(c(s, "Would we"), time=snapped(c(s, "Would we")["t0"] - 1.5))],
            ), every, 5,
        ),
    }  # fmt: skip


def beside_pictures(step: Captions) -> None:
    """Extra footage that starts a little into one caption and ends a little before the end of the next."""
    a, b = (next(c for c in step.state({})["pack"]["captions"] if x in c["text"]) for x in ("Then came", "We fixed"))
    step.footage = [{"out0": round(a["t0"] + 0.2, 3), "out1": round(b["t1"] - 0.2, 3), "fade": 0}]


def beside_a_late_picture(step: Captions) -> None:
    """Extra footage that starts while the last word of a sentence is still being said."""
    state = step.state({})
    s = next(x for x in step.sents if "Then came" in x["text"])
    p = next(p for p in state["edl"]["pieces"] if s["id"] in p["sids"])
    end = p["out0"] + s["t1"] - p["src0"]
    step.footage = [{"out0": round(end - 0.07, 3), "out1": round(end + 1.5, 3), "fade": 0}]


def on_its_words(step: Captions) -> None:
    """Extra footage from a little into one sentence to just before the end of the next: it moves with them."""
    a, b = (next(x for x in step.sents if y in x["text"]) for y in ("We fixed", "Would we"))
    step.footage = [{"src0": a["t0"] + 0.13, "src1": b["t1"] - 0.07}]


def beside_large_type(step: Captions) -> None:
    """The last words of one sentence stand on the picture as large type while they are said."""
    state = step.state({})
    s = next(x for x in step.sents if "Then came" in x["text"])
    p = next(p for p in state["edl"]["pieces"] if s["id"] in p["sids"])
    first = step.words[s["w1"] - 2]
    f0 = p["f0"] + round((first["t0"] - p["src0"]) * FPS)
    step.large = [{"w0": s["w1"] - 2, "w1": s["w1"], "f0": f0, "f1": f0 + 40}]


def beside_cases() -> dict[str, tuple]:
    """name -> as in ``named``, and what else is on the picture"""
    every = set(range(len(SHORT)))
    c = caption
    return {
        "beside extra footage": (
            *then(
                lambda s: [ask(c(s, "We fixed"), time=snapped(c(s, "We fixed")["t0"] + 0.3))],
                lambda s: [ask(c(s, "Then came"), time=snapped(c(s, "Then came")["word_t0"] - 0.4)), ask(c(s, "Would we"), "reject")],
                lambda s: [ask(c(s, "Then came"), time=snapped(c(s, "Then came")["word_t0"] + 0.1), hold=1.4)],
            ), every, 0, beside_pictures,
        ),
        "a last word over the next picture": (
            *then(
                lambda s: [ask(c(s, "nothing worked"), text="and nobody worked at all.")],
                lambda s: [ask(c(s, "We fixed"), time=snapped(c(s, "We fixed")["t0"] + 0.4))],
                lambda s: [ask(c(s, "nobody worked"), text="and nobody in that company worked much at all.")],
            ), every, 0, beside_a_late_picture,
        ),
        "beside words in large type": (
            *then(
                lambda s: [ask(c(s, "Then came"), time=snapped(c(s, "Then came")["t0"] - 0.6))],
                lambda s: [ask(c(s, "Then came"), time=snapped(c(s, "Then came")["t0"] + 1.0), hold=3.0)],
            ), every, 0, beside_large_type,
        ),
    }  # fmt: skip


def body(state: dict, says: str) -> dict:
    """The caption in the body, not its copy in the opening."""
    return [c for c in state["pack"]["captions"] if says in c["text"]][-1]


def cut_cases() -> dict[str, tuple]:
    every = set(range(len(SHORT)))
    c = caption
    return {
        "a piece goes and a caption moves": (
            *then(
                lambda s: [ask(cut_with(s, "Then came"), "reject"), ask(c(s, "Would we"), time=snapped(c(s, "Would we")["t0"] + 0.4))],
                lambda s: [ask(c(s, "Would we"), time=snapped(c(s, "Would we")["word_t0"]))],
            ), every - {2}, 0,
        ),
        "the first word of a caption with a time of its own goes": (
            *then(
                lambda s: [ask(c(s, "We fixed"), time=snapped(c(s, "We fixed")["t0"] + 0.8))],
                out("We fixed", 0),
                lambda s: [ask(c(s, "24 of them"), time=snapped(c(s, "24 of them")["t0"] - 0.3))],
            ), every - {1, 3}, 0,
        ),
        "a caption moves past a sentence that comes back": (
            *then(
                lambda s: [ask(s["pack"]["removed"][0], "reject"), ask(c(s, "Would we"), time=snapped(c(s, "Would we")["t0"] - 0.5))],
                lambda s: [ask(c(s, "Would we"), time=snapped(c(s, "Would we")["t0"] - 1.0))],
            ), every - {2}, 3,
        ),
        "extra footage goes with the cut": (
            *then(
                lambda s: [ask(cut_with(s, "The first"), "reject"), ask(c(s, "Would we"), text="Would we ever do it again?")],
                lambda s: [ask(s["pack"]["removed"][0], "reject"), ask(c(s, "We fixed"), text="We fixed 25 of them by hand.")],
            ), every - {1, 4}, 0, on_its_words,
        ),
        "a video that opens on a later line": (
            *then(
                lambda s: [ask(body(s, "Would we"), time=snapped(body(s, "Would we")["t0"] + 0.2))],
                lambda s: [ask(s["pack"]["removed"][0], "reject"), ask(body(s, "Would we"), text="Would anybody do it again?")],
                lambda s: [ask(next(p for p in s["pack"]["cuts"] if 3 in p["sids"] and not p.get("cold_open")), "reject")],
            ), every - {1}, 0, 3,
        ),
    }  # fmt: skip


def back_cases() -> dict[str, tuple]:
    every = set(range(len(SHORT)))
    bring = then(lambda s: [ask(r, "reject") for r in s["pack"]["removed"]])
    return {
        f"{name}, {'the first' if gone == {0} else 'the last' if 4 in gone else 'two'}": (*bring, every - gone, look)
        for name, look in (("spoken", 0), ("keywords", 2), ("word by word", 4), ("two rows", 5))
        for gone in (({0}, {1, 2}, {4}) if look == 0 else ({1, 2},))
    }


def held_views() -> list[dict]:
    """What the camera shows at a join, which a part that comes back there keeps."""
    rng = random.Random(5)
    step = Camera(rng, [9.0, 11.0, 7.0], [1.0, 1.5, 1.2])
    state = step.state({})
    segs = M.segments(state["doc"]["moves"])
    out = []
    for a, b in zip(step.pieces, step.pieces[1:]):
        gap = {"id": "removed:aaaaaaaaaa", "rev": "1", "src0": a["src1"] + 0.2, "src1": b["src0"] - 0.2}
        n = round((gap["src1"] - gap["src0"]) * FPS)
        view = [round(v, 6) for v in rect(*transform_at(segs, a["f1"] - 1))[:3]]
        out.append({"before": camera_for_page(state), "removed": gap, "at": a["f1"], "frames": n, "view": view})
    return out


def shades() -> list[dict]:
    """The colours of a cut before and after a part comes back, and of the whole recording: two scenes and a slow change."""
    stretch = lambda a, b, start, end: {"src0": a, "src1": b, "start": [start, 1.0, 0, 0], "end": [end, 1.0, 0, 0]}  # noqa: E731
    out = []
    for off, last in ((0.0, 0.0), (0.2, 0.0), (0.0, 0.3)):  # the last: one light on both sides of the join, another between
        lit = [stretch(0.0, 5.0, 0.3, 0.3), stretch(5.0, 9.0, -0.4, 0.2), stretch(9.0, 30.0, last, last)]
        plan = {"exposure": {"roles": {"main": {"matched": True, "offset": off, "stretches": lit}}}}

        def cut(*rows: tuple[float, float]) -> list[Piece]:
            pieces, f = [], 0
            for a, b in rows:
                n = round((b - a) * FPS)
                pieces.append(Piece("main", a, b, f / FPS, (f + n) / FPS, f, f + n))
                f += n
            return pieces

        colours = lambda spans: [[a, b, list(c)] for a, b, c in spans]  # noqa: E731
        before = cut((0.5, 3.0), (10.0, 12.0))
        for a, b in ((4.0, 6.0), (6.0, 8.5), (8.0, 9.5)):
            now = cut((0.5, 3.0), (a, b), (10.0, 12.0))
            out.append(
                {"offset": off, "pieces": [[p.f0, p.f1, p.src0, p.src1] for p in before], "removed": [a, b],
                 "shades": colours(timeline(plan, "main", before, FPS)),
                 "scenes": live_plan._once([tuple(x) for x in colours(recording(plan, "main", round((30 + off) * FPS), FPS))]),
                 "after": colours(timeline(plan, "main", now, FPS))}
            )  # fmt: skip
    return out


def cases(root: Path) -> dict:
    def talks(rows: dict) -> list[dict]:
        done = []
        for k, (name, (choose, n, start, look, *opening)) in enumerate(rows.items()):
            beside = opening[0] if opening and callable(opening[0]) else None
            first = opening[0] if opening and not beside else None
            look = LOOKS[look] | ({"captions.max_late": 0.25} if beside else {})
            step = Captions(root / f"{len(rows)}-{k}", random.Random(k), start, SHORT, first, **look)
            if beside:
                beside(step)
            done.append({"name": name, "rounds": caption_rounds(step, choose, n)})
        return done

    rng = random.Random(3)
    screen = Camera(rng, [8.0, 6.0, 9.0], [1.0, 1.0, 1.0], screens=(1,))
    push = lambda s, k=0: [m for m in s["pack"]["moves"] if m.get("least")][k]  # noqa: E731
    onto = then(
        lambda s: [ask(push(s), time=8.5)],
        lambda s: [ask(push(s), time=1.0, hold=2.0, params={"scale": 1.5})],
        lambda s: [ask(push(s), time=11.0, hold=9.0)],
    )
    pick = then(
        lambda s: [ask(push(s), params={"scale": 1.55, "centre": [0.4, 0.4]}, hold=0.6)],
        lambda s: [ask(push(s), hold=3.0)],
        lambda s: [ask(push(s), time=2.0)],
    )
    short = then(
        lambda s: [ask(push(s), hold=0.05)],
        lambda s: [ask(push(s), hold=0.05, time=2.0, params={"scale": 1.4})],
    )
    camera = [
        {"name": "as short as it goes", "rounds": camera_rounds(Camera(random.Random(4), [9.0, 7.0], [1.0, 1.0]), *short)},
        {"name": "onto a screen recording", "rounds": camera_rounds(screen, *onto)},
        {"name": "closer and shorter at once", "rounds": camera_rounds(Camera(random.Random(4), [9.0, 7.0], [1.0, 1.0]), *pick)},
    ]
    camera += [{"name": f"by chance {n}", "rounds": r} for n in range(40, 58) if (r := some(n, root, "camera", 1 + n % 2))][:8]
    return {
        "about": "made by tests/test_player_rules.py, run by ui/tests/unit/player-rules.test.ts",
        "captions": [
            *talks(named()),
            *talks(beside_cases()),
            # 12 frames, just the least a line shows for, are left of it before its words stand there large
            {"name": "a short rest beside large type", "rounds": some(500010, root / "rest", "captions", 1, 1)},
        ],
        "cuts": talks(cut_cases()),
        "back": talks(back_cases()),
        "camera": camera,
        "views": held_views(),
        "shades": shades(),
        "words": words(),
        "lit": lit(),
    }


def words() -> list[dict]:
    old = "And then the winter came to all of us".split()
    rows = []
    for text, gone in (
        ("Then the winter came to all of us", [0]), ("And then the summer came to all of us", [0, 1]), ("winter came", [3]),
        ("And then the cold, dark winter came to all of us", [3]), ("something else", [0]), ("something else", list(range(9))),
        ("And and then the Winter, came", [1]), ("", [0]),
    ):  # fmt: skip
        rows.append(
            {"text": text, "old": old, "gone": gone, "pairs": pair_words(text.split(), old), "left": text_left(text, old, gone)}
        )
    return rows


def lit() -> list[dict]:
    rng = random.Random(9)
    rows = []
    for _ in range(40):
        said, t = [], 30
        for _w in range(rng.randint(1, 6)):
            long = rng.choice([0, 0, 1, 4, 9, 14])
            said.append([t, t + long])
            t += long + rng.choice([0, 0, 1, 6])
        f0 = 30 + rng.randint(-25, 30)
        f1 = f0 + rng.randint(1, 60)
        by_hand = rng.random() < 0.6
        steps, tied = lit_steps(said, f0, f1, by_hand)
        rows.append({"said": said, "on": [f0, f1], "moved": by_hand, "steps": [list(x) for x in steps],
                     "tied": sorted(map(list, tied.items())), "words": [list(x) for x in word_steps(said, f0, f1)]})  # fmt: skip
    return rows


def test_the_player_runs_the_same_cases(tmp_path):
    now = json.loads(json.dumps(cases(tmp_path)))
    if os.environ.get("RUSHES_WRITE_PLAYER_RULES"):
        FILE.write_text(json.dumps(now, separators=(",", ":")) + "\n", encoding="utf-8")
    kept = json.loads(FILE.read_text(encoding="utf-8"))
    for kind in now:
        assert kept[kind] == now[kind], (
            f"{kind}: RUSHES_WRITE_PLAYER_RULES=1 uv run pytest tests/test_player_rules.py writes it again"
        )


def test_the_cases_are_what_they_say(tmp_path):
    """The table is no use if a case stops doing what its name says."""
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    by = {c["name"]: c["rounds"] for kind in ("captions", "cuts", "back") for c in doc[kind]}
    first, second = by["earlier, and back again"]
    start = lambda row, says: next(a for a, _b, text, *_ in row if says in text)  # noqa: E731
    plain = next(c for c in first["before"]["captions"] if "but it never" in c["text"])
    assert start(first["after"], "but it never") == pytest.approx((plain["word_t0"] - 0.6) * FPS, abs=1.1)
    assert start(second["after"], "but it never") == pytest.approx(plain["t0"] * FPS, abs=1.1)
    ends = [[a["t0"], a["t1"]] for a in by["earlier, and back again"][1]["before"]["captions"]]
    assert ends != [[a["t0"], a["t1"]] for a in first["before"]["captions"]]
    assert len(by["there, here, there, here"]) == 4
    row = next(x for x in by["gone before its first word"][0]["after"] if "We fixed" in x[2])
    assert row[3] == -1  # on the picture, no word lit
    kept = by["the first word of a caption with a time of its own goes"]
    assert any(x[2].lower().startswith("fixed 24") for x in kept[1]["after"])
    lay = kept[2]["before"]["letters"]["lay"]["cues"]
    assert any(c["ask"].get("shift") == pytest.approx(0.8, abs=0.05) for c in lay if c.get("ask"))
    side = by["beside extra footage"][0]["before"]["letters"]["lay"]
    assert len(side["pictures"]) == 2 and side["rules"]["max_late_s"] > 0
    said = {b - a for a, b, text, *_ in by["beside words in large type"][0]["after"] if "Then came" in text}
    assert by["beside words in large type"][0]["before"]["letters"]["lay"]["large"] and said
    assert any(len({tuple(c) for a, b, c in x["after"]}) > 3 for x in doc["shades"])
    for r in next(c for c in doc["camera"] if c["name"] == "as short as it goes")["rounds"]:
        push = next(m for m in r["after"] if m["ease"] != "hold")
        assert (
            push["f1"] - push["f0"] < 150
            and M.smoothness(
                {"kind": "push-in", "scale0": push["s0"], "scale1": push["s1"], "centre": [push["c0"], push["c1"]], **push}
            )[0]
        )
    views = doc["views"]
    assert any(v["view"][2] < 0.999 for v in views)


@pytest.mark.parametrize("kind", ["captions", "cuts", "camera"])
def test_changes_by_chance_go_through_the_steps(kind):
    """The schema takes what the steps write after any of them, and nothing is refused."""
    with tempfile.TemporaryDirectory() as d:
        for seed in range(6):
            some(seed, Path(d) / f"{seed}", kind, 2, 2)


def test_what_the_page_gets_is_small(tmp_path):
    step = Captions(tmp_path, random.Random(1), set(range(5)), SHORT)
    page = for_page(step.state({}))
    assert len(json.dumps(page["letters"]["lay"])) < 12_000
