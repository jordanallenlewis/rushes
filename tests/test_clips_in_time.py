"""Clips over the voice keep what the profile says about them (#1003) and show the part that fits the words (#999)."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import broll as B
from rushes import clip_time as CT
from rushes import edit_history, edit_log
from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.pipeline import load_stages, run_stage
from rushes.storyboard import approve, bind, board, check, edits, follow, in_time, offers, pins, propose, steer

from .conftest import has_ffmpeg
from .storyboard_look import row, shot, spoken
from .test_storyboard_follow import _ctx_of, _validate, ask, clock, shows  # noqa: F401 - a fixture
from .test_storyboard_propose import story

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
NOW = CT.NOW
CASES = json.loads((Path(__file__).parent / "data/clip-time.json").read_text(encoding="utf-8"))


def named(text):
    words = text.split()
    return [(words[int(m[0])], *m[3:]) for m in CT.times([(w, i) for i, w in enumerate(words)])]


# ------------------------------------------------------------------------------------------------ the times that are named
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_page_and_the_build_choose_the_same_part(case):
    how = {k: v for k, v in case["clip"].items() if k != "run"}
    run = case["clip"].get("run") or []
    got = CT.fit(case["seconds"], case["shown"], run, CT.heard(case["marks"], case["t0"], case["t1"]), **how)
    assert got == case["from"]
    if case["years"]:
        ends = (got, got + min(case["shown"], case["seconds"]))
        assert [CT.year_at(run, t / case["seconds"]) for t in ends] == case["years"]


@pytest.mark.parametrize("text", [
    "This decade is the warmest.", "It is warmer today.", "It is now warmer.", "These days it is hot.", "At the moment it melts.",
    "The latest data is clear.", "Over the last ten years it rose.", "In recent years it rose.", "It is hotter than ever.", "Last year was hot.",
])  # fmt: skip
def test_words_about_now(text):
    assert [m[2] for m in named(text)] == [NOW]


@pytest.mark.parametrize(("text", "years"), [
    ("In 1950, it was cool.", (1950, 1950)), ("The 1950s were cool.", (1950, 1959)), ("In the '80s it rose.", (1980, 1989)),
    ("In nineteen fifty three it rose.", (1953, 1953)), ("The nineteen fifties were cool.", (1950, 1959)),
    ("A hundred and forty years ago.", (NOW - 140, NOW - 140)), ("In nineteen hundred and fifty three it rose.", (1953, 1953)),
    ("As you see, 1950 looks cooler.", (1950, 1950)), ("The 1998 floods were bad.", (1998, 1998)), ("Here 2016 sets a record.", (2016, 2016)),
    ("In the 20s it was cool.", (1920, 1929)), ("In the twenties it was cool.", (1920, 1929)),
    ("This decade is the warmest one since 1880.", (NOW, NOW)), ("Today it is much warmer than in 1950.", (NOW, NOW)),
    ("The last 30 years compared with 1950.", (NOW - 30, NOW)), ("Unlike today it was cooler in 1950.", (1950, 1950)),
    ("Today's temperatures are higher than those of the 1940s.", (NOW, NOW)), ("What we see now is nothing like 1900.", (NOW, NOW)),
    ("The world is one degree warmer than it was in 1900.", (NOW, NOW)), ("Compared to 1990, it is up a lot.", (NOW, NOW)),
    ("In the early nineties the ice began to retreat.", (1990, 1999)), ("At the turn of the century it was cool.", (2000, 2000)),
    ("In 1950 it was cooler than today.", (1950, 1950)),
    ("In nineteen hundred and fifty it rose.", (1950, 1950)), ("In nineteen oh five it rose.", (1905, 1905)), ("The mid-1950s.", (1950, 1959)),
    ("In the fifties it was cool.", (1950, 1959)), ("In twenty-ten it rose.", (2010, 2010)), ("In 2000 scientists found it.", (2000, 2000)),
    ("In two thousand and ten it rose.", (2010, 2010)), ("In twenty twenty three it rose.", (2023, 2023)),
    ("The 1951–1980 mean.", (1951, 1980)), ("Forty years ago it was cool.", (NOW - 40, NOW - 40)),
    ("Half a century ago it was cool.", (NOW - 50, NOW - 50)), ("Twenty five years ago.", (NOW - 25, NOW - 25)),
])  # fmt: skip
def test_a_year_is_heard_however_it_is_said(text, years):
    assert [m[1:] for m in named(text)] == [years]


@pytest.mark.parametrize("text", [
    "The ocean current flows north.", "2000 people came.", "By 2,000 stations.", "Now, let us start.", "Temperatures in the 80s.",
    "Okay so now click on the map.", "Now this is where it gets interesting.", "And now for something different.",
    "Hey guys, today is all about maps.", "I made this map last week.", "The file has 1950 rows.", "The video is 1920 by 1080.",
    "Ten thousand and forty years ago.", "Now you can see the map.", "Today we look at ice.", "Now we go to the map.", "So now let us look at the map.", "Every now and then it rains.", "From now on we look at the map.", "Today I want to show you a map.",
    "In today's video we look at ice.", "A million years ago it was hot.", "Two thousand years ago.", "Years ago it was cold.",
    "2000 trees fell.", "Two thousand of them.", "It rose 2.5 degrees.", "Give me a moment.", "One at a time.", "It lasted a long time.",
])  # fmt: skip
def test_words_that_name_no_time(text):
    assert named(text) == []


# What a sentence asks of a clip that runs from 1880 to 2023, shown for 4 of its 20 seconds: the last year that is seen;
# None: the words are not clear, so nothing is chosen for them and the clip plays as it does without years.
MEANS = [
    # a year before an everyday noun is a year where the word in front of it says so
    ("In 2012 people noticed that it was warmer.", 2012), ("In 2012 families moved away.", 2012), ("In 2012 homes burned.", 2012),
    ("In 2012 species vanished.", 2012), ("In 2012 miles of coast were lost.", 2012), ("Since 2012 people have moved away.", 2023),
    ("From 2012 people moved away.", 2012), ("In 2000 people noticed it.", 2000), ("Until 2012 homes were safe.", 2012),
    ("In July 2012 people noticed it.", 2012), ("After all, by 2012 families had left.", 2012), ("The 2012 homes survey was bad.", 2012),
    ("From 1900 to 2000 people moved away.", 2000), ("Between 1900 and 2000 families left.", 2000), ("In 2000, people noticed.", 2000),
    ("In nineteen fifty people noticed it.", 1950), ("Before 2000 people knew little.", 2000), ("After 2000 homes got bigger.", 2023), ("2000 marks a turning point.", 2000), ("In 2012 of all years it broke.", 2012),
    # and a number of things where it does not
    ("We asked 2000 people.", None), ("The data come from 2000 stations.", None), ("In 2000 miles there is no road.", None),
    ("In 2000 years the ice will be gone.", None), ("About 2000 homes burned.", None), ("The 2000 people who came were cold.", None),
    ("It grew to 2000 people.", None), ("It costs $2000 now and then.", None), ("It is 2000% more.", None), ("There were more than 2000.", None),
    ("Take the 1950m road.", None), ("Between 1900 and 2000 homes burned down.", 2000),
    # "since": from that year on, so up to the clip's end
    ("Since 1950 it has warmed.", 2023), ("It has warmed since the early 1950s.", 2023), ("Not since 1936 was it this hot.", 2023),
    ("Ever since about 1950 it has warmed.", 2023), ("From 1950 on it warmed.", 2023), ("From the 1950s onwards it warmed.", 2023),
    ("After 1950 it warmed quickly.", 1980), ("Shortly after 1950 it cooled.", 1950), ("Two years after 1950 it cooled.", 1950),
    ("Since 1950 it has warmed, but 1998 was a shock.", 1998), ("From 1950 to 1980 it cooled.", 1980), ("After 1950 and before 1980 it cooled.", 1980),
    # centuries
    ("In the 20th century it rose.", 2000), ("In the twentieth century it rose.", 2000), ("In the 19th century it was cool.", 1900),
    ("In the 21st century it is hot.", 2023), ("In the twenty-first century it is hot.", 2023), ("In the twenty first century it is hot.", 2023),
    ("In the early 20th century it was cool.", 1930), ("In the mid-20th century it was cool.", 1960), ("Late in the 19th century it was cool.", 1900),
    ("In the first half of the 20th century it was cool.", 1950), ("At the beginning of the 20th century it was cool.", 1910),
    ("At the turn of the 20th century it was cool.", 1900), ("The first decade of this century was hot.", 2010),
    ("The last decade of the 19th century was cool.", 1900), ("In the 19th and 20th centuries it rose.", 2000),
    ("Since the 19th century it has warmed.", 2023), ("At the beginning of this century it rose.", 2010),
    ("In the last century it was cooler.", 2000), ("Over the last century it has warmed.", 2023), ("In the 1800s it was cool.", 1899),
    ("In the eighteen hundreds it was cool.", 1899), ("In the 1900s it was cool.", 1909),
    # "now", "today" and the like about the video
    ("Now you see how it rose.", None), ("Now you see how the ice melts.", None), ("Now we see that the ice melts.", None), ("Now watch the ice.", None),
    ("You can now see the ice.", None), ("So now the interesting part.", None), ("We now turn to the ice.", None), ("Click on the map now.", None),
    ("Now that we have the map, look at it.", None), ("Now for the ice.", None), ("As we now know, 1936 was hot.", 1936), ("Now the ice.", None),
    ("So far so good.", None), ("So far, so good!", None), ("So far we have looked at the ice.", None), ("That is not so far away.", None),
    ("I uploaded this today.", None), ("We uploaded this video today.", None), ("Thanks for watching today.", None), ("I recently made a map.", None),
    ("Today you will see how it rose.", None), ("I filmed this last summer.", None), ("My camera broke this week.", None), ("My map is up to date.", None),
    ("Today is about the ice.", None), ("The record of 1936 still stands today.", 1936), ("At the moment of the break it was cold.", None),
    # and about the time
    ("It is the warmest year so far.", 2023), ("So far this century it has only risen.", 2023), ("Right now the ice is at its lowest.", 2023),
    ("Now it is warmer than that.", 2023), ("I think it is warmer today.", 2023), ("In 1950 it was cool, but now it is hot.", 2023),
    ("Until now it has only risen.", 2023), ("To this day it has not cooled.", 2023), ("On this day in 1936 it was hot.", 1936),
    # an age is no decade
    ("In her early thirties she moved away.", None), ("In his 30s he moved away.", None), ("She was in her mid-thirties.", None), ("People in their late 20s left.", None),
    ("In early thirties style.", None), ("In the early thirties it was hot.", 1939), ("The thirties and forties were hot.", 1949),
    # later than the clip: its end is the nearest there is
    ("It will be hot by 2100.", 2023), ("By the end of the century it will be hot.", 2023), ("In the next fifty years it will rise.", 2023),
    ("In the coming decades it will rise.", 2023),
    # compared with a year, or long gone
    ("It is far above 1990 levels.", 2023), ("In 1936 it was hotter than ever.", 1936), ("In past decades it was cooler.", None),
    ("Five thousand years ago it was cool.", None), ("5000 years ago it was cool.", None), ("This decade is the warmest.", 2023), ("In 1936 it was hot.", 1936),
    # a year that is named comes before a "since", a "last century" and any word about now that is only compared with it
    ("In 1936 the heat was the worst since 1900.", 1936),
    ("1998 was the hottest year since 1880.", 1998),
    ("The 1930s were the hottest decade since records began in 1880.", 1939),
    ("In 1950 there was twice as much ice as today.", 1950),
    ("In 1900 the city was half the size it is today.", 1900),
    ("In 1950 there were fewer people than there are now.", 1950),
    ("In 1950 the world did not look like it does today.", 1950),
    ("In 1950 today's temperatures were unthinkable.", 1950),
    ("In the 1930s nobody imagined the heat we have today.", 1939),
    ("1936 was hot even by today's standards.", 1936),
    ("1936 remains the hottest summer to this day.", 1936),
    ("1936 is the hottest summer to date.", 1936),
    ("In 1896 Arrhenius predicted today's warming.", 1896),
    ("In 1998 it was not as hot as last year.", 1998),
    ("In 1910 the Arctic is now frozen.", 1910),
    ("In 1940 it is warm, but in the coming decades it cools.", 1940),
    ("From 1950 to today it warmed.", 2023),
    ("From the 1950s until now it warmed.", 2023),
    ("Between 1950 and today it warmed.", 2023),
    ("In 1950 it was cool, today it is hot.", 2023),
    ("In 1950 on average it was cool.", 1950),
    ("In 1969 on the moon it was cold.", 1969),
    ("From 1950 on average it was cool.", 1950),
    ("After 1940 it cooled for thirty years.", 1970),
    ("The years after 1945 were cool.", 1975),
    ("Not long after 1950 it cooled.", 1950),
    ("After 1980 it rose.", 2010),
    ("The driest summer of the last century was 1976.", 1976),
    ("In the last century, the 1930s stood out.", 1939),
    ("In the early years of the 20th century it was cool.", 1930),
    ("In the first two decades of the 20th century it was cool.", 1920),
    ("Early last century it was cool.", 1930),
    ("At the start of the last century it was cool.", 1910),
    ("In the first half of the last century it was cool.", 1950),
    ("Before the 20th century it was cool.", 1900),
    ("Up to the 20th century it was cool.", 1900),
    ("Before the 1950s it was cool.", 1950),
    ("Nothing was worse than 1936.", 1936),
    ("Few summers were hotter than 1936.", 1936),
    ("No decade was colder than the 1910s.", 1919),
    ("Emissions fell below 1990 levels.", 1990),
    ("Today it is warmer than forty years ago.", 2023),
    ("Unlike forty years ago, summers are hot.", 2023),
    ("Compared to forty years ago it's warmer.", 2023),
    ("Highs in the 90s are common here.", None),
    ("The heat reached the 90s before noon.", None),
    ("Forty ² years ago it was cool.", None),
    ("Since the turn of the century it has warmed.", 2023), ("Since forty years ago it has shrunk.", 2023),
    ("In 1950 the current level was unthinkable.", 1950), ("In 1896 it began, and today we know it.", 1896), ("What you see now is the map.", None),
    ("You're currently looking at a map.", None),
    ("Forty years ago there was twice as much ice as today.", 1983), ("Forty years ago the city was half the size it is today.", 1983),
    ("Fifty years ago there were fewer people than there are now.", 1973), ("Fifty years ago today's temperatures were unthinkable.", 1973),
    ("A century ago the ice reached what is now a car park.", 1923), ("Fifty years ago winters were harsh, today they are mild.", 2023),
    # what we are and have in the world, and what we do in the video
    ("Today, we are at 1.5 degrees.", 2023), ("Today we have twice as much.", 2023), ("We are now at 1.5 degrees above normal.", 2023),
    ("We now live in a warmer world.", 2023), ("But now it is hot.", 2023), ("And now the ice is gone.", 2023), ("Today we are seeing record heat.", 2023),
    ("It is warmer in my town today.", 2023), ("My grandmother says it is warmer today.", 2023), ("Today we're losing the ice.", 2023),
    ("Today we are looking at ice.", None), ("Today we have a map.", None), ("We are now going to look at ice.", None), ("We're now looking at ice.", None),
    ("Now we are here.", None), ("And now the interesting part.", None), ("Today we're looking at ice.", None), ("We have now seen the map.", None),
    ("Today we have learned how the ice melts.", None),
    ("Today we have four maps for you.", None),
    ("Today we have special guests.", None),
    ("Today we have got a map.", None),
    ("Today we are using a new map.", None),
    ("Today we're getting started.", None),
    ("Today we are finally looking at ice.", None),
    ("Today we are happy to show you a map.", None),
    ("Today we are all about maps.", None),
    ("We are now at the last map.", None),
    ("We have now reached the last map.", None),
    ("But now it is time for the map.", None),
    ("Now the next map is a bit warmer.", None),
    ("Today we have the warmest years.", 2023),
    ("Today we have a warmer world.", 2023),
    ("We now have the warmest climate.", 2023),
    ("Now summers are hot.", 2023),
    ("Today we use more coal.", 2023),
    ("Today we find less ice.", 2023),
    ("In the late 1900s it rose.", 1999), ("In the mid-1900s it was cool.", 1959), ("In the early 1900s it was cool.", 1909),
    # a stretch of years that ends now
    ("The ice halved between 1950 and now.", 2023), ("Between 1979 and now, the Arctic lost half its summer ice.", 2023),
    ("Between 1950 and the present it warmed.", 2023), ("Between 1950 and the present day it warmed.", 2023),
    ("Between 1950 and now you can see the ice shrink.", 2023), ("From 1950 to now you can see the ice shrink.", 2023),
    ("Between 1950 and today we look at a warmer world.", 2023), ("From 1950 until today you will see the ice shrink.", 2023),
    ("Between the 1950s and now it warmed.", 2023), ("Between nineteen fifty and now it warmed.", 2023),
    ("From nineteen fifty three to today it warmed.", 2023), ("Between the early 20th century and now it warmed.", 2023),
    ("Between forty years ago and now the ice halved.", 2023), ("Between about 1950 and right now it warmed.", 2023),
    ("Somewhere between July 1950 and the present the ice went.", 2023), ("Between 1950 and this decade it warmed.", 2023),
    ("From 1950 up to now you can see how it rose.", 2023), ("From 1950 up until now, you see how it rose.", 2023),
    ("From 1950 all the way to now you see how it rose.", 2023), ("From 1950 right up to now, we see how it rose.", 2023),
    ("From the cool 1950s to now you see it rise.", 2023), ("Between 1945, the end of the war, and now, you see it rise.", 2023),
    ("Between nineteen hundred and fifty and now you see it rise.", 2023),
    ("We looked at the time between 1950 and 1980, and now we go on.", 1980), ("Look at the years between 1950 and 1980 and now let us look at the next map.", 1980),
    ("We looked at the time between 1950 and 1980 and today we go on.", 1980), ("The ice between 1900 and 1950, and now the question is why.", 1950),
    ("Depuis 1900 dans les Alpes.", 1900), ("Seit 1900 dieses Bild.", 1900),
    ("They played 2000 shows.", None), ("It cost 2000 marks.", None), ("It costs 2000 less.", None), ("The film has 2000 takes.", None),
    ("Between now and 2100 it will rise.", 2023), ("In 1950 it was cool and now the map.", 1950),
    ("Between 1950 and 1980 it cooled and now the next map.", 1980), ("Between 1950 and 1980 it cooled, and now you see how.", 1980),
    # a round year before a word that ends in "s" and is no number of things
    ("La carte de 1900 dans les Alpes.", 1900), ("The map of 1900 shows less ice.", 1900), ("The winter of 1900 was cold.", 1900),
    ("The heat of 2000 stands alone.", 2000), ("Un mapa de 1900 pues hacía frío.", 1900), ("A herd of 2000 cows.", None), ("A total of 2000 homes burned.", None),
]  # fmt: skip


@pytest.mark.parametrize(("text", "last"), MEANS, ids=[t for t, _ in MEANS])
def test_common_sentences_show_no_year_that_contradicts_them(text, last):
    """The same answer for the storyboard and, without one, for the ``broll`` step."""
    words = [(w, k * 0.3) for k, w in enumerate(text.split())]
    named_ = CT.heard(CT.times(words), 0.0, len(words) * 0.3)
    run = [[0.0, 1880], [1.0, 2023]]
    start = CT.fit(20.0, 4.0, run, named_)
    got = None if start is None else CT.year_at(run, (start + 4.0) / 20)
    # a year in the first 4 s of the clip shows with the ones after it: the clip cannot start any earlier
    assert got == (None if last is None else max(last, 1908))
    assert (CT.meant(run, named_) or (None, None))[1] == last


REVIEWED = {  # what the build without a storyboard showed for these before, by main's rule: the year the clip ended at
    "In 2012 people noticed": 2012, "In 2012 families moved": 2012, "In 2012 homes burned": 2012, "In 2012 species vanished": 2012,
    "Since 1950 it has warmed": 2023, "In the 20th century it rose": 2000, "Now you see how it rose": None, "So far so good": None,
    "I uploaded this today": None, "In her early thirties she left": None, "It will be hot by 2100": 2023, "This decade is hot": 2023,
    "In 1936 it was hot": 1936,
}  # fmt: skip


@pytest.mark.parametrize(("text", "last"), REVIEWED.items(), ids=REVIEWED)
def test_without_a_storyboard_the_same_sentences_choose_the_same_part(text, last):
    from .test_broll import DATA, FPS, _sents, _words, frame_pieces

    said = _words(f"{text} warming . " + " ".join(["x"] * 30) + " .", step=0.5)
    ends = _sents(said, [len(text.split()), len(said) - 1])
    insert = {**DATA, "max_s": 8.0, "years": [1880, 2023]}
    (sp,) = B.plan(
        said, ends, frame_pieces([(0.0, 30.0)], FPS), [], 30.0, FPS, {"gis": insert}, {}, clip_frames={"gis": 900}
    ).spans
    if last is None:
        assert (sp["clip_f0"], sp["window"]["mode"]) == (0, "start")
    else:
        assert sp["clip_f1"] == round((last - 1880) / 143 * 900)


@pytest.mark.parametrize(("name", "run"), [
    ("warming_1880-2023.mp4", [1880, 2023]), ("sea ice 1979 to 2024.mov", [1979, 2024]), ("trip 2019-2020.mp4", None),
    ("IMG_20230101_120000.mp4", None), ("clip_1920x1080.mp4", None), ("2023-1880.mp4", None), ("cam_2024-05-01_1530-2045.mp4", None), ("VID_20240501_1530-2045.mp4", None),
    ("warming_1880-2023_2024-05-01.mp4", [1880, 2023]), ("warming_1880-2023-10-01.mp4", [1880, 2023]), ("map_1880-2023_10-20.mp4", [1880, 2023]),
])  # fmt: skip
def test_the_years_in_a_file_name(name, run):
    assert [p[1] for p in CT.named_run(name)] == (run or [])


def test_a_counter_in_the_picture_is_read():
    seen = [(k / 5, ["Global map", "baseline 1951-1980", str(1880 + round(143 * k / 5))]) for k in range(6)]
    assert [p[1] for p in CT.counter(seen)][:: len(CT.counter(seen)) - 1] == [1880, 2023]
    stands = CT.counter([(0.02 + 0.96 * k / 5, [str(min(2023, 1880 + 50 * k))]) for k in range(6)])
    assert stands[-1] == [1.0, 2023], "no year after the last one it shows"
    assert CT.counter([(k / 5, ["Founded 1951"]) for k in range(6)]) == []  # a title stands still
    assert CT.counter([(k / 5, [str(y)]) for k, y in enumerate((1990, 1950, 2010, 1890, 2000, 1970))]) == []


# --------------------------------------------------------------------------------------------------------- the storyboard
MAP = {"file": "map.mp4", "phrases": ["the map"], "years": [1880, 2023], "max_s": 4.0}


def told(tmp_path, sentence, insert=None, name="map.mp4", before=("Hello and welcome back to the workshop .",), **more):
    """The clip of the storyboard over ``sentence``: ``(picture, seconds it shows)``."""
    texts = [*before, sentence, "And that is all we have for you here ."]
    look = spoken(texts, [row(name, "footage", shots=[shot(0, 20, None)], duration=20.0)])
    st, plan = story(tmp_path, look, **{"broll.inserts": {"map": insert} if insert else {}, **more})
    plan = st.apply_house(st.settle(plan))
    return st, plan


def pic_of(st, plan):
    doc = board.lay_out(st.look, st.units, plan, st.prof)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in st.look["files"]})
    parts = {r["id"]: r for r in edits.resolve(doc, said, {})["parts"]}
    for b in doc["beats"]:
        for s in bind._shown(b):
            at = in_time.played(parts[b["id"]]["spans"], s["start"]["t"]) if s.get("start") else 0.0
            return s, min(s["hold"], parts[b["id"]]["s"] - at), parts[b["id"]]
    raise AssertionError("no clip is shown")


def years(s, secs, seconds=20.0, run=((0, 1880), (1, 2023))):
    return [CT.year_at([list(p) for p in run], t / seconds) for t in (s["from"], s["from"] + secs)]


def test_the_storyboard_shows_the_year_that_is_said(tmp_path):
    st, plan = told(tmp_path, "Look at the map , because in the 1950s all of this was still a very cold place .", MAP)
    s, secs, _ = pic_of(st, plan)
    assert years(s, secs)[1] == 1959, "the last picture is the last year that is meant"


def test_over_words_about_now_it_shows_the_end(tmp_path):
    st, plan = told(tmp_path, "Look at the map , because this decade is the warmest one that anybody has seen .", MAP)
    s, secs, _ = pic_of(st, plan)
    assert s["from"] + secs == pytest.approx(20.0, abs=0.02) and years(s, secs)[1] == 2023


@pytest.mark.parametrize("when", ["today", "now"])
@pytest.mark.parametrize("sentence", [
    "The map shows us how warm the oceans are", "The chart tells me how much ice is left",
    "I can see how high the river is", "My children breathe cleaner air", "The sea near us is warmer",
    "The film shows how the town looks", "The video shows where the coast lies", "The channel is deeper",
    "The footage shows how little snow is left", "My garden gets more rain", "The river behind me is wider",
    "Our guests tell us how far the glacier reaches", "I wonder how many people live here",
    "Look at how hot the water is", "See how far the tide comes in", "The hills around my school are bare",
    "The red line shows us where the ice ends", "A neighbour asked me how much coal we use",
    "The episode of drought still affects the area", "This map tells us what the world looks like",
])  # fmt: skip
def test_the_subject_of_the_sentence_does_not_hide_the_present(sentence, when):
    assert [m[2] for m in named(f"{sentence} {when}.")] == [NOW]


@pytest.mark.parametrize("when", ["today", "now"])
@pytest.mark.parametrize("sentence", [
    "Join us", "Come with me", "Thanks for joining us", "Subscribe", "Press play", "Click on the map",
    "I recorded this", "I uploaded this", "I filmed it", "I made this", "Watch the video", "Thanks for watching",
])  # fmt: skip
def test_an_invitation_or_a_recording_date_does_not_move_the_clip(sentence, when):
    assert not named(f"{sentence} {when}.")


def test_the_map_shows_us_the_present(tmp_path):
    st, plan = told(tmp_path, "The map shows us how warm the oceans are today .", MAP)
    s, secs, _ = pic_of(st, plan)
    assert s["from"] + secs == pytest.approx(20.0, abs=0.02)


def test_the_end_is_reached_where_the_part_is_shorter_than_the_clip_may_show(tmp_path):
    """``max_s`` 14 in a part of 5 s: starting 14 s before the end showed the middle."""
    st, plan = told(
        tmp_path, "Look at the map , because this decade is the warmest .", {**MAP, "max_s": 14.0, "cumulative": True}
    )
    s, secs, part = pic_of(st, plan)
    assert secs < 6 and s["from"] + secs == pytest.approx(20.0, abs=0.02)


def test_a_clip_the_storyboard_chose_by_itself_fits_too(tmp_path):
    st, plan = told(tmp_path, "In this decade it is warmer than in any other that we know .", name="warming_1880-2023.mp4")
    part = next(g for g in board.group(st.by_n, plan) if any("decade" in st.by_n[n]["text"] for n in g))
    assert st.set_picture(plan, part, next(iter(st.options())), "", "", st.options(), st.source())
    s, secs, _ = pic_of(st, plan)
    assert s["from"] + secs == pytest.approx(20.0, abs=0.02) and "layout" not in s


def test_a_counter_found_in_the_picture_counts_like_the_profiles_years(tmp_path):
    st, plan = told(
        tmp_path, "Look at the map , because this decade is the warmest .", {k: v for k, v in MAP.items() if k != "years"}
    )
    assert pic_of(st, plan)[0]["from"] == 0.0
    st.look["counter"] = lambda name: [[0.0, 1880], [1.0, 2023]]
    s, secs, _ = pic_of(st, plan)
    assert s["from"] + secs == pytest.approx(20.0, abs=0.02)


def test_other_clips_stay_where_they_were(tmp_path):
    for insert, text in (
        (MAP, "Look at the map and the many places on it ."),
        ({**MAP, "years": []}, "Look at the map of today ."),
    ):
        st, plan = told(tmp_path, text, insert)
        assert pic_of(st, plan)[0]["from"] == 0.0


def test_without_a_storyboard_the_words_choose_the_part_too():
    from .test_broll import DATA, _one

    ins = {**DATA, "max_s": 8.0, "years": [1880, 2023]}
    sp = _one(ins, "the warming of this decade is clear . " + " ".join(["x"] * 30) + " .")
    assert sp["clip_f1"] == 900 and sp["clip_f0"] == 900 - (sp["f1"] - sp["f0"]) and sp["window"]["mode"] == "end"
    then = _one(ins, "unlike today the warming in 1950 was small . " + " ".join(["x"] * 30) + " .")
    assert then["clip_f1"] - then["clip_f0"] == then["f1"] - then["f0"] and then["clip_f1"] == round((1950 - 1880) / 143 * 900)
    before = _one(ins, "today we see warming . " + " ".join(["x"] * 30) + " .")
    assert before["window"]["mode"] == "end", "said earlier in the same sentence"


# ------------------------------------------------------------------------------------------- what the profile says of a clip
def test_the_least_time_setting_of_the_profile_is_kept(tmp_path):
    text = "All of this we can read very well and quite easily from the map here ."
    st, plan = told(tmp_path, text, {**MAP, "years": []})
    late, short, _ = pic_of(st, plan)
    assert short < 3.0
    st, plan = told(tmp_path, text, {**MAP, "years": [], "min_s": 3.0})
    s, secs, part = pic_of(st, plan)
    assert secs >= 3.0 and s["start"]["t"] < late["start"]["t"] and part["t0"] <= s["start"]["t"]


def both(tmp_path, one=None, two=None, dur=20.0):
    """Two clips of the profile on one part, on "the ice" and "sea": what each shows, ``[(file, start, seconds)]``."""
    clips = [row(n, "footage", shots=[shot(0, dur, None)], duration=dur) for n in ("a.mp4", "b.mp4")]
    first = "Hello and welcome back to the workshop where we look at some more of the old maps ."
    look = spoken([first, "Look at all of the ice up here in the north and then at the sea .", "And that is it ."], clips)
    ins = {
        "a": {"file": "a.mp4", "phrases": ["the ice"], **(one or {})},
        "b": {"file": "b.mp4", "phrases": ["sea"], **(two or {})},
    }
    st, plan = story(tmp_path, look, **{"broll.inserts": ins})
    doc = board.lay_out(st.look, st.units, st.apply_house(st.settle(plan)), st.prof)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in st.look["files"]})
    parts = {r["id"]: r for r in edits.resolve(doc, said, {})["parts"]}
    (b,) = [b for b in doc["beats"] if bind._shown(b)]
    pics = [{"file": p["file"], "at": p["at"] - parts[b["id"]]["from"], "s": p["seconds"], "word": p["word"]}
            for p in steer._laid(b, parts[b["id"]], {}, False)]  # fmt: skip
    return pics, parts[b["id"]]["s"], (doc, said, b)


def test_the_least_time_of_a_clip_leaves_the_picture_before_it_its_own(tmp_path):
    (a, b), _, _ = both(tmp_path / "0")
    assert a["s"] > 3.0 > b["s"], "as they are said"
    usual = B.DEFAULTS["min_on_screen_s"]
    (a1, b1), whole, _ = both(tmp_path / "1", two={"min_s": 4.0})
    assert usual <= a1["s"] <= a["s"] and b1["s"] >= b["s"], "the first keeps the usual least time"
    (a2, b2), _, _ = both(tmp_path / "2", one={"min_s": 3.0}, two={"min_s": 3.0})
    assert a2["s"] >= 3.0 and b2["s"] >= b["s"], "the first keeps its own"
    (a3, _), _, _ = both(tmp_path / "3", one={"max_s": 1.0}, two={"min_s": 3.0})
    assert a3["s"] == pytest.approx(1.0), "one that shows shorter by itself needs no more"


def test_a_clip_whose_neighbour_comes_in_earlier_still_shows_the_years_that_fit(tmp_path, monkeypatch):
    """Where each picture comes in is settled first: "today" is said over a clip that now ends sooner."""
    real = spoken
    monkeypatch.setitem(globals(), "spoken", lambda t, c: real([t[0], t[1].replace("up here", "up here today"), t[2]], c))
    (a, _), _, (_, _, b) = both(tmp_path, one={"years": [1880, 2023]}, two={"min_s": 4.0})
    assert b["seen"]["from"] + a["s"] == pytest.approx(20.0, abs=0.02)


def test_the_least_time_of_a_clip_is_no_longer_than_the_clip(tmp_path):
    ((pic,), whole, _) = both(tmp_path, one={"phrases": ["nobody says this"]}, two={"min_s": 5.0}, dur=3.0)
    assert pic["s"] == pytest.approx(3.0, abs=0.02) and pic["at"] + 3.0 <= whole + 0.01
    own = both(tmp_path / "x", one={"phrases": ["nobody says this"]}, dur=3.0)[0][0]
    assert pic["at"] < own["at"] < pic["at"] + pic["s"], "it still shows when its own word is said"


def test_a_clip_that_comes_earlier_stays_until_its_word():
    row_ = {"spans": [[0.0, 10.0]], "s": 10.0}
    s = {"start": {"word": "map", "t": 9.0}, "hold": 3.0}
    in_time.earlier(s, 3.0, row_, [["all", 0.5, 0.8], ["is", 4.0, 4.6], ["map", 9.0, 9.4]])
    assert s["start"]["t"] == 4.0 and s["start"]["t"] + s["hold"] > 9.0
    s = {"start": {"word": "map", "t": 9.0}, "hold": 3.0}
    in_time.earlier(s, 3.0, row_, [["all", 0.5, 0.8], ["is", 4.0, 4.6], ["map", 9.0, 9.4]], clip_s=3.0)
    assert s["start"]["t"] == 9.0, "the clip is too short to reach it"


def test_two_inserts_with_one_phrase_do_not_lock_a_part(tmp_path):
    (pic,), _, (doc, said, b) = both(tmp_path, one={"phrases": ["the ice"]}, two={"phrases": ["the ice"]})
    assert pic["file"] == "a.mp4"
    edits.check(doc, said, {"set": [{"entry": f"beats/{b['id']}/seen", **{"to": offers.laid(offers.pictures(b))}}]})


def test_an_earlier_word_is_one_that_is_heard():
    row_ = {"spans": [[0.0, 2.0], [4.0, 8.0]], "s": 6.0}
    s = {"start": {"word": "map", "t": 7.0}, "hold": 1.0}
    in_time.earlier(s, 3.0, row_, [["all", 0.5, 0.8], ["is", 4.4, 4.6], ["map", 7.0, 7.4]], None)
    assert s["start"] == {"word": "is", "t": 4.4}


def test_a_title_in_front_of_a_map_does_not_hide_its_end(tmp_path):
    st, plan = told(tmp_path, "In this decade it is warmer than in any other that we know .", name="warming_1880-2023.mp4")
    st.look["files"][1]["shots"] = [shot(0, 5, None), shot(5, 20, None)]
    board.number_shots(st.look)
    part = next(g for g in board.group(st.by_n, plan) if any("decade" in st.by_n[n]["text"] for n in g))
    st.set_picture(plan, part, next(iter(st.options())), "", "", st.options(), st.source())
    s, secs, _ = pic_of(st, plan)
    assert s["from"] + secs == pytest.approx(20.0, abs=0.02)


def test_a_clip_that_could_not_be_read_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(in_time, "_reader", lambda: lambda im: [])
    assert (
        in_time.counter(tmp_path / "gone.mp4", tmp_path / "look", 10.0) == [] and in_time.kept_counter(tmp_path / "look") is None
    )


def test_long_words_without_full_stops_stay_small():
    words = [{"w": "1950" if k % 40 == 0 else "word", "t0": k * 0.4, "t1": k * 0.4 + 0.3} for k in range(9000)]
    beats = [{"id": f"b{k}", "at": {"file": "a", "t0": k * 9.0, "t1": k * 9.0 + 9}, "heard": {"trims": []}} for k in range(400)]
    said = edits.words_of({"beats": beats, "left_out": []}, {"a": words})
    assert max(len(p.get("times", [])) for p in said.values()) <= 3


def test_the_part_and_layout_settings_of_the_profile_are_kept(tmp_path):
    st, plan = told(tmp_path, "Look at the map , because this decade is the warmest .", {**MAP, "at_s": 7.5, "layout": "screen"})
    s, _, _ = pic_of(st, plan)
    assert s["from"] == 7.5 and s["layout"] == "screen"


def test_the_first_second_of_a_clip_can_be_asked_for(tmp_path):
    st, plan = told(tmp_path, "Look at the map , because this decade is the warmest .", {**MAP, "at_s": 0.0})
    assert pic_of(st, plan)[0]["from"] == 0.0


def spans_of(s, inserts, start=0.0, hold=2.0, frames=600):
    one = {**shows("map.mp4", at=1.0, hold=hold, start=start), "word": "the map", **s}
    mine = lambda x: B.insert_for(inserts, x["file"], x.get("word", ""), x.get("insert", ""))  # noqa: E731
    return follow.pictures(
        [ask(one)], clock((0.0, 5.0)), {"map.mp4": frames}, [], [], layout="screen+cam", floor_s=2.5, settings=mine
    )


def test_an_old_approval_keeps_the_transition_and_other_settings_of_the_profile():
    ins = {"map": {**MAP, "layout": "screen", "transition_s": 0.6, "min_s": 1.0}}
    (sp,), odd = spans_of({}, ins)  # an old approval: nothing was written down about the speaker
    assert not odd and (sp["layout"], sp["transition_s"], sp["kind"], sp["ease"]) == ("screen", 0.6, "data", "smooth")
    long = {"map": {**ins["map"], "min_s": 3.0}}
    assert [spans_of({}, x, hold=4.0)[0][0]["min_on_screen_s"] for x in (ins, long)] == [2.5, 3.0]
    assert spans_of({"layout": "screen+cam"}, ins)[0][0]["layout"] == "screen+cam", (
        "what was decided on the storyboard comes first"
    )
    two = {**ins, "other": {"file": "map.mp4", "phrases": ["the ice"], "layout": "screen+cam", "kind": "footage"}}
    assert spans_of({"word": "and", "insert": "other"}, two)[0][0]["kind"] == "footage", "it came in earlier, on another word"
    assert spans_of({"word": "the ice"}, two)[0][0]["layout"] == "screen+cam", "two inserts of one file: the one that is said"


PICKS = json.loads((Path(__file__).parent / "data/clip-inserts.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", PICKS, ids=[c["name"] for c in PICKS])
def test_the_page_and_the_build_ask_the_same_insert(case):
    inserts = {k: {**v, "at_s": float(n)} for n, (k, v) in enumerate(case["inserts"].items())}
    raw = B.insert_for(inserts, case["file"], case["word"], case["insert"])
    assert raw == (inserts[case["is"]] if case["is"] else None)
    prof = SimpleNamespace(get=lambda k, d=None: {"broll.inserts": inserts, "broll.enabled": True}.get(k, d))
    row_ = {"file": case["file"], **in_time.ways(case["file"], prof)}
    pic = {"file": case["file"], "start": {"word": case["word"], "t": 1.0}, "insert": case["insert"]}
    assert in_time.fit_of(pic, row_).get("at_s") == (raw or {}).get("at_s")
    assert ("fits" in row_) == (len(B.inserts_of(inserts, case["file"])) > 1)


def test_a_clip_of_the_storyboard_keeps_the_default():
    (sp,), _ = spans_of({}, {"other": {"file": "chart*", "phrases": ["the map"], "layout": "screen"}})
    assert (sp["layout"], sp["transition_s"], sp["kind"]) == ("screen+cam", None, "footage")


def test_a_clip_that_ends_with_its_file_never_runs_out():
    """The full words make the part a few tenths longer than the storyboard thought: it starts that much earlier."""
    (sp,), odd = spans_of({}, {}, start=16.2, hold=3.8)
    assert sp["f1"] - sp["f0"] == 120 and sp["clip_f0"] == 480 and not odd
    want = {"from": 16.2, "still": False}
    assert check._starts(sp, want, 30.0) == pytest.approx(16.0)
    assert check._starts({**sp, "clip_f0": 300}, want, 30.0) == 16.2, "another part of the clip is no such thing"


def test_the_ask_carries_the_word_and_what_was_decided():
    from .test_storyboard_bind import ING, approved, full, part, script

    spec, at = script(["look at the map"])
    pic = {
        "kind": "clip",
        "file": "map.mp4",
        "from": 0.0,
        "hold": 1.0,
        "layout": "screen",
        "insert": "near",
        "start": {"word": "the", "t": spec[2][1]},
    }
    p = part(1, *at[0], words=spec, seen={**pic, "otherwise": {"kind": "speaker"}})
    doc = approved([p], spec)
    rows = bind.pins_of(doc, bind.fit(doc, full(spec), ING), ING)["broll"]
    assert rows[1]["shows"][0]["word"] == "the"
    assert rows[1]["shows"][0]["layout"] == "screen"
    assert rows[1]["shows"][0]["insert"] == "near", "of two inserts of one file the one it was chosen by"


@needs_ffmpeg
@pytest.mark.parametrize("layout", ["screen", "screen+cam"])
def test_the_finished_film_shows_the_clip_without_the_speaker(tmp_path, layout):
    """The profile says ``layout = "screen"``, the storyboard is approved: the clip has the whole frame. With the other
    setting the speaker (blue) stands over the red clip, as before."""
    from .test_broll_stage import _frames, _run, _take

    folder = _take(tmp_path, layout=layout)
    sets = ("camoverlay.enabled=true", "camoverlay.style=rounded")
    out = _run(tmp_path, folder, *sets, "cut.max_pause=5")
    ctx = _ctx_of(out, folder, tmp_path)
    ctx.profile.values.update({"camoverlay.enabled": True, "camoverlay.style": "rounded"})
    pins.write(
        ctx.work, {"broll": [{"key": "only", "id": ""}, ask(shows("screen-map.mp4", at=3.0, hold=1.9), spans=((2.0, 6.0),))]}
    )
    for name in ("broll", "camoverlay", "render"):
        assert run_stage(ctx, load_stages()[name]), name
    (sp,) = read_artifact(ctx.w("broll.json"), "broll")["spans"]
    frame = _frames(out / "out" / "master.mp4")[(sp["f0"] + sp["f1"]) // 2]
    blue = float(np.mean((frame[..., 2] > 180) & (frame[..., 0] < 80)))
    assert sp["layout"] == layout and (blue == 0.0 if layout == "screen" else blue > 0.02)


@needs_ffmpeg
def test_the_film_plays_the_end_of_the_clip(tmp_path):
    """A clip that turns from red to green: over "this decade" the finished film ends on green."""
    from .test_broll_stage import _ff, _frames, _run, _take

    folder = _take(tmp_path)
    halves = "color=c=red:s=640x360:r=30:d=6[a];color=c=lime:s=640x360:r=30:d=2[b];[a][b]concat=n=2:v=1"
    _ff("-f", "lavfi", "-i", halves, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", folder / "screen-map.mp4")
    out = _run(tmp_path, folder, "cut.max_pause=5")
    ctx = _ctx_of(out, folder, tmp_path)
    start = CT.fit(8.0, 2.0, [[0, 1880], [1, 2023]], [(NOW, NOW)])
    pins.write(
        ctx.work,
        {"broll": [{"key": "only", "id": ""}, ask(shows("screen-map.mp4", at=3.0, hold=2.0, start=start), spans=((2.0, 5.2),))]},
    )
    for name in ("broll", "render"):
        assert run_stage(ctx, load_stages()[name]), name
    (sp,) = read_artifact(ctx.w("broll.json"), "broll")["spans"]
    assert sp["clip_f0"] + sp["f1"] - sp["f0"] == 240, "the last picture is the clip's last"
    mid = _frames(out / "out" / "master.mp4")[sp["f1"] - 10].reshape(-1, 3).mean(0)
    assert mid[1] > 180 and mid[0] < 80


@needs_ffmpeg
def test_from_the_words_to_the_finished_film(tmp_path, capsys, monkeypatch):
    """The whole way: a project whose words say "today", a map of the profile that runs from 1880 to 2023 (red, then lime for
    its last years) with ``layout = "screen"``, a storyboard, its approval and the film."""
    from rushes.cli import main

    from .test_broll_stage import _ff, _frames, _run, _take

    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    folder = _take(tmp_path)
    spec = json.loads((folder / "transcript.json").read_text())
    for k, w in {6: "the", 7: "map", 10: "today", 14: "warm."}.items():
        spec["words"][k]["w"] = w
    (folder / "transcript.json").write_text(json.dumps(spec))
    (folder / "screen-map.mp4").unlink()
    (clips := tmp_path / "clips").mkdir()
    halves = "color=c=red:s=640x360:r=30:d=6[a];color=c=lime:s=640x360:r=30:d=4[b];[a][b]concat=n=2:v=1"
    _ff("-f", "lavfi", "-i", halves, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clips / "map.mp4")
    toml = tmp_path / "br.toml"
    head = toml.read_text().split("[broll.inserts.map]")[0]
    toml.write_text(
        head
        + 'library = "../clips"\n[broll.inserts.map]\nfile = "map.mp4"\nphrases = ["the map"]\nyears = [1880, 2023]\nmax_s = 3.0\nmin_s = 1.0\n'
        'layout = "screen"\ntransition_s = 0\n[camoverlay]\nenabled = true\nstyle = "rounded"\n[captions]\nburn = false\n'
        "[thumbnails]\ncount = 0\n[retakes]\nenabled = false\n"
    )
    prof = ["--profile", str(toml), "--out", str(tmp_path / "out"), "--json"]
    assert main(["storyboard", "make", str(folder), *prof, "--sketch"]) == 0
    doc = json.loads((tmp_path / "out/work/storyboard/proposal.json").read_text())
    (pic,) = [s for b in doc["beats"] for s in bind._shown(b)]
    assert pic["layout"] == "screen" and pic["from"] + pic["hold"] == pytest.approx(10.0, abs=0.02)
    assert main(["storyboard", "approve", str(folder), *prof]) == 0
    capsys.readouterr()
    out = _run(tmp_path, folder, "review.storyboard=ask")
    (sp,) = read_artifact(out / "work/broll.json", "broll")["spans"]
    assert (sp["layout"], sp["transition_s"], sp["fade"], sp["joins"]) == ("screen", 0.0, 0.0, {"in": "cut", "out": "cut"})
    film = _frames(out / "out/master.mp4")
    shown = film[sp["f0"] + 1 : sp["f1"] - 1]
    lime = (shown[..., 1] > 180) & (shown[..., 0] < 80) & (shown[..., 2] < 80)
    assert lime.mean() > 0.99, "only the last years of the map, over the whole frame, without the speaker"


@needs_ffmpeg
def test_focus_and_screen_of_the_profile_reach_the_picture(tmp_path):
    from .test_broll_stage import _run, _take

    folder = _take(tmp_path, extra='screen = "tilt"\nfocus = [0, 0, 320, 180]')
    out = _run(tmp_path, folder, "cut.max_pause=5")
    ctx = _ctx_of(out, folder, tmp_path)
    pins.write(
        ctx.work, {"broll": [{"key": "only", "id": ""}, ask(shows("screen-map.mp4", at=3.0, hold=1.9), spans=((2.0, 6.0),))]}
    )
    assert run_stage(ctx, load_stages()["broll"])
    (sp,) = read_artifact(ctx.w("broll.json"), "broll")["spans"]
    assert sp["picture"]["screen"]["mode"] == "tilt" and sp["picture"]["focus"]["source"]


@needs_ffmpeg
def test_every_picture_of_the_storyboard_keeps_its_own_insert(tmp_path):
    """Two inserts of one file, and a file of the storyboard's own: the speaker, the focus and the entry of each."""
    from .test_broll_stage import _run, _take

    folder = _take(tmp_path, layout="screen", extra='screen = "tilt"\nfocus = [0, 0, 320, 180]')
    toml = tmp_path / "br.toml"
    toml.write_text(toml.read_text() + '\n[broll.inserts.near]\nfile = "screen-map*"\nphrases = ["w12"]\nlayout = "screen+cam"\n')
    (folder / "own.mp4").write_bytes((folder / "screen-map.mp4").read_bytes())
    out = _run(tmp_path, folder, "cut.max_pause=5")
    ctx = _ctx_of(out, folder, tmp_path)
    three = [
        {**shows("screen-map.mp4", at=2.2, hold=1.2), "word": "warming"},
        {**shows("screen-map.mp4", at=5.0, hold=1.2), "word": "and", "insert": "near"},  # it came in on another word
        shows("own.mp4", at=6.6, hold=1.2),
    ]
    pins.write(ctx.work, {"broll": [{"key": "only", "id": ""}, ask(*three, spans=((2.0, 8.0),))]})
    assert run_stage(ctx, load_stages()["broll"])
    doc = read_artifact(ctx.w("broll.json"), "broll")
    look = [(sp["layout"], (sp["picture"].get("screen") or {}).get("mode"), "focus" in sp["picture"]) for sp in doc["spans"]]
    assert look == [("screen", "tilt", True), ("screen+cam", None, False), ("screen+cam", None, False)]


