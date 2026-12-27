"""A request in words is drawn as it was meant, or asked about: made-up wishes, held against a reading of their own.

What is expected is worked out here from how a wish was put together, never with the code that reads it."""

import calendar
import datetime as dt
import functools
import itertools
import random
import re
import time

import pytest

from rushes.scenes.numbers import T, wish

LANDS = ("Peru", "Germany", "Chad", "Italy", "France", "Poland", "South Sudan", "Sudan")
TABLES = {
    "years": "year,rain\n" + "".join(f"{y},{(y * 7) % 41 + 0.5}\n" for y in range(1990, 2025)),
    "people": "year,births,deaths,death rate\n" + "".join(f"{y},{y % 7 + 3},{y % 5 + 2},{y % 3 + 1}\n" for y in range(1990, 2025)),
    "lands": "country,GDP\n" + "".join(f"{c},{k * 3 % 8 + 1}.5\n" for k, c in enumerate(LANDS)),
    "days": "day,rain\n" + "".join(f"{dt.date(2021, 1, 1) + dt.timedelta(k)},{k % 7 + 1}\n" for k in range(420)),
    "months": "month,rain\n" + "".join(f"{2015 + k // 12}-{k % 12 + 1:02d},{k % 7 + 1}\n" for k in range(100)),
    "weeks": "week,rain\n" + "".join("{}-{:02d},{}\n".format(*(dt.date(2020, 1, 6) + dt.timedelta(7 * k)).isocalendar()[:2], k % 7 + 1) for k in range(90)),
    "quakes": "year,lat,lon,mag,place\n1950,1,1,8.0,Assam\n1960,-39,-73,9.5,Valdivia\n1964,61,-147,9.2,Alaska\n1970,5,5,8.3,Nigeria\n1971,-30,140,8.4,Australia\n",
}  # fmt: skip


@functools.lru_cache
def table(name):
    return T.parse("a.csv", TABLES[name].encode())


def read(name, text):
    """(document, marks), or None when it was asked about."""
    try:
        got = wish.read(text, table(name))
    except ValueError as e:
        assert str(e).strip()
        return None
    return got.doc, got.marks


GOOD = [
    ("years", "please show me the rain as bars, source NASA"),
    ("years", "the yearly rain since 2000 as a line chart, mark the highest and 2010, source NASA"),
    ("years", "rain of the last 10 years with 2020 marked, source World Bank"),
    ("years", 'bars called "A dry time", source NASA and mark 1998 as "dry"'),
    ("years", "compare the average rain of 1990 to 2000 with 2010 to 2020, source: NASA"),
    ("years", "source the town, the highest so far with 1 decimal"),
    ("years", "rain between 1995 and 2005; point out the two lowest; source U.S. Geological Survey"),
    ("people", "births and deaths over time as lines, mark the last, source NASA"),
    ("people", "compare births to deaths until 2010, source NASA"),
    ("people", "show the deaths, not births, source NASA"),
    ("people", "the death rate in the 1990s, source NASA"),
    ("lands", "GDP by country, mark Germany and South Sudan, source World Bank"),
    ("lands", "GDP of all countries, mark the highest, source World Bank"),
    ("days", "rain of the last 3 months, source the town"),
    ("days", "daily rain since 2021-05-04 and mark 2021-06-01, source the town"),
    ("months", "monthly rain from 2016-03 to 2018-02, source the town"),
    ("quakes", "a map of the mag, mark Alaska and the strongest, source USGS"),
    ("quakes", "on a globe, mark Valdivia in 1960, source USGS"),
]
STRANGE = (
    "leave omit hide skip drop exclude remove ignore without except but not never no nor neither unless instead other others rest besides "
    "sum total add plus minus times divided multiply percent percentage share shares proportion ratio pie donut stacked area scatter radar "
    "cumulative running median average typical mode variance spread trend forecast growth rate difference double half quarter-wise twice "
    "sorted descending reversed upside backwards random alternate second third fourth top bottom few some any most-of several many every both "
    "above below over under around near outside beyond within roughly about more less fewer greater bigger smaller equal exceeding positive "
    "negative zero relative compared versus-average per logarithmic log scaled normalized index rank inverted red blue dark thick dotted "
    "animated slowly twice zoom rotate Europe Atlantis Tuesday winter 7 1066 3000 12% #1 * + = > \u2265 % \u00d7 / ~ nicht ohne au\u00dfer sans sauf "
    "sin excepto \u0431\u0435\u0437 \u9664\u4e86 \u0628\u062f\u0648\u0646 \U0001f967 or if when why who which until since after before between"
).split()


def test_the_wishes_these_tests_start_from_are_understood():
    for name, text in GOOD:
        assert read(name, text), text


def _gaps(text):
    """Every place between two words that is not inside a title or a label."""
    return [m.start() for m in re.finditer(r" |$", text) if text[: m.start()].count('"') % 2 == 0]


@pytest.mark.parametrize("name, text", GOOD)
def test_a_word_nothing_used_is_asked_about(name, text):
    """Whatever stands anywhere in a wish that is understood: it is asked about, or nothing would say it was not followed."""
    pick = random.Random(text)
    for at in _gaps(text):
        for word in pick.sample(STRANGE, 45):
            odd = f"{text[:at]} {word}{text[at:]}"
            got = read(name, odd)
            if got and word in got[0]["source"] and not re.fullmatch(r"[a-z-]+", word):
                continue  # "source Europe World Bank": a name, and the picture shows it as one
            assert got is None or _read_by_hand(name, odd, word), (odd, got)


