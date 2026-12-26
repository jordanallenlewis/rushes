import json
import re

import pytest

from rushes.scenes import make as M
from rushes.scenes.numbers import BUILD, D, T
from rushes.storyboard import steer
from tests.number_scenes import CASES, TABLES, case, folder, row
from tests.scene_words import timed


def table(name):
    return T.parse(name, (TABLES / name).read_bytes())


def wrong(name="bars", /, **change):
    words, data = case(name, **change)
    return D.problems(data, table(data["file"]) if data["file"] else None, words)


@pytest.mark.parametrize("name", CASES)
def test_the_examples_are_sound(name):
    assert wrong(name) == []


def test_no_number_of_its_own():
    assert "3" in wrong(title="It is 3 degrees warmer")[0]
    assert wrong(title="CO2 warms the world") == []  # part of a name
    assert wrong(title="Warmer since 1980") == []  # in the file
    words, data = case("bars", note="Warmer for 45 years")
    t = table("temperature.csv")
    heard = [*words, *timed("for forty five years, for 45 years")]
    assert D.problems(data, t, words) and not D.problems(data, t, heard)
    assert D.problems(data | {"title": data["note"]}, t, heard)


def test_the_source_is_required():
    _, data = case("bars")
    del data["source"]
    assert "source" in D.problems(data, table("temperature.csv"))[0]


def test_a_changed_file_is_refused():
    assert wrong(sha256=table("temperature.csv").sha256) == []
    assert "was changed" in wrong(sha256="0" * 64)[0]


@pytest.mark.parametrize(
    "change, says",
    [
        ({"y": ["wind"]}, "no column 'wind'"),
        ({"x": "change", "y": ["year"], "from": 9}, "no row 9"),
        ({"from": 1990, "to": 1980}, "comes after"),
        ({"marks": [{"x": 1700}]}, "no row 1700"),
        ({"decimals": 4}, "only 2 decimals"),
        ({"kind": "pie"}, "kind"),
        ({"value": 3}, "value"),
        ({"from": 2024, "to": 2024}, "fewer than two"),
    ],
)
def test_what_is_wrong_is_said(change, says):
    assert says in "; ".join(wrong(**change))


def test_two_rows_of_one_name():
    t = T.parse("a.csv", b"year,v\n2001,1\n2001,2\n2002,3\n")
    doc = {"kind": "bars", "file": "a.csv", "title": "Two", "source": "nobody"}
    assert "two rows" in D.problems(doc, t)[0]


def test_every_kind_is_known_everywhere():
    assert set(D.KINDS) == set(BUILD) == set(steer.NUMBERS) == set(CASES)


def test_the_schema_of_edits_json_is_in_step():
    import runpy
    from pathlib import Path

    tool = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "scene_schema.py"))
    kept = json.loads(tool["FILE"].read_text(encoding="utf-8"))["properties"]["scenes"]["items"]
    assert kept == tool["scene_row"](), "uv run python scripts/scene_schema.py writes it again"


def test_the_design_and_the_page_name_every_field():
    from pathlib import Path

    text = (Path(__file__).parents[1] / "docs/design/data-pictures.md").read_text(encoding="utf-8")
    assert [k for k in D.SCHEMA["properties"] if not re.search(rf"`{k}`", text)] == []


def test_the_example_of_the_page_is_drawn_as_it_is_printed(tmp_path):
    from pathlib import Path

    text = (Path(__file__).parents[1] / "docs/stages/data-pictures.md").read_text(encoding="utf-8")
    (change,) = json.loads(
        re.search(r"edit talks/climate --do '(\[\{\"do\": \"numbers\", \"part\": 2, \"data\".*?)'", text, re.DOTALL)[1]
    )
    words = timed(
        "Look at the world. In the end the bars climb, year after year after year, all the way to 2024, the warmest of them all."
    )
    data = change["data"]
    data["marks"][0]["t"] = next(w.t0 for w in words if "2024" in w.text)
    (s,), left = M.plans(words, [w.t0 for w in words], [row(words, data)], [], False, 3, 20, folder(tmp_path))
    made = M.make(s, words, 30.0, words[-1].t1 + 5, M.style_of({"style": "paper"}), (1920, 1080), 0.8, take=tmp_path)
    assert not left and {"+1.28 °C", "Source: NASA GISTEMP v4"} <= {n.get("_text") for n in made.score["nodes"]}


def test_an_average_is_the_one_of_the_file():
    _, data = case("averages")
    rows = [r.split(",") for r in (TABLES / "temperature.csv").read_text().split()[1:]]
    want = [sum(float(v) for y, v in rows if a <= int(y) <= b) / 30 for a, b in ((1885, 1914), (1996, 2025))]
    assert [g["mean"] for g in D.resolve(data, table("temperature.csv")).groups] == pytest.approx(want)


@pytest.mark.parametrize(
    "change, says",
    [
        ({"groups": [{"from": 1900, "to": 1950}, {"from": 1940, "to": 1990}]}, "share rows"),
        ({"marks": [{"x": 1900}]}, "no single rows"),
        ({"kind": "bars"}, "only averages"),
        ({"groups": [{"from": 1700, "to": 1750}, {"from": 1940, "to": 1990}]}, "no row 1700"),
    ],
)
def test_two_groups(change, says):
    assert says in "; ".join(wrong("averages", **change))


@pytest.mark.parametrize(
    "change, says",
    [
        ({"lat": "magnitude", "lon": "nowhere"}, "no column of the longitude"),
        ({"lat": "year"}, "not on the globe"),
        ({"kind": "bars"}, "bars has no name"),
        ({"x": "place"}, "no year"),
        ({"from": 1960, "to": 1960, "marks": []}, "nothing to run through"),
        ({"marks": [{"x": 1960, "name": "Atlantis"}]}, "called 'Atlantis'"),
        ({"file": "temperature.csv", "name": "year", "y": []}, "y"),
    ],
)
def test_places(change, says):
    assert says in "; ".join(wrong("map", **change))


@pytest.mark.parametrize(
    "change, says",
    [
        ({"reach": "far"}, "no column of numbers called 'far'"),
        ({"kind": "map"}, "only a globe"),
        ({"marks": [{"x": "2012-10-29"}, {"x": "2012-10-30"}]}, "points out one place"),
    ],
)
def test_reaches(change, says):
    assert says in "; ".join(wrong("globe", **change))


@pytest.mark.parametrize(
    "raw, says",
    [
        ("year,lat,lon,reach\n2001,1,1,200 mi\n2002,2,2,300 mi\n", "has mi"),
        ("year,lat,lon,radius (nm)\n2001,1,1,200\n2002,2,2,300\n", "does not say so"),
        ("year,Breite,lon,km\n2001,1S,1,200\n2002,2S,2,300\n", "'S' beside it"),
    ],
)
def test_a_reach_in_miles_and_a_side_that_is_not_understood(raw, says):
    t = T.parse("a.csv", raw.encode())
    doc = {"kind": "globe", "file": "a.csv", "title": "Far", "source": "nobody", "reach": t.columns[3], "lat": t.columns[1]}
    assert says in "; ".join(D.problems(doc, t))


def test_a_reach_is_a_distance_on_the_earth():
    t = T.parse("a.csv", b"year,lat,lon,km\n2001,1,1,20\n2002,2,2,20000\n")
    doc = {"kind": "globe", "file": "a.csv", "title": "Far", "source": "nobody", "reach": "km"}
    assert "9,000 km" in D.problems(doc, t)[0]


def test_a_title_may_only_say_what_was_read():
    t = T.parse("a.csv", b"Jahr;Grad\n2001;1,5\n2002;2,25\n")
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody"}
    for title, fine in (
        ("Up by 1.5 degrees", True),
        ("Up by 1,5 degrees", True),
        ("Up by 15 degrees", False),
        ("Since 2001", True),
    ):
        assert (D.problems({**doc, "title": title}, t) == []) == fine, title