@needs_ffmpeg
def test_the_years_in_a_picture_are_looked_for_once(tmp_path, monkeypatch):
    """A clip that gets brighter, and a reader that reads the brightness as a year."""
    from .test_broll_stage import _ff

    clip, look = tmp_path / "clip.mp4", tmp_path / "look"
    _ff("-f", "lavfi", "-i", "color=c=black:s=320x180:r=30:d=4,geq=lum='20+50*T':cb=128:cr=128", "-pix_fmt", "yuv420p", clip)
    reads = []

    def read(im):
        reads.append(1)
        return ["Global map", str(1880 + round(float(np.asarray(im).mean()) / 2))]

    monkeypatch.setattr(in_time, "_reader", lambda: read)
    run = in_time.counter(clip, look, 4.0)
    assert run[0][0] == 0.0 and run[-1][0] == 1.0 and run[-1][1] - run[0][1] > 50 and len(reads) == CT.READS
    assert in_time.counter(clip, look, 4.0) == run == in_time.kept_counter(look) and len(reads) == CT.READS
    monkeypatch.setattr(in_time, "_reader", lambda: lambda im: ["no year"])
    assert in_time.counter(clip, tmp_path / "other", 4.0) == [] == in_time.kept_counter(tmp_path / "other")


def test_the_maker_and_the_page_use_the_years_in_the_picture(tmp_path, monkeypatch):
    run = [[0.0, 1880], [1.0, 2023]]
    (tmp_path / "map.mp4").write_bytes(b"x")
    monkeypatch.setattr(
        "rushes.storyboard.read.look_at_file", lambda p, *a: {"kind": "video", "dir": str(tmp_path / "look"), "duration": 9.0}
    )
    asked = []
    monkeypatch.setattr(in_time, "counter", lambda path, folder, s: asked.append(path.name) or run)
    me = SimpleNamespace(reader=SimpleNamespace(take=tmp_path, root=tmp_path))
    of = propose.Maker._counter(me, {"files": [], "library": [{"name": "map.mp4", "path": str(tmp_path / "map.mp4")}]})
    assert of("map.mp4") == run == of("map.mp4") and asked == ["map.mp4"]