def _read_by_hand(name, odd, word):
    """The few strange words that make a wish of another sort at some places, and which wish that is."""
    fine = {
        "until": r"until (?:19|20)\d\d", "since": r"since (?:19|20)\d\d", "after": r"after (?:19|20)\d\d", "before": r"before (?:19|20)\d\d",
        "between": r"between \d{4}\S* (?:and|to)", "rate": r"rate", "every": r"every (?:year|country)", "second": r"second (?:highest|lowest|strongest)",
        "third": r"third (?:highest|lowest|strongest)", "when": r"when I say",
        "1066": r"1066 until 2010", "7": r"7 until 2010", "average": r"compare .*average", "over": r"over (?:the last|last|all)", "=": r"source:? = ",
    }  # fmt: skip
    return word in fine and bool(re.search(fine[word], odd))


OUT = ("leave out {}", "but not {}", "except {}", "except for {}", "all but {}", "without {}", "not {}", "hide {}", "skip {}", "drop {}", "exclude {}",
       "minus {}", "other than {}", "omit {}", "everything but {}", "do not show {}", "don't mark {}", "never mark {}", "no {}", "ignoring {}", "{} left out",
       "{} removed", "{} aside", "less {}", "excluding {}", "apart from {}", "rather than {}", "mark all but {}", "mark everything except {}")  # fmt: skip


def test_what_is_to_be_left_out_is_never_shown_as_if_nothing_was_said():
    pick = random.Random(1)
    said = {
        "years": ["2020", "the year 2003", "2000 to 2005", "the highest", "the last 3 years", "the 1990s"],
        "lands": ["Italy", "Germany and France", "South Sudan", "the highest", "the last country"],
        "days": ["2021-05-04", "the last 2 weeks", "2021-05", "the first month"],
        "people": ["deaths", "births and deaths", "2010"],
        "quakes": ["Alaska", "the strongest", "1960"],
    }
    base = {"years": "rain", "lands": "GDP", "days": "rain", "people": "births", "quakes": "a map of the mag"}
    for (name, what), out in itertools.product([(n, w) for n, ws in said.items() for w in ws], OUT):
        wish_ = out.format(what)
        for text in (
            f"{base[name]}, {wish_}, source NASA",
            f"{base[name]}, source NASA {wish_}",
            f"{base[name]} {wish_} as bars. Source: World Bank",
            f"{wish_}, {base[name]}, source NASA, mark {what}",
        ):
            got = read(name, text)
            if name == "people" and wish_ == "not deaths" and got:  # the one that is understood: "births, not deaths"
                assert got[0]["y"] == ["births"], text
                continue
            assert got is None, (text, got)
    assert pick


SUMS = ("the sum of {}", "total {}", "cumulative {}", "{} added up", "the share of {}", "{} in percent", "{} as a pie", "{} as a pie chart", "a donut of {}",
        "median {}", "average {}", "the mean {}", "{} divided by 2", "{} per head", "{} / 2", "{} * 3", "{} + 1", "{} growth", "the change in {}", "{} every five years",
        "{} per decade", "{} smoothed", "{} sorted", "the ratio of {}", "a running total of {}", "{} doubled", "log {}", "{} by size", "the {} trend", "{} squared", "{}\u00b2",
        "{} relative to 2000", "{} above 3", "{} > 3", "{} in dollars", "{} so far", "the top 3 of {}", "the highest {}", "{} upside down", "{} stacked", "1/{}", "-{}", "{}%")  # fmt: skip


def test_a_sum_a_share_or_a_pie_is_asked_about():
    for (name, column), how in itertools.product(
        (("years", "rain"), ("people", "births"), ("people", "births and deaths"), ("lands", "GDP"), ("days", "rain")), SUMS
    ):
        for text in (
            f"{how.format(column)}, source NASA",
            f"source NASA, {how.format(column)}",
            f"show me {how.format(column)} as bars, source NASA",
        ):
            assert read(name, text) is None, text


def test_two_columns_are_only_shown_together_when_that_was_said():
    for word in (
        "over",
        "by",
        "per",
        "of",
        "in",
        "for",
        "minus",
        "plus",
        "without",
        "against",
        "to",
        "-",
        "/",
        "+",
        ":",
        "\u00d7",
        "",
        "from",
        "as",
        "on",
        "under",
        "or",
        "than",
    ):
        for tail in ("", " as lines", " since 2000"):
            assert read("people", f"births {word} deaths{tail}, source NASA") is None, word
    for word in ("and", ",", "&", "vs", "versus", "with"):
        assert read("people", f"births {word} deaths, source NASA")[0]["y"] == ["births", "deaths"], word


# ------------------------------------------------------------------------------------- the same wish, read by somebody else
def _day_of(name, cell):
    if name == "days":
        return dt.date.fromisoformat(cell)
    if name == "months":
        return dt.date(int(cell[:4]), int(cell[5:]), 1)
    return dt.date.fromisocalendar(int(cell[:4]), int(cell[5:]), 1)


def _back(day, months):
    y, m = divmod(day.year * 12 + day.month - 1 - months, 12)
    if (day + dt.timedelta(1)).day == 1:  # three months before the 28th of February is the last of November
        return dt.date(y + m // 11, (m + 1) % 12 + 1, 1) - dt.timedelta(1)
    return dt.date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))


COUNT = {2: "two", 3: "three", 5: "five", 10: "ten", 12: "twelve", 20: "twenty"}


@pytest.mark.parametrize("name", ["days", "weeks", "months"])
def test_time_is_counted_in_time(name):
    cells = [r[0] for r in table(name).rows]
    days = [_day_of(name, c) for c in cells]
    fits = {"days": ("day", "week", "month", "year"), "weeks": ("week", "month", "year"), "months": ("month", "year")}[name]
    for unit, n in itertools.product(("day", "week", "month", "year"), (1, 2, 3, 5, 10, 12, 20)):
        for how in ("last", "past", "latest"):
            number = COUNT.get(n, str(n)) if how == "past" else str(n)
            got = read(name, f"rain of the {how} {number} {unit}{'s' if n > 1 else ''}, source NASA")
            if unit in ("day", "week"):
                shown = [c for c, d in zip(cells, days) if (days[-1] - d).days < n * (1 if unit == "day" else 7)]
            else:
                shown = [c for c, d in zip(cells, days) if d > _back(days[-1], n * (1 if unit == "month" else 12))]
            if unit not in fits or len(shown) < 2:
                assert got is None, (unit, n, got)
            else:
                assert got[0]["from"] == shown[0] and "to" not in got[0], (unit, n, got)