def test_a_row_that_cannot_be_read_is_never_passed_over():
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody"}
    raw = "year,v\n2001,1.5\n2002,about 2\n2003,3.5\n2004,4\nTotal,9\n"
    assert "Line 3 of a.csv says 'about 2'" in D.problems(doc, T.parse("a.csv", raw.replace("Total,9\n", "").encode()))[0]
    assert "Line 6 of a.csv says 'Total'" in D.problems(doc, T.parse("a.csv", raw.replace("about ", "").encode()))[0]
    assert D.problems({**doc, "from": 2003, "to": 2004}, T.parse("a.csv", raw.replace("Total,9\n", "").encode())) == []
    assert "nothing in the column 'year'" in D.problems(doc, T.parse("a.csv", b"year,v\n2001,1\n,2\n2003,3\n"))[0]


def test_a_mark_on_a_gap_says_so():
    t = T.parse("a.csv", b"year,v\n2001,1\n2002,\n2003,3\n")
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody", "marks": [{"x": 2002}]}
    assert D.problems(doc, t) == ["marks: 2002 has no value"]


def test_the_start_is_part_of_the_document():
    words, data = case("bars", start={"word": "decades"})
    assert D.problems(data, table("temperature.csv"), words) == []
    assert "word" in D.problems({**data, "start": {}}, table("temperature.csv"), words)[0]


QUAKES = b"year,lat,lon,mag,place\n1950,1,1,8.0,Assam\n1960,-39,-73,8.1,Valdivia\n1960,-38,-74,9.5,Concepcion\n1964,61,-147,9.2,Alaska\n"


def test_a_mark_that_can_be_two_rows_is_asked():
    t = T.parse("a.csv", QUAKES)
    doc = {"kind": "map", "file": "a.csv", "title": "x", "source": "nobody", "y": ["mag"], "marks": [{"x": 1960}]}
    assert "2 rows are called 1960: Valdivia, Concepcion" in D.problems(doc, t)[0]
    doc |= {"name": "place", "marks": [{"x": 1960, "name": "Concep"}]}
    assert D.problems(doc, t) == [] and D.resolve(doc, t).value(D.resolve(doc, t).marks[0]["k"]) == 9.5


def test_rows_from_new_to_old_are_no_record():
    t = T.parse("a.csv", b"when,v\nFY2024,9\nFY2023,7\nFY2022,5\n")
    doc = {"kind": "record", "file": "a.csv", "title": "x", "source": "nobody"}
    assert "from new to old" in D.problems(doc, t)[0] and D.problems({**doc, "kind": "bars"}, t) == []


@pytest.mark.parametrize(
    "cells",
    [
        ["H2 2023", "H1 2023", "H2 2022"], ["Dec-20", "Nov-20", "Oct-20"], ["02/01/21", "01/01/21", "31/12/20"],
        ["01/02/2021", "01/01/2021", "01/12/2020"], ["FY24", "FY23", "FY22"],
    ],
)  # fmt: skip
def test_rows_that_run_backwards_are_found(cells):
    t = T.parse("a.csv", ("when;v\n" + "".join(f"{c};{k + 1}.5\n" for k, c in enumerate(cells))).encode())
    doc = {"kind": "record", "file": "a.csv", "title": "x", "source": "nobody"}
    assert "from new to old" in D.problems(doc, t)[0]
    t = T.parse("a.csv", ("when;v\n" + "".join(f"{c};{k + 1}.5\n" for k, c in enumerate(reversed(cells)))).encode())
    assert D.problems(doc, t) == []


def test_days_that_were_read_as_numbers_are_found():
    t = T.parse("a.csv", b"Tag;v\n30.11;1,5\n1.12;2,5\n2.12;3,5\n")
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody", "y": ["v"], "x": "Tag"}
    assert "not in the order" in D.problems(doc, t)[0]


@pytest.mark.parametrize("name", ["radius (1000 km)", "R34_NE", "diameter (km)", "reach", "width in km"])
def test_a_reach_has_to_say_that_it_is_in_km(name):
    t = T.parse("a.csv", f"year,lat,lon,{name}\n2001,1,1,20\n2002,2,2,30\n".encode())
    doc = {"kind": "globe", "file": "a.csv", "title": "Far", "source": "nobody", "reach": name}
    assert "counted in km" in D.problems(doc, t)[0]
    good = T.parse("a.csv", b"year,lat,lon,far\n2001,1,1,20 km\n2002,2,2,30 km\n")
    assert D.problems({**doc, "reach": "far"}, good) == []


def test_two_marks_on_one_word_are_said():
    t = T.parse("a.csv", b"year,v\n2001,1.5\n2002,2.5\n2003,3.5\n")
    doc = {
        "kind": "bars",
        "file": "a.csv",
        "title": "x",
        "source": "nobody",
        "marks": [{"x": 2001, "t": 1.0}, {"x": 2002, "t": 1.0}],
    }
    assert "on the same word" in D.problems(doc, t)[0]


@pytest.mark.parametrize(
    "change", [{"marks": [{"x": 10**400}]}, {"from": 10**400}, {"title": "   "}, {"note": " "}, {"decimals": 1.0}]
)
def test_odd_values_are_answered_in_words(change):
    t = T.parse("a.csv", b"year,v\n2001,1.5\n2002,2.5\n")
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody", **change}
    assert bool(D.problems(doc, t)) == ("decimals" not in change)


def test_a_column_called_after_a_year_can_be_the_title():
    t = T.parse("a.csv", b"country,GDP 2019,GDP 2020\nPeru,1.5,2.5\nChad,3.5,4.5\n")
    doc = {"kind": "bars", "file": "a.csv", "title": "GDP 2020", "source": "nobody", "y": ["GDP 2020"]}
    assert D.problems(doc, t) == [] and D.problems({**doc, "title": "GDP 2019"}, t)


def test_the_average_of_three_and_four_tenths():
    t = T.parse("a.csv", b"year,v\n1,1.1\n2,2.2\n3,0.3\n4,0.4\n")
    doc = {
        "kind": "averages",
        "file": "a.csv",
        "title": "x",
        "source": "nobody",
        "groups": [{"from": 1, "to": 2}, {"from": 3, "to": 4}],
    }
    assert [g["mean"] for g in D.resolve(doc, t).groups] == [1.65, 0.35]


@pytest.mark.parametrize(
    "cells",
    [["08:00", "08:30", "09:00"], ["01/30", "01/31", "02/01"], ["Week 52", "Week 1"], ["Q1", "Q2", "Q3"], ["Round 1", "Round 2"]],
)
def test_rows_that_run_forward_are_fine(cells):
    t = T.parse("a.csv", ("when;v\n" + "".join(f"{c};{k + 1}.5\n" for k, c in enumerate(cells))).encode())
    assert D.problems({"kind": "lines", "file": "a.csv", "title": "x", "source": "nobody"}, t) == []


UNITS = b"month,temperature,rain\n2021-01,3.5,40\n2021-02,4.5,640\n2021-03,6.5,20\n"
IN_NAMES = "month,temperature (°C),rain (mm)\n2021-01,3.5,40\n2021-02,4.5,640\n2021-03,6.5,20\n".encode()
IN_CELLS = "month,temperature,rain\n2021-01,3.5 °C,40 mm\n2021-02,4.5 °C,640 mm\n2021-03,6.5 °C,20 mm\n".encode()


@pytest.mark.parametrize(
    "raw, y, unit, says",
    [
        (UNITS, ["temperature", "rain"], " °C", "would stand beside every line"),
        (IN_NAMES, ["temperature (°C)", "rain (mm)"], " °C", "'rain (mm)' is counted in mm"),
        (IN_CELLS, ["temperature", "rain"], " °C", "'rain' is counted in mm"),
        (IN_CELLS, ["rain"], " °C", "'rain' is counted in mm"),
        (IN_CELLS, ["temperature", "rain"], [" °C"], "Give one for each"),
        (IN_CELLS, ["temperature", "rain"], [" mm", " °C"], "'temperature' is counted in °C"),
        (UNITS, ["temperature", "rain"], [" °C", " mm"], ""),
        (IN_NAMES, ["temperature (°C)", "rain (mm)"], [" °C", " mm"], ""),
        (IN_CELLS, ["temperature", "rain"], None, ""),
        (UNITS, ["temperature"], " °C", ""),
        (IN_CELLS, ["rain"], " mm", ""),
        ("year,cost ($),share (%)\n2001,5,1\n2002,6,2\n".encode(), ["cost ($)"], " mn dollars", "is counted in"),
        ("year,cost ($),share (%)\n2001,5,1\n2002,6,2\n".encode(), ["share (%)"], " percent", ""),
        (b"year,change (male)\n2001,5\n2002,6\n", ["change (male)"], " °C", ""),
    ],
)
def test_a_unit_belongs_to_its_column(raw, y, unit, says):
    t = T.parse("a.csv", raw)
    doc = {"kind": "lines", "file": "a.csv", "y": y, "title": "Weather", "source": "the town"} | ({"unit": unit} if unit else {})
    found = "; ".join(D.problems(doc, t))
    assert says in found and bool(found) == bool(says), found