def test_a_new_storyboard_looks_for_the_years_in_the_picture(tmp_path, monkeypatch):
    """``make`` lays the storyboard out once more with what the pictures say, also without a model."""
    from .storyboard_look import profile

    insert = {k: v for k, v in MAP.items() if k != "years"}
    clip = row("map.mp4", "footage", shots=[shot(0, 20, None)], duration=20.0)
    look = spoken(["Hello and welcome back to the workshop .", "Look at the map , because this decade is the warmest ."], [clip])
    m = propose.Maker(tmp_path, profile(**{"broll.inserts": {"map": insert}}), tmp_path / "run", lambda *a, **k: None, 1)
    monkeypatch.setattr("rushes.storyboard.read.give_roles", lambda rows: None)
    monkeypatch.setattr(propose, "library", lambda ctx: [])
    monkeypatch.setattr(m, "_counter", lambda look: lambda name: [[0.0, 1880], [1.0, 2023]])
    m.reader.read = lambda on_words=None: {"files": look["files"], "seconds": {}}
    m.reader.seconds["read"] = 1.0
    doc = m.make(model=False)
    (pic,) = [s for b in doc["beats"] for s in bind._shown(b)]
    assert pic["from"] + pic["hold"] == pytest.approx(20.0, abs=0.02)