def _wish(pick, name):
    """A wish put together from parts, in some order, and what somebody who made it so expects."""
    want: dict = {}
    if name == "lands":
        parts = [pick.choice(["GDP", "the GDP", "GDP by country", "GDP of all countries"])]
        rows, values = list(LANDS), [float(r[1]) for r in table(name).rows]
    else:
        parts = [pick.choice(["rain", "the rain", "yearly rain", "the rain per year", "rain over time"])]
        rows, values = [str(y) for y in range(1990, 2025)], [float(r[1]) for r in table(name).rows]
        a, b = sorted(pick.sample(range(1991, 2023), 2))
        if b - a > 4:
            how = pick.randrange(8)
            said, keep = [
                (f"from {a} to {b}", (a, b)), (f"between {a} and {b}", (a, b)), (f"since {a}", (a, None)), (f"after the year {a}", (a + 1, None)),
                (f"until {b}", (None, b)), (f"before {b}", (None, b - 1)), (f"of the last {b - a} years", (2025 - (b - a), None)), ("", (None, None)),
            ][how]  # fmt: skip
            parts += [said] if said else []
            want["from"], want["to"] = (None if v is None else str(v) for v in keep)
            shown = [k for k, y in enumerate(rows) if int(y) >= (keep[0] or 0) and int(y) <= (keep[1] or 9999)]
            rows, values = [rows[k] for k in shown], [values[k] for k in shown]
    want.setdefault("from", None)
    want.setdefault("to", None)
    if kind := pick.choice(["", "bars", "lines", "record"]):
        parts.append(
            {
                "bars": pick.choice(["as bars", "in bars", "as a bar chart"]),
                "lines": pick.choice(["as a line", "as a line chart"]),
                "record": "the record so far",
            }[kind]
        )
        want["kind"] = kind
    ranked = sorted(range(len(rows)), key=lambda k: values[k])
    ways = {
        "the highest": [ranked[-1]],
        "the lowest": [ranked[0]],
        "the second highest": [ranked[-2]],
        "the two lowest": ranked[:2],
        "the last": [len(rows) - 1],
    }
    named = pick.sample(range(len(rows)), 2)
    ways |= {rows[named[0]]: [named[0]], f"{rows[named[0]]} and {rows[named[1]]}": named}
    said = pick.choice([None, *ways])
    # two rows of one value could both be meant; "the last" of the names of countries is nothing anybody says
    if said and not (len(set(values)) < len(values) and "est" in said) and not (name == "lands" and "last" in said):
        parts.append(pick.choice([f"mark {said}", f"point out {said}", f"highlight {said}"]))
        want["marks"] = sorted(rows[k] for k in ways[said])
    if pick.random() < 0.4:
        want["title"] = pick.choice(["Not without rain", "All but one", "Rain, 1066"])
        parts.append(f'title "{want["title"]}"')
    want["source"] = pick.choice(["NASA", "World Bank", "NASA GISTEMP v4", "UN", "the Institute of Land and Sea"])
    parts.append(f"source {want['source']}")
    first, rest = parts[0], parts[1:]
    pick.shuffle(rest)
    return pick.choice([", ", "; "]).join([pick.choice(["", "show ", "please show me ", "draw "]) + first, *rest]), want


@pytest.mark.parametrize("name", ["years", "lands"])
def test_the_same_wish_as_somebody_reads_it(name):
    pick, understood = random.Random(7), 0
    for _ in range(700):
        text, want = _wish(pick, name)
        got = read(name, text)
        assert got, (text, want)
        doc, marks = got
        have = {k: doc.get(k) for k in want if k != "marks"}
        assert have == {k: v for k, v in want.items() if k != "marks"}, (text, doc)
        assert sorted(m["x"] for m in marks) == want.get("marks", []), (text, marks)
        understood += 1
    assert understood == 700


def test_what_is_made_is_what_was_asked_for():
    """Take any word away from a wish that was understood: it is no wish any more, or another one, or the word was small."""
    said_twice = "as bars line chart yearly daily monthly by all countries over time year years so far compare average per lines death rate map 1960 show me"
    small = wish.SMALL | set(f"{said_twice} rain gdp".split())  # what the table settles by itself
    for name, text in GOOD:
        doc = read(name, text)
        inside = [m.span() for m in re.finditer(r'"[^"]*"|source.*?(?:[;,](?= )|$| and mark)', text)]
        for m in re.finditer(r"[\w-]+", text):
            if m[0].lower() in small or any(a <= m.start() < b for a, b in inside):
                continue
            assert read(name, text[: m.start()] + text[m.end() :]) != doc, (m[0], text)


SOURCES = [
    ("source NASA but not 2020", None), ("source NASA leave out 2020", None), ("source NASA, leave out 2020", None), ("source NASA Except Italy", None),
    ("source NASA without 2020", None), ("source the town reversed", None), ("source NASA 2020", None), ("source National Records", None),
    ("source NASA. Hide 2020", None), ("source NASA (inverted)", None), ("source NASA, source NOAA", None), ("source of water", None),
    ("source NASA", "NASA"), ("source EU", "EU"), ("(source UN)", "UN"), ("source: NASA, GISTEMP v4", "NASA, GISTEMP v4"), ('source "The 2020 census, hidden"', "The 2020 census, hidden"),
    ("source NASA and NOAA", "NASA and NOAA"), ("source is the Institute of Land and Sea", "the Institute of Land and Sea"), ("source our own measurements", "our own measurements"),
    ("source U.S. Census Bureau", "U.S. Census Bureau"), ("source https://data.un.org/rain", "https://data.un.org/rain"), ("source the town of Bath", "the town of Bath"),
]  # fmt: skip