@pytest.mark.parametrize("name", ["week", "Week", "ISO week", "isoWeek", "week_no", "Kalenderwoche", "KW", "semaine"])
def test_a_week_is_no_month(name):
    rows = "".join(f"2021-{w:02d},{w}\n" for w in range(1, 11))
    col = T.parse("a.csv", f"{name},v\n{rows}".encode()).column(name)
    assert col.kind == "date" and col.step == "week" and not col.months
    assert col.names[0] == "Week 1, 2021" and [b - a for a, b in zip(col.places, col.places[1:])] == [7.0] * 9


@pytest.mark.parametrize(
    "name, cells, step, first",
    [
        ("month", ["2021-01", "2021-02"], "month", "January 2021"),
        ("when", ["2021-01", "2021-02"], "month", "January 2021"),
        ("when", ["2021-W05", "2021-W06"], "week", "Week 5, 2021"),
        ("x", ["KW 5 2021", "KW 6 2021"], "week", "Week 5, 2021"),
        ("week", ["202151", "202152", "202201"], "week", "Week 51, 2021"),
        ("week", ["2021-01-04", "2021-01-11"], "day", "4 January 2021"),
        ("weekday", ["2021-01", "2021-02"], "month", "January 2021"),
        ("month", ["2008-09", "2009-10", "2010-11"], "month", "September 2008"),
        ("season", ["2008-09", "2009-10", "2010-11"], "season", "2008-09"),
    ],
)
def test_what_a_column_of_dates_counts(name, cells, step, first):
    col = T.parse("a.csv", f"{name},v\n{''.join(f'{c},1.5{chr(10)}' for c in cells)}".encode()).column(name)
    assert (col.kind, col.step, col.names[0]) == ("date", step, first)


@pytest.mark.parametrize(
    "name, cells",
    [
        ("week", ["2021-5", "2021-6"]), ("week", ["2021/5", "2021/6"]), ("week", ["5/2021", "6/2021"]), ("week", ["05.2021", "06.2021"]), ("yearweek", ["2021-05", "2021-06"]),
        ("epiweek", ["202105", "202106"]), ("Wochennummer", ["2021-05", "2021-06"]), ("weekly", ["2021-05", "2021-06"]), ("YYYY-WW", ["2021-05", "2021-06"]),
    ],
)  # fmt: skip
def test_a_week_is_a_week_however_it_is_written(name, cells):
    col = T.parse("a.csv", f"{name},v\n{''.join(f'{c},1.5{chr(10)}' for c in cells)}".encode()).column(name)
    assert (col.step, col.names[0]) == ("week", "Week 5, 2021")


@pytest.mark.parametrize("name", ["month", "month (4 weeks)", "weeks per month", "month, not week", "week-ending month"])
def test_a_month_that_speaks_of_weeks_is_a_month(name):
    col = T.parse("a.csv", f'"{name}",v\n2021-01,1.5\n2021-02,2.5\n'.encode()).column(name)
    assert (col.step, col.names[0]) == ("month", "January 2021")


@pytest.mark.parametrize(
    "column, unit, fits",
    [
        ("power (mW)", " MW", False), ("power (mW)", " mW", True), ("length (m)", " M", False), ("length (mm)", " Mm", False), ("distance (km)", " million km", False),
        ("rain (mm)", "0 mm", False), ("rain (mm)", "00 mm", False), ("rain", "e6", False), ("rain", "-3", False), ("rain", " 000", False), ("temp_c", " \u00b0F", False), ("temp_c", " \u00b0C", True),
        ("temperature (deg C)", " \u00b0F", False), ("temperature (deg C)", " \u00b0C", True), ("price EUR", " $", False), ("price EUR", " \u20ac", True), ("price_usd", " \u20ac", False),
        ("sales in USD", " \u20ac", False), ("sales in USD", " dollars", True), ("rain (mm/day)", " inches", False), ("rain (mm) per day", " mm per day", True), ("rain (mm per year)", " \u00b0C", False),
        ("mm rain", " \u00b0C", False), ("rainMM", " \u00b0C", False), ("weight (tonnes)", " kg", False), ("weight (tonnes)", " t", True), ("time (min)", " h", False), ("pressure (Pa)", " bar", False),
        ("population (thousands)", " million", False), ("people (millions)", " million", True), ("GDP (billion $)", " $", False), ("GDP (billion $)", " bn dollars", True),
        ("sales (kEUR)", " \u20ac", False), ("sales (kEUR)", " thousand \u20ac", True), ("rate per 1000", "%", False), ("change (male)", " \u00b0C", True), ("rain", " mm", True), ("area", " km\u00b2", True), ("area (km2)", " km\u00b2", True), ("gas", " CO2", True),
    ],
)  # fmt: skip
def test_a_unit_is_the_one_of_the_name(column, unit, fits):
    t = T.parse("a.csv", f'year,"{column}"\n2001,3.5\n2002,4.5\n'.encode())
    doc = {"kind": "bars", "file": "a.csv", "y": [column], "title": "A", "source": "the town", "unit": unit}
    assert (D.problems(doc, t) == []) == fits, D.problems(doc, t)


@pytest.mark.parametrize(
    "cells, sound",
    [
        ("Apr-21, Aug-21, Feb-21, Jan-21, Jul-21", False), ("Apr 21, Aug 21, Feb 21", False), ("2021 April, 2021 August, 2021 December, 2021 February", False),
        ("1 Apr, 1 Aug, 1 Feb, 1 Jan", False), ("Week 1, Week 10, Week 11, Week 2", False), ("Day 1, Day 10, Day 2", False), ("Friday, Monday, Saturday, Sunday", False),
        ("2021M1, 2021M10, 2021M2", False), ("Q1 21, Q1 22, Q2 21", False), ("H1 2021, H1 2022, H2 2021", False), ("FY21, FY20, FY22", False), ("June, July, May", False),
        ("April, August, December, February", False), ("Jan-21, Feb-21, Mar-21", True), ("Week 51, Week 52, Week 1, Week 2", True), ("Q3 21, Q4 21, Q1 22", True),
        ("Monday, Tuesday, Wednesday", True), ("Saturday, Sunday, Monday", True), ("FY20, FY21, FY22", True), ("0-4, 5-9, 10-14", True), ("Under 5, 5 to 9, 10 to 14", True),
        ("Lagos, Lima, Oslo", True), ("1 Jan, 2 Jan, 1 Feb", True), ("Dec-20, Jan-21, Feb-21", True),
    ],
)  # fmt: skip
def test_a_line_runs_in_the_order_of_its_rows(cells, sound):
    rows = "".join(f'"{c}",{k + 1}\n' for k, c in enumerate(cells.split(", ")))
    t = T.parse("a.csv", f"when,v\n{rows}".encode())
    assert t.kind("when") == "text" or sound
    for kind in ("lines", "record"):
        assert (D.problems({"kind": kind, "file": "a.csv", "title": "A", "source": "the town"}, t) == []) == sound, cells
    rows = cells.split(", ")
    groups = [{"from": rows[0], "to": rows[0]}, {"from": rows[1], "to": rows[-1]}]
    assert (
        D.problems({"kind": "averages", "file": "a.csv", "title": "A", "source": "the town", "groups": groups}, t) == []
    ) == sound


def test_no_number_of_its_own_beside_a_row():
    assert "7" in wrong(marks=[{"x": 2024, "label": "7 degrees more", "word": "2024"}])[0]


def test_a_week_that_is_none_is_shown_as_it_is_written():
    t = T.parse("a.csv", b"week,v\n2021-51,1\n2021-52,2\n2021-53,3\n")  # 2021 had 52 weeks
    assert t.kind("week") == "text" and t.column("week").names[2] == "2021-53"