def test_the_pages_files_know_the_years_in_the_picture(take):  # noqa: F811
    from rushes.serve.storyboard import Boards

    (folder,) = (d for d in (take / "_rushes/.look").iterdir() if d.is_dir())
    (folder / in_time.COUNTER).write_text('{"run": [[0.0, 1880], [1.0, 2023]]}')
    boards = Boards()
    files = boards.files(take, "talking-head")
    assert boards.pictures(take, take / "_rushes/talking-head", None, files)[0]["fit"] == {
        "run": [[0.0, 1880], [1.0, 2023]],
        "read": True,
    }


def test_the_check_of_the_film_knows_whether_the_speaker_was_approved():
    want = {**shows("map.mp4", at=1.0), "layout": "screen"}
    clk = clock((0.0, 5.0))
    (sp,), _ = follow.pictures([ask(want)], clk, {"map.mp4": 600}, [], [], layout="screen+cam", floor_s=2.5)
    look = SimpleNamespace(docs={"broll": {"spans": [sp]}}, clock=clk, at=clk.stretches, _shown=lambda a, mine: "")
    assert check._Look._broll(look, ask(want), "followed") == ""
    sp["layout"] = "screen+cam"
    assert "the speaker is over map.mp4" in check._Look._broll(look, ask(want), "followed")


# ------------------------------------------------------------------------------------------------ to see and to change
pytest.importorskip("starlette")
from rushes.serve.storyboard import Boards  # noqa: E402
from rushes.serve.storyboard import edit as serve_edit  # noqa: E402

from .test_serve_storyboard import A, take  # noqa: E402, F401 - the fixture
from .test_storyboard_offers import it  # noqa: E402, F401 - the fixture


@pytest.fixture
def dated(it, monkeypatch):  # noqa: F811
    """The harbour storyboard whose first part says "this decade" at 4.4 s, and a map of the style."""
    monkeypatch.setattr("rushes.serve.storyboard.speaker_over", lambda *a: True)
    real = edits.words_of

    def words_of(*given):
        out = real(*given)
        out[A]["times"] = [[4.4, 2.0, 5.5, NOW, NOW]]
        return out

    monkeypatch.setattr(edits, "words_of", words_of)
    it.style(map={"file": "map.mp4", "phrases": ["the harbour"], "years": [1880, 2023], "max_s": 2.0, "layout": "screen"})
    it.view = lambda: steer.view(it.take, it.run, it.prof)
    it.first = lambda: it.view()["parts"][0]["pictures"][0]
    return it


def test_the_view_says_which_part_shows_first_and_last(dated):
    (offer,) = dated.page()["offers"]
    dated.do({"do": "take_offer", "offer": offer["id"]})
    got = dated.first()
    assert (
        offers.pictures({"seen": edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"] | {"more": []}})[0]["layout"]
        == "screen"
    )
    assert got["to"] == pytest.approx(9.0) and got["years"][1] == 2023 and got["speaker"] is False
    assert "to 9.0 of the clip" in steer.text_of(dated.view()) and "without the speaker" in steer.text_of(dated.view())
    row_ = next(p for p in dated.page()["pictures"] if p["file"] == "map.mp4")
    assert row_["fit"] == {"run": [[0.0, 1880], [1.0, 2023]], "layout": "screen"}


def test_whether_the_speaker_stays_is_changed_on_the_storyboard(dated):
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "word": "harbour", "seconds": 1.0})
    assert dated.first()["speaker"] is False, "as the profile has it"
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    assert dated.first()["speaker"] is True and dated.first()["to"] == pytest.approx(9.0)
    dated.do({"do": "picture", "part": 1, "which": 1, "seconds": 0.8})
    assert dated.first()["speaker"] is True, "another change of the picture keeps it"
    part = approve.approve(dated.take, dated.run, "talking-head")["parts"][0]
    assert part["seen"]["layout"] == "screen+cam"
    dated.do({"do": "picture", "part": 1, "which": 1, "file": "boat.mp4"})
    assert "layout" not in offers.pictures({"seen": edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"] | {"more": []}})[0]


def test_two_inserts_of_one_file_are_two_answers(dated):
    """The page, the view and the build say the same about the speaker and the part of the clip, picture by picture."""
    one = {"file": "map.mp4", "phrases": ["nobody says this"], "years": [1880, 2023], "layout": "screen"}
    two = {"file": "map.mp4", "phrases": ["the harbour"], "layout": "screen+cam", "at_s": 2.0}
    dated.style(a=one, b=two)
    words = [w[0] for w in dated.page()["words"][A]["words"]]
    at = next(k for k, w in enumerate(words) if w.lower().startswith("harbour")) - 1
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "word": " ".join(words[at : at + 2]), "seconds": 0.6})
    got = dated.first()
    assert (got["speaker"], got["from"]) == (True, 2.0) and "years" not in got
    seen = edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"]
    assert seen["insert"] == "b" and B.insert_for({"a": one, "b": two}, "map.mp4", seen["start"]["word"], "b") is two
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "seconds": 0.6})  # at the start of the part: neither is said
    got = dated.first()
    assert (got["speaker"], got["from"]) == (False, 8.4) and got["years"][1] == 2023


def test_a_picture_added_by_hand_fits_and_a_part_chosen_by_hand_stays(dated):
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "word": "harbour", "seconds": 1.0})
    assert dated.first()["from"] == 8.0
    dated.do({"do": "picture", "part": 1, "which": 1, "seconds": 0.6})
    assert dated.first()["from"] == 8.4 and dated.first()["to"] == 9.0
    dated.do({"do": "picture", "part": 1, "which": 1, "from": 3.0})
    dated.do({"do": "picture", "part": 1, "which": 1, "seconds": 1.0})
    assert dated.first()["from"] == 3.0


def ends_at(dated, k=0):
    """The last year of the picture that the view names."""
    return dated.view()["parts"][0]["pictures"][k]["years"][1]


def on_page(dated, op, *rows):
    from rushes.serve.storyboard import Boards, edit

    body = {"operations": [{"op": op, "say": "x", "set": list(rows)}]}
    return edit(Boards(), dated.take, dated.run, "talking-head", body, [])


