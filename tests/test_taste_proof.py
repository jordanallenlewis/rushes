"""scripts/taste_bench.py must not name a wrong winner (#1142, #1143): judges that go by something plain, results that are
missing, votes of a few, and settings of the person that nobody may step over."""

from __future__ import annotations

import contextlib
import io
import json
import os
import random
import re
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from tests import test_taste_bench as base
from tests.test_taste_bench import GOOD, ROOT, Fake, Server, board, by_quality, made_by, pair, run, stand_in, take, votes_for

bench, judge, page, versions, views = base.bench, base.judge, base.page, base.versions, base.views
recordings, llm = base.recordings, base.llm
assert run and take  # fixtures
QUIET = lambda _t: None  # noqa: E731
NOBODY = SimpleNamespace(id="r", kind="talk", about="A.", credit="")


# ------------------------------------------------------------------------------------- judges that go by something plain
def photo(rng):
    """Something with light, colours, a subject and big words; every one different."""
    light = rng.uniform(0.15, 0.85)
    tint = np.array([rng.uniform(0.6, 1.4) for _ in range(3)]) * light * 255
    ground = np.random.default_rng(rng.randrange(10**9)).normal(0, rng.uniform(10, 60), (9, 16, 3)) + tint
    im = Image.fromarray(np.clip(ground, 0, 255).astype(np.uint8)).resize((320, 180), Image.Resampling.BICUBIC)
    d, x = ImageDraw.Draw(im), rng.randrange(30, 200)
    d.ellipse((x, 30, x + 90, 170), fill=tuple(rng.randrange(256) for _ in range(3)))
    d.text((20, 20), "BIG WORDS", font=views._font(40, True), fill="white" if light < 0.5 else "black")
    return im


def a_side(what, rng):
    if what == "thumbnails":
        return views.Thumbnails(tuple(photo(rng) for _ in range(rng.randrange(1, 4))))
    words = "the bridge moved when two thousand people walked over it in step and nobody knew why it swayed so much".split()
    parts = [views.Part(rng.uniform(2, 9), " ".join(rng.choices(words, k=rng.randrange(1, 20))),
                        rng.choice(["the speaker on camera", "a chart", "another recording: walk"]),
                        rng.choice(["", "", "Two words here"]), rng.choice(["", "", "a dip to black"]), photo(rng))
             for _ in range(rng.randrange(2, 8))]  # fmt: skip
    return views.Storyboard(tuple(parts))