@pytest.mark.parametrize(
    "cells, says",
    [
        (["03/04/2021", "05/04/2021", "09/04/2021"], "3 April or the 4 March"),
        (["03/04/21", "05/04/21", "09/04/21"], "3 April or the 4 March"),
        (["April", "August", "December", "February", "January", "July"], "not in their order"),
        (["Apr", "Aug", "Dec", "Feb", "Jan", "Jul", "Jun", "Mar", "May", "Nov", "Oct", "Sep"], "not in their order"),
        (["January", "February", "March"], ""),
        (["November", "December", "January", "February"], ""),
        (["Lagos", "Lima", "Oslo"], ""),
        (["04/04/2021", "05/05/2021"], ""),
        (["13/04/21", "14/04/21", "20/04/21"], "place in time"),
        (["01/02/2021", "01/03/2021", "01/04/2021"], ""),  # even steps, whichever of the two is meant
    ],
)
def test_rows_without_a_sure_place_in_time_are_no_line(cells, says):
    t = T.parse("a.csv", f"day,v\n{''.join(f'{c},{k + 1}{chr(10)}' for k, c in enumerate(cells))}".encode())
    doc = {"file": "a.csv", "title": "Weather", "source": "the town"}
    for kind in ("lines", "record"):
        found = "; ".join(D.problems({**doc, "kind": kind}, t))
        assert says in found and bool(found) == bool(says), found
    assert D.problems({**doc, "kind": "bars"}, t) == []  # every bar has its name as it is written


def test_a_source_may_be_two_letters():
    assert wrong(source="UN") == [] and wrong(source="EU") == [] and wrong(source="U") != []


def numbers_of(raw, **doc):
    """(what is wrong, the rows as they are drawn)"""
    t = T.parse("a.csv", raw.encode())
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody", **doc}
    found = D.problems(doc, t)
    return "; ".join(found), None if found else D.resolve(doc, t)


@pytest.mark.parametrize(
    "name, cells, says",
    [
        ("week", "50 51 52 1 2", "52, then 1"), ("month", "11 12 1 2", "12, then 1"), ("KW", "50 51 52 1", "52, then 1"), ("hour", "22 23 0 1", "23, then 0"),
        ("day", "30 31 1 2", "31, then 1"), ("month", "3 1 2", "3, then 1"), ("month", "12 1", "12, then 1"), ("month", "11 1 3", "11, then 1"), ("month", "2 1 12 11", "1, then 12"), ("week", "1 52 51 50", "1, then 52"), ("week", "3 2 1 52", "1, then 52"), ("hour", "0 23 22 21", "0, then 23"), ("month", "2 1 3", "2, then 1"),
        ("month_no", "11 12 1 2", "12, then 1"), ("Stunde", "20 22 0 2", "22, then 0"), ("quarter", "3 4 1 2", "4, then 1"), ("when", "51 52 1 2", "52, then 1"),
        ("minute", "30 45 0 15", "45, then 0"), ("week", "50 51  1 2", "51, then 1"),
        ("week", "1 2 50 51", ""), ("week", "5 4 3 2", ""), ("month", "2 1", ""), ("hour", "0 6 12 18", ""), ("day", "9 8 6 1", ""),
        ("time", "20 23 2 5", "23, then 2"), ("Period", "50 52 1 2", "52, then 1"), ("Qtr", "3 4 1 2", "4, then 1"), ("mo", "9 11 2 4", "11, then 2"), ("DOY", "350 360 5 20", "360, then 5"),
        ("Kalendermonat", "9 11 2 4", "11, then 2"), ("day of the year", "350 360 5 20", "360, then 5"), ("ISO week no", "50 52 2 4", "52, then 2"),
        ("hours of sleep", "8 6 7 5", ""), ("days since sowing", "9 3 6 1", ""), ("hours studied", "10 40 2 5", "40, then 2"), ("year", "2001 2002 1990 1991", ""), ("size", "10 40 2 5", "40, then 2"), ("day", "1 2 3 4", ""), ("date", "2001 2010 2005", ""), ("time", "2001 2010 2005", ""), ("hours per year", "1200 1300 1000 1100", "1300, then 1000"), ("day", "1000 2000 500 700", "2000, then 500"),
        ("time", "2200 2300 0 100", "2300, then 0"), ("hour", "2200 2300 0 100", "2300, then 0"), ("time", "2300 100", "2300, then 100"), ("time", "2330 2345 0 15 30", "2345, then 0"),
        ("clock", "2200 2300 100 200", "2300, then 100"), ("time", "2300 2400 100", "2400, then 100"), ("hour", "2100 0 2300 100 2200", "2300, then 100"), ("hhmmss", "220000 230000 0 10000", "230000, then 0"),
        ("time", "22.5 23.5 0.5 1.5", "23.5, then 0.5"), ("time", "0 600 1200 2359", ""), ("hour", "2200 1200 600 0", ""),
        ("Week starting", "51 52 2 3", "52, then 2"), ("weekofyear", "50 51 52 2 3", "52, then 2"), ("Month of sale", "10 12 2 3", "12, then 2"), ("Month of sale", "10 2 12 3", "12, then 3"),
        ("hour", "18 12 19 13", "18, then 12"), ("hour", "22 0 23 1", "22, then 0"), ("step", "4 3 9 8", "3, then 9"), ("step", "3 1 2", ""),
        ("step", "1 2 3 9", ""), ("step", "9 5 3 1", ""), ("step", "5 1 7 2", ""), ("step", "2 1", ""), ("year", "98 99 0 1", "99, then 0"),
    ],
)  # fmt: skip
def test_rows_that_begin_again_are_asked(name, cells, says):
    raw = f"{name},v\n" + "".join(f"{c},{k + 1}\n" for k, c in enumerate(cells.split(" ")) if c)
    for kind in ("bars", "lines", "record"):
        wrong_, _ = numbers_of(raw, kind=kind, x=name)
        assert says in wrong_ and bool(wrong_) == bool(says), wrong_
    lines = raw.splitlines()
    raw = "\n".join([f"{lines[0]},lat,lon", *(f"{r},1,{k}" for k, r in enumerate(lines[1:]))])
    wrong_, _ = numbers_of(raw, kind="map", x=name)
    assert says in wrong_ and bool(wrong_) == bool(says), wrong_


ORDERED = "Week #|Month #|Week N\u00ba|Week:|Fiscal week|Work week|Trading day|Hour (EST)|Hour ending|Month index|Week ID|Tag im Monat|Jour du mois|obs hour|time|weeks|hours|local time|Time (h)|time_h|Time (24h)|Time (EST)|Start time|Time of day|KW|Mes del a\u00f1o|week_no|ISO week|Week starting|weekofyear|dayofyear|hour_beginning|Month of sale|Week of the season"
AMOUNTS = "hours of sleep|days since sowing|minutes played|weeks on air|candidate|Candidate No|update|sentiment|Lifetime|reaction time (ms)|Time to failure|sales per day|price|Power (kW)|Engine kW|kW|Power (W)|Dia (mm)|Day length (h)|Day rate|Month salary|30 day mortality|Quarter mile time|day trips|Jours de pluie|Horas de sol|wet days|Time (ms)"


@pytest.mark.parametrize("name", ORDERED.split("|") + AMOUNTS.split("|"))
def test_an_hour_is_a_time_and_hours_of_sleep_are_an_amount(name):
    for cells, any_name in (("50 52 2 4", True), ("12 18 0 6 13 19", False)):  # a run that is cut once is asked about everywhere
        raw = f'"{name}",v\n' + "".join(f"{c},{k + 1}\n" for k, c in enumerate(cells.split()))
        assert bool(numbers_of(raw, x=name)[0]) == (any_name or name in ORDERED.split("|")), cells


def test_a_stretch_of_rows_that_begin_again_is_asked_too():
    raw = "week,v\n50,1\n51,2\n52,3\n1,4\n2,5\n"
    assert "52, then 1" in numbers_of(raw, **{"from": 2, "to": 50})[0]
    from rushes.scenes.numbers import wish

    with pytest.raises(ValueError, match="52, then 1"):
        wish.read("as bars, mark the last, source NASA", T.parse("a.csv", raw.encode()))
    assert "52, then 1" in numbers_of(raw, kind="averages", groups=[{"from": 1, "to": 2}, {"from": 50, "to": 52}])[0]