def proposed(dated, **more):
    """The map on part 1 as Rushes proposes it: its end, over "this decade"."""
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    pic = {"kind": "clip", "file": "map.mp4", "from": 7.5, "hold": 1.5, "start": {"word": "harbour", "t": 4.0}, **more}
    doc["beats"][0]["seen"] = {**pic, "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc))
    words = dated.page()["words"][A]["words"]
    return [w[0].strip(".") for w in words], words


@pytest.mark.parametrize("by", ["command", "page"])
def test_a_shortened_part_still_shows_the_years_that_fit(dated, by):
    said, words = proposed(dated)
    assert ends_at(dated) == 2023
    if by == "command":
        dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    else:
        got = on_page(dated, "a", {"entry": f"beats/{A}/end", "to": {"t1": words[-2][2]}})
        assert len(got["operations"][-1]["set"]) == 2, "the page is told what else changed"
    first = dated.first()
    assert first["seconds"] < 1.5 and ends_at(dated) == 2023
    if by == "command":
        dated.do({"do": "picture", "part": 1, "which": 1, "seconds": 0.6})
        assert ends_at(dated) == 2023, "it was not chosen by hand"
        dated.do({"do": "whole", "part": 1})
    else:
        on_page(dated, "b", {"entry": f"beats/{A}/end", "drop": True})
        assert f"beats/{A}/seen" not in edit_log.snapshot(dated.take), "as it was proposed"
    assert ends_at(dated) == 2023


REFIT = json.loads((Path(__file__).parent / "data/clip-refit.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", REFIT["cases"], ids=[c["name"] for c in REFIT["cases"]])
def test_the_page_and_the_build_fit_a_changed_part_the_same(case):
    data = json.loads((Path(__file__).parent / "data/storyboard-edits.json").read_text(encoding="utf-8"))
    doc, said, clips = data["board"], data["words"], {r["file"]: r for r in REFIT["pictures"]}
    said[REFIT["part"]]["times"] = case.get("times") or REFIT["times"]
    if case["seen"]:
        doc["beats"][0]["seen"] = {**case["seen"], "otherwise": {"kind": "speaker"}}
    if case.get("next"):  # the part after it
        doc["beats"][1]["seen"] = {**case["next"], "otherwise": {"kind": "speaker"}}
    changes = in_time.follow(doc, case["was"], case["now"], said, lambda: clips)
    assert changes == case["changes"]
    for x in changes:
        edit_log._check_value(x["entry"], x["to"])
    entries = {**case["now"], **{x["entry"]: x["to"] for x in changes}}
    got = in_time.fitted(edits.pictured(doc, entries), entries, said)
    assert [s["from"] for s in offers.pictures(got["beats"][0])] == case["shows"]
    assert in_time.fitted(edits.pictured(got, entries), entries, said) == got, "adding up again changes nothing"


def test_a_picture_beside_it_leaves_the_years_that_fit(dated):
    said, words = proposed(dated)
    dated.do({"do": "picture", "part": 1, "file": "boat.mp4", "word": said[-2], "also": True})
    assert dated.first()["seconds"] < 1.5 and ends_at(dated) == 2023, "a second one was added"
    dated.do({"do": "no_picture", "part": 1, "which": 2})
    assert dated.first()["seconds"] == pytest.approx(1.5) and ends_at(dated) == 2023, "and taken away"
    dated.do({"do": "picture", "part": 1, "file": "boat.mp4", "word": said[-2], "also": True})
    dated.do({"do": "picture", "part": 1, "which": 2, "word": said[-3]})
    assert ends_at(dated) == 2023, "and moved"
    dated.do({"do": "picture", "part": 1, "file": "wall.mp4", "word": said[1], "also": True, "seconds": 0.5})
    dated.do({"do": "picture", "part": 1, "which": 1, "file": "map.mp4"})
    assert ends_at(dated) == 2023 == ends_at(dated, 1), "one put in the place of another counts its neighbour too"


def test_a_clip_that_nothing_chose_follows_the_words_it_is_moved_to(dated, monkeypatch):
    """Over words that name no time it plays from its start; that is no choice by hand."""
    monkeypatch.setattr(in_time.CT, "SENTENCE_S", 0.0)
    proposed(dated, **{"from": 0.0, "hold": 0.5, "start": {"word": "The", "t": 2.0}})
    assert ends_at(dated) < 1900
    dated.do({"do": "picture", "part": 1, "which": 1, "word": "harbour", "seconds": 1.0})
    assert ends_at(dated) == 2023


def test_a_part_of_a_clip_that_was_chosen_by_hand_stays_when_the_words_change(dated):
    said, _ = proposed(dated)
    dated.do({"do": "picture", "part": 1, "which": 1, "from": 3.0})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert dated.first()["from"] == 3.0
    dated.do({"do": "whole", "part": 1})
    assert dated.first()["from"] == 3.0


def test_a_second_that_is_named_with_another_change_stands(dated):
    """Also where it is the second the clip had, by the words."""
    proposed(dated)
    dated.do({"do": "picture", "part": 1, "which": 1, "from": 7.5, "seconds": 0.6})
    assert dated.first()["from"] == 7.5
    dated.do({"do": "picture", "part": 1, "file": "boat.mp4", "word": "The boat", "seconds": 0.5, "also": True})
    dated.do({"do": "picture", "part": 1, "which": 2, "from": 7.5, "seconds": 0.5})
    assert dated.view()["parts"][0]["pictures"][1]["from"] == 7.5, "of a later picture too"


def test_one_call_that_shortens_and_changes_fits_too(dated):
    said, _ = proposed(dated)
    dated.do({"do": "end_at", "part": 1, "word": said[-2]}, {"do": "picture", "part": 1, "which": 1, "seconds": 0.5})
    assert ends_at(dated) == 2023
    dated.do({"do": "proposed_picture", "part": 1})
    assert dated.first()["seconds"] > 0.5 and ends_at(dated) == 2023, "the proposal was made for the whole part"


def test_shortening_a_part_is_no_choice_of_its_pictures(dated):
    """What only followed the words is not taken for a picture chosen by hand: a longer one of the style is still offered."""
    said, _ = proposed(dated)
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    was = {"file": "map.mp4", "phrases": ["harbour"], "years": [1880, 2023], "max_s": 1.5}
    doc["made"]["style"] = {"broll.inserts": {"map": was}}
    path.write_text(json.dumps(doc))
    dated.style(map={**was, "max_s": 3.0})
    assert [o["hold"] for o in dated.page()["offers"]] == [3.0]
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert dated.first()["from"] != 7.5 and [o["hold"] for o in dated.page()["offers"]] == [3.0]


def test_a_new_process_knows_the_years_in_the_picture_of_the_styles_clip(dated):
    """The command line starts anew each time: a counter that was read before still says which years a clip runs through."""
    from rushes.cache import rush_hash
    from rushes.serve.storyboard import Boards
    from rushes.storyboard import read

    clip, rushes = dated.folder / "map.mp4", dated.take / "_rushes"
    folder = rushes / read.LOOK_DIR / f"{rush_hash(clip, rushes / 'hashes.json')[:20]}-r{read.RECIPE}"
    folder.mkdir(parents=True)
    (folder / "file.json").write_text(
        json.dumps({"name": "map.mp4", "kind": "video", "duration": 9.0, "picture_s": 9.0, "fps": 30.0})
    )
    (folder / in_time.COUNTER).write_text('{"run": [[0.0, 1880], [1.0, 2023]]}')
    dated.style(map={"file": "map.mp4", "phrases": ["the harbour"], "max_s": 2.0})
    said, _ = proposed(dated)
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert ends_at(dated) == 2023
    Boards().recall(dated.take, dated.run, None)


def test_an_old_approval_is_still_the_approved_one(dated):
    """The profile's layout reaches the page and the build without a change of the storyboard itself."""
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    pic = {"kind": "clip", "file": "map.mp4", "from": 0.0, "hold": 1.0, "start": {"word": "harbour", "t": 4.0}}
    doc["beats"][0]["seen"] = {**pic, "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc))
    dated.style()
    approve.approve(dated.take, dated.run, "talking-head")
    dated.style(map={**MAP, "layout": "screen"})
    assert dated.page()["approval"]["state"] == "approved" and dated.first()["speaker"] is False


# --------------------------------------------------------------- a clip fitted again is nobody's choice of the pictures
def newer(dated, *pics):
    """A newer storyboard with these pictures on part 1, beside the one the person works on."""
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["point"] += " Again."
    doc["beats"][0]["seen"] = {**pics[0], "more": list(pics[1:]), "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc))
    dated.page()


SECOND = "beat:bbbbbbbbbb"
MAP_PIC = {"kind": "clip", "file": "map.mp4", "from": 7.5, "hold": 1.5, "start": {"word": "harbour", "t": 4.0}}
BOAT_PIC = {"kind": "clip", "file": "boat.mp4", "from": 0.0, "hold": 1.0, "start": {"word": "The boat", "t": 2.0}}


def shorten(dated, by, said, words):
    if by == "command":
        dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    else:
        pin = {"op": "pin", "set": [{"entry": "storyboard/talking-head", "to": {"rev": dated.page()["rev"]}}]}
        cut = {"op": "cut", "say": "x", "set": [{"entry": f"beats/{A}/end", "to": {"t1": words[-2][2]}}]}
        serve_edit(Boards(), dated.take, dated.run, "talking-head", {"operations": [pin, cut]}, [])


def go_on(dated, by):
    if by == "command":
        dated.do({"do": "use_newest"})
    else:
        on_page(dated, "newest", {"entry": "storyboard/talking-head", "to": {"rev": dated.page()["newest"]}})


@pytest.mark.parametrize("by", ["command", "page"])
def test_a_newer_storyboard_shows_its_pictures_on_a_part_that_was_shortened(dated, by):
    """Nobody chose a picture there: the clip only followed the words."""
    from .test_storyboard_offers import left_out

    said, words = proposed(dated)
    shorten(dated, by, said, words)
    assert ends_at(dated) == 2023
    dated.style(
        map={"file": "map.mp4", "phrases": ["harbour"], "years": [1880, 2023], "max_s": 2.0},
        boat={"file": "boat.mp4", "phrases": ["the boat"], "max_s": 1.0},
    )
    newer(dated, BOAT_PIC, MAP_PIC)
    go_on(dated, by)
    assert [p["file"] for p in dated.view()["parts"][0]["pictures"]] == ["boat.mp4", "map.mp4"]
    assert ends_at(dated, 1) == 2023 and dated.view()["parts"][0]["shortened"]
    assert dated.page()["offers"] == [] and left_out(dated) == []


@pytest.mark.parametrize("by", ["command", "page"])
def test_a_clip_that_only_the_newer_storyboard_shows_is_fitted_too(dated, by):
    """The part was shortened before the clip was there."""
    said, words = proposed(dated, file="boat.mp4", **{"from": 0.0})
    shorten(dated, by, said, words)
    newer(dated, MAP_PIC)
    go_on(dated, by)
    assert dated.first()["file"] == "map.mp4" and dated.first()["seconds"] < 1.5 and ends_at(dated) == 2023


@pytest.mark.parametrize("by", ["command", "page"])
def test_shortening_writes_no_picture_down(dated, by):
    said, words = proposed(dated)
    shorten(dated, by, said, words)
    assert dated.first()["from"] != 7.5 and f"beats/{A}/seen" not in edit_log.snapshot(dated.take)


def test_what_rushes_wrote_with_an_edit_is_no_edit_of_its_own(dated):
    said, _ = proposed(dated)
    with pytest.raises(RushesError, match="like this already"):
        dated.do({"do": "start_at", "part": 1, "word": said[1]}, {"do": "whole", "part": 1})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    newer(dated, MAP_PIC)
    go_on(dated, "command")
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["beats"][0]["id"], doc["point"] = "beat:9999999999", "Another one."
    path.write_text(json.dumps(doc))
    dated.page()
    entries = edit_log.snapshot(dated.take) | {"storyboard/talking-head": {"rev": dated.page()["newest"]}}
    assert edits.resolve(doc, {}, entries)["lost"] == [f"beats/{A}/end"], "it does not count as one that fits no more"


def undo(dated, k):
    """The change ``k`` undone by itself, and what the history asks first."""
    op = [r for r in edit_log.load(dated.take)["operations"] if r.get("say")][k]["op"]
    return edit_history.act(dated.take, "undo", op=op, by="person")


def test_an_older_picture_change_is_undone_alone_after_shortening(dated):
    said, words = proposed(dated)
    dated.do({"do": "picture", "part": 1, "file": "boat.mp4", "word": said[-3], "also": True, "seconds": 0.5})
    assert ends_at(dated) == 2023
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert ends_at(dated) == 2023
    got = undo(dated, 0)
    assert not got.get("ask"), "the shortening changed no picture"
    (only,) = dated.view()["parts"][0]["pictures"]
    assert only["file"] == "map.mp4" and ends_at(dated) == 2023 and dated.view()["parts"][0]["shortened"]
    undo(dated, 1)
    assert dated.first()["from"] == 7.5, "as it was proposed"


def test_a_picture_change_of_an_earlier_version_is_undone_alone_too(dated):
    """Its pictures do not say who placed them; shortening the part does not write them again."""
    said, _ = proposed(dated)
    seen = offers.laid([BOAT_PIC, MAP_PIC])
    old = {"schema": edit_log.SCHEMA, "op": "old", "by": "person", "at": "2026-01-01T00:00:00Z", "say": "Added"}
    edit_log.append(dated.take, {**old, "set": [{"entry": f"beats/{A}/seen", "to": seen}]})
    for word in (said[-2], said[-3]):
        dated.do({"do": "end_at", "part": 1, "word": word})
        assert ends_at(dated, 1) == 2023 and edit_log.snapshot(dated.take)[f"beats/{A}/seen"] == seen
    assert not undo(dated, 0)["ask"]
    assert dated.first()["file"] == "map.mp4" and ends_at(dated) == 2023


def test_a_start_chosen_later_stands_before_what_an_earlier_version_did(dated):
    said, _ = proposed(dated)
    old = {"schema": edit_log.SCHEMA, "op": "old", "by": "person", "at": "2026-01-01T00:00:00Z", "say": "Added"}
    edit_log.append(dated.take, {**old, "set": [{"entry": f"beats/{A}/seen", "to": offers.laid([MAP_PIC])}]})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    dated.do({"do": "picture", "part": 1, "which": 1, "from": 7.5})
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    assert dated.first()["from"] == 7.5


def test_a_clip_that_came_to_the_style_after_the_shortening_is_fitted_too(dated):
    """The part is whole when the newer storyboard comes, and short again after an undo."""
    said, _ = proposed(dated, file="boat.mp4", **{"from": 0.0})
    own = dated.prof.get("broll.inserts")
    dated.style()
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    dated.do({"do": "whole", "part": 1})
    dated.style(**own)
    newer(dated, MAP_PIC)
    go_on(dated, "command")
    assert dated.first()["from"] == 7.5 and not undo(dated, 1)["ask"]
    assert dated.view()["parts"][0]["shortened"] and ends_at(dated) == 2023


@pytest.mark.parametrize("on", [True, False])
def test_the_page_notes_the_years_when_the_next_part_goes_and_only_where_a_clip_runs_on(dated, on, monkeypatch):
    """What fits a clip is looked up only where it is needed: a change of the order answers at once."""
    proposed(dated, **{"from": 6.44, "hold": 1.68} if on else {})
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    if on:
        more = {"kind": "clip", "file": "map.mp4", "from": 8.12, "hold": 0.88, "runs_on": True, "otherwise": {"kind": "speaker"}}
        doc["beats"][1]["seen"] = more
        path.write_text(json.dumps(doc))
        assert ends_at(dated) == 2009
    looked = []
    real = Boards.pictures
    monkeypatch.setattr(Boards, "pictures", lambda self, *a: looked.append(1) or real(self, *a))
    on_page(dated, "out", {"entry": f"beats/{SECOND}/keep", "to": {"keep": False}})
    assert bool(looked) is on and (f"beats/{A}/fit" in edit_log.snapshot(dated.take)) is on
    assert ends_at(dated) == 2023


def test_a_clip_that_goes_on_in_the_next_part_stays_placed_by_the_words(dated):
    """The view adds the quiet after the last word of a part. That is no end of the clip, and no choice of anybody."""
    proposed(dated, **{"from": 6.44, "hold": 1.68})
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    more = {"kind": "clip", "file": "map.mp4", "from": 8.12, "hold": 0.88, "runs_on": True, "otherwise": {"kind": "speaker"}}
    doc["beats"][1]["seen"] = more
    path.write_text(json.dumps(doc))
    first, then = (p["pictures"][0] for p in dated.view()["parts"][:2])
    assert first["to"] == then["from"] == 8.12 and first["at"] + first["seconds"] == pytest.approx(then["at"], abs=0.01)
    assert first["note"] == "It goes on in the next part." and "on" not in first
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    seen = edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"]
    assert seen["from"] == 6.44 and seen.get("placed") != "hand"


def test_a_clip_over_a_whole_part_goes_on_although_the_part_begins_with_quiet(dated):
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    clip = {"kind": "clip", "file": "map.mp4", "from": 1.0, "hold": 3.76, "otherwise": {"kind": "speaker"}}
    doc["beats"][1]["seen"] = clip
    doc["beats"][2]["seen"] = {**clip, "from": 4.76, "hold": 0.88, "runs_on": True}
    path.write_text(json.dumps(doc))
    first, then = (p["pictures"][0] for p in dated.view()["parts"][1:3])
    assert first["to"] == then["from"] == 4.76 and first["note"] == "It goes on in the next part."


def test_who_placed_a_clip_is_nothing_that_is_approved(dated):
    said, _ = proposed(dated)
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    pics = offers.pictures(dated.page()["board"]["beats"][0])
    assert pics[0]["placed"] == "words"
    approve.approve(dated.take, dated.run, "talking-head")
    on_page(dated, "same", {"entry": f"beats/{A}/seen", "to": offers.laid([{**pics[0], "placed": "hand"}])})
    assert dated.page()["approval"]["state"] == "approved"
    on_page(dated, "back", {"entry": f"beats/{A}/seen", "to": offers.laid(pics)})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert dated.page()["approval"]["state"] == "changed"
    dated.do({"do": "whole", "part": 1})
    assert dated.page()["approval"]["state"] == "approved"


@pytest.mark.parametrize(("start", "offered"), [(None, [3.0]), (3.0, [])])
def test_a_clip_the_words_placed_is_still_offered_longer(dated, start, offered):
    """Also after a picture came and went beside it. One whose start somebody chose is left alone."""
    was = {"file": "map.mp4", "phrases": ["harbour"], "years": [1880, 2023], "max_s": 1.5}
    said, _ = proposed(dated)
    path = dated.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["made"]["style"] = {"broll.inserts": {"map": was}}
    path.write_text(json.dumps(doc))
    dated.style(map={**was, "max_s": 3.0})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    dated.do({"do": "picture", "part": 1, "file": "boat.mp4", "word": "The boat", "seconds": 0.5, "also": True})
    dated.do({"do": "no_picture", "part": 1, "which": 1})
    if start:
        dated.do({"do": "picture", "part": 1, "which": 1, "from": start})
    assert [o["hold"] for o in dated.page()["offers"]] == offered


def test_undo_across_two_storyboards_leaves_the_years_that_fit(dated):
    """The part was shortened while another storyboard, without the clip, was shown."""
    said, _ = proposed(dated)
    dated.do({"do": "camera", "part": 1, "to": "still"})
    newer(dated, BOAT_PIC)
    go_on(dated, "command")
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert not undo(dated, 1)["ask"]
    assert dated.first()["file"] == "map.mp4" and ends_at(dated) == 2023


def test_redo_across_two_storyboards_leaves_the_years_that_fit(dated):
    said, _ = proposed(dated, file="boat.mp4", **{"from": 0.0})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    dated.do({"do": "whole", "part": 1})
    newer(dated, MAP_PIC)
    go_on(dated, "command")
    assert not undo(dated, 1)["ask"]
    assert dated.view()["parts"][0]["shortened"] and ends_at(dated) == 2023


@pytest.mark.parametrize("late", ["the page has the whole part", "the page has the shortened part"])
def test_a_page_that_is_behind_makes_no_choice_by_hand(dated, late):
    """A second window shortened the part, or made it whole; this one hides the speaker with the start it still shows."""
    said, _ = proposed(dated)
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": False})
    if late.endswith("shortened part"):
        dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    (pic,) = offers.pictures(dated.page()["board"]["beats"][0])
    dated.do({"do": "whole", "part": 1} if late.endswith("shortened part") else {"do": "end_at", "part": 1, "word": said[-2]})
    on_page(dated, "late", {"entry": f"beats/{A}/seen", "to": offers.laid([{**pic, "layout": "screen+cam"}])})
    assert ends_at(dated) == 2023 and dated.first()["speaker"] is True
    dated.do({"do": "end_at", "part": 1, "word": said[-3]})
    assert ends_at(dated) == 2023


# -------------------------------------------------------------------------- versions, late years and years that are gone
def compared(dated, first):
    from rushes.serve.history import compare

    return [d["entry"] for d in compare(dated.take, first, None, [])["differences"]]


def last_op(dated):
    return edit_log.load(dated.take)["operations"][-1]["op"]


def test_comparing_versions_names_only_what_somebody_changed(dated):
    """What fits a clip to the words is written with an edit, by Rushes. It is no difference between two versions."""
    said, words = proposed(dated)
    dated.do({"do": "camera", "part": 1, "to": "still"})
    first = last_op(dated)
    dated.do({"do": "end_at", "part": 1, "word": said[-2]}, {"do": "title", "text": "Another one"})
    assert compared(dated, first) == [f"beats/{A}/end", "title"]
    dated.do({"do": "title", "text": dated.page()["board"]["title"]})
    assert compared(dated, first) == [f"beats/{A}/end"], "the title Rushes proposed is no other one"
    dated.do({"do": "whole", "part": 1})
    assert f"beats/{A}/fit" in edit_log.snapshot(dated.take) and compared(dated, first) == []


def test_a_note_of_who_placed_a_clip_is_no_difference(dated):
    proposed(dated)
    seen = offers.laid([MAP_PIC])
    old = {"schema": edit_log.SCHEMA, "op": "old", "by": "person", "at": "2026-01-01T00:00:00Z", "say": "Added"}
    edit_log.append(dated.take, {**old, "set": [{"entry": f"beats/{A}/seen", "to": seen}]})
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": False})
    assert compared(dated, "old") == [], "the style hides the speaker already"
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    assert compared(dated, "old") == [f"beats/{A}/seen"]
    on_page(dated, "back", {"entry": f"beats/{A}/seen", "to": seen})
    assert edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"]["placed"] and compared(dated, "old") == []


def test_a_clip_that_shows_the_same_years_again_is_no_difference(dated):
    """Its start is worked out anew each time; what the last edit of its pictures wrote down is not what shows."""
    said, _ = proposed(dated)

    def speaker(op, layout):  # as the page does it: the picture as it shows now, with one thing changed
        (pic,) = offers.pictures(dated.page()["board"]["beats"][0])
        on_page(dated, op, {"entry": f"beats/{A}/seen", "to": offers.laid([{**pic, "layout": layout}])})

    speaker("a", "screen")
    first, shown = last_op(dated), dated.first()
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    speaker("b", "screen+cam")
    speaker("c", "screen")
    assert edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"]["from"] != shown["from"]
    assert compared(dated, first) == [f"beats/{A}/end"]
    dated.do({"do": "whole", "part": 1})
    assert dated.first() == shown and compared(dated, first) == []
    dated.do({"do": "picture", "part": 1, "which": 1, "from": 3.0})
    assert compared(dated, first) == [f"beats/{A}/seen"], "another part of the clip is one"
    (rows,) = edit_history.compare(edit_log.load(dated.take), first, None)
    assert rows["say"] == "A part of the video: different", "also without a storyboard to ask"


@pytest.mark.parametrize("way", ["proposal back", "added and gone", "speaker twice", "end put back", "order"])
def test_what_was_changed_and_changed_back_is_no_difference(dated, way):
    said, words = proposed(dated)
    dated.do({"do": "camera", "part": 2, "to": "still"})
    first, shown = last_op(dated), dated.view()["parts"]
    there = {
        "proposal back": [{"do": "no_picture", "part": 1}, {"do": "proposed_picture", "part": 1}],
        "added and gone": [{"do": "picture", "part": 1, "file": "boat.mp4", "word": "The boat", "seconds": 0.6, "also": True},
                           {"do": "no_picture", "part": 1, "which": 1}],
        "speaker twice": [{"do": "picture", "part": 1, "which": 1, "speaker": x} for x in (True, False)],
        "end put back": [{"do": "end_at", "part": 1, "word": w} for w in (said[-2], said[-1])],
        "order": [{"do": "move", "part": A, "after": SECOND}, {"do": "move", "part": SECOND, "after": A}],
    }[way]  # fmt: skip
    dated.do(there[0])
    assert compared(dated, first) != []
    dated.do(there[1])
    same = [{k: v for k, v in p.items() if k != "shortened"} for p in dated.view()["parts"]]
    assert same == [{k: v for k, v in p.items() if k != "shortened"} for p in shown] and compared(dated, first) == []


def test_a_shot_that_is_not_asked_for_any_more_is_a_difference(dated):
    dated.do({"do": "camera", "part": 1, "to": "still"})
    first = last_op(dated)
    assert "shot_needed" in dated.view()["parts"][1]
    dated.do({"do": "no_picture", "part": 2})
    assert "shot_needed" not in dated.view()["parts"][1] and compared(dated, first) == [f"beats/{SECOND}/seen"]


def test_a_storyboard_that_cannot_be_opened_hides_no_difference(dated):
    """Of two styles one can be asked: that says nothing about the parts of the other."""
    dated.do({"do": "camera", "part": 1, "to": "still"})
    pin = edit_log.snapshot(dated.take)["storyboard/talking-head"]
    row_ = {"schema": edit_log.SCHEMA, "by": "person", "at": "2026-01-01T00:00:00Z", "say": "x"}
    edit_log.append(dated.take, {**row_, "op": "two", "set": [{"entry": "storyboard/other", "to": pin}]})
    edit_log.append(dated.take, {**row_, "op": "gone", "set": [{"entry": "beats/beat:ffffffffff/keep", "to": {"keep": False}}]})
    assert compared(dated, "two") == ["beats/beat:ffffffffff/keep"]


class Board:
    """A storyboard that shows what ``of`` makes of the numbers of its ``order`` entries."""

    def __init__(self, of):
        self.of = of

    def state(self, entries):
        return {"x": self.of({int(k[6:]) for k in entries if k.startswith("order/")})}

    def own_note(self, entry):
        return False


@pytest.mark.parametrize(("of", "named_"), [
    (lambda there: len(there) > 2, [1, 2, 3]),  # each alone changes nothing in either version, all three together do
    (lambda there: ({1, 2} <= there, 3 in there), [1, 2, 3]),  # the second version would show less without 1 or 2
    (lambda there: 3 in there, [3]),
    (lambda there: 0, []),
])  # fmt: skip
def test_no_change_is_left_out_that_shows_something_else(of, named_):
    row_ = {"schema": edit_log.SCHEMA, "by": "person", "at": "2026-01-01T00:00:00Z", "say": "x"}
    rows = [{**row_, "op": f"o{k}", "set": [{"entry": f"order/{k}", "to": {"rank": k}}]} for k in range(4)]
    found = edit_history.compare({"start": {}, "operations": rows}, "o0", "o3", Board(of))
    assert [d["entry"] for d in found] == [f"order/{k}" for k in named_]


def test_a_picture_on_a_part_that_is_left_out_is_a_difference(dated):
    dated.do({"do": "camera", "part": 1, "to": "still"})
    first, (out,) = last_op(dated), dated.view()["left_out"]
    on_page(dated, "out", {"entry": f"beats/{out['id']}/seen", "to": offers.laid([{**BOAT_PIC, "start": None}])})
    assert compared(dated, first) == [f"beats/{out['id']}/seen"]


# ------------------------------------------------------------------- a dated clip and the next one leave no flash between them
NEXT = {"file": "boat.mp4", "phrases": ["the boat"], "max_s": 2.0}


def close_together(texts, inserts=None, seconds=20.0, **more):
    """A storyboard with a map and, shortly after it, a boat; its beats with their rows, and what the build makes of it."""
    from . import test_storyboard_no_flash as nf

    clips = [row("map.mp4", "footage", shots=[shot(0, seconds, None)], duration=seconds), nf.clip("boat.mp4", 9.0)]
    look, doc = nf.made(Path("t"), texts, inserts or {"a": {**MAP, "max_s": 1.6, **more}, "b": NEXT}, clips)
    return look, doc, nf.rows_of(look, doc), nf.built(look, doc)


def maps_of(doc):
    return [s for b in doc["beats"] for s in bind._shown(b) if s["file"] == "map.mp4"]


@pytest.mark.parametrize("gap", [0.2, 0.4, 0.5, 0.7, 0.9])
@pytest.mark.parametrize("year", [1911, 1930, 1950, 1980, 2000])
def test_shortening_a_map_keeps_the_spoken_year_when_the_gap_is_filled(gap, year):
    row_ = {"t0": 0.0, "t1": 9.0, "spans": [[0, 9]], "s": 9.0, "from": 0.0}
    marks = [[2.0, 0.0, 6.0, year, year]]
    boat = {"file": "boat.mp4", "kind": "clip", "hold": 2.0, "start": {"word": "boat", "t": 5.6}}
    first = {"file": "map.mp4", "kind": "clip", "hold": 4 - gap, "start": {"word": "map", "t": 1.6}}
    first["from"] = in_time.fits(row_, [first, boat], 0, CLIPS["map.mp4"], marks)
    pics = steer._laid(offers.laid([first, boat]), row_, CLIPS, False)
    steer._no_flash(pics, CLIPS)
    assert pics[0]["seconds"] == 4 and pics[0]["years"][-1] == year
    wanted = ask(shows("map.mp4", 1.6, first["hold"], first["from"]), shows("boat.mp4", 5.6), spans=((0, 9),))
    (sp, next_), _ = follow.pictures(
        [wanted], clock((0, 9)), {"map.mp4": 600, "boat.mp4": 300}, [], [], layout="screen", floor_s=0
    )
    assert sp["f1"] == next_["f0"] == 168
    assert sp["clip_f0"] == round(pics[0]["from"] * 30)
    assert sp["clip_f1"] == sp["clip_f0"] + sp["f1"] - sp["f0"]
    assert 1880 + (sp["clip_f1"] - 1) * 144 // 600 == year


def test_a_map_runs_on_to_the_next_clip_and_still_ends_with_the_year_that_is_meant():
    """Its last picture is the end of its file: it starts earlier there, instead of the next clip being left out."""
    texts = ["Look at the map because today it is so warm and the boat is out on the dry land again ."]
    look, doc, rows_, (spans, odd) = close_together(texts)
    (one,) = maps_of(doc)
    assert one["hold"] > 1.8 and one["from"] + one["hold"] == pytest.approx(20.0, abs=0.03)
    assert [s["insert"] for s in spans] == ["map.mp4", "boat.mp4"] and not odd and B.flashes(spans, 30.0) == []
    assert spans[0]["clip_f0"] + spans[0]["f1"] - spans[0]["f0"] == pytest.approx(600, abs=2)
    look, doc, _, _ = close_together([texts[0].replace("today it is", "in the 1950s it was")])
    (one,) = maps_of(doc)
    assert CT.year_at([[0, 1880], [1, 2023]], (one["from"] + one["hold"]) / 20) == 1959


ACROSS = ["We begin with a few words about how all this was found and look at the map of today .", "And then the boat lies on the land , a long way from the water and from the town ."]  # fmt: skip


def test_a_map_ends_with_its_part_where_the_next_clip_starts_with_its_own():
    """Too little of the next part would be left for it."""
    look, doc, _, (spans, odd) = close_together([ACROSS[0], ACROSS[1].replace("And then", "And")])
    (one,) = maps_of(doc)
    assert "start" not in doc["beats"][-1]["seen"] and not odd and B.flashes(spans, 30.0) == []
    assert one["from"] + one["hold"] == pytest.approx(20.0, abs=0.03)


def test_a_map_that_runs_on_into_the_next_part_never_jumps():
    """Also after its part was shortened: it ends there where it goes on in the next one, with the speaker as before."""
    look, doc, rows_, (spans, odd) = close_together(ACROSS, layout="screen")
    first, on = maps_of(doc)
    assert on["runs_on"] and on["layout"] == "screen" and first["from"] + first["hold"] == pytest.approx(on["from"], abs=0.02)
    assert on["from"] + on["hold"] == pytest.approx(20.0, abs=0.05) and not odd and B.flashes(spans, 30.0) == []
    k = next(k for k, b in enumerate(doc["beats"]) if first in bind._shown(b))
    beat, said = doc["beats"][k], edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    assert next(r for r in rows_ if r["id"] == beat["id"])["on"] == on["hold"]
    clips = {"map.mp4": {"file": "map.mp4", "kind": "clip", "seconds": 20.0, "fit": {"run": [[0, 1880], [1, 2023]]}}}
    now_ = {f"beats/{beat['id']}/end": {"t1": said[beat["id"]]["words"][-2][2]}}
    now_ |= {x["entry"]: x["to"] for x in in_time.follow(doc, {}, now_, said, lambda: clips)}
    shown = in_time.fitted(edits.pictured(doc, now_), now_, said)
    row_ = next(r for r in edits.resolve(shown, said, now_)["parts"] if r["id"] == beat["id"])
    (short,) = bind._shown(shown["beats"][k])
    assert short["from"] > first["from"] + 0.2, "less of it is shown"
    assert short["from"] + in_time.over(row_, [short], 0, 20.0)[2] == pytest.approx(on["from"], abs=0.03)


CLIPS = {"map.mp4": {"file": "map.mp4", "kind": "clip", "seconds": 20.0, "fit": {"run": [[0, 1880], [1, 2023]]}}}


def after(doc, said, *steps):
    """The storyboard after these edits, one after the other, with what Rushes writes down besides; and its entries."""
    was = {}
    for step in steps:
        now_ = {k: v for k, v in {**was, **step}.items() if v is not None}
        now_ |= {x["entry"]: x["to"] for x in in_time.follow(doc, was, now_, said, lambda: CLIPS)}
        for k, v in now_.items():
            edit_log._check_value(k, v)
        was = now_
    return in_time.fitted(edits.pictured(doc, was), was, said), was


def stretches(doc, said, entries):
    """[from, to] of every showing of the map, as the parts play now."""
    out, beats = [], {b["id"]: b for b in doc["beats"]}
    for r in (r for r in edits.resolve(doc, said, entries)["parts"] if r["keep"] and r["id"] in beats):
        shown = bind._shown(beats[r["id"]])
        for i, s in enumerate(shown):
            if s["file"] == "map.mp4":
                out.append([s["from"], s["from"] + in_time.over(r, shown, i, 20.0)[2]])
    return out


@pytest.mark.parametrize(
    "what", ["left out", "moved", "no picture", "shorter", "a boat over it", "longer again", "both", "undone"]
)
def test_whatever_happens_to_the_next_part_the_map_ends_with_its_year(what):
    look, doc, _, _ = close_together(ACROSS)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    one, two = (b["id"] for b in doc["beats"][-2:])
    ws, boat = said[two]["words"], bind._shown(doc["beats"][-1])[1]
    on = {k: v for k, v in bind._shown(doc["beats"][-1])[0].items() if k not in ("more", "otherwise")}
    cut, short = {f"beats/{two}/end": {"t1": ws[2][2]}}, {f"beats/{one}/end": {"t1": said[one]["words"][-2][2]}}
    early = {**boat, "start": {"word": ws[1][0], "t": ws[1][1]}}
    steps = {
        "left out": [{f"beats/{two}/keep": {"keep": False}}],
        "moved": [{f"order/{two}": {"rank": -1.0}}],
        "no picture": [{f"beats/{two}/seen": {"seen": {"kind": "filmed"}}}],
        "shorter": [cut],
        "a boat over it": [{f"beats/{two}/seen": offers.laid([on, early])}],
        "longer again": [cut, {f"beats/{two}/end": None}],
        "both": [short, cut],
        "undone": [{f"beats/{two}/keep": {"keep": False}}, short, {f"beats/{two}/keep": None}],
    }[what]
    shown, entries = after(doc, said, *steps)
    got = [x for x in stretches(shown, said, entries) if what != "moved" or x[1] - x[0] > 0.8]
    assert got[-1][1] == pytest.approx(20.0, abs=0.06), "it ends with this year"
    for a, b in zip(got, got[1:]):
        assert a[1] == pytest.approx(b[0], abs=0.061), "and never jumps"
    again = {f"beats/{one}/end": {"t1": said[one]["words"][-2][2]}}
    shown, entries = after(doc, said, *steps, again)
    got = [x for x in stretches(shown, said, entries) if what != "moved" or x[1] - x[0] > 0.8]
    assert got[-1][1] == pytest.approx(20.0, abs=0.06), "nor is it taken for a part chosen by hand"


def test_a_part_that_an_undo_brings_back_ends_with_its_year_too():
    """It was left out first, then the next one; only the first of the two is undone."""
    look, doc, _, _ = close_together(ACROSS)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    one, two = (f"beats/{b['id']}/keep" for b in doc["beats"][-2:])
    out = {"keep": False}
    rows_, was = [], {}
    for k, key in enumerate((one, two)):
        now_ = {**was, key: out}
        more = {x["entry"]: x["to"] for x in in_time.follow(doc, was, now_, said, lambda: CLIPS)}
        op = {"schema": edit_log.SCHEMA, "op": f"o{k}", "by": "person", "at": "2026-01-01T00:00:00Z", "say": "x"}
        rows_.append({**op, "set": [{"entry": e, "to": v} for e, v in {key: out, **more}.items()]})
        was = {**now_, **more}
    entries = edit_log.add_up({}, [*rows_, {k: v for k, v in op.items() if k != "say"} | {"op": "u", "undo": "o0"}])["entries"]
    assert one not in entries and two in entries
    shown = in_time.fitted(edits.pictured(doc, entries), entries, said)
    assert stretches(shown, said, entries)[-1][1] == pytest.approx(20.0, abs=0.06)


def test_what_somebody_decides_about_the_first_half_holds_for_the_rest():
    look, doc, _, _ = close_together(ACROSS)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    one = doc["beats"][-2]["id"]
    (pic,) = offers.pictures(doc["beats"][-2])
    shown, _ = after(doc, said, {f"beats/{one}/seen": offers.laid([{**pic, "from": 2.0, "layout": "screen"}])})
    first, on = maps_of(shown)
    assert first["from"] == 2.0 and on["from"] == pytest.approx(2.0 + first["hold"], abs=0.02) and on["layout"] == "screen"


@pytest.mark.parametrize("seed", range(60))
def test_random_storyboards_with_maps_hold_both_promises(seed):
    """No flash of the speaker, no clip past its end, no jump where one runs on, and the last year is the one meant."""
    import random

    rnd = random.Random(seed)
    spots, inserts, texts, clips = 0, {}, [], []
    for _ in range(rnd.randint(2, 5)):
        words = [f"word{spots + k}x" for k in range(rnd.randint(8, 24))]
        spots += len(words)
        for w in rnd.sample(words, rnd.randint(1, 3)):
            n = f"c{len(clips)}"
            years = {"years": [1880, 2023]} if rnd.random() < 0.6 else {}
            clips.append(row(f"{n}.mp4", "footage", shots=[], duration=rnd.choice([3.0, 6.0, 20.0])))
            clips[-1]["shots"] = [shot(0, clips[-1]["duration"], None)]
            inserts[n] = {"file": f"{n}.*", "phrases": [w], "max_s": rnd.choice([0.8, 1.4, 2.4]), **years}
        words.insert(rnd.randrange(len(words)), rnd.choice(["today", "1950", "1998"]))
        texts.append(" ".join(words) + " .")
    from . import test_storyboard_no_flash as nf

    look, doc = nf.made(Path("t"), texts, inserts, clips)
    spans, _ = nf.built(look, doc)
    assert B.flashes(spans, 30.0) == []
    length, run = {c["name"]: c["duration"] for c in clips}, [[0, 1880], [1, 2023]]
    rows_ = nf.rows_of(look, doc)
    said = edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})
    before = None
    for b in doc["beats"]:
        r, shown = next(x for x in rows_ if x["id"] == b["id"]), bind._shown(b)
        for i, s in enumerate(shown):
            assert s["from"] + s["hold"] <= length[s["file"]] + 0.03
            if s.get("runs_on"):
                assert before["file"] == s["file"] and before["from"] + before["hold"] == pytest.approx(s["from"], abs=0.03)
            elif "years" in inserts[s["file"][:-4]]:
                t0, t1, secs = in_time.over(r, shown, i, length[s["file"]])
                meant = CT.meant(run, CT.heard(said[b["id"]].get("times") or [], t0, t1))
                whole = secs + (r.get("on", 0.0) if i == len(shown) - 1 else 0.0)
                if meant and s["from"] > 0:
                    last = length[s["file"]] * CT.share_at(run, meant[1])
                    assert s["from"] + whole == pytest.approx(last, abs=0.05)
            before = s


def test_which_storyboard_an_edit_was_made_on_is_no_difference(dated):
    """The first edit notes it by itself. To go on with another one is a change somebody makes."""
    dated.do({"do": "camera", "part": 1, "to": "still"})
    assert "storyboard/talking-head" in edit_log.snapshot(dated.take)
    second = last_op(dated)
    dated.do({"do": "camera", "part": 1, "to": "auto"})
    assert compared(dated, edit_history.START) == []
    newer(dated, BOAT_PIC)
    go_on(dated, "command")
    assert compared(dated, edit_history.START) == ["storyboard/talking-head"]
    rows = edit_history.compare(edit_log.load(dated.take), edit_history.START, second)
    assert [r["entry"] for r in rows] == [f"beats/{A}/camera"], "what came later says nothing about these two"


def test_a_start_that_meets_the_edges_of_the_final_check_leaves_the_years_that_fit(tmp_path):
    """The voice runs into the first sentence and out of the last: the parts move, and each map still fits what is heard."""
    st, plan = told(tmp_path, "Look at the map , because in the 1950s all of this was still a very cold place .", MAP)
    talk = st.look["files"][0]
    runs = {"starts": {"0": "runs_on"}, "ends": {str(len(talk["words"]) - 1): "runs_on"}}
    talk["edges"] = runs
    units = board.units_of(st.look, st.prof)
    new = propose.Story(st.ctx, st.look, units, lambda *a, **k: None)
    sure = new.apply_house(new.settle(propose.rules_plan(st.look, units, st.prof)))
    doc = board.lay_out(st.look, units, sure, st.prof)
    s, secs, part_ = pic_of(new, sure)
    assert [b["heard"]["text"].split()[0] for b in doc["beats"]][0] == "Look" and years(s, secs)[1] == 1959
    # the page is told where the video could not start, and shortening there leaves the years as well
    said = edits.words_of(doc, {talk["name"]: talk["words"]}, {talk["name"]: runs})
    key, at = doc["beats"][0]["id"], doc["beats"][0]["at"]
    said[key]["no_start"] = [[at["t0"], "runs_on"]]
    was, now_ = {}, {f"beats/{key}/end": {"t1": said[key]["words"][-3][2]}}
    clips = {"map.mp4": {"file": "map.mp4", "kind": "clip", "seconds": 20.0, **in_time.ways("map.mp4", st.prof)}}
    now_ |= {x["entry"]: x["to"] for x in in_time.follow(doc, was, now_, said, lambda: clips)}
    shown = in_time.fitted(edits.pictured(doc, now_), now_, said)
    got = edits.resolve(shown, said, now_)
    (pic,) = bind._shown(shown["beats"][0])
    row_ = next(r for r in got["parts"] if r["id"] == key)
    assert got["edges"][0]["side"] == "start" and got["lost"] == []
    assert years(pic, in_time.over(row_, [pic], 0, 20.0)[2])[1] == 1959


def late_years(dated):
    """The map is added while nobody read the years in its picture; then they are read."""
    without = {"file": "map.mp4", "phrases": ["the harbour"], "max_s": 2.0}
    dated.style(map=without)
    said = [w[0].strip(".") for w in dated.page()["words"][A]["words"]]
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "word": "harbour", "seconds": 1.0})
    assert dated.first()["from"] == 0.0 and "years" not in dated.first()
    dated.style(map={**without, "years": [1880, 2023]})
    return said