@pytest.mark.parametrize("said, source", SOURCES)
def test_a_wish_is_no_part_of_a_source(said, source):
    got = read("years", f"rain as bars, {said}")
    assert (got[0]["source"] if got else None) == source
    if source:
        assert read("years", f"{said}; rain as bars, mark 2003")[1] == [{"x": "2003"}]


@pytest.mark.parametrize(
    "raw, text, says",
    [
        ("country,v\nPeru,3\nChad,2\nTotal,5\n", "mark the highest", "'Total' looks like a row that adds up"),
        ("country,v\nPeru,3\nChad,2\nMean,2.5\n", "mark the second lowest", "'Mean' looks like"),
        ("year,v\n2001,3\n2002,-9\n2003,2\n", "mark the largest", "below zero"),
        ("year,rain\n2001,3\n2002,9\n2003,2\n", "mark the warmest year", "temperatures"),
        ("year,v\n2001,3\n2002,9\n2003,2\n", "on a map", "latitude"),
        ("year,v\n2001,3\n2002,9\n2003,2\n", "mark 2001, 2002, 2003 and the last", "is said twice|at most 3|was not understood"),
        ("year,v,w\n2001,3,1\n2002,9,1\n2003,2,1\n", "v, mark the highest w", "marked on the first one, 'v'"),
        ("day,v\n2021-01-01,3\n2021-01-02,9\n", "the last 3 hours", "only one row"),
    ],
)  # fmt: skip
def test_what_could_be_meant_in_two_ways_is_asked(raw, text, says):
    if "2001, 2002" in text:  # the last one is 2003 again: nothing is lost
        assert len(wish.read(f"{text}, source NASA", T.parse("a.csv", raw.encode())).marks) == 3
        return
    with pytest.raises(ValueError, match=says):
        wish.read(f"{text}, source NASA", T.parse("a.csv", raw.encode()))


@pytest.mark.budget
def test_a_long_table_is_read_at_once():
    rows = "".join(f"{dt.date(1970, 1, 1) + dt.timedelta(k)},{k % 7},Place {k}\n" for k in range(20_000))
    t = T.parse("a.csv", f"day,rain,name\n{rows}".encode())
    [t.column(c) for c in t.columns]
    began = time.process_time()
    assert wish.read("rain, mark 2001-06-01, source World Bank", t).marks == [{"x": "2001-06-01"}]
    assert time.process_time() - began < 4  # it was 14 s, a pattern for each name


def test_a_row_is_marked_under_its_whole_name():
    t = table("quakes")
    for near in ("Austria", "Niger", "Al", "Vald", "Alask"):
        assert read("quakes", f"a map, mark {near}, source USGS") is None, near
    twice = T.parse("a.csv", b"year,lat,lon,place\n2005,1,1,Sumatra\n2012,2,2,Sumatra\n2013,3,3,Java\n")
    with pytest.raises(ValueError, match="2005, 2012"):
        wish.read("a map, mark Sumatra, source USGS", twice)
    assert wish.read("a map, mark the 2012 Sumatra, source USGS", twice).marks == [{"x": "2012", "name": "Sumatra"}]
    assert t.columns


def test_the_small_words_are_these_and_no_others():
    """A word more in this list is a word that is left out in silence: ask what it could mean before you add one."""
    assert " ".join(sorted(wish.SMALL)) == (
        "a also an and are as at be chart diagram for from graph here in is my of on our picture please plot thanks that the these this those with"
    )
    assert " ".join(sorted(wish.SMALL_IN_MARK)) == "a also an and at for in of on please that the with"


MORE = {
    "codes": "country,GDP\nDE,4\nUS,9\nIT,2\nFR,3\nPE,1\n",
    "uk": "year,UK,US\n" + "".join(f"{y},{y % 7},{y % 5}\n" for y in range(1990, 2025)),
    "areas": "Country or Area,Population\nPeru,33\nChad,17\nItaly,59\n",
    "lows": "year,high,low\n2001,5,1\n2002,6,0.5\n2003,4,2\n",
    "rates": "year,births,deaths,birth rate,death rate\n2001,5,1,2,3\n2002,6,2,2,3\n2003,4,3,2,3\n",
    "growth": "country,GDP per capita,GDP growth (%),population density\nPeru,3,1,2\nChad,2,1,2\n",
    "total": "country,v\nPeru,3\nChad,2\nWorld total,5\n",
    "sigma": "country,v\nPeru,3\nChad,2\n\u03a3,5\n",
    "alphabet": "month,rain\nApril,3\nAugust,4\nDecember,5\nFebruary,6\nJanuary,3\n",
    "monthly": "date,rain\n" + "".join(f"{(dt.date(2020 + (k + 1) // 12, (k + 1) % 12 + 1, 1) - dt.timedelta(1))},{k % 5}\n" for k in range(18)),
    "hills": "elevation,cost\n1000,1\n1100,2\n1200,3\n",
    "one_to_twelve": "month,rain\n" + "".join(f"{m},{m % 5}\n" for m in range(1, 13)),
}  # fmt: skip
TABLES |= MORE