def test_a_place_is_never_drawn_unless_it_is_named():
    raw = "time,latitude,wind,longitude\n2001,1,5,3\n2002,2,6,4\n"
    _, s = numbers_of(raw)
    assert s.y == ["wind"]
    assert "no column of numbers to draw" in numbers_of("time,latitude,longitude\n2001,1,3\n2002,2,4\n")[0]
    _, s = numbers_of(raw, y=["latitude"])
    assert s.y == ["latitude"]


@pytest.mark.parametrize("kind", ["map", "globe"])
@pytest.mark.parametrize(
    "row, y, says",
    [
        ("1960,-39.8,-73.2,,20", ["mag"], "'mag'"), ("1960,-39.8,-73.2,n/a,20", ["mag"], "'mag'"), ("1960,-39.8,-73.2,0,20", ["mag"], "0"),
        ("1960,,-73.2,9.5,20", None, "'lat'"), ("1960,-39.8,,9.5,20", None, "'lon'"), ("1960,,,9.5,20", None, "'lat'"),
        ("1960,-39.8,-73.2,,20", None, ""), ("1960,-39.8,-73.2,9.5,20", ["mag"], ""), ("1960,,,,", ["mag"], ""),
    ],
)  # fmt: skip
def test_no_place_is_left_out_without_a_word(kind, row, y, says):
    raw = f"year,lat,lon,mag,reach (km)\n1952,52.6,159.8,9.0,20\n{row}\n1964,60.9,-147.3,9.2,20\n2011,38.3,142.4,9.1,20\n"
    found, s = numbers_of(raw, kind=kind, **({"y": y} if y else {}))
    assert (says in found and "Line 3 of a.csv" in found) if says else not found, found
    assert says or len(s.rows) == (3 if row.endswith(",,") else 4)
    assert numbers_of(raw, kind=kind, **{"from": 1964}, **({"y": y} if y else {}))[0] == ""  # it is not among the rows then


def test_a_dot_too_small_to_be_seen_is_named():
    raw = "year,lat,lon,people\n1952,52,15,37000000\n1960,-39,-73,50\n1964,60,-14,2000000\n"
    assert "Line 3 of a.csv has 50 in the column 'people'" in numbers_of(raw, kind="map", y=["people"])[0]
    assert numbers_of(raw.replace(",50\n", ",90000\n"), kind="map", y=["people"])[0] == ""


@pytest.mark.parametrize("row", [",,,,Lisbon", ",,,7,Lisbon"])
def test_a_place_without_its_year_is_named(row):
    raw = f"year,lat,lon,mag,place\n1952,52,15,8,Rome\n{row}\n1964,60,-14,9,Oslo\n"
    assert "Line 3 of a.csv" in numbers_of(raw, kind="map")[0]
    assert "Line 3 of a.csv" in numbers_of("country,v,w\nPeru,1,2\n,,5\nMali,2,4\n", y=["v"])[0]


@pytest.mark.parametrize(
    "name",
    [
        "latitude (deg)",
        "Lat.",
        "lat_deg",
        "start_lat",
        "decimalLatitude",
        "reclat",
        "LATITUDE N",
        "latitud",
        "lats",
        "latdeg",
        "LATDD",
        "CLAT",
        "centerlat",
        "wgs84lat",
        "long.",
        "pickup_long",
        "Breitengrad",
        "\u7eac\u5ea6",
    ],
)
def test_a_place_by_another_name_is_no_default(name):
    found, s = numbers_of(f"year,{name},mag\n2001,1,5\n2002,2,6\n")
    whole = any(w in name.lower() for w in ("latitud", "grad", "\u5ea6"))  # a short name alone can be something else
    assert s.y == ["mag"] if whole else f"{name!r} of a.csv can be a" in found
    other = re.sub("(?i)lat", "lon", name) if "lat" in name.lower() else re.sub("(?i)long", "lat", name)
    if not whole:  # beside its partner it is a place
        assert numbers_of(f"year,{name},{other},mag\n2001,1,3,5\n2002,2,4,6\n")[1].y == ["mag"]


LONG = "date,Long,Short\n2024-01-01,500,100\n2024-01-02,600,110\n2024-01-03,650,90\n"


def saved(raw, title, **more):
    """A picture as an earlier version kept it: with the checksum of its file, and without the names of its columns."""
    return numbers_of(raw, title=title, sha256=T.parse("a.csv", raw.encode()).sha256, **more)


def test_long_beside_short_is_no_longitude():
    for of in (saved, lambda raw, title: numbers_of(raw, title=title)):
        assert of(LONG, "Long positions")[1].y == ["Long"]
        assert "Short" not in of(LONG, "Long positions")[0]
    assert saved(LONG, "Short positions")[1].y == ["Short"]
    found, _ = saved(LONG, "Positions")  # one version drew Long, a later one Short: nothing says which this was
    assert "'Long'" in found and "'Short'" in found and "as y" in found
    found, _ = numbers_of(LONG, title="Positions")
    assert "'Long' of a.csv can be a longitude" in found and "Short" in found and "y" in found
    assert "names the column 'Short'" in numbers_of(LONG, title="Short positions")[0]
    assert numbers_of(LONG, title="Positions", y=["Short"])[1].y == ["Short"]
    assert numbers_of("date,Long\n2024-01-01,500\n2024-01-02,600\n")[1].y == ["Long"]  # there is no other one
    found, _ = numbers_of("Long,Short\n5,1\n6,2\n")
    assert "'Long' of a.csv can be a longitude" in found and "as x" in found


def test_how_long_is_a_time():
    raw = "name,How long (min),Rating\nAnna,30,4\nBert,45,5\n"
    assert numbers_of(raw)[1].y == ["How long (min)"] and saved(raw, "How long films are")[1].y == ["How long (min)"]
    assert saved(raw, "The rating")[1].y == ["Rating"]  # as the title says, and as one version drew it
    assert "names the column 'Rating'" in numbers_of(raw, title="The rating")[0]
    for name in ("Long (EUR)", "Lat (ms)", "Lon (m)"):
        assert numbers_of(f"name,{name},Rating\nAnna,30,4\nBert,45,5\n")[1].y == [name]


def test_a_place_has_its_partner_and_lies_on_the_globe():
    assert numbers_of("city,lat,long,v\nRome,41,12,5\nOslo,59,10,6\n")[1].y == ["v"]
    for raw in (
        "city,lat,long,v\nRome,4100000,1200000,5\nOslo,5900000,1000000,6\n",
        "city,lat,end_long,v\nRome,41,12,5\nOslo,59,10,6\n",
    ):
        assert "'lat' of a.csv can be a latitude" in numbers_of(raw)[0]
    assert numbers_of("city,lat,long,v\nRome,41.902,12.496,5\nOslo,59.911,10.757,6\n")[1].y == ["v"]
    assert numbers_of("city,start_lat,start_lng,v\nRome,41,12,5\nOslo,59,10,6\n")[1].y == ["v"]


def test_a_title_that_names_another_column_is_asked():
    raw = "year,births,deaths,births in towns\n2001,5,3,1\n2002,6,4,2\n"
    assert "names the column 'deaths'" in numbers_of(raw, title="Fewer Deaths")[0]
    assert "names the column 'births in towns'" in numbers_of(raw, title="Births in towns")[0]
    for title in ("Births and deaths", "People"):
        assert numbers_of(raw, title=title)[1].y == ["births"]
    for title in ("Fewer Deaths", "People"):  # it was kept, and every version drew this
        assert saved(raw, title)[1].y == ["births"]


def test_a_saved_picture_of_a_place_is_drawn_or_asked_and_never_another():
    raw = "city,latitude,longitude,wind (knots)\nRome,41,12,5\nOslo,59,10,6\n"
    assert saved(raw, "Latitude of two cities")[1].y == ["latitude"]
    assert saved(raw, "Wind in two cities")[1].y == ["wind (knots)"]
    for title in ("Two cities", "Wind by latitude"):  # one version drew this, and another that
        found, _ = saved(raw, title)
        assert "'latitude'" in found and "'wind (knots)'" in found, title
    found, _ = saved("lat,lon,mag,city\n1,3,5,Rome\n2,4,6,Oslo\n", "Two cities", y=["mag"])
    assert "'lat'" in found and "'city'" in found and "as x" in found