def test_a_clip_added_before_its_years_are_known_stays_as_the_docs_say(dated):
    """docs/stages/broll.md, "With an approved storyboard": it stays at its beginning; added again, it fits."""
    said = late_years(dated)
    assert dated.first()["from"] == 0.0 and dated.first()["years"][0] == 1880, "the page names the years it shows"
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    dated.do({"do": "picture", "part": 1, "which": 1, "seconds": 0.6})
    assert dated.first()["from"] == 0.0
    dated.do({"do": "no_picture", "part": 1})
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "word": "harbour", "seconds": 0.6})
    assert ends_at(dated) == 2023


@pytest.mark.parametrize("by", ["command", "page"])
def test_years_removed_from_a_style_no_longer_count(dated, by):
    said, words = proposed(dated)
    shorten(dated, by, said, words)
    assert dated.first()["from"] != 7.5 and ends_at(dated) == 2023
    dated.style(map={"file": "map.mp4", "phrases": ["the harbour"], "max_s": 2.0})
    if by == "command":
        dated.do({"do": "end_at", "part": 1, "word": said[-3]})
    else:
        on_page(dated, "again", {"entry": f"beats/{A}/end", "to": {"t1": words[-3][2]}})
    assert dated.first()["from"] == 7.5, "where it was proposed"
    assert edit_log.snapshot(dated.take)[f"beats/{A}/fit"]["fit"] == {"map.mp4": {"seconds": 9.0, "fit": {}}}