@pytest.mark.parametrize(
    "name, text",
    [
        *(("lands", t) for t in ("mark Peru and Italy, bar Germany", "mark the highest, bar Germany", "mark Peru, the record", "mark Peru with a line", "mark most countries", 'mark Peru and the country called "Germany"', "GDP, source World Bank and Germany", "countries with GDP")),
        *(("years", t) for t in (
            "mark 2003 as a record year", "mark 2010 with a line", "mark 2003, the highest so far", "mark 2010 until 2015", "mark the highest and the last 5 years",
            "mark the last and the first 10 years", "mark 2018 and the years after 2015", "mark the highest and the years since 2010", "rain since 10 years",
            "rain after 5 years", "mark the highest since 10 years", "rain in the 1900s", "rain in the 2000s", "rain of the last century", "rain as a table", "make a table",
            "rain in numbers", "rain with the values on the bars", "rain as bars and show the numbers", "show all the values of rain", "rain with a decimal comma",
            "year on year change", "the rain year on year", "mark the highest in this year", "mark the highest in 2020", "mark most years", "mark the last years", "mark the first years and 2010",
            "mark the highest values", "mark the two highest and lowest", 'mark 1998 and 2010 as "dry"', "rain in the US", 'rain as "without 2020"', "in the 1990s, the last 10 years",
            "with grid and legend in bold", "rain with labels", "just 2020", "rain, source NASA Reversed", "rain, source unknown", "rain, source TBD", "rain, the source is wrong", "rain, source NASA, Style v2")),
        ("codes", "gdp of us"), ("codes", "gdp, mark fr, it and de"), ("codes", "gdp, mark de and us"), ("uk", "show uk and us"),
        ("areas", "population per area"), ("lows", "the record low"), ("lows", "the record so far of the low"), ("rates", "birth and death rate"),
        ("growth", "GDP"), ("growth", "population"), ("total", "mark the highest"), ("total", "the record so far"), ("total", "mark the last"), ("sigma", "mark the highest"),
        ("alphabet", "mark the last"), ("monthly", "daily rain"), ("hills", "cost per year"), ("hills", "cost of the last 300 years"), ("one_to_twelve", "mark 3 months"),
        ("people", "births and deaths, mark 1995 in deaths"), ("people", "births and deaths; use births"), ("people", "births, !deaths"), ("people", "births, - deaths"),
        ("people", 'births and a line titled "deaths"'), ("people", "show the years with up to 2000 births"), ("people", "births of the years with between 1995 and 2005 deaths"),
        ("people", "births, rate"), ("quakes", "a map, mark Alaskan"),
    ],
)  # fmt: skip
def test_what_somebody_else_found_is_asked_about(name, text):
    """Requests of a reader who tried to be misunderstood: each of these was drawn as something else."""
    text = text if "source" in text else f"{text}, source NASA"
    assert read(name, text) is None


@pytest.mark.parametrize(
    "name, text, want, marks",
    [
        ("uk", "show the US", {"y": ["US"]}, []),
        ("codes", 'mark "US" and DE', {}, ["US", "DE"]),
        ("codes", "show us the gdp, mark FR", {}, ["FR"]),
        ("monthly", "monthly rain of the last 3 months", {"from": "2021-04-30"}, []),
        ("monthly", "rain of the first 3 months", {"to": "2020-03-31"}, []),
        ("people", "both births and deaths", {"y": ["births", "deaths"]}, []),
        ("people", "births and deaths, mark 1995 births", {"y": ["births", "deaths"]}, ["1995"]),
        ("years", "only mark 2003", {}, ["2003"]),
        ("years", "mark the year with the most rain", {}, [str(max(range(1990, 2025), key=lambda y: (y * 7) % 41))]),
        ("years", "rain with 1 decimal place", {"decimals": 1}, []),
        ("years", "show the numbers of this file as bars", {"kind": "bars"}, []),
        ("quakes", "a map, mark the 1964 Alaska", {}, ["1964"]),
    ],
)  # fmt: skip
def test_and_what_is_clear_is_drawn(name, text, want, marks):
    doc, got = read(name, f"{text}, source NASA")
    assert want.items() <= doc.items() and [m["x"] for m in got] == marks


FOUND = {
    "goals": "season,goals for,goals against\n2001,3,1\n2002,5,2\n2003,4,3\n",
    "split": "year,population (male),population growth\n2001,3,1\n2002,5,2\n2003,4,3\n",
    "both": "year,births,birth rate,deaths,death rate\n2001,3,1,3,1\n2002,5,2,3,1\n2003,4,3,3,1\n",
    "ages": "age,weight,height\n" + "".join(f"{a},{a + 2},{a + 100}\n" for a in range(1, 41)),
    "weeks_by_number": "week,cases\n" + "".join(f"{w},{w * 3 % 53}\n" for w in range(1, 53)),
    "ties": "year,goals\n2001,4\n2002,9\n2003,9\n2004,9\n",
    "ranks": "year,rank\n2001,4\n2002,9\n2003,1\n",
    "rest": "country,population\nPeru,3\nChad,2\nOther,500\n",
}  # fmt: skip
TABLES |= FOUND


@pytest.mark.parametrize(
    "name, text",
    [
        *(("years", t) for t in ("the rain record", "the annual rain record since 1995", "show the records", "the record of rain", "rain on record",
                                 "mark the highest before 2000", "mark the highest since 2000", "rain since 1995 and mark the highest until 2010", "mark 2004, the highest year",
                                 "rain, source World Bank Percent", "rain, source World Bank and Rain", "rain, source World Bank Pie")),
        ("goals", "show goals"), ("goals", "goals per season"), ("split", "population"), ("both", "the birth and the death rate"), ("both", "birth, death rate"),
        ("both", "birth vs death rate"), ("both", "compare the birth with the death rate"), ("ages", "mark a weight of 30, height"), ("ages", "weight up to 30"),
        ("ages", "show the weight between 20 and 40"), ("weeks_by_number", "mark 20 cases"), ("weeks_by_number", "mark cases of 20"), ("weeks_by_number", "cases up to 30"),
        ("ties", "mark the highest"), ("ties", "mark the second highest"), ("ranks", "mark the highest rank"), ("rest", "mark the highest country"), ("people", "births and only deaths"),
    ],
)  # fmt: skip
def test_what_a_second_reader_found_is_asked_about(name, text):
    assert read(name, text if "source" in text else f"{text}, source NASA") is None