def test_the_columns_that_were_chosen_are_written_down():
    t = T.parse("a.csv", LONG.encode())
    doc = {"kind": "bars", "file": "a.csv", "title": "Long positions", "source": "nobody"}
    assert D.settled(doc, t) == {**doc, "x": "date", "y": ["Long"]}
    t = T.parse("a.csv", b"year,lat,long,v\n2001,1,2,3\n2002,2,3,4\n")
    assert D.settled({**doc, "kind": "map"}, t) == {**doc, "kind": "map", "x": "year", "lat": "lat", "lon": "long"}


def test_a_small_letter_beside_a_place_is_its_side_or_asked():
    _, s = numbers_of("time,lat,lon\n2001,25.1n,78.6w\n2002,26n,79w\n", kind="map")
    assert s.table.column("lon").values == (-78.6, -79.0) and s.table.column("lat").values == (25.1, 26.0)
    for name, cell in (
        ("lon", "78w"),
        ("lat", "30 s"),
        ("Longitude", "78w"),
        ("start_lon", "78w"),
        ("lon (deg)", "78W"),
        ("long.", "78w"),
    ):
        found, _ = numbers_of(f"time,{name}\n2001,{cell}\n2002,{cell}\n", y=[name])
        assert "can be a side of the globe" in found
    assert numbers_of("time,latency\n2001,30 s\n2002,40 s\n")[0] == ""


def test_a_minus_that_speaks_against_its_side_is_asked():
    found, _ = numbers_of("year,lat,lon\n2001,-25.1n,78.6w\n2002,26n,79w\n", kind="map")
    assert found.startswith("Line 2 of a.csv: '-25.1n'") and "minus" in found
    found, _ = numbers_of("year,lat,lon\n2001,25.1N,78W\n2002,-26N,79W\n2003,-27N,80W\n", kind="map")
    assert found.startswith("Lines 3 and 4 of a.csv: '-26N'")
    assert numbers_of("year,lat,lon\n2001,95,1\n2002,26,2\n2003,200,3\n", kind="map")[0].startswith(
        "Lines 2 and 4 of a.csv: the latitude 95 is"
    )
    assert numbers_of("year,lat,lon\n2001,-25.1N,-78.6E\n2002,-26N,-79E\n", kind="map")[0]
    _, s = numbers_of("year,lat,lon\n2001,-25.1S,-78.6W\n2002,-26S,-79W\n", kind="map")
    assert s.table.column("lat").values == (-25.1, -26.0)
    assert (
        "Line 3 of a.csv: the longitude 190w is not on the globe"
        == numbers_of("year,lat,lon\n2001,25.1n,78.6w\n2002,26n,190w\n", kind="map")[0]
    )


def test_a_title_names_a_column_however_it_is_written():
    for raw, title, column in (
        ("year,GDP (USD),GDP (EUR)", "GDP (EUR)", "GDP (EUR)"),
        ("year,temp (min),temp (max)", "Temp (max) in May", "temp (max)"),
        ("year,temp (min),temp (max)", "Max temp in May", "temp (max)"),
        ("year,temp_min,temp_max", "The max temp", "temp_max"),
        ("year,GDP (USD),GDP (EUR)", "GDP in EUR", "GDP (EUR)"),
        ("year,deaths,birthRate", "Birth rate", "birthRate"),
        ("year,deaths,birth rate", "The birth-rate", "birth rate"),
        ("year,rain,death", "Deaths", "death"),
        ("year,rain,deaths", "One death", "deaths"),
        ("year,B,A", "A", "A"),
    ):
        table_ = f"{raw}\n2001,10,20\n2002,11,21\n"
        assert f"names the column {column!r}" in numbers_of(table_, title=title)[0], title
    found, _ = numbers_of("year,temp (min),temp (max)\n2001,10,20\n2002,11,21\n", title="Temp in May")
    assert "'temp (min)' or 'temp (max)'" in found
    assert numbers_of("year,temp (min),temp (max)\n2001,10,20\n2002,11,21\n", title="Temp (min) in May")[1].y == ["temp (min)"]
    assert numbers_of("year,B,A\n2001,10,20\n2002,11,21\n", title="A dry year")[1].y == ["B"]


def test_what_only_one_version_could_draw_is_drawn_as_it_was():
    assert saved("city,latitude\nRome,41\nOslo,59\n", "Two cities")[1].y == ["latitude"]
    _, s = saved("lat,start_lng,mag\n10,5,1\n20,6,2\n30,7,3\n", "Mag by place")
    assert (s.x, s.y) == ("lat", ["start_lng"])


@pytest.mark.parametrize(
    "columns, title, drawn",
    [
        ("births,birth", "Birth", ""), ("goals,goal", "Goal", ""), ("GDP (USD),GDP", "GDP", ""), ("temp (max),temp", "temp", ""), ("deaths,CO2Level", "CO2 level", ""),
        ("births,\u4eba\u53e3", "\u4eba\u53e3\u589e\u957f", ""), ("births,cafe\u0301", "Caf\u00e9", ""),
        ("birth,births", "Birth", "birth"), ("rate,rates (net)", "Rate", "rate"), ("GDP,GDP (EUR)", "GDP", "GDP"), ("birth,births", "Births", ""),
        ("temp,temp (max)", "The max temp", ""), ("births,births (net)", "Net births", ""), ("GDP,GDP (EUR)", "GDP in EUR", ""), ("sales,sales net", "Net sales", ""),
        ("people,loss", "Los Angeles grows", "people"), ("people,news", "New York grows", "people"), ("people,share of work", "Work is a share of life", "people"),
        ("deathRate,death_rate", "death_rate", ""), ("pop,Pop", "Pop", ""), ("pop,Pop", "pop", "pop"), ("A (x),B (x)", "B", ""),
    ],
)  # fmt: skip
def test_the_very_name_counts_before_one_like_it(columns, title, drawn):
    for kind in ("bars", "lines"):
        found, s = numbers_of(f"year,{columns}\n2001,10,20\n2002,11,21\n", title=title, kind=kind)
        assert s.y == [drawn] if drawn else f"names the column {columns.split(',')[1]!r}" in found, found


def test_a_kept_title_with_a_name_of_one_letter_decides_nothing_wrong():
    for title in ("v by lat", "Lat and V"):
        found, _ = saved("city,lat,v\nRome,1.1,2\nOslo,1.4,2\nBonn,1,2\n", title)
        assert "'lat'" in found and "'v'" in found


def test_lines_that_a_title_names_together_are_asked():
    raw = "year,births,deaths\n2001,5,3\n2002,6,4\n"
    assert "'births' and 'deaths'" in numbers_of(raw, kind="lines", title="Births and deaths")[0]
    assert numbers_of(raw, kind="lines", title="Births and deaths", y=["births", "deaths"])[0] == ""


def test_places_that_are_missing_are_named_for_every_column():
    raw = "year,lat,lon,v\n2001,,1,5\n2002,2,,5\n2003,3,3,\n2005,5,5,5\n2006,6,6,6\n"
    found, _ = numbers_of(raw, kind="map", y=["v"])
    assert all(f"Line {n} of a.csv has nothing in the column {c!r}" in found for n, c in ((2, "lat"), (3, "lon"), (4, "v")))


def test_every_line_that_cannot_be_read_is_named():
    assert (
        "Lines 3 and 4 of a.csv are filled in, but have nothing in the column 'year'" in numbers_of("year,v\n2001,1\n,2\n,3\n")[0]
    )
    found, _ = numbers_of("year,v\n2001,1\n2002,x\n2003,3\n2004,y\n2005,5\n2006,6\n")
    assert "Line 3 of a.csv says 'x'" in found and "Line 5 of a.csv says 'y'" in found


def test_a_map_only_one_version_could_draw_is_drawn():
    assert saved("longitude,latitude,city,mag\n1,2,Rome,5\n2,3,Oslo,6\n", "Two", kind="map")[1].x == "longitude"


def test_the_advice_fits_the_column():
    assert "2021-W52" in numbers_of("week,v\n51,1\n52,2\n1,3\n")[0]
    found, _ = numbers_of("Season,v\n2023,1\n2024,2\n2021,3\n2022,4\n")
    assert "Sort them" in found and "W52" not in found