def test_a_clip_of_the_words_follows_them_again_when_its_years_come_back(dated):
    """Without years it stays where it was; that nobody placed it by hand is not forgotten."""
    said, _ = proposed(dated)
    own = dated.prof.get("broll.inserts")
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    dated.style(map={k: v for k, v in own["map"].items() if k != "years"})
    dated.do({"do": "end_at", "part": 1, "word": said[-2]}, {"do": "picture", "part": 1, "which": 1, "speaker": False})
    assert dated.first()["from"] == 7.5
    dated.style(**own)
    dated.do({"do": "end_at", "part": 1, "word": said[-3]})
    assert dated.first()["from"] != 7.5 and ends_at(dated) == 2023


@pytest.mark.parametrize("shorter", [False, True])
def test_a_proposed_clip_changed_while_its_years_are_gone_is_still_nobodys_choice(dated, shorter):
    """``shorter``: the part changes once more first, so that the edit knows of no years at all."""
    said, _ = proposed(dated)
    own = dated.prof.get("broll.inserts")
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    dated.style(map={k: v for k, v in own["map"].items() if k != "years"})
    if shorter:
        dated.do({"do": "camera", "part": 1, "to": "still"}, {"do": "end_at", "part": 1, "word": said[-3]})
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    assert edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"]["placed"] == "words"
    dated.style(**own)
    dated.do({"do": "end_at", "part": 1, "word": said[-4 if shorter else -3]})
    assert ends_at(dated) == 2023