@pytest.mark.parametrize(
    "file, text",
    [
        ("population-growth", "show population growth since 2000"), ("population-density", "population density"), ("population-pie", "as pie"), ("urban-share", "share of the population"),
        ("population-top-ten", "top ten"), ("population-forecast", "show the forecast"), ("population-total", "total population"), ("population-sorted", "population sorted"),
    ],
)  # fmt: skip
def test_the_name_of_the_file_hides_no_wish(file, text):
    t = T.parse(f"{file}.csv", b"year,population\n1999,3\n2000,4\n2001,5\n2002,6\n")
    with pytest.raises(ValueError):
        wish.read(f"{text}, source UN", t)


def test_the_name_of_the_file_says_what_is_in_it():
    raw = b"year,change\n1999,3\n2000,4\n2001,5\n"
    for file, text in (
        ("temperature", "the yearly temperature"),
        ("carbon-dioxide", "carbon dioxide as bars"),
        ("temperature", "the temperature change"),
    ):
        assert wish.read(f"{text}, source NASA", T.parse(f"{file}.csv", raw)).doc["y"] == ["change"]


def test_a_mark_and_a_stretch_side_by_side():
    doc, marks = read("years", "rain, mark the highest, since 2000, source NASA!")
    assert doc["from"] == "2000" and len(marks) == 1
    assert read("weeks_by_number", "cases, mark week 20, source NASA")[1] == [{"x": "20"}]
    assert read("people", "births only, source NASA")[0]["y"] == ["births"]


LAST = {
    "climate": "month,rain (mm),temperature (\u00b0C)\nJan,80,2\nApr,40,9\nJul,10,23\nNov,90,6\n",
    "names": "month,rain\nJan,80\nFeb,40\nMar,10\nApr,90\n",
    "floors": "floor,people\n1,30\n2,12\n3,44\n4,21\n",
    "lakes": "lake,area,depth\nBaikal,31722,1642\nSuperior,82100,406\nVictoria,68870,81\n",
    "strong": "year,latitude,longitude,magnitude,depth,place\n1960,1,1,9.5,10,Chile\n2004,2,2,9.1,30,Sumatra\n2013,3,3,8.3,600,Okhotsk\n",
    "letters": "year,a,b\n2001,1,2\n2002,2,5\n2003,3,4\n",
    "shop": "product,sales\nBars,3\nLines,4\nCards,5\n",
}  # fmt: skip
TABLES |= LAST


@pytest.mark.parametrize(
    "name, text",
    [
        ("climate", "rain as bars, mark the hottest"), ("climate", "rain as bars, mark the coldest month"), ("floors", "people by floor, mark the highest floor"),
        ("floors", "people per floor, mark 3 floors"), ("lakes", "depth by lake, mark the largest lake"), ("lakes", "depth by lake, mark the smallest lake"),
        ("people", "births since 1995 and deaths until 2010"), ("people", "births (since 2000), deaths (until 2010)"), ("people", "births before 2005 and deaths after 1995"),
        ("people", "births since 2000; deaths"), ("strong", "depth on a map, mark the strongest"), ("letters", "b, as a line"), ("shop", "sales of lines"), ("shop", "sales of Bars"),
        ("people", "show births, then deaths"), ("years", "rain as it will be"),
    ],
)  # fmt: skip
def test_what_the_last_reader_found_is_asked_about(name, text):
    assert read(name, f"{text}, source NASA") is None


@pytest.mark.parametrize(
    "file, column, text",
    [
        ("sales", "cost", "sales as bars"),
        ("temperature", "rain", "temperature"),
        ("growth", "sales", "show growth"),
        ("weekly", "visitors", "weekly visitors"),
    ],
)
def test_the_name_of_the_file_is_no_other_column(file, column, text):
    days = "".join(f"2021-01-{d:02d},{d}\n" for d in range(1, 20))
    with pytest.raises(ValueError):
        wish.read(f"{text}, source NASA", T.parse(f"{file}.csv", f"date,{column}\n{days}".encode()))


def test_plain_requests_are_drawn():
    for text, marks in (
        ("rain by month as bars", []), ("rain per month, mark the highest month", ["Apr"]), ("monthly rain as bars, mark Feb", ["Feb"]), ("rain as bars, then mark the first month", ["Jan"]),
    ):  # fmt: skip
        got = read("names", f"{text}, source NASA")
        assert got and [m["x"] for m in got[1]] == marks, text
    assert [m["x"] for m in read("climate", "temperature as bars, mark the hottest and the coldest month, source NASA")[1]] == [
        "Jul",
        "Jan",
    ]
    assert [m["x"] for m in read("floors", "people by floor, mark floor 3 and the lowest value, source NASA")[1]] == ["3", "2"]
    assert [m["name"] for m in read("strong", "a map of the magnitude, mark the strongest, source USGS")[1]] == ["Chile"]


ONE = ("{c} this {x}", "{c} in that {x}", "{c} of the {x}", "{c} this {x} and mark the highest", "{c} from this {x} on", "a {x} of {c}", "a {x} of the {c}", "{c} for a {x}", "{c} over the {x}",
       "{c} all {x}", "{c} in my {x}", "{c} on this {x} as bars", "{x} {c}", "{c} {x}s", "{x}s of {c}")  # fmt: skip