def test_every_line_is_named_at_once():
    raw = "year,lat,lon,cases\n" + "".join(f"{2000 + k},{k},1,{0 if k % 3 == 0 else 50}\n" for k in range(1, 10))
    assert "Lines 4, 7 and 10 of a.csv have 0 in the column 'cases'" in numbers_of(raw, kind="map", y=["cases"])[0]
    assert (
        "Lines 4, 7 and 10 of a.csv have nothing in the column 'cases'"
        in numbers_of(raw.replace(",0\n", ",\n"), kind="map", y=["cases"])[0]
    )
    raw = "country,v\nPeru,\nChad,4\nMali,\n"
    assert (
        "Lines 2 and 4 of a.csv have nothing in the column 'v', and the picture would leave out 'Peru' and 'Mali'"
        in numbers_of(raw)[0]
    )


def test_a_word_that_only_looks_like_a_place_is_a_column_like_others():
    for name in ("Longitudinal score", "p99_lat", "lat ms", "latency", "long jump", "platform"):
        assert numbers_of(f"year,{name}\n2001,1\n2002,2\n")[1].y == [name]
    _, s = numbers_of("Latitude zone,temp\nTropics,25\nTemperate,12\nPolar,-10\n")
    assert (s.x, s.y) == ("Latitude zone", ["temp"])


def test_the_rows_are_never_ordered_by_a_place_unless_it_is_named():
    _, s = numbers_of("lat,lon,mag,city\n1,3,5,Rome\n2,4,6,Oslo\n")
    assert (s.x, s.y) == ("city", ["mag"])
    for kind in ("bars", "map"):
        assert "Name it as x" in numbers_of("lat,lon,mag\n1,3,5\n2,4,6\n", kind=kind)[0]
        assert numbers_of("lat,lon,mag\n1,3,5\n2,4,6\n", kind=kind, x="mag", y=["mag"] if kind == "map" else ["lat"])[0] == ""


def test_a_place_without_its_reach_is_named():
    raw = "year,lat,lon,reach (km)\n1952,52.6,159.8,20\n1960,-39.8,-73.2,\n1964,60.9,-147.3,20\n"
    assert "Line 3 of a.csv has nothing in the column 'reach (km)'" in numbers_of(raw, kind="globe", reach="reach (km)")[0]


@pytest.mark.parametrize("last", ["Chad,\nMali,3\n", "Mali,3\nChad,n/a\n"])
def test_a_name_without_a_value_is_not_left_out_without_a_word(last):
    raw = "country,v\nPeru,1\n" + last
    line = 3 if last.startswith("Chad") else 4
    assert f"Line {line} of a.csv has nothing in the column 'v'" in numbers_of(raw)[0]
    assert "Line 3 of a.csv" in numbers_of("team,v\nTeam 1,4\nTeam 2,\nTeam 3,5\nTeam 4,6\n")[0]
    assert "Line 5 of a.csv" in numbers_of("month,v\nJan,1\nFeb,2\nMar,3\nApr,\n", kind="record")[0]
    assert "Lines 2 and 5 of a.csv" in numbers_of("country,v\nPeru,\nChad,4\nMali,6\nKenya,\n", kind="lines")[0]
    assert "Line 5 of a.csv" in numbers_of("country,v\nPeru,3\nChad,4\nMali,6\nKenya,\n", kind="lines")[0]
    assert numbers_of("country,v\nPeru,3\nChad,\nMali,6\nKenya,5\n", kind="lines")[0] == ""  # an open line under its name
    assert numbers_of("year,v\n2001,1\n2002,\n2003,3\n")[0] == ""


@pytest.mark.parametrize(
    "columns, title, drawn",
    [
        ("births,deaths per 1000 people", "Deaths are falling", "deaths per 1000 people"), ("births,GDP_per_capita", "GDP since 2001", "GDP_per_capita"),
        ("rain,windSpeed (km/h)", "The wind in Bergen", "windSpeed (km/h)"), ("rain,temp in the city", "Temp in the garden", "temp in the city"),
        ("deaths,death rate", "Deaths", "deaths"), ("births,number of deaths", "The number of people", "births"), ("births,total cost", "In total", "births"),
        ("births per 1000,deaths per 1000", "Births and deaths", "births per 1000"), ("rain,wind speed at noon,wind gusts at noon", "Wind gusts in May", "wind gusts at noon"),
        ("anomaly,is estimate", "The world is getting warmer", "anomaly"), ("arrivals,on time", "Trains on the rise", "arrivals"),
        ("price,for export", "Coffee for everyone", "price"), ("co2,year over year change", "Year after year it climbs", "co2"),
        ("China exports,US exports", "The US is falling behind", "US exports"), ("budget,IT spending", "IT costs more", "IT spending"),
        ("budget,IT spending", "Did it cost more", "budget"), ("wages,hours worked", "Hours are falling", "hours worked"), ("tv,news reports", "News is dying", "news reports"),
        ("revenue,top 10 share", "The top of the hill", "revenue"), ("price,not sold", "It is not over", "price"),
        ("rain,windmills built", "The wind in Bergen", "rain"), ("births,deaths per 1000", "A town", "births"),
    ],
)  # fmt: skip
def test_a_title_that_names_the_start_of_a_name_chooses_that_column(columns, title, drawn):
    cells = ["10", "20", "30"][: len(columns.split(","))]
    raw = f"year,{columns}\n2001,{','.join(cells)}\n2002,{','.join(c + '.5' for c in cells)}\n"
    found, s = numbers_of(raw, title=title)
    assert found == "" and s.y == [drawn]
    t = T.parse("a.csv", raw.encode())
    assert D.settled({"kind": "bars", "file": "a.csv", "title": title, "source": "nobody"}, t)["y"] == [drawn]


def test_a_start_that_two_names_share_is_asked():
    raw = "year,{}\n2001,10,20,30\n2002,11,21,31\n"
    for columns in ("temp max,temp min,rain", "rain,temp max,temp min"):
        found, _ = numbers_of(raw.format(columns), title="The temp in May")
        assert "'temp max' or 'temp min'" in found and "as y" in found
        assert numbers_of(raw.format(columns), title="The temp in May", y=["temp min"])[1].y == ["temp min"]
    found, _ = numbers_of("year,births,deaths per 1000\n2001,5,3\n2002,6,4\n", title="Births and deaths", kind="lines")
    assert "'births' and 'deaths per 1000'" in found and "as y" in found
    found, s = numbers_of("year,deaths,deaths per 1000\n2001,5,3\n2002,6,4\n", title="Deaths", kind="lines")
    assert found == "" and s.y == ["deaths"]
    found, _ = numbers_of(raw.format("rain,births per 1000,deaths per 1000"), title="Births and deaths", kind="lines")
    assert "'births per 1000'" in found and "'deaths per 1000'" in found and "as y" in found


def test_a_short_table_is_only_asked_about_when_both_runs_have_two_rows():
    def rows(cells):
        return numbers_of("share,v\n" + "".join(f"{c},{k + 1}\n" for k, c in enumerate(cells.split())))

    for cells in ("30 40 10", "30 10 20", "30 10", "40 50 60 10", "50 10 20 30", "10 30 20", "20 40 10"):
        found, s = rows(cells)
        assert found == "" and s.at == sorted(s.at), cells
    for cells in ("30 40 10 20", "30 40 50 10 20", "20 10 40 30"):
        assert "which came first is not said" in rows(cells)[0], cells


@pytest.mark.parametrize("name", ["TIME", "TIME_PERIOD", "Time period", "time_period", "time"])
def test_years_in_a_column_called_time_are_years(name):
    for years in ("2010 2011 2000 2001", "2019 2020 2021 2015 2016", "2020 2015 2010 2012", "1990 2000 1950 1960"):
        found, s = numbers_of(f"{name},v\n" + "".join(f"{y},{k + 1}\n" for k, y in enumerate(years.split())))
        assert found == "" and s.at == sorted(s.at), years
    for hours in ("2200 2300 0 100", "51 52 1 2"):  # and what is no year is none
        assert "which came first" in numbers_of(f"{name},v\n" + "".join(f"{h},{k + 1}\n" for k, h in enumerate(hours.split())))[0]


