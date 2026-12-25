"""Data pictures for the tests: the example tables of the repository on words with times."""

import copy
import shutil
from pathlib import Path

from rushes.scenes import make as M
from tests.scene_words import timed

TABLES = Path(__file__).parents[1] / "examples" / "numbers"
CASES = {
    "bars": {
        "text": "Every one of these bars is a year. For decades nothing much happens, and then it climbs, all the way to 2024, the "
        "warmest year we have ever measured.",
        "data": {
            "kind": "bars", "file": "temperature.csv", "title": "The world is getting warmer", "unit": " °C",
            "note": "Global yearly temperature against the 1951 to 1980 average", "source": "NASA GISTEMP v4",
            "marks": [{"x": 2024, "label": "the warmest year", "word": "2024"}],
        },
    },
    "record": {
        "text": "Whenever a year was hotter than every year before it, the record climbs one step. It took more than a hundred years to "
        "get here, and then the steps came faster and faster.",
        "data": {
            "kind": "record", "file": "temperature.csv", "title": "The record keeps climbing", "unit": " °C",
            "note": "Global yearly temperature against the 1951 to 1980 average", "source": "NASA GISTEMP v4",
        },
    },
    "averages": {
        "text": "Take the years our great grandparents lived through, around 1900, and put them beside the last thirty years. "
        "That is a different planet, and we did it in one lifetime.",
        "data": {
            "kind": "averages", "file": "temperature.csv", "title": "Two different worlds", "unit": " °C", "decimals": 2,
            "note": "Global yearly temperature against the 1951 to 1980 average", "source": "NASA GISTEMP v4",
            "groups": [{"from": 1885, "to": 1914, "word": "1900"}, {"from": 1996, "to": 2025, "word": "thirty"}],
        },
    },
    "lines": {
        "text": "On a mountain in Hawaii somebody has measured the air every single day since 1959. The line has never once turned round, "
        "and today it is higher than it was at any time in the life of our species.",
        "data": {
            "kind": "lines", "file": "carbon-dioxide.csv", "title": "The air is changing", "unit": " ppm",
            "note": "Carbon dioxide at Mauna Loa, in parts per million", "source": "NOAA Global Monitoring Laboratory",
            "marks": [{"x": 2025, "word": "today"}],
        },
    },
    "map": {
        "text": "Here is every great earthquake since 1905. They do not come just anywhere: again and again they draw the same line round "
        "the Pacific. The strongest one ever measured hit Chile in 1960, and people felt it on the other side of the ocean.",
        "data": {
            "kind": "map", "file": "earthquakes.csv", "title": "The ring that shakes", "y": ["magnitude"], "name": "place",
            "note": "Earthquakes of magnitude 8.2 and more", "source": "USGS earthquake catalogue", "stay": 10, "trail": True,
            "marks": [{"x": 1960, "name": "Chil", "label": "Chile", "word": "Chile"}],
        },
    },
    "globe": {
        "text": "It was born in the warm water south of Jamaica. For six days it moved north, and its winds reached further and further "
        "from its middle. Then it turned left, towards the coast, and the whole city behind it went dark.",
        "data": {
            "kind": "globe", "file": "hurricane.csv", "title": "Sandy nears the coast", "reach": "reach (km)", "stay": 0.25, "to": "2012-10-29 18:00",
            "note": "Each circle shows how far Hurricane Sandy's gale-force winds reached on their longest side", "source": "NOAA National Hurricane Center", "trail": True,
            "marks": [{"x": "2012-10-29 18:00", "label": "off New Jersey", "word": "coast"}],
        },
    },
}  # fmt: skip


def folder(take: Path) -> Path:
    (take / "data").mkdir(parents=True, exist_ok=True)
    for f in TABLES.glob("*.csv"):
        shutil.copy(f, take / "data" / f.name)
    return take


def case(name: str, /, **change):
    """(words, the document with the times of its words). A change to None takes a field away."""
    words = timed(CASES[name]["text"])
    data = {k: v for k, v in {**copy.deepcopy(CASES[name]["data"]), **change}.items() if v is not None}
    for m in [*data.get("marks", []), *data.get("groups", []), *([data["start"]] if "start" in data else [])]:
        if "word" in m and "t" not in m:
            m["t"] = next(w.t0 for w in words if w.text.strip(".,") == m["word"])
    return words, data


def row(words, data, **more):
    return {"t": words[0].t0, "until": words[-1].t0, "scene": {"data": data}, **more}


def made(take, name, /, size=(1920, 1080), floor=0.8, style=None, words=None, **change):
    """The checked scene of a case, as the stage and the storyboard make it."""
    own, data = case(name, **change)
    words = words or own
    plans, left = M.plans(words, [w.t0 for w in words], [row(own, data)], [], False, 3, 20, folder(take))
    assert not left, left
    return M.make(plans[0], words, 30.0, words[-1].t1 + 8, M.style_of(style or {}), size, floor, take=take)