def test_years_read_in_the_picture_hold_while_they_cannot_be_found(dated, monkeypatch):
    """The style's clip was copied, so nothing kept of it is found: that takes no years out of the style."""
    said, _ = proposed(dated)
    dated.style(map={"file": "map.mp4", "phrases": ["the harbour"], "max_s": 2.0})
    real, there = in_time.ways, [True]
    monkeypatch.setattr(in_time, "ways", lambda n, p, seen=None: real(n, p, [[0.0, 1880], [1.0, 2023]] if there[0] and n == "map.mp4" else seen))  # fmt: skip
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    there[0] = False
    dated.do({"do": "end_at", "part": 1, "word": said[-3]})
    assert dated.first()["to"] == 9.0
    monkeypatch.setattr(Boards, "_seconds", lambda self, p: 9.04)  # another way to measure the same clip
    dated.do({"do": "end_at", "part": 1, "word": said[-2]})
    assert dated.first()["to"] == pytest.approx(9.04, abs=0.011)
    monkeypatch.setattr(Boards, "_seconds", lambda self, p: 7.0)
    dated.do({"do": "end_at", "part": 1, "word": said[-3]})
    assert edit_log.snapshot(dated.take)[f"beats/{A}/fit"]["fit"]["map.mp4"]["fit"] == {}, "another clip by this name"


def test_a_picture_that_was_looked_at_and_has_no_years_ends_the_old_ones(dated):
    run, row_ = [[0.0, 1880], [1.0, 2023]], {"file": "map.mp4", "kind": "clip", "seconds": 9.0, "of": "this take"}
    old = {"seconds": 9.0, "fit": {"run": run, "read": True}}
    assert in_time._now(None, old, row_) == old
    assert in_time._now(None, old, {**row_, "looked": True}) == {"seconds": 9.0, "fit": {}}


def test_the_years_of_a_clip_that_has_its_light_copy_are_looked_for_too(tmp_path, monkeypatch):
    """Footage of the take has one from the start: a map that is added by hand would never get its years."""
    from rushes.storyboard import read

    asked, copied = [], []
    (tmp_path / "map.mp4").write_bytes(b"x")
    video = {"kind": "video", "picture_s": 9.0, "duration": 9.0, "dir": str(tmp_path)}
    monkeypatch.setattr(read, "look_at_file", lambda p, *a: video)
    monkeypatch.setattr(read, "light_copy", lambda r, piece, n: copied.append(piece))
    monkeypatch.setattr(in_time, "counter", lambda path, *a: asked.append(path.name) or [])
    monkeypatch.setattr("threading.Thread.start", lambda self: self.run())
    boards, files = Boards(), {"map.mp4": {"kind": "video", "light": [True]}}
    for _ in range(3):
        boards.prepare(tmp_path, tmp_path, None, {"map.mp4"}, files)
    assert (asked, copied) == (["map.mp4"], []), "once, and nothing is copied again"
    Boards().prepare(tmp_path, tmp_path, None, {"map.mp4"}, {"map.mp4": {**files["map.mp4"], "looked": True}})
    assert asked == ["map.mp4"]


def test_a_picture_that_cannot_be_shown_yet_comes_before_the_years_of_the_others(tmp_path, monkeypatch):
    from rushes.storyboard import read

    done, boards, names = [], Boards(), ("a.mp4", "b.mp4", "c.mp4", "new.mp4")
    for n in names:
        (tmp_path / n).write_bytes(n.encode())
    files = {n: {"kind": "video", "light": [True]} for n in names[:3]}
    video = {"kind": "video", "picture_s": 9.0, "duration": 9.0, "dir": str(tmp_path)}

    def look(p, *a):
        done.append(p.name)
        if p.name == "a.mp4":  # while the first is read, somebody adds one
            boards.prepare(tmp_path, tmp_path, None, set(names), files)
        return video

    monkeypatch.setattr(read, "look_at_file", look)
    monkeypatch.setattr(read, "light_copy", lambda *a: None)
    monkeypatch.setattr(in_time, "counter", lambda *a: [])
    monkeypatch.setattr("threading.Thread.start", lambda self: self.run())
    boards.prepare(tmp_path, tmp_path, None, set(names[:3]), files)
    assert done == ["a.mp4", "new.mp4", "b.mp4", "c.mp4"] and not boards._busy


def test_a_start_put_by_hand_where_the_words_had_it_is_a_difference_once_it_shows_another_part(dated):
    """The same second is written down both times, but one follows the words and the other stays."""
    proposed(dated, **{"from": 7.0, "hold": 2.0, "start": {"word": "The", "t": 2.0}})
    dated.do({"do": "picture", "part": 1, "which": 1, "speaker": True})
    dated.do({"do": "picture", "part": 1, "file": "boat.mp4", "word": "under", "also": True})
    seen = edit_log.snapshot(dated.take)[f"beats/{A}/seen"]["seen"]
    first, shown = last_op(dated), dated.first()["from"]
    assert shown != seen["from"]
    dated.do({"do": "picture", "part": 1, "which": 1, "from": seen["from"], "seconds": seen["hold"]})
    assert dated.first()["from"] != shown and compared(dated, first) == [f"beats/{A}/seen"]
    assert [d["entry"] for d in edit_history.compare(edit_log.load(dated.take), first, None)] == [f"beats/{A}/seen"]


def test_only_rushes_says_what_fits_a_clip(dated):
    said, words = proposed(dated)
    shorten(dated, "page", said, words)
    log = (dated.take / edit_log.LOG).read_bytes()
    bad = {"fit": {"map.mp4": {"seconds": 2.0, "fit": {"window": "end"}}}}
    for n, x in enumerate(({"to": bad}, {"drop": True})):
        with pytest.raises(RushesError, match="does not belong"):
            on_page(dated, f"alone{n}", {"entry": f"beats/{A}/fit", **x})
    assert (dated.take / edit_log.LOG).read_bytes() == log
    on_page(dated, "with", {"entry": f"beats/{SECOND}/fit", "to": bad}, {"entry": f"beats/{A}/fit", "to": bad}, {"entry": f"beats/{A}/end", "to": {"t1": words[-3][2]}})  # fmt: skip
    got = edit_log.snapshot(dated.take)
    assert f"beats/{SECOND}/fit" not in got and got[f"beats/{A}/fit"]["fit"]["map.mp4"]["seconds"] == 9.0
    with pytest.raises(RushesError, match="Invalid value"):
        edit_log._check_value("beats/x/fit", {"fit": {"map.mp4": {"seconds": 1e308, "fit": {"window": "end"}}}})


@pytest.mark.parametrize("by", ["command", "page"])
def test_one_file_twice_and_the_second_set_to_the_start_of_the_first(dated, by):
    """The start of the first was chosen by the words; that says nothing about the second."""
    proposed(dated, **{"from": 8.2, "hold": 0.8, "start": {"word": "The", "t": 2.0}})
    dated.do({"do": "picture", "part": 1, "file": "map.mp4", "word": "harbour", "also": True, "seconds": 0.6})
    starts = lambda: [p["from"] for p in dated.view()["parts"][0]["pictures"]]  # noqa: E731
    assert starts() == [8.2, 8.4]
    dated.do({"do": "picture", "part": 1, "which": 2, "from": 3.0})
    if by == "command":
        dated.do({"do": "picture", "part": 1, "which": 2, "from": 8.2})
    else:
        rows = offers.pictures(dated.page()["board"]["beats"][0])
        on_page(dated, "same", {"entry": f"beats/{A}/seen", "to": offers.laid([rows[0], {**rows[1], "from": 8.2}])})
    assert starts() == [8.2, 8.2]
    dated.do({"do": "camera", "part": 1, "to": "still"}, {"do": "picture", "part": 1, "which": 1, "seconds": 0.6})
    assert starts() == [8.4, 8.2], "each on its own, also after the next change"


def test_the_speaker_is_only_spoken_of_where_there_is_one(tmp_path):
    from rushes.serve.storyboard import speaker_over

    style = lambda on: SimpleNamespace(get=lambda k, d=None: on)  # noqa: E731
    assert speaker_over(tmp_path, style(True)) and not speaker_over(tmp_path, style(False)) and not speaker_over(tmp_path, None)
    (tmp_path / "work").mkdir()
    (tmp_path / "work/ingest.json").write_text('{"cam": "face.mp4"}')
    assert not speaker_over(tmp_path, style(True)), "a second camera shows them all the time"


@pytest.mark.parametrize("bad", ["cam", None, 1])
def test_a_wrong_layout_is_refused(bad):
    pic = {"kind": "clip", "file": "a.mp4", "from": 0, "hold": 1}
    edit_log._check_value("beats/x/seen", {"seen": {**pic, "layout": "screen"}})
    with pytest.raises(Exception, match="Invalid value"):
        edit_log._check_value("beats/x/seen", {"seen": {**pic, "layout": bad}})


@needs_ffmpeg
def test_the_part_that_shows_gets_its_light_copy(tmp_path, monkeypatch):
    """The end of a long clip lies after its first half minute: the page needs a copy of that part to show it."""
    from rushes.serve.storyboard import Boards
    from rushes.storyboard import read

    made = []
    take_ = tmp_path / "t"
    take_.mkdir()
    (take_ / "map.mp4").write_bytes(b"x")
    monkeypatch.setattr(
        read, "look_at_file", lambda p, *a: {"kind": "video", "picture_s": 75.0, "duration": 75.0, "dir": str(tmp_path)}
    )
    monkeypatch.setattr(read, "light_copy", lambda r, piece, n: made.append(piece[0]))
    monkeypatch.setattr(in_time, "counter", lambda *a: [])
    monkeypatch.setattr("threading.Thread.start", lambda self: self.run())
    files = {"map.mp4": {"light": [True, False, False]}}
    for _ in range(2):
        Boards().prepare(take_, tmp_path, None, {"map.mp4"}, files, {"map.mp4": {2}})
    assert made == [2, 2]
    Boards().prepare(take_, tmp_path, None, {"map.mp4"}, files, {"map.mp4": {0}})
    assert made == [2, 2]


def test_a_clip_an_older_rushes_looked_at_is_prepared_where_its_board_plays_it(tmp_path, monkeypatch):
    """Looking at it anew would start an empty folder, and the copies that are there would no longer be found."""
    from rushes.cache import rush_hash
    from rushes.storyboard import read

    clip = tmp_path / "map.mp4"
    clip.write_bytes(b"x")
    look = tmp_path / "_rushes" / read.LOOK_DIR
    own = look / f"{rush_hash(clip, tmp_path / '_rushes/hashes.json')[:20]}-r{read.EARLIER}"
    (own / "light").mkdir(parents=True)
    video = {"kind": "video", "width": 64, "height": 36, "fps": 30.0, "picture_s": 45.0, "duration": 45.0}
    (own / "file.json").write_text(json.dumps(video))
    (own / "light/000.json").write_text("{}")
    made = []
    monkeypatch.setattr(read, "light_copy", lambda r, piece, n: made.append((r["dir"], r["path"], piece[0])))
    monkeypatch.setattr(in_time, "counter", lambda *a: [])
    monkeypatch.setattr("threading.Thread.start", lambda self: self.run())
    boards = Boards()
    files = boards.files(tmp_path, "base")
    assert files["map.mp4"]["light"] == [True, False]
    boards.prepare(tmp_path, tmp_path, None, {"map.mp4"}, files, {"map.mp4": {0, 1}})
    assert made == [(str(own), str(clip), 1)] and [d.name for d in look.iterdir()] == [own.name]
    assert boards.files(tmp_path, "base")["map.mp4"]["light"][0]


def test_insert_window_keeps_a_time_hint():
    assert propose.insert_window({"at_s": 3.0, "max_s": 4.0}, 20.0) == (3.0, 4.0)
    assert propose.insert_window({"cumulative": True, "max_s": 4.0}, 20.0) == (16.0, 4.0)
    assert propose.insert_window({}, None) == (0.0, 6.0)