def test_hours_of_the_evening_are_no_years():
    for name, times in (
        ("time", "2000 2100 1800 1930"),
        ("Time", "1807 1932 2115 1010 1122"),
        ("TIME", "1800 1930 2100 1000 1130"),
    ):
        raw = f"{name},v\n" + "".join(f"{t},{k}\n" for k, t in enumerate(times.split()))
        assert "which came first" in numbers_of(raw)[0], name


def test_a_title_that_says_a_year_chooses_no_column():
    raw = "year,revenue,2020 budget\n2019,5,3\n2020,6,4\n"
    assert numbers_of(raw, title="What happened after 2020")[1].y == ["revenue"]


def test_a_kept_picture_reads_its_header_as_it_did():
    assert saved("region,Year_,v\nNorth,2001,5\nSouth,2002,6\n", "Regions")[1].y == ["Year_"]


def test_the_years_of_a_table_of_the_statistics_office_order_its_rows():
    raw = "geo,TIME_PERIOD,OBS_VALUE\nNorway,2002,3\nNorway,2003,5\nNorway,2001,4\n"
    _, s = numbers_of(raw)
    assert (s.x, s.y, s.at) == ("TIME_PERIOD", ["OBS_VALUE"], [2001.0, 2002.0, 2003.0])


@pytest.mark.parametrize("window", [{"from": 2020}, {"to": 2023}, {"from": 2020, "to": 2023}])
def test_an_average_never_loses_rows_outside_the_picture(window):
    t = T.parse("rain.csv", b"year,rain\n2019,100\n2020,2\n2021,4\n2022,8\n2023,10\n2024,100\n")
    groups = [{"from": 2019, "to": 2021}, {"from": 2022, "to": 2024}]
    doc = {"kind": "averages", "file": t.name, "title": "Rain", "source": "Town", "groups": groups}
    assert [g["mean"] for g in D.resolve(doc, t).groups] == [106 / 3, 118 / 3]
    assert "outside" in " ".join(D.problems(doc | window, t))
    with pytest.raises(ValueError, match="outside"):
        D.resolve(doc | window, t)


@pytest.mark.parametrize("value, other", [("-7", "+7"), ("7", "−7"), ("7", "-7"), ("-0.00001", "+0.00001"), ("1.5", "−1,5")])
def test_a_number_keeps_its_sign(value, other):
    t = T.parse("change.csv", f"year,change\n2022,4\n2023,{value}\n".encode())
    doc = {"kind": "bars", "file": t.name, "title": "Change", "source": "Town"}
    assert not D.problems(doc | {"title": f"Change in 2023 was {value}"}, t)
    for field in [{"title": f"Change in 2023 was {other}"}, {"note": other}, {"marks": [{"x": 2023, "label": other}]}]:
        assert D.problems(doc | field, t)


def test_the_sign_of_a_number_in_the_words_counts_too():
    for said in ("minus seven", "−7", "-7", "minus 7", "seven below zero"):
        heard = D.spoken(timed(f"It was {said}"))
        assert -7 in heard and 7 not in heard
    assert D.figures("2021-2023, CO2, −.25 and +1e-5") == [{2021}, {2023}, {-0.25}, {0.00001}]


def test_another_rows_measurement_cannot_supply_the_value():
    t = T.parse("change.csv", b"year,change\n2021,-5\n2022,7\n2023,-7\n")
    doc = {"kind": "bars", "file": t.name, "title": "Change", "source": "Town"}
    for year, correct, wrong in [(2022, "+7", "-7"), (2023, "−7", "+7")]:
        for value, ok in [(correct, True), (wrong, False), ("-5", False)]:
            for field in [{"title": f"{year}: {value}"}, {"marks": [{"x": year, "label": value}]}]:
                assert (D.problems(doc | field, t) == []) == ok
            assert not D.problems(doc | {"title": f"Change in {year} was {value}"}, t)


SALES = "year,sales\n2021,5\n2022,6\n2023,7\n"
CHANGES = "year,change\n2021,-5\n2022,7\n2023,-7\n"


@pytest.mark.parametrize("dash", [" – ", " - ", " — ", "–", "-", "– ", "- ", " − ", "—", " "])
@pytest.mark.parametrize("prefix", ["Sales", "Sales in 2021"])
def test_a_separator_is_no_sign(prefix, dash):
    assert not numbers_of(SALES, title=f"{prefix}{dash}2023")[0]


@pytest.mark.parametrize("before", ["", " ", "(", "[", "{", ":", "=", "/", ",", ";", "|", "&", "s", ")", "]"])
def test_only_a_sign_in_the_right_place_counts(before):
    title = f"Sales{before}-2023" if before else "-2023"
    assert bool(numbers_of(SALES, title=title)[0]) == (before in ("", " ", "(", "[", "{", ":"))


@pytest.mark.parametrize(
    "title",
    [
        "Since 2021, sales rose to 7", "Sales hit 7 after 2021", "From 5 to 7", "2021 to 2023", "7 after 6",
        "Before 2023 sales were 5", "Sales after 2021: 7", "2021: sales later hit 7", "Sales in 2021 – 2023",
        "Sales were 5 before 2022", "By 2023 sales had passed 6", "Sales: 5, 6 and 7", "Sales: 2021–2023",
        "2021: 5", "2022 = 6", "2023: +7", "2021: 5, 2022: 6, 2023: 7", "2021 = 5 and 2022 = 6",
        "Sales (2021–2023)", "In 2023, sales climbed from 6 to 7",
    ],
)  # fmt: skip
def test_only_a_label_and_value_name_a_row(title):
    assert not numbers_of(SALES, title=title)[0]


@pytest.mark.parametrize("join", [", ", ",", "; ", " and ", " | ", " / "])
@pytest.mark.parametrize("op", [": ", " = "])
@pytest.mark.parametrize("labels", [("2022", "2023"), ("North", "South")])
def test_each_pair_in_a_title_keeps_its_sign(join, op, labels):
    a, b = labels
    raw = CHANGES if a == "2022" else "region,change\nNorth,7\nSouth,-7\n"
    assert not numbers_of(raw, title=f"{a}{op}+7{join}{b}{op}−7")[0]
    assert "wrong value" in numbers_of(raw, title=f"{a}{op}−7{join}{b}{op}+7")[0]
    assert "wrong value" in numbers_of(raw, title=f"{a}{op}+7{join}{b}{op}+7")[0]
    assert "wrong value" in numbers_of(raw, title=f"{a}{op}+7{join}{b}{op}+7.")[0]


def test_a_title_can_compare_with_a_row_outside_the_picture():
    assert not numbers_of(CHANGES, title="2022: +7, 2023: −7", to=2022)[0]
    assert "wrong value" in numbers_of(CHANGES, title="2022: +7, 2023: +7", to=2022)[0]


@pytest.mark.parametrize(
    "title",
    [
        "Down 5", "Fell by 5", "A drop of 5%", "5% decline", "Lost 5", "A 5% fall", "Change:−5", "(-5)", "[–5]", "{-5}",
        "A 5 percent drop", "Sales falling 5%", "Down by 5", "Loss of 5", "5% lower", "A decrease of 5",
        "Change dropped by 5%", "A fall of 5", "A loss of 5%", "Falling by 5",
    ],
)  # fmt: skip
def test_a_fall_can_give_the_size_of_a_loss(title):
    assert not numbers_of(CHANGES, title=title)[0]


@pytest.mark.parametrize(
    "title",
    [
        "Change 5", "Up 5", "Down +5", "Fell by +5", "A +5% decline", "Down 7, then 5", "5 after a fall",
        "Change - 5", "Change–5", "Change-5", "2021: 7", "2023 = 7", "2023: 2023", "2022: -5",
        "2021: -5, 2022: 7, 2023: +7", "Change 8", "Change since 2020", "(-2022)", "–2023", "Change:−2021",
    ],
)  # fmt: skip
def test_a_title_cannot_invent_a_number_or_its_sign(title):
    assert "title" in numbers_of(CHANGES, title=title)[0]


def test_a_measurement_that_needs_more_digits_is_refused():
    t = T.parse("change.csv", b"year,change\n2021,1.3e-12\n2022,2e-12\n")
    doc = {"kind": "record", "file": t.name, "title": "Change", "source": "Town"}
    assert "exactly" in " ".join(D.problems(doc, t))