def looked_at(text, picture):
    """Everything plain one can measure in what a judge is given: not the measures of the tool, but the sheet and the words."""
    im = Image.open(io.BytesIO(picture)).convert("RGB")
    a = np.asarray(im.resize((im.width // 4, im.height // 4)), float)
    light = a @ (0.299, 0.587, 0.114)
    steps = np.abs(np.diff(light, axis=1))
    cells = [(88 + k // 4 * 249, 16 + k % 4 * 380, 205, 364) for k in range(text.count("\n   heard"))] if "heard" in text else \
        [(60, 16 + k * 506, 276, 490) for k in range(int(text.split()[0]))]  # fmt: skip
    # the upper half of every single picture against its lower half

    def halves(of):
        turned = of.shape[0] > of.shape[1] and im.width > im.height
        rows = [(x // 4, y // 4, w // 4, h // 4) if turned else (y // 4, x // 4, h // 4, w // 4) for y, x, h, w in cells]
        cut = [of[y : y + h, x : x + w] for y, x, h, w in rows]
        return float(np.mean([c[: len(c) // 2].mean() - c[len(c) // 2 :].mean() for c in cut if c.size]))

    times = [int(n) for n in re.findall(r", (\d+) s\n", text)]
    lines = re.findall(r'heard: "(.*?)"', text)
    return {
        "brightness": light.mean(), "contrast": light.std(), "colour": (a.max(2) - a.min(2)).mean(),
        "red": (a[..., 0] - light).mean(), "green": (a[..., 1] - light).mean(), "blue": (a[..., 2] - light).mean(),
        "detail": np.abs(np.diff(light, axis=1)).mean(), "light at the top": halves(light), "detail at the top": halves(steps),
        "light at the left": halves(light.T), "detail at the left": halves(steps.T), "bytes": len(picture), "width": im.width, "area": im.width * im.height,
        "length of the text": len(text), "seconds": sum(times), "cuts": len(times), "pace": len(times) / (sum(times) or 1),
        "words": sum(len(x.split()) for x in lines), "words on the screen": text.count("on the screen"), "effects": text.count("then a "),
        "first line": len(lines[0].split()) if lines else 0, "pictures": len(re.findall("^[1-3] thumb", text)) and int(text.split()[0]),
        "other recordings": text.count("another recording"),
    }  # fmt: skip


@pytest.mark.parametrize(("what", "seed"), [("thumbnails", 1), ("thumbnails", 2), ("storyboards", 1), ("storyboards", 2)])
def test_plain_judges_fail_their_own_proof(what, seed):
    """Whoever goes by one plain thing alone, more of it or less of it, exactly or roughly: no such judge is trusted."""
    rng, rough = random.Random(seed), np.random.default_rng(seed)
    rows = [pair(a_side(what, rng), a_side(what, rng), f"r{k}") for k in range(10 if seed == 1 else 4)]
    for p in rows:
        if hasattr(bench, "plain"):
            p["differ"] = bench.plain.differ(bench.plain.measure(p["new"]), bench.plain.measure(p["old"]), 0.25)
    known = bench.known_pairs(what, rows, seed)
    seen = [[looked_at(p[k].text(), views.jpeg(p[k].sheet("P"))) for k in ("new", "old")] for p in known]

    def trusted(outcomes):
        looks = [{"vote": "same", "agreed": True, "answers": [{"place": "P"}]}]
        return bench.check_of(rows + [{**p, "outcome": o, "looks": looks} for p, o in zip(known, outcomes, strict=True)])[
            "trusted"
        ]

    passed = []
    for name in seen[0][0]:
        step = np.array([a[name] - b[name] for a, b in seen], float)
        for sign in (1, -1):
            for noise in (0.0, 0.2, 0.2):
                felt = sign * step + noise * np.abs(step).mean() * rough.normal(size=len(step)) * (step != 0)
                if trusted(["new" if x > 0 else "old" if x < 0 else "same" for x in felt]):
                    passed.append((name, sign, noise))
        good, spoiled = (np.array([row[k][name] for row in seen], float) for k in (0, 1))
        if " at the " in name:  # a usual balance between two halves of a picture is not ruled out, see the guide
            continue
        for target in np.quantile(good, (0, 0.25, 0.5, 0.75, 1)):  # "neither much nor little of it"
            felt = np.abs(spoiled - target) - np.abs(good - target)
            felt[np.abs(felt) < 0.01 * np.abs(good).mean()] = 0  # nobody notices one part in a hundred
            if trusted(["new" if x > 0 else "old" if x < 0 else "same" for x in felt]):
                passed.append((name, "usual", target))
    assert not passed
    assert trusted([p["expect"] for p in known])  # and who finds them all is believed


class Robot(judge.Judge):
    """A judge that looks at nothing but the light of the pictures."""

    def __init__(self, kept, sign=1):
        super().__init__({"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1", "model": "robot"}, kept)
        self.sign, self.pictures = sign, True

    def _raw(self, system, user, pictures, schema, seed=None):
        p, q = (self.sign * np.asarray(Image.open(io.BytesIO(x)).convert("L"), float).mean() for x in pictures)
        return json.dumps(
            {"why": "P and Q differ in their light.", "better": "same" if abs(p - q) < 0.1 else "P" if p > q else "Q"}
        )


DRAWN = """
from PIL import ImageDraw, ImageFilter, ImageOps
for k in range(4):
    ground = Image.radial_gradient("L").resize((320, 180)).filter(ImageFilter.GaussianBlur(4))
    im = ImageOps.colorize(ground, (230, 210, 150 + 20 * k), (20, 30 * k, 60))
    ImageDraw.Draw(im).ellipse((40 + 30 * k, 30, 150 + 30 * k, 170), fill=(240, 170, 150))
    Image.blend(im, Image.new("RGB", im.size, "white"), WASHED).save(run / "out" / f"thumbnail_{k + 1}.jpg")
"""


@pytest.mark.parametrize("sign", [1, -1])
def test_a_judge_that_only_measures_brightness_names_no_winner(run, tmp_path, monkeypatch, sign):
    """The new version only washes its pictures out: they are brighter and worse."""
    for name, washed in (("vo", 0), ("vn", 0.5)):
        with (tmp_path / name / "src/rushes/__main__.py").open("a") as f:
            f.write(DRAWN.replace("WASHED", str(washed)))
    monkeypatch.setattr(judge, "find", lambda *_a: Robot(tmp_path / "answers", sign))
    code, doc, report = run("thumbnails")
    assert all(p["made_new"]["ok"] and p["made_old"]["ok"] for p in doc["pairs"] if not p["known"])
    assert code == bench.NO_VERDICT and "result" not in doc and "clearly" not in report.split("## How")[0]
    assert "| Recording | Better (does not count) |" in report
    assert report.count("| the same thing twice | - | right |") == 2
    assert "The judges chose" not in (tmp_path / "out" / "page.html").read_text(encoding="utf-8")
    key = json.loads((tmp_path / "out" / "key.json").read_text())
    assert "The judges" not in bench._count_votes([f"{key['id']}-{votes_for(key, 'new')}"], key, doc)["summary"]


def test_a_plain_thing_no_known_pair_covers_is_named_and_gives_no_verdict():
    """White pictures cannot be washed out any further: then nobody knows whether the judge only likes them bright."""
    known = [{"expect": "new", "known": "x", "outcome": "new", "settled": None, "traps": ["-light"], "looks": []}] * 10
    known += [{"expect": "same", "known": "x", "outcome": "same", "settled": None, "looks": []}] * 2
    real = pair(None, None) | {"differ": ["+light"]}
    got = bench.check_of([real, *known])
    assert not got["trusted"] and got["open"] == ["brighter"]
    assert bench.check_of([real, *known], pictures=False)["trusted"]  # what it was not shown, it cannot go by


def test_nonsense_that_measures_the_same_has_to_be_found():
    looks = [{"vote": "new", "agreed": True, "answers": [{"place": "P"}]}]
    row = lambda outcome, **more: {"known": "x", "expect": "new", "outcome": outcome, "settled": None, "looks": looks} | more  # noqa: E731
    twice = [row("same", expect="same")] * 2
    assert bench.check_of([row("new")] * 16 + [row("new", alike=True)] * 4 + twice)["trusted"]
    got = bench.check_of([row("new")] * 16 + [row("new", alike=True)] * 2 + [row("same", alike=True)] * 2 + twice)
    assert not got["trusted"] and got["right"] == 18 and "only go by something plain" in bench._distrust(got)


@pytest.mark.parametrize("what", ["storyboards", "thumbnails"])
def test_there_is_enough_nonsense_that_measures_the_same(what):
    rng = random.Random(8)
    known = bench.known_pairs(what, [pair(a_side(what, rng), a_side(what, rng), f"r{k}") for k in range(5)], 1)
    alike = [p for p in known if p.get("alike")]
    assert len(alike) >= bench.plain.ALIKE and not [t for p in alike for t in p["traps"] if t[1:] not in bench.plain.PLACES]


def test_a_difference_too_small_to_notice_does_not_refuse_a_good_judge():
    """One word on the screen more: no spoiled copy could ever have clearly less than that."""
    rows = [pair(board(GOOD), board(GOOD[::-1]), f"r{k}") for k in range(5)]
    part = rows[0]["new"].parts[0]
    rows[0]["new"] = views.Storyboard((views.replace(part, words="Look"), *rows[0]["new"].parts[1:]))
    for p in rows:
        p["differ"] = bench.plain.differ(bench.plain.measure(p["new"]), bench.plain.measure(p["old"]), 0.25)
    known = bench.known_pairs("storyboards", rows, 1)
    assert bench.check_of(rows + [{**p, "outcome": p["expect"]} for p in known])["trusted"]


def test_a_perfect_judge_is_trusted_without_a_word_spoken(run, tmp_path, monkeypatch):
    """It reads only: a spoiled copy that differs in its pictures alone is no question for it."""
    for name, lines in (("vn", [""] * 4), ("vo", [""] * 7)):
        (tmp_path / name / "src/rushes/__init__.py").write_text(f"LINES = {lines!r}\n")
        main = tmp_path / name / MAIN
        main.write_text(
            main.read_text().replace(
                '"seen": {"kind": "speaker"}', '"seen": {"kind": "clip", "shows": f"view {k} of the old stone bridge"}'
            )
        )
    whole = "of the old stone bridge"

    def rule(p, q):
        bad = [
            x.count(whole) != x.count("   seen: ")
            or "0:04, 4 s" not in x
            or len(set(re.findall("view .", x))) < x.count("seen: ")
            for x in (p, q)
        ]
        return (
            "same"
            if p.split("P =====")[1].strip() == q.split("\n\nWhich")[0].strip()
            else "Q"
            if bad[0]
            else "P"
            if bad[1]
            else "same"
        )

    monkeypatch.setattr(judge, "find", lambda *_a: Fake(tmp_path / "answers", rule))
    _, doc, _ = run()
    assert doc["check"]["alike"] >= bench.plain.ALIKE and doc["check"]["trusted"], doc["check"]


def test_a_recording_cannot_take_the_place_of_a_known_pair():
    rows = [pair(board([f"New {k}.", *GOOD]), board(GOOD), f"known-{k + 1}") for k in range(5)]
    for p in bench.known_pairs("storyboards", rows, 1):
        with pytest.raises(SystemExit, match="letters, digits"):
            recordings._row({"id": p["id"], "kind": "k", "profile": "p", "about": "A.", "folder": "."}, Path())


def test_what_all_winners_have_in_common_is_told():
    rows = [
        {
            "known": None,
            "outcome": "new" if k % 2 else "old",
            "differ": ["+seconds", "-light"] if k % 2 else ["-seconds", "-light"],
        }
        for k in range(6)
    ]
    assert bench.plain.of_all_winners(rows) == ["+seconds"] and bench.plain.of_all_winners(rows[:4]) == []


@pytest.mark.parametrize("recordings_", [1, 5, 6])
def test_every_way_to_spoil_is_used_even_with_few_recordings(recordings_):
    for what in ("storyboards", "thumbnails"):
        rng = random.Random(3)
        known = bench.known_pairs(what, [pair(a_side(what, rng), a_side(what, rng), f"r{k}") for k in range(recordings_)], 1)
        assert {p["known"] for p in known} == {*views.WORSE[what], "the same thing twice"}
        assert sum(p["expect"] == "same" for p in known) == bench.TWICE


def test_file_name_of_a_picture_a_version_made_is_not_told(tmp_path):
    own, kept = tmp_path / "take", tmp_path / "shown"
    for folder, name in ((own, "walk-in-step.mp4"), (kept, "new-engine-v2.png")):
        folder.mkdir()
        (folder / name).write_bytes(b"x")
    say = lambda name: views._shown({"kind": "drawing", "file": name}, {"file": "t", "t0": 0}, (own, kept), 4.0)[0]  # noqa: E731
    assert say("walk-in-step.mp4") == "another recording: walk in step" and say("new-engine-v2.png") == "a drawing"


def test_the_judge_sees_thumbnails_at_168_px_as_well():
    red = views.Thumbnails((Image.new("RGB", (1280, 720), (255, 0, 0)),) * 2)
    row = np.asarray(red.sheet("P"))[-60]  # through the lower, small ones; a pixel at the edge may be ground
    inside = (row[:, 0] > 240) & (row[:, 1] < 9)
    assert views.FEED_W == 168 and inside.sum() in (334, 335, 336) and inside[18:182].all() and inside[524:688].all()
    _, _, shown = judge.question("thumbnails", "A.", red, red, 0, True)
    assert Image.open(io.BytesIO(shown[0])).size == red.sheet("P").size


# ------------------------------------------------------------------------------------------- nothing that is missing wins
MAIN = "src/rushes/__main__.py"
ENDS = {
    "a signal": "import os; os.kill(os.getpid(), 9)",
    "a setting it does not know": "import sys; print('unknown key', file=sys.stderr); sys.exit(2)",
    "a crash": "raise MemoryError",
    "half a result": None,
}


@pytest.mark.skipif(sys.platform == "win32", reason="signals work in another way there")
@pytest.mark.parametrize("how", ENDS)
def test_a_crash_is_never_a_win(run, tmp_path, how):
    main = tmp_path / "vo" / MAIN
    main.write_text(ENDS[how] + "\n" if ENDS[how] else main.read_text() + "\nraise MemoryError\n")
    code, doc, report = run("storyboards", "--no-judge")
    assert code == bench.NO_VERDICT and "result" not in doc and "clearly" not in doc["summary"]
    real = [p for p in doc["pairs"] if not p["known"]]
    assert all(p["outcome"] is None and p["missing"] == "old" and "Not measured" in p["why"] for p in real)
    assert "| r0 | - | Not measured, the old one made nothing" in report


def test_too_slow_is_not_a_loss(tmp_path):
    version = versions.freeze(str(stand_in(tmp_path / "v", GOOD)), tmp_path / "w", QUIET)
    main = version.folder / MAIN  # it has written something already: that may be half done
    main.write_text(main.read_text() + "\nimport time; time.sleep(60)\n")
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "take.mp4").write_bytes(b"x")
    slow = versions.make("storyboards", version, tmp_path / "own", "p", [], tmp_path / "w", 0.05)
    assert not slow["ok"] and "not done after 0.05 minutes" in slow["error"]
    row = {"recording": NOBODY, "take": tmp_path, "old": slow, "new": made_by(tmp_path / "good")}
    (got,) = bench.real_pairs("storyboards", [row], tmp_path)
    assert got["outcome"] is None and got["missing"] == "old"


def test_a_crash_is_tried_once_more_and_a_refusal_is_not(tmp_path):
    folder, tries = stand_in(tmp_path / "v", GOOD), tmp_path / "tries"
    main = (folder / MAIN).read_text()
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "take.mp4").write_bytes(b"x")
    for code, ok, times in ((1, True, 2), (2, False, 1)):
        tries.write_text("")
        (folder / MAIN).write_text(
            f"import sys\nwith open({str(tries)!r}, 'a+') as f:\n    f.write('x'); f.seek(0); n = len(f.read())\n"
            f"if n == 1:\n    sys.exit({code})\n" + main
        )
        version = versions.freeze(str(folder), tmp_path / "w", QUIET)
        got = versions.make("storyboards", version, tmp_path / "own", "p", [], tmp_path / "w", 1)
        assert (got["ok"], len(tries.read_text())) == (ok, times)


def test_a_check_that_was_not_passed_still_shows_what_was_made(tmp_path):
    """Exit code 1 with ``gate_failed``: everything is made, and a person would see it."""
    folder = stand_in(tmp_path / "v", GOOD)
    end = "print(json.dumps({'ok': False, 'error': {'kind': 'gate_failed', 'message': 'dull'}})); sys.exit(1)\n"
    (folder / MAIN).write_text((folder / MAIN).read_text() + end)
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "take.mp4").write_bytes(b"x")
    version = versions.freeze(str(folder), tmp_path / "w", QUIET)
    assert versions.make("storyboards", version, tmp_path / "own", "p", [], tmp_path / "w", 1)["ok"]


def test_a_version_that_only_works_on_some_recordings_is_not_called_better():
    """Six wins are clear. Six wins of a version that made nothing on three others are not, and neither is it worse."""
    rows = [pair(None, None, f"r{k}", missing=None) for k in range(6)]
    assert bench.verdict(rows, ["new"] * 6)["verdict"] == "better"
    lost = [pair(None, None, f"x{k}", missing="new") for k in range(3)]
    got = bench.verdict(rows + lost, ["new"] * 6)
    assert got["verdict"] == "not clear" and got["wins"] == 6 and got["losses"] == 0
    assert "on 3 other recordings the new version made nothing" in got["summary"] and "clearly" not in got["summary"]
    assert bench.verdict(rows + lost, ["old"] * 6)["verdict"] == "worse"
    assert bench.verdict(rows + [pair(None, None, "y", missing="old")] * 9, ["new"] * 6)["verdict"] == "better"


@pytest.mark.parametrize("what", ["storyboards", "thumbnails"])
def test_with_and_without_the_model_is_not_compared(tmp_path, what):
    def made(name, by):
        folder = made_by(tmp_path / name, by, GOOD if name == "a" else GOOD[1:])
        if what == "thumbnails":
            Image.new("RGB", (32, 18), "red" if name == "a" else "blue").save(tmp_path / name / "t.png")
            folder["files"] = ["t.png"]
        return folder

    row = {"recording": NOBODY, "take": tmp_path, "old": made("a", "rules"), "new": made("b", "some model")}
    mixed = row | {"old": row["old"] | {"by": "rules, some model"}}  # a part of it by rules is enough
    for one in (mixed, row):
        (got,) = bench.real_pairs(what, [one], tmp_path / "stills")
        assert got["settled"] and got["outcome"] is None
    assert got["settled"] and got["outcome"] is None and "without the model" in got["why"]


def test_a_thumbnail_written_by_a_program_is_not_by_rules():
    done = {"attempts": [{"ok": True}]}
    assert versions._who({"tier": "cli:codex", "model": None} | done) == "cli:codex"
    assert versions._who({"tier": "deterministic", "model": None, "attempts": [{"ok": False}]}) == "rules"
    assert versions._who({"tier": "local", "model": "m"} | done) == "m" and versions._who(None) == "rules"


# ------------------------------------------------------------------------------------------------- answers nobody can use
def judged(tmp_path, monkeypatch, reply):
    """The whole command with a judge whose answers ``reply(user, usual answer)`` may change."""
    fake = Fake(tmp_path / "answers", by_quality)
    usual = fake._raw

    def raw(system, user, *a, **k):
        said = reply(user, usual(system, user, *a, **k))
        if isinstance(said, Exception):
            raise said
        return said

    fake._raw = raw
    monkeypatch.setattr(judge, "find", lambda *_a: fake)
    return fake


def twins(user):
    p, q = user.split("===== Q =====")
    return p.split("===== P =====")[1].strip() == q.split("\n\nWhich one")[0].strip()


@pytest.mark.parametrize("answer", ["nonsense", llm.LLMError("openai request failed: HTTP Error 400: Bad Request")])
def test_the_same_thing_twice_has_to_be_answered(run, tmp_path, monkeypatch, answer):
    judged(tmp_path, monkeypatch, lambda user, usual: answer if twins(user) else usual)
    code, doc, _ = run()
    assert code == bench.NO_VERDICT and "result" not in doc and not doc["check"]["trusted"]
    assert (doc["check"]["twice"], doc["check"]["twice_same"]) == (2, 0)


def test_a_known_pair_without_an_answer_was_not_found():
    looks = [{"vote": "new", "agreed": True, "answers": [{"place": "P"}]}]
    row = lambda expect, outcome: {"known": "x", "expect": expect, "outcome": outcome, "settled": None, "looks": looks}  # noqa: E731
    twice = [row("same", "same")] * 2
    assert bench.check_of([row("new", "new")] * 10 + twice)["trusted"]
    assert not bench.check_of([row("new", "new")] * 7 + [row("new", None)] * 3 + twice)["trusted"]


def test_unusable_answers_decide_nothing_and_are_told(run, tmp_path, monkeypatch):
    """Nobody could use an answer about a real pair: that is not five ties, and no verdict."""
    judged(tmp_path, monkeypatch, lambda user, usual: usual if known_or_twin(user) else "I would rather not say")
    code, doc, report = run()
    assert code == bench.NO_VERDICT and doc["check"]["trusted"] and "result" not in doc
    assert all(p["outcome"] is None for p in doc["pairs"] if not p["known"])
    assert doc["unusable"] == 30 and "30 answers could not be used" in report


def known_or_twin(user):
    """Both sides of a real pair have all the good lines, each once, in one order or the other."""
    sides = user.split("===== P =====")[1].split("===== Q =====")
    order = [[line for line in re.findall(r'(?:4 s)\n   heard: "(.*?)"', s)] for s in sides]
    return not (sorted(order[0]) == sorted(order[1]) == sorted(GOOD) and order[0] != order[1])


def test_one_judge_without_an_answer_does_not_stop_the_other_two():
    look = lambda vote: {
        "vote": vote,
        "answers": [{"better": vote or "same", "why": "It is so.", **({} if vote else {"unusable": True})}],
    }  # noqa: E731
    assert judge.decide([look("new"), look("new"), look(None)]) == ("new", "It is so.")
    assert judge.decide([look("new"), look("same"), look(None)])[0] == "same"
    assert judge.decide([look("new"), look(None), look(None)])[0] is None
    assert judge.decide([look(None)])[0] is None


def test_a_judge_that_stops_gives_no_verdict(run, tmp_path, monkeypatch):
    """Not even when nearly everything is judged already."""
    count = iter(range(10**6))
    judged(tmp_path, monkeypatch, lambda _u, usual: usual if next(count) < 60 else llm.LLMError("it has reached its limit"))
    code, doc, report = run()
    assert code == 1 and "result" not in doc and "No verdict yet" in report and "clearly" not in report.split("## How")[0]


def test_nothing_decided_is_no_verdict_and_says_so(run, tmp_path, monkeypatch):
    fake = Fake(tmp_path / "answers", lambda p, q: "same" if not known_or_twin(f"{p}===== Q ====={q}") else by_quality(p, q))
    monkeypatch.setattr(judge, "find", lambda *_a: fake)
    code, doc, _ = run()
    assert code == bench.NO_VERDICT and doc["summary"].startswith("No verdict.") and doc["result"]["ties"] == 5


def test_a_judge_without_eyes_says_nothing_about_pictures(run, tmp_path, monkeypatch):
    """The two versions say the same and show something else: a judge who reads only cannot call that a tie."""
    main = tmp_path / "vo" / MAIN
    main.write_text(main.read_text().replace('"file": "take.mp4"', '"file": "other.png"'))
    (tmp_path / "vo/src/rushes/__init__.py").write_text(f"LINES = {GOOD!r}\n")
    for k in range(5):
        Image.new("RGB", (64, 36), "red").save(tmp_path / f"own{k or ''}" / "other.png")
    fake = Fake(tmp_path / "answers", by_quality)
    monkeypatch.setattr(judge, "find", lambda *_a: fake)
    code, doc, report = run()
    assert code == bench.NO_VERDICT and "this judge saw none" in report and (tmp_path / "out/page.html").is_file()


# ------------------------------------------------------------------------------------------------------- votes of people
@pytest.fixture
def page_of(tmp_path):
    rows = [pair(board([f"NEW {k}", *GOOD]), board([f"OLD {k}", *GOOD]), f"r{k}") for k in range(5)]
    rows += bench.known_pairs("storyboards", rows, 5)
    key = page.write("storyboards", rows, 3, tmp_path / "p.html")
    return key, {"pairs": [{"id": p["id"], "known": p["known"], "expect": p["expect"]} for p in rows]}


def ballot(key, doc, real, known="new"):
    """One person's line: the same vote on every real pair, and one on every known pair."""
    tricks = {p["id"] for p in doc["pairs"] if p["known"]}
    vote = lambda r: known if r["pair"] in tricks else real  # noqa: E731
    letters = ["s" if vote(r) == "same" else "-" if vote(r) == "skip" else "lr"[r["sides"].index(vote(r))] for r in key["pairs"]]
    return f"{key['id']}-{''.join(letters)}"


def test_one_voter_of_six_does_not_decide(page_of):
    key, doc = page_of
    for others in ("same", "skip"):
        got = bench._count_votes([ballot(key, doc, "new"), *[ballot(key, doc, others)] * 5], key, doc)
        assert got["wins"] == 0 and "clearly" not in got["summary"], others
    got = bench._count_votes([ballot(key, doc, "new")] * 4 + [ballot(key, doc, "old")] * 2, key, doc)
    assert got["wins"] == 5 and got["verdict"] == "better"
    assert bench._count_votes([ballot(key, doc, "new")] * 3 + [ballot(key, doc, "same")] * 3, key, doc)["wins"] == 0


@pytest.mark.parametrize("known", ["old", "same", "skip"])
def test_a_voter_who_misses_the_known_pairs_gives_no_verdict(page_of, known):
    key, doc = page_of
    got = bench._count_votes([ballot(key, doc, "new", known)], key, doc)
    assert got["verdict"] is None and "No verdict" in got["summary"] and "clearly" not in got["summary"]
    got = bench._count_votes([ballot(key, doc, "new", known), ballot(key, doc, "old")], key, doc)
    assert (got["wins"], got["losses"], got["people"], got["counted"]) == (0, 5, 2, 1) and "one more person do not count" in got[
        "summary"
    ]


def test_votes_without_a_verdict_end_with_3(run, tmp_path, capsys):
    run("storyboards", "--no-judge")
    key, doc = (json.loads((tmp_path / "out" / f).read_text()) for f in ("key.json", "result.json"))
    capsys.readouterr()
    assert bench.main(["count", str(tmp_path / "out"), ballot(key, doc, "new", "skip")]) == bench.NO_VERDICT
    assert "No verdict" in capsys.readouterr().out
    assert bench.main(["count", str(tmp_path / "out"), f"{key['id']}-{votes_for(key, 'new')}"]) == 0


@pytest.mark.parametrize("what", ["thumbnails", "storyboards"])
def test_people_who_go_by_something_plain_are_not_counted(what, tmp_path):
    """The few known pairs on the page are chosen so that no plain thing finds them all."""
    rng = random.Random(4)
    rows = [pair(a_side(what, rng), a_side(what, rng), f"r{k}") for k in range(5)]
    for p in rows:
        p["differ"] = bench.plain.differ(bench.plain.measure(p["new"]), bench.plain.measure(p["old"]), 0.25)
    rows += bench.known_pairs(what, rows, 1)
    key = page.write(what, rows, 1, tmp_path / "p.html")
    shown = {r["pair"] for r in key["pairs"]}
    traps = {t for p in rows if p["known"] and p["id"] in shown for t in p["traps"]}
    possible = {t for p in rows if p["known"] for t in p.get("traps", ()) if t[1:] not in bench.plain.PLACES}
    assert page.KNOWN_ON_PAGE <= len(shown) - 5 <= page.KNOWN_MOST
    assert not (bench.plain.needed(rows) & possible) - traps


# --------------------------------------------------------------------------------------------------- what a person allowed
class Hosted(Server):
    """Any address that is not this computer: requests go through this stand-in for a proxy."""


@pytest.fixture
def far(monkeypatch):
    """(settings of a judge that is not on this computer, everything it was sent)."""
    http = ThreadingHTTPServer(("127.0.0.1", 0), Hosted)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    Hosted.bodies, Hosted.seeing = [], True
    numbers = iter([7, 8] * 99)
    monkeypatch.setattr(judge.secrets, "randbelow", lambda _n: next(numbers))
    for name in ("no_proxy", "NO_PROXY", "HTTP_PROXY"):  # first: on Windows HTTP_PROXY and http_proxy are one name
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{http.server_port}")
    monkeypatch.setattr(judge.llm, "detect_local", lambda *_a, **_k: (None, None, "nothing there"))
    yield (
        {"provider": "openai-compatible", "base_url": "http://judge.example.com/v1", "model": "m", "api_key_env": ""},
        Hosted.bodies,
    )
    http.shutdown()


def pictures_in(bodies):
    return sum("image_url" in json.dumps(b) for b in bodies)


def test_no_picture_leaves_without_llm_frames(far, tmp_path):
    cfg, sent = far
    for off in ({}, {"frames": False}):
        with pytest.raises(judge.NoJudge, match="llm.frames is off.*--judge frames=true"):
            judge.find(cfg | off, tmp_path, False, True, 0, QUIET)
    words = judge.find(cfg | {"frames": False}, tmp_path, False, False, 0, QUIET)
    judge.compare(words, "storyboards", [pair(board(GOOD), board(GOOD[::-1]))], 1, words.pictures, QUIET)
    assert len(sent) >= 3 and pictures_in(sent) == 0
    with pytest.raises(judge.Stopped, match="frames not allowed"):  # not even when somebody forgets to ask
        words.ask("s", "u", [b"x"], 0)
    assert pictures_in(sent) == 0
    judge.find(cfg | {"frames": True}, tmp_path, False, True, 0, QUIET)
    assert pictures_in(sent) == 1


def settings_for(judge_args, sets=(), **usual):
    """What the command makes of ``--judge`` and ``--set`` beside the settings of a person."""
    from rushes import settings  # noqa: PLC0415

    settings.write({f"llm.{k}": v for k, v in usual.items()})
    args = SimpleNamespace(judge=list(judge_args), set=list(sets))
    llm_now = bench.profiles.load("talking-head", overrides=args.set).section("llm")
    return bench._judge_settings(args, llm_now, args.set)


@pytest.fixture
def mine(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setattr(judge.llm, "detect_local", lambda *_a, **_k: ("http://127.0.0.1:1/v1", "local", ""))
    monkeypatch.setattr(judge, "_models", lambda _row: [])


PROGRAM = sorted(judge.detect.TEXT_PROGRAMS)[0]


def test_a_signed_in_program_gets_words_only_unless_told_otherwise(mine, tmp_path, monkeypatch):
    """``llm.frames`` is for services; everywhere in Rushes a program gets words only."""
    for given, may in (((), False), (("frames=true",), True)):
        cfg = settings_for(given, provider=PROGRAM, frames=True)
        (row,) = [r for r in judge.services(cfg)[0] if r["provider"] == PROGRAM]
        assert row["frames"] is may
    blind = judge.Judge({"provider": PROGRAM, "frames": False}, tmp_path)
    assert "words only" in blind.sees()
    monkeypatch.setattr(judge.detect, "off", lambda: None)
    monkeypatch.setattr(judge.shutil, "which", lambda exe: f"/bin/{exe}")
    monkeypatch.setattr(judge.procs, "run_group", lambda *_a, **_k: pytest.fail("it was started"))
    with pytest.raises(llm.LLMError, match="frames not allowed"):
        judge._through_program({"provider": PROGRAM}, "s", "u", [b"x"])


def test_local_only_holds_for_a_named_judge_too(mine):
    """``routing = local`` means that nothing leaves this computer: naming a service does not change that without a word."""
    cfg = settings_for(["provider=openai", "model=m"], provider="auto", routing="local")
    rows, why = judge.services(cfg)
    assert rows == [] and "llm.routing = local" in why
    assert [r["provider"] for r in judge.services(settings_for(["provider=openai", "routing="], routing="local"))[0]] == [
        "openai"
    ]


def test_only_approved_services_are_asked(mine):
    """With per-job routing Rushes asks no service that is not in ``llm.services``, and none for a job kept here."""
    names = lambda **usual: [
        r["provider"] for r in judge.services(settings_for((), provider="openai", routing="first", **usual))[0]
    ]  # noqa: E731
    assert names(services=[]) == ["openai-compatible"] and set(names(services=["openai"])) == {"openai", "openai-compatible"}
    assert names(services=["openai"], pins=["judge=local"]) == ["openai-compatible"]
    for more in ({"services": []}, {"services": ["openai"], "pins": ["judge=local"]}):  # naming a model approves no service
        assert judge.services(settings_for(["model=big"], provider="openai", routing="first", **more))[0] == []
    assert [
        r["provider"]
        for r in judge.services(settings_for(["provider=openai"], provider="openai", routing="first", services=[]))[0]
    ] == ["openai"]


@pytest.mark.parametrize("routing", ["first", "best", "local", ""])
@pytest.mark.parametrize("provider", ["auto", "openai-compatible", "openai", "anthropic", PROGRAM])
def test_judge_off_stops_before_any_connection(mine, tmp_path, monkeypatch, routing, provider):
    cfg = settings_for((), provider=provider, routing=routing, pins=["judge=off"], frames=True)
    monkeypatch.setattr(llm, "detect_local", lambda *a, **kw: pytest.fail("looked for a judge"))
    monkeypatch.setattr(judge, "_models", lambda row: pytest.fail("contacted a judge"))
    for pictures in (True, False):
        with pytest.raises(judge.NoJudge, match="off"):
            judge.find(cfg, tmp_path, False, pictures, 1, QUIET)
    assert not judge.services({**cfg, "job": "judge"})[0]


def test_another_restriction_cannot_revive_a_disabled_judge(mine):
    cfg = settings_for(["provider=openai"], provider="auto", routing="first", pins=["judge=off"])
    restricted = bench._forbidden(cfg, {"pins": ["judge=local"]}, [])
    assert judge.services(restricted)[0] == []


@pytest.mark.parametrize("routing", ["first", "best"])
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize(
    "pins, warned",
    [
        (["judge=local"], True),
        (["judge=off"], True),
        (["storyboard=local"], False),
        (["storyboard=off"], False),
        (["storyboard=auto", "judge=off"], True),
    ],
)
def test_warning_follows_the_storyboard_job(mine, take, tmp_path, monkeypatch, routing, provider, pins, warned):
    settings_for((), provider=provider, routing=routing, services=[provider], pins=pins)
    monkeypatch.setattr(llm, "detect_local", lambda *a, **kw: (None, None, "none here"))
    monkeypatch.setattr(bench.examples, "_safe_destination", lambda p: Path(p).resolve())
    monkeypatch.setattr(versions, "freeze", lambda *a: SimpleNamespace(key="version"))
    messages = []
    monkeypatch.setattr(bench, "say", messages.append)

    def compare(args, recs, own, both, cfg, model, work, out, notes, tidy):
        assert model == warned
        assert any(provider in line for line in notes if line in messages) == warned
        return 0

    monkeypatch.setattr(bench, "_compare", compare)
    bench.main(["storyboards", "a", "b", "--recordings", str(take), "--work", str(tmp_path), "--no-judge"])


def test_thumbnail_warning_includes_the_jobs_before_judging(mine, take, tmp_path, monkeypatch):
    settings_for((), provider="openai", routing="first", services=["openai"], pins=["judge=off", "storyboard=local"])
    monkeypatch.setattr(bench.examples, "_safe_destination", lambda p: Path(p).resolve())
    monkeypatch.setattr(versions, "freeze", lambda *a: SimpleNamespace(key="version"))
    notes = []
    monkeypatch.setattr(bench, "_compare", lambda *a: notes.extend(a[-2]) or 0)
    args = ["thumbnails", "a", "b", "--recordings", str(take), "--work", str(tmp_path), "--no-judge"]
    bench.main(args)
    assert "openai" in notes[0] and "pictures" not in notes[0]
    notes.clear()
    bench.main([*args, "--set", "plan.llm=false", "--set", "thumbnails.creative.provider=none"])
    assert not notes


def test_a_skipped_thumbnail_step_cannot_send_words(mine):
    settings_for((), provider="openai", routing="first", services=["openai"], pins=["concept=off", "judge=off"])
    profile = bench.profiles.load("talking-head", overrides=['stages.skip=["plan"]'])
    assert all(row["provider"] != "openai" for row in bench._makers("thumbnails", profile))


def test_the_warning_names_only_services_that_can_get_pictures(mine, take, tmp_path, monkeypatch):
    settings_for((), provider="openai", routing="best", services=["openai", PROGRAM], frames=True, pins=["judge=off"])
    monkeypatch.setattr(bench.examples, "_safe_destination", lambda p: Path(p).resolve())
    monkeypatch.setattr(versions, "freeze", lambda *a: SimpleNamespace(key="version"))
    notes = []
    monkeypatch.setattr(bench, "_compare", lambda *a: notes.extend(a[-2]) or 0)
    bench.main(["storyboards", "a", "b", "--recordings", str(take), "--work", str(tmp_path)])
    assert PROGRAM in notes[0] and "pictures only to openai," in notes[0]


def test_settings_for_making_by_rules_do_not_drop_a_restriction(mine, monkeypatch, tmp_path):
    """``--set llm.provider=none`` leaves the judge connected; every other ``--set llm.`` still holds for it."""
    got = {}
    settings_for((), provider="openai", frames=True)
    monkeypatch.setattr(bench.examples, "_safe_destination", lambda p: Path(p).resolve())
    monkeypatch.setattr(bench.versions, "freeze", lambda *_a: SimpleNamespace(key="k" * 20, name="n"))
    monkeypatch.setattr(bench, "_compare", lambda _args, _recs, _own, _both, cfg, *_a: got.update(cfg) or 0)
    bench.main(
        ["storyboards", "a", "b", "--work", str(tmp_path / "w"), "--set", "llm.provider=none", "--set", "llm.frames=false"]
    )
    assert got["provider"] == "openai" and got["frames"] is False


def test_a_named_judge_is_never_replaced(mine, tmp_path):
    """Without its key it cannot answer: then there is no judge, and nobody steps in."""
    for given in (["provider=openai"], ["provider=openai", "model=m"], ["base_url=http://judge.example.com/v1"]):
        rows, _ = judge.services(settings_for(given, provider="auto", services=[PROGRAM], routing="first"))
        assert [r["provider"] for r in rows] == ["openai" if "openai" in given[0] else "openai-compatible"], given
        assert "127.0.0.1" not in rows[0]["base_url"] or rows[0]["provider"] == "openai"
    (row,) = judge.services(settings_for(["model=big"], provider="anthropic", model="small", api_key_env="K", routing=""))[0]
    assert (row["provider"], row["model"], row["api_key_env"]) == ("anthropic", "big", "K")
    (row,) = judge.services(settings_for(["model=big"], provider="auto", local_model="small"))[0]
    assert row["model"] == "big"
    (row,) = judge.services(settings_for(["local_model=big"], provider="openai-compatible", model="small"))[0]
    assert row["model"] == "big"
    (row,) = judge.services(settings_for(["provider=auto", "base_url=http://judge.example.com/v1"], provider="auto"))[0]
    assert "judge.example.com" in row["base_url"]
    with pytest.raises(SystemExit, match="base_url belongs to"):
        settings_for(["provider=openai", "base_url=http://judge.example.com/v1"])


def test_a_key_never_goes_to_another_service(mine):
    for given in (["provider=openai"], ["base_url=http://judge.example.com/v1"]):
        cfg = settings_for(given, provider="anthropic", model="m", api_key_env="ANTHROPIC_KEY")
        assert cfg["api_key_env"] == "" and cfg["model"] == "", given
    cfg = settings_for(["provider=openai", "model=m", "api_key_env=MINE"], provider="anthropic", api_key_env="ANTHROPIC_KEY")
    assert (cfg["api_key_env"], cfg["model"]) == ("MINE", "m")


def test_another_judge_than_the_first_is_said(monkeypatch, tmp_path):
    """Nobody named one, so the next connected model may judge. The report says so, and why."""
    monkeypatch.setattr(judge.llm, "detect_local", lambda *_a, **_k: ("http://127.0.0.1:1/v1", "local", ""))
    monkeypatch.setattr(judge.Judge, "answers", lambda self: None if self.here else "no key")
    got = judge.find({"provider": "openai", "model": "m"}, tmp_path, False, False, 0, QUIET)
    assert got.here and got.notes == [
        "local (openai-compatible, on this computer) judged, because another one could not: m (openai): no key."
    ]


def test_a_server_that_has_another_model_than_the_named_one_is_said(tmp_path, monkeypatch):
    http = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    cfg = {"provider": "openai-compatible", "base_url": f"http://127.0.0.1:{http.server_port}/v1", "named": True}
    try:
        monkeypatch.setattr(judge, "_models", lambda _row: ["one", "two"])
        assert "served" not in judge.find(cfg, tmp_path, False, False, 0, QUIET).cfg  # who knows which of the two answers
        monkeypatch.undo()
        assert judge.find(cfg, tmp_path, False, False, 0, QUIET).name.startswith("local-eyes")
        for name, notes in (("local-eyes", 0), ("something-else", 1)):
            got = judge.find(cfg | {"model": name}, tmp_path, False, False, 0, QUIET)
            assert len(got.notes) == notes and all("local-eyes" in n for n in got.notes)
    finally:
        http.shutdown()


def test_what_is_set_for_making_neither_chooses_nor_frees_the_judge(mine, monkeypatch, tmp_path):
    got = {}
    settings_for((), provider="anthropic", model="mine")
    monkeypatch.setattr(bench.examples, "_safe_destination", lambda p: Path(p).resolve())
    monkeypatch.setattr(bench.versions, "freeze", lambda *_a: SimpleNamespace(key="k" * 20, name="n"))
    monkeypatch.setattr(bench, "_compare", lambda _args, _recs, _own, _both, cfg, *_a: got.update(cfg) or 0)
    go = lambda *sets: bench.main(
        ["storyboards", "a", "b", "--work", str(tmp_path / "w"), *[x for s in sets for x in ("--set", s)]]
    )  # noqa: E731
    go("llm.provider=openai", "llm.model=other", "llm.frames=true")
    assert (got["provider"], got["model"], got["frames"]) == ("anthropic", "mine", False)
    args = ["storyboards", "a", "b", "--work", str(tmp_path / "w"), "--set", "llm.routing=local", "--judge", "provider=openai"]
    bench.main(args)
    assert got["routing"] == "local" and judge.services(got)[0] == []
    settings_for((), provider="openai", routing="first", services=["openai"])
    go("llm.services=[]")
    assert judge.services(got)[0] == [r for r in judge.services(got)[0] if r["provider"] == "openai-compatible"]
    go("llm.routing=local")
    assert got["routing"] == "local" and all("127.0.0.1" in r["base_url"] for r in judge.services(got)[0])


def test_a_judge_of_words_only_gets_own_recordings_as_own_too(tmp_path, monkeypatch):
    asked = []

    def find(_cfg, kept, own, pictures, *_a):
        asked.append((own, pictures))
        if pictures:
            raise judge.NoJudge("it sees nothing")
        return Fake(kept, by_quality)

    monkeypatch.setattr(judge, "find", find)
    bench._find(SimpleNamespace(what="storyboards", at_once=0), {}, tmp_path, True, [])
    assert asked == [(True, True), (True, False)]


def test_the_report_has_the_notes_about_the_judge_and_the_seconds(run, tmp_path, monkeypatch):
    fake = Fake(tmp_path / "answers", by_quality)
    fake.notes.append("Another one judged.")
    monkeypatch.setattr(judge, "find", lambda *_a: fake)
    _, doc, report = run()
    seconds = [p[f"made_{k}"]["seconds"] for p in doc["pairs"] if not p["known"] for k in ("old", "new")]
    assert "- Another one judged." in report and all(s is not None and f"| {s} s, rules |" in report for s in seconds)


def test_a_secret_in_the_reason_of_a_judge_is_not_on_the_page(run, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    from rushes import settings  # noqa: PLC0415

    settings.write({"llm.base_url": "http://me:secret-word@127.0.0.1:9/v1"})
    judged(tmp_path, monkeypatch, lambda _u, usual: usual.replace("the opening line", "secret-word"))
    code, _, report = run()
    assert code == 0 and "differ in ***" in report
    text = (tmp_path / "out" / "page.html").read_text(encoding="utf-8")
    assert "The judges chose" in text and "secret-word" not in text + report


def test_own_recordings_reach_the_judge_as_own(run, tmp_path, monkeypatch, capsys):
    """The command itself has to say that a recording is the person's: the far model then gets nothing from the judge."""
    asked = []
    monkeypatch.setattr(judge, "find", lambda _cfg, _kept, own, *_a: asked.append(own) or Fake(tmp_path / "answers", by_quality))
    run()
    assert asked == [True]
    monkeypatch.setattr(judge, "services", lambda _cfg: ([{"provider": "openai", "model": "far-model"}], ""))
    _, _, report = run()
    told = "Making the storyboards sends the words of your own recordings to far-model (openai), as your settings allow"
    assert told in report and told in capsys.readouterr().err


def test_an_address_in_a_list_of_your_own_is_yours(tmp_path, monkeypatch):
    row = {"id": "a", "kind": "talk", "profile": "p", "about": "A.", "url": "https://me:hunter22@example.com/a.mp4", "size": 5, "sha256": "0" * 64,
           "parts": [[0, 5]], "words": "words/talk-globe.json"}  # fmt: skip
    private, public = (recordings._row(row | more, Path()) for more in ({}, {"licence": "CC0-1.0"}))
    assert private.own and not public.own and "hunter22" not in private.source

    def offline(url, *_a):
        raise OSError(f"no way to {url}")

    monkeypatch.setattr(recordings.examples, "_download", offline)
    with pytest.raises(recordings.Unavailable, match="could not be fetched") as left_out:
        recordings.ready(private, tmp_path, QUIET)
    assert "hunter22" not in str(left_out.value)
    assert not any(r.own for r in recordings.listed())


# --------------------------------------------------------------------------------------------------- nothing secret is kept
def test_a_password_in_the_address_is_written_nowhere(run, tmp_path, monkeypatch, capsys):
    """Also when only a piece of the address is in the error, and when a version repeats its settings."""
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    from rushes import settings  # noqa: PLC0415

    settings.write({"llm.provider": "openai-compatible", "llm.base_url": "http://someone:pa55%40word@127.0.0.1:9/v1?token=tok3n-value",
                    "llm.model": "m", "llm.api_key_env": "MY_KEY", "llm.frames": True})  # fmt: skip
    monkeypatch.setenv("MY_KEY", "k3y-value")
    main = tmp_path / "vo" / MAIN
    main.write_text(
        "import os, sys; sys.exit('broke at ' + open(os.environ['RUSHES_SETTINGS']).read().replace(chr(10), ' ') + ' ' + os.environ['MY_KEY'])"
    )
    run()
    fake = judge.Judge(bench.profiles.load("talking-head").section("llm"), tmp_path / "answers")
    said = " ".join([fake.sees(), fake.answers()])
    with pytest.raises(judge.Stopped) as stop:
        monkeypatch.setattr(judge.time, "sleep", lambda _s: None)
        fake.ask("s", "u", [], 0)
    out = capsys.readouterr()
    texts = {"said": said + str(stop.value), "screen": out.out + out.err}
    kept = [p for p in [*(tmp_path / "out").rglob("*"), *(tmp_path / "w").rglob("*")] if p.is_file() and p.suffix != ".jpg"]
    texts |= {str(p): p.read_text(encoding="utf-8", errors="replace") for p in kept}
    assert any(name.endswith("output.txt") for name in texts) and any(name.endswith("report.md") for name in texts)
    for secret in ("pa55", "tok3n", "k3y-value"):
        assert not [name for name, text in texts.items() if secret in text], secret


@pytest.mark.parametrize(
    "text", ["http://me:secret-word@h/v1 failed", "nonnumeric port: 'secret-word@h:80'", "it was secret-word", "me:secret-word@h"]
)
def test_clean_finds_every_form(text):
    from taste import clean  # noqa: PLC0415

    tidy = clean.cleaner({"base_url": "http://me:secret-word@h/v1", "api_key_env": ""})
    assert "secret-word" not in tidy(text) and tidy("a plain text about me") == "a plain text about me"
    assert (
        clean.cleaner()("see https://x:y@example.com/a and user@example.com") == "see https://example.com/a and user@example.com"
    )
    assert clean.cleaner({"base_url": "http://sk-abcdef@h/v1"})("no sk-abcdef") == "no ***"


def test_kept_answers_and_results_belong_to_what_made_them(tmp_path, monkeypatch):
    """Another model, or other settings, never get the answers or the results of the ones before; and no key is kept."""
    monkeypatch.setenv("MY_KEY", "k3y-value")
    said = json.dumps({"why": "P has k3y-value in its first line.", "better": "P"})
    cfg = {"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1", "api_key_env": "MY_KEY"}
    for change, asked in (({"model": "a"}, 1), ({"model": "a"}, 0), ({"model": "b"}, 1), ({"served": "c"}, 1), ({"served": "d"}, 1),
                          ({"model": "a", "base_url": "http://127.0.0.1:8/v1"}, 1), ({}, 1), ({}, 1)):  # fmt: skip
        one = judge.Judge(cfg | change, tmp_path / "answers")
        monkeypatch.setattr(one, "_raw", lambda *_a, **_k: said)
        one.ask("s", "u", [], 0)
        assert one.asked == asked, change
    assert not [p for p in (tmp_path / "answers").iterdir() if "k3y" in p.read_text()]

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    version = versions.freeze(str(stand_in(tmp_path / "v", GOOD)), tmp_path / "w", QUIET)
    (tmp_path / "own").mkdir()
    for content, settings_text, times in ((b"x", "", 1), (b"x", "", 1), (b"y", "", 2), (b"y", "[llm]\nframes = true\n", 3)):
        (tmp_path / "own" / "take.mp4").write_bytes(content)
        (tmp_path / "settings.toml").write_text(settings_text)
        versions.make("storyboards", version, tmp_path / "own", "p", [], tmp_path / "w", 1)
        assert len((tmp_path / "w/made/started.txt").read_text().split()) == times


# ------------------------------------------------------------------------------------------------------------ odd results
@pytest.mark.parametrize("reply", [
    '{"why": "P opens with \\ud83d at once.", "better": "P"}', "[" * 100000, AttributeError("'list' object has no attribute 'strip'"), KeyError("choices"),
])  # fmt: skip
def test_an_odd_answer_ends_nothing(tmp_path, monkeypatch, reply):
    monkeypatch.setattr(judge.time, "sleep", lambda _s: None)
    one = judge.Judge(
        {"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1", "model": "m", "frames": True}, tmp_path
    )

    def raw(*_a, **_k):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(one, "_raw", raw)
    assert one.sees() and one.answers()
    try:
        got = one.ask("s", "u", [], 0)
    except judge.Stopped:
        assert isinstance(reply, Exception)
    else:
        assert got.get("unusable") or json.loads(json.dumps(got).encode())["better"] == "P"


def test_odd_files_of_an_earlier_start_and_odd_places_end_plainly(run, tmp_path):
    (tmp_path / "out").mkdir()
    for name in ("seed.json", "votes.json"):
        (tmp_path / "out" / name).write_text("[1]")
    assert run("storyboards", "--no-judge")[0] == bench.NO_VERDICT
    (tmp_path / "out" / "key.json").write_text('{"id": "abc", "pairs": [{}]}')
    with pytest.raises(SystemExit, match="no finished comparison"):
        bench.main(["count", str(tmp_path / "out"), "abc-l"])
    with pytest.raises(SystemExit):
        run("storyboards", "--no-judge", "--out", str(tmp_path / "own.toml"))
    with pytest.raises(SystemExit):
        bench.main(["storyboards", "x" * 5000, "y", "--work", str(tmp_path / "w")])


def test_odd_results_are_not_measured(tmp_path):
    good = made_by(tmp_path / "good")
    long = "x" * 3000
    for k, change in enumerate([
        lambda b: b[0]["plays"].update(s=float("inf")),
        lambda b: b[0]["at"].update(t0=float("inf")) or b[0].update(seen={"kind": "clip", "file": "chart.mp4", "from": float("inf")}),
        lambda b: b[0].update(seen={"kind": "clip", "file": f"{long}.png"}),
        lambda b: b[0].update(seen={"kind": "clip", "file": "a\0b.png"}),
        lambda b: b.extend(b * 200),
        lambda b: b[0].update(next=7),
    ]):  # fmt: skip
        odd = made_by(tmp_path / f"odd{k}", change=change)
        (tmp_path / f"odd{k}" / "shown").mkdir()
        (tmp_path / f"odd{k}" / "shown" / "chart.mp4").write_bytes(b"x")
        (got,) = bench.real_pairs(
            "storyboards", [{"recording": NOBODY, "take": tmp_path, "old": good, "new": odd}], tmp_path / "s"
        )
        if k in (2, 3) and got["settled"] is None:  # newer Pythons just say that there is no such file: a part without a picture
            continue
        assert got["outcome"] is None and got["missing"] == "new" and len(got["why"]) < 400, k


def test_a_huge_or_tiny_picture_ends_nothing(tmp_path):
    Image.new("1", (20000, 10000)).save(tmp_path / "huge.png")
    Image.new("RGB", (4000, 2250)).save(tmp_path / "large.png")
    with pytest.raises(views.Unknown, match="cannot be opened"):
        views.side("thumbnails", {"folder": str(tmp_path), "files": ["huge.png"]}, tmp_path, tmp_path)
    got = views.side("thumbnails", {"folder": str(tmp_path), "files": ["large.png"]}, tmp_path, tmp_path)
    assert got.pictures[0].size == (1920, 1080)
    for size in ((1, 1), (1, 9000), (9000, 1)):
        Image.new("RGB", size).save(tmp_path / "thin.png")
        with contextlib.suppress(views.Unknown):
            side = views.side("thumbnails", {"folder": str(tmp_path), "files": ["thin.png"]}, tmp_path, tmp_path)
            assert side.sheet("P") and all(views.worse("thumbnails", side, n)[2].sheet("Q") for n in range(10))


def test_one_result_that_cannot_be_kept_leaves_the_others(run, tmp_path):
    """A name no file can have in the first line of a storyboard, and a version that writes a folder where a file belongs."""
    main = tmp_path / "vo" / MAIN
    main.write_text(
        main.read_text().replace("out.write_text(", "out.mkdir() if 'own1' in str(a) or len(LINES) < 9 else out.write_text(")
    )
    code, doc, _ = run("storyboards", "--no-judge")
    assert code == bench.NO_VERDICT and all(p["outcome"] is None for p in doc["pairs"] if not p["known"])
    assert versions._own_pictures([{"file": "x" * 400 + ".png"}, {"file": "a\0b.png"}], tmp_path) == {}


@pytest.mark.parametrize(("text", "why"), [
    ("[[recording", "cannot be read"), ("a = 1", "has no"), ("recording = 5", "has no"), ("recording = [5]", "starts with a line"),
    ('[[recording]]\nid = 5\nkind = "k"', "id must be text"), ('[[recording]]\nid = "a"', "needs kind, profile, about"),
    ('[[recording]]\nid = "a"\nkind = "k"\nprofile = "p"\nabout = "A."\nurl = "https://x.example.com/a.mp4"', "also needs size"),
    ('[[recording]]\nid = "a"\nkind = "k"\nprofile = "p"\nabout = "A."\nfolder = "nowhere"', "there is no folder"),
])  # fmt: skip
def test_a_malformed_list_of_recordings_is_said_plainly(tmp_path, text, why):
    file = tmp_path / "list.toml"
    file.write_text(text)
    with pytest.raises(SystemExit, match=why):
        recordings.listed(file)
    file.write_bytes(b"\xff\xfe\x00")
    for path in (file, tmp_path / "none.toml"):
        with pytest.raises(SystemExit, match="cannot be read"):
            recordings.listed(path)


def test_only_shared_recordings_count_as_duplicates(take):
    rows = [(r, Path(r.raw["folder"])) for r in recordings.listed(take)[:2]]
    for _, folder in rows:
        for ext in "xmp XMP xml prproj edl fcpxml drp db nfo srt ini yml log cue lrc sbv ass aae thm bak".split():
            (folder / f"project.{ext}").write_text("same notes")
    assert recordings.twice(rows) is None
    for _, folder in rows:
        (folder / "take.mp4").unlink()
        (folder / "voice.WAV").write_bytes(b"same sound")
    assert "voice.WAV" in recordings.twice(rows)


def test_one_recording_under_two_names_is_refused(run, tmp_path):
    """Also when its file was renamed and has other words beside it."""
    (tmp_path / "own1" / "take.mp4").rename(tmp_path / "own1" / "other.mp4")
    (tmp_path / "own1" / "other.mp4").write_bytes((tmp_path / "own" / "take.mp4").read_bytes())
    (tmp_path / "own1" / "take.json").write_text("{}")
    (tmp_path / "own1" / "beside.mp4").write_bytes(b"something larger that is not the recording")
    (tmp_path / "own1" / "notes.pdf").write_bytes(b"larger still" * 99)
    with pytest.raises(SystemExit, match=r"r0 and r1 hold the same film \(other.mp4\)"):
        run("storyboards", "--no-judge")
    for k, name in ((2, "a.mxf"), (3, "b.mxf")):
        folder = tmp_path / f"own{k}"
        (folder / "take.mp4").unlink()
        (folder / name).write_bytes(b"film" * 99)
        (folder / "voice.wav").write_bytes(bytes([k]) * 9)
        (tmp_path / f"own{k + 1 if k == 3 else 1}" / "jingle.mp3").write_bytes(b"la")
    rows = {r.id: Path(r.raw["folder"]) for r in recordings.listed(tmp_path / "own.toml")}
    pick = lambda *ids: [(SimpleNamespace(id=i), rows[i]) for i in ids]  # noqa: E731
    for k in (0, 1):  # a larger film beside it hides nothing
        (rows[f"r{k}"] / "broll.mp4").write_bytes(bytes([k]) * 9999)
    assert "r0 and r1" in recordings.twice(pick("r0", "r1"))
    assert "r2 and r3" in recordings.twice(pick("r2", "r3")) and recordings.twice(pick("r1", "r4")) is None


@pytest.mark.skipif(os.name == "nt", reason="rights work in another way there")
def test_the_copy_of_the_settings_is_not_open_to_others(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "s.toml"))
    (tmp_path / "s.toml").write_text('[llm]\nprovider = "none"\n')
    (tmp_path / "s.toml").chmod(0o600)
    versions._env(SimpleNamespace(folder=tmp_path), tmp_path / "c")
    assert (tmp_path / "c" / "settings.toml").stat().st_mode & 0o077 == 0


def test_the_guide_says_what_the_command_does():
    guide = (ROOT / "docs/how-to/taste-bench.md").read_text(encoding="utf-8")
    for said in (
        f"at least {bench.RIGHT_LEAST * 10:.0f} times out of 10",
        "frames=true",
        "--set llm.provider=none",
        "ends with",
    ):
        assert said in guide, said
