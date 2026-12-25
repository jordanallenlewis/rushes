"""An interview of seven and a half minutes as a storyboard, for requests in plain words. Nobody recorded it."""

import copy
import json

from rushes.cache import rush_hash
from rushes.storyboard import board, propose, read

from .storyboard_look import profile, spoken

# (title, what is said); one second a word
SAID = [
    ("", "Hello and thank you for coming all the way up here to our small station ."),
    ("The institute", "The institute was founded by two brothers who measured the rain in their own garden for forty years ."),
    (
        "The first building",
        "Their history begins in a wooden house , and the institute still owns that house and the garden today .",
    ),
    ("A warm record", "Last summer was the warmest one we have ever measured at this station since the records began ."),
    ("The hottest year", "How would anyone know that a year is the hottest ?"),
    ("Thousands of stations", "You take the readings of thousands of stations and compare every one of them with its own past ."),
    ("What a normal is", "A normal is the average of thirty years , so that one odd winter does not count for much ."),
    (
        "The satellites",
        "Satellites measure the light that comes back from the clouds and we turn that light into a temperature .",
    ),
    ("Old satellites", "The first satellites drifted a little every year , so we had to correct their numbers later ."),
    ("The models", "The models are programs that work out the weather of the whole planet on a very large computer ."),
    ("Models and doubt", "We run the models many times over and look at how far their answers lie apart ."),
    ("My father", "My father kept a diary of the first frost and I still write in the same book ."),
    ("The city", "People ask whether the city makes the readings warmer , and it does , so we leave those stations out ."),
    ("Sea and land", "Water warms more slowly than land , so the coast is always a few weeks behind the hills ."),
    ("Snow in May", "We had snow in May that year and the newspapers wrote that the warming was over ."),
    ("One cold month", "One cold month in one country says very little about the whole planet over a whole year ."),
    ("Cooler than normal", "And even when it is cooler than normal , we do not go back to what it was ."),
    ("The way home", "Mind the step on your way out , the stairs are steep and the light is broken ."),
    ("What I would like", "I would like people to look at the long line and not at the last point of it ."),
]
LEFT_OUT = (0, 17)
REQUEST = (
    "Make this about three minutes, not seven and a half. One question carries it: how would anyone know a year is the hottest? "
    'Leave out the history of the institute, the satellites and the models. End on "even when it is cooler than normal, we do not '
    'go back to what it was".'
)


def look(said=SAID):
    got = spoken([text for _, text in said])
    got["files"][0]["name"] = "interview.mp4"
    return got


def slowly(doc, raw, by=10 / 3):
    """Everything as long as somebody takes who says one word a second (``words_of`` says one in 0.3 s)."""
    row = raw["files"][0]
    row["words"] = [{**w, "t0": round(w["t0"] * by, 2), "t1": round(w["t1"] * by, 2)} for w in row["words"]]
    row["duration"] = round(row["words"][-1]["t1"] + 1, 2)
    for b in [*doc["beats"], *doc["left_out"]]:
        b["at"] |= {k: round(b["at"][k] * by, 2) for k in ("t0", "t1")}
        b["rank"] = round(b["rank"] * by, 3)
        b["heard"]["trims"] = [[round(x * by, 2) for x in pair] for pair in b["heard"]["trims"]]
    return doc, raw


def document(said=SAID, left=LEFT_OUT, together=1):
    """The storyboard; ``together``: how many of the lines make one part."""
    raw, prof = look(said), profile()
    board.number_shots(raw)
    units = board.units_of(raw, prof)
    first = {}  # line -> its first unit
    for u in units:
        first.setdefault(u["sentence"][1], u["n"])
    lines = sorted(first)
    line_of = {u["n"]: lines.index(u["sentence"][1]) for u in units}
    plan = propose.rules_plan(raw, units, prof)
    plan.drop = {n: "not about the question" for n, k in line_of.items() if k in left}
    plan.fixed, plan.starts = True, {n for k, n in enumerate(first.values()) if k % together == 0 or k - 1 in left}
    doc = board.lay_out(raw, units, plan, prof)
    for b in [*doc["beats"], *doc["left_out"]]:
        b["title"] = said[line_of[b["units"][0]]][0]
    return slowly(copy.deepcopy(doc), raw)


def take(root, doc=None, raw=None):
    """A take folder that holds the storyboard and its words, as the page reads them."""
    if doc is None:
        doc, raw = document()
    t = root / "interview"
    (folder := t / "_rushes/talking-head/work/storyboard").mkdir(parents=True)
    (t / "interview.mp4").write_bytes(b"not a video, only a name")
    (folder / "proposal.json").write_text(json.dumps(doc), encoding="utf-8")
    key = f"{rush_hash(t / 'interview.mp4', t / '_rushes/hashes.json')[:20]}-r{read.RECIPE}"
    (seen := t / "_rushes" / read.LOOK_DIR / key).mkdir(parents=True)
    seconds = raw["files"][0]["duration"]
    row = {
        "name": "interview.mp4",
        "kind": "video",
        "duration": seconds,
        "picture_s": seconds,
        "width": 1920,
        "height": 1080,
        "fps": 30.0,
    }
    (seen / "file.json").write_text(json.dumps(row), encoding="utf-8")
    (seen / "voice24.wav").write_bytes(b"RIFF" + bytes(400))
    (seen / "words-1.json").write_text(json.dumps({"words": raw["files"][0]["words"]}), encoding="utf-8")
    return t