@pytest.mark.parametrize(
    "name, column, x",
    [
        ("years", "rain", "year"),
        ("people", "births", "year"),
        ("months", "rain", "month"),
        ("weeks", "rain", "week"),
        ("days", "rain", "day"),
        ("shop", "sales", "product"),
        ("names", "rain", "month"),
    ],
)
def test_one_row_is_not_all_of_them(name, column, x):
    """ "births this year" is no picture of every year."""
    for said in ONE:
        assert read(name, f"{said.format(c=column, x=x)}, source NASA") is None, said
    for said in ("{c} per {x}", "{c} by {x}", "{c} for each {x}", "{c} of all the {x}s", "{c} over the {x}s"):
        assert read(name, f"{said.format(c=column, x=x)}, source NASA"), said


@pytest.mark.parametrize("text", ["mag per year", "mag over time", "yearly mag"])
def test_places_over_time_are_asked_about(text):
    assert read("quakes", f"{text}, source USGS") is None


def test_a_unit_is_no_part_of_a_source():
    assert read("years", "rain, source IEA TWh") is None


@pytest.mark.parametrize(
    "said",
    [
        'mark 2008 called "crash"',
        'mark 2008, named "crash"',
        'mark 2008 with the title "crash"',
        'highlight 2008 and call it "crash"',
        'mark the highest called "peak"',
    ],
)
def test_a_name_beside_a_mark_is_no_title(said):
    assert read("years", f"rain as bars, {said}, source NASA") is None


def test_a_row_can_be_given_its_words():
    for way in ("highest", "lowest", "last", "first", "peak"):
        assert read("years", f'rain, mark the {way} as "hot", source NASA')[1][0]["label"] == "hot"
    assert read("years", 'rain, mark 2008, title "Crash", source NASA')[0]["title"] == "Crash"


@pytest.mark.parametrize(
    "column, said", [("CO2 (ppm)", "CO2"), ("co2 (Mt)", "co2"), ("PM2.5 (\u00b5g/m\u00b3)", "PM2.5"), ("ozone (ug/m3)", "ozone")]
)
def test_a_column_is_named_without_its_unit(column, said):
    t = T.parse("a.csv", f"year,{column},other\n2001,1.5,3\n2002,2.5,4\n2003,2,5\n".encode())
    assert wish.read(f"{said} as bars, source NASA", t).doc["y"] == [column]
    twice = T.parse("a.csv", b"year,CO2 (ppm),CO2 (Mt)\n2001,1.5,3\n2002,2.5,4\n")
    with pytest.raises(ValueError):
        wish.read("CO2 as bars, source NASA", twice)


TABLES |= {
    "poor": "year,GDP per capita,population growth,births,infant deaths\n2001,1,2,3,4\n2002,2,3,4,6\n2003,3,5,6,5\n",
    "ill": "date,cases,deaths,new cases,new deaths\n2021-01-01,1,2,3,4\n2021-01-02,2,3,4,6\n2021-01-03,3,5,6,5\n",
    "trade": "year,sales (EUR),customers,US sales\n2001,1,2,3\n2002,2,3,4\n2003,3,5,6\n",
}


@pytest.mark.parametrize(
    "name, text",
    [
        ("poor", "GDP per capita and GDP"), ("poor", "population and population growth"), ("poor", "births, infant deaths and deaths"), ("poor", "GDP per capita, mark the highest GDP"),
        ("ill", "new cases and deaths"), ("ill", "new deaths and cases as lines"), ("ill", "daily cases"), ("ill", "cases per day"), ("trade", "number of sales"), ("trade", "show us sales"),
        ("trade", "give us sales since 2002"), ("people", "births in us since 2000"), ("people", "births, source World Bank for Germany"), ("people", "births with a counter"),
        ("years", "mark the highest, 2004"),
    ],
)  # fmt: skip
def test_a_part_of_a_name_is_no_second_column(name, text):
    assert read(name, text if "source" in text else f"{text}, source NASA") is None


def test_whole_names_are_drawn():
    for name, text, y in (
        ("ill", "new cases and new deaths", ["new cases", "new deaths"]), ("ill", "cases and deaths", ["cases", "deaths"]), ("poor", "births and infant deaths", ["births", "infant deaths"]),
        ("trade", "show US sales", ["US sales"]), ("trade", "number of customers", ["customers"]), ("poor", "GDP per capita, mark the highest GDP per capita", ["GDP per capita"]),
    ):  # fmt: skip
        assert read(name, f"{text}, source NASA")[0]["y"] == y, text


TABLES |= {
    "wins": "season,home wins,home draws,home losses\n2001,1,2,3\n2002,2,3,4\n2003,3,5,6\n",
    "offices": "year,Sales UK,Sales US,Sales IT\n2001,1,2,3\n2002,2,3,4\n2003,3,5,6\n",
    "flats": "year,flats sold,flats let\n2001,1,2\n2002,2,3\n2003,3,5\n",
    "vitamins": "year,vitamin A,vitamin B,vitamin C\n2001,1,2,3\n2002,2,3,4\n2003,3,5,6\n",
    "teams": "Team,Points\nTeam A,3\nTeam B,5\nTeam C,4\n",
}


@pytest.mark.parametrize(
    "name, text",
    [
        ("lands", "show GDP in the us"), ("lands", "show the us GDP"), ("years", "rain in the us since 2000"), ("quakes", "a map of the us"), ("quakes", "map the us"),
        ("quakes", "where were the quakes in the us"), ("offices", "show uk and us sales"), ("offices", "sales in the uk and the us"), ("offices", "show sales uk and it"),
        ("wins", "show home wins and draws"), ("wins", "home wins, draws"), ("flats", "show flats sold and let"), ("vitamins", "show vitamin c and a"), ("teams", "points, mark team b and a"),
        ("years", "mark the years with the most rain"), ("lands", "mark the countries with the highest GDP"), ("years", "rain and use"), ("years", "let rain"),
    ],
)  # fmt: skip
def test_a_small_word_can_be_a_name(name, text):
    assert read(name, f"{text}, source NASA") is None


def test_ways_to_ask():
    for lead in (
        "show",
        "please show me",
        "can you show us",
        "Could you please draw",
        "let me see",
        "let's see",
        "I would like to see",
        "I want to see",
        "give me",
        "make",
        "plot",
        "use",
    ):
        assert read("years", f"{lead} the rain as bars, source NASA"), lead
    for text in (
        "rain, and show it as bars",
        "rain. Please draw it as a line",
        "here is the rain, show it on bars",
        "mark 2003 and use bars, rain",
    ):
        got = read("years", f"{text}, source NASA")
        assert got is None or got[0]["y"] == ["rain"], text


@pytest.mark.parametrize(
    "column, kind", [("depth (km)", "map"), ("breaches", "map"), ("reach (km)", "globe"), ("radius_km", "globe"), ("km", "globe")]
)
def test_only_a_reach_is_drawn_as_one(column, kind):
    t = T.parse("a.csv", f"year,lat,lon,{column}\n1952,52.6,159.8,20\n1960,-39,-73,25\n1964,60.9,-147.3,30\n".encode())
    doc = wish.read("show me this, source USGS", t).doc
    assert doc["kind"] == kind and doc.get("reach") == (column if kind == "globe" else None)
    assert wish.read("on a globe, source USGS", t).doc.get("reach") == (column if kind == "globe" else None)


def test_rows_can_be_ordered_by_a_place_that_is_named():
    t = T.parse("a.csv", b"latitude,temp\n10,27\n30,20\n50,9\n")
    assert {k: wish.read("bars of temp by latitude, source NASA", t).doc[k] for k in ("x", "y")} == {
        "x": "latitude",
        "y": ["temp"],
    }
    t = T.parse("a.csv", b"city,lat,lon,temp\nRome,41,12,16\nOslo,59,10,6\nCairo,30,31,22\n")
    for text in ("temp by lat", "show the temp by lat as bars"):
        doc = wish.read(f"{text}, source NASA", t).doc
        assert (doc["kind"], doc["x"], doc["y"]) == ("bars", "lat", ["temp"])
    doc = wish.read("temp by city as bars, source NASA", t).doc
    assert (doc["x"], doc["y"]) == ("city", ["temp"])
    for text in ("temp by lat and lon", "on a map by lat and lon", "on a map by lat", "bars of temp"):
        try:
            doc = wish.read(f"{text}, source NASA", t).doc
        except ValueError:
            continue
        assert doc["x"] == "city" and doc.get("y", ["temp"]) == ["temp"], text
    t = T.parse("a.csv", b"lat,lon,temp\n41,12,16\n59,10,6\n")
    with pytest.raises(ValueError, match="orders the rows"):
        wish.read("bars of temp, source NASA", t)


def test_a_title_in_words_names_the_column_too():
    t = T.parse("a.csv", b"year,longitude,temp\n2001,1,16\n2002,2,6\n")
    with pytest.raises(ValueError, match="names the column 'longitude'"):
        wish.read('bars, title "Longitude over time", source NASA', t)
    assert wish.read('temp as bars, title "Longitude over time", source NASA', t).doc["y"] == ["temp"]
    assert wish.read('bars, title "Temp over time", source NASA', t).doc["y"] == ["temp"]


def test_words_draw_long_and_not_short():
    t = T.parse("a.csv", b"date,Long,Short\n2024-01-01,500,100\n2024-01-02,600,110\n2024-01-03,650,90\n")
    assert wish.read("bars of long, source NASA", t).doc["y"] == ["Long"]
    assert wish.read("long and short as lines, source NASA", t).doc["y"] == ["Long", "Short"]
    with pytest.raises(ValueError, match="Long, Short"):
        wish.read("show this as bars, source NASA", t)
    t = T.parse("a.csv", b"city,latitude,temp\nRome,41,16\nOslo,59,6\n")
    assert wish.read("show this as bars, source NASA", t).doc["y"] == ["temp"]
    assert wish.read("the latitude as bars, source NASA", t).doc["y"] == ["latitude"]


@pytest.mark.parametrize("lat, lon", [("lat", "lon"), ("Lat", "Long"), ("lat.", "lng")])
def test_by_latitude_is_understood_when_the_column_is_called_lat(lat, lon):
    t = T.parse("a.csv", f"city,{lat},{lon},temp\nRome,41,12,16\nOslo,59,10,6\nCairo,30,31,22\n".encode())
    for text, x in (("temp by latitude", lat), ("bars of temp by the latitude", lat), ("temp by longitude as bars", lon)):
        doc = wish.read(f"{text}, source NASA", t).doc
        assert (doc["x"], doc["y"]) == (x, ["temp"]), text
    t = T.parse("a.csv", f"{lat},temp\n41,16\n59,6\n30,22\n".encode())
    assert wish.read("temp by latitude as bars, source NASA", t).doc["x"] == lat


def test_by_latitude_names_no_column_that_is_none():
    for raw in ("city,lat (ms),temp\nRome,41,16\nOslo,59,6\n", "city,lat,temp\nRome,4100,16\nOslo,5900,6\n"):
        with pytest.raises(ValueError, match="latitude"):
            wish.read("temp by latitude as bars, source NASA", T.parse("a.csv", raw.encode()))
    two = b"city,start_lat,start_lon,end_lat,end_lon,temp\nRome,41,12,42,13,16\nOslo,59,10,58,11,6\n"
    with pytest.raises(ValueError, match="start_lat or end_lat"):
        wish.read("temp by latitude as bars, source NASA", T.parse("a.csv", two))
