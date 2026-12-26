"""Small tables as people really save them. What each one says was written down by hand, never worked out by the reader.

``.`` in a key is what ``Table.told`` was answered: "" when nobody was asked.
"""

import codecs

import pytest

from rushes.scenes.numbers import D, T

NB, NN, TH = "\u00a0", "\u202f", "\u2009"
MINUS, DASH = "\u2212", "\u2013"
# name: (the bytes of the file, the column, what a person reads in it from top to bottom)
READ = {
    # decimal point
    "plain": ("year,v\n2001,1.5\n2002,2.25\n", "v", [1.5, 2.25]),
    "no zero before the point": ("year,v\n2001,.5\n2002,-.17\n", "v", [0.5, -0.17]),
    "three decimals below one": ("year,v\n2001,0.125\n2002,1.234\n", "v", [0.125, 1.234]),
    "three decimals settled by a longer number": ("year,v\n2001,1234.567\n2002,1.234\n", "v", [1234.567, 1.234]),
    "whole numbers": ("year,v\n2001,7\n2002,1200\n", "v", [7, 1200]),
    "point settled by another column": ("year,a,b\n2001,1.234,0.5\n2002,2.345,0.7\n", "a", [1.234, 2.345]),
    # decimal comma
    "german semicolons": ("Jahr;Wert\n2001;1,5\n2002;2,25\n", "Wert", [1.5, 2.25]),
    "comma in the header of a semicolon file": ("Jahr;Wert, in Mio\n2021;1,5\n2022;2,5\n", "Wert, in Mio", [1.5, 2.5]),
    "comma in both names": ("Jahr, Ort;Wert, in Mio\n2021;1,5\n2022;2,5\n", "Wert, in Mio", [1.5, 2.5]),
    "comma decimals with tabs": ("Jahr\tWert\n2001\t1,5\n2002\t12,75\n", "Wert", [1.5, 12.75]),
    "quoted comma decimals in a comma file": ('Jahr,Wert\n2001,"1,5"\n2002,"2,5"\n', "Wert", [1.5, 2.5]),
    "comma decimals, three of them, settled": ("Jahr;Wert\n2001;0,125\n2002;1,234\n", "Wert", [0.125, 1.234]),
    "comma settled by another column": ("Jahr;Anteil;Wert\n2001;1,5;1,234\n2002;2,5;2,345\n", "Wert", [1.234, 2.345]),
    "no zero before the comma": ("Jahr;Wert\n2001;,5\n2002;-,25\n", "Wert", [0.5, -0.25]),
    # thousands
    "american": ('year,v\n2001,"1,234,567"\n2002,"950,000"\n', "v", [1234567, 950000]),
    "american with decimals": ('year,v\n2001,"1,234.5"\n2002,"12,345"\n', "v", [1234.5, 12345]),
    "american with tabs": ("year\tv\n2001\t1,250,000\n2002\t999\n", "v", [1250000, 999]),
    "german": ("Jahr;Leute\n2001;1.234.567\n2002;950.000\n", "Leute", [1234567, 950000]),
    "german with decimals": ("Jahr;Euro\n2001;1.234,50\n2002;12.345\n", "Euro", [1234.5, 12345]),
    "german thousands settled by a share": ("Jahr;Anteil;Leute\n2001;1,5;1.234\n2002;2,5;2.345\n", "Leute", [1234, 2345]),
    "english thousands settled by a share": ('year,share,v\n2001,1.5,"1,234"\n2002,2.5,"2,345"\n', "v", [1234, 2345]),
    "french with narrow spaces": (f"Année;Prix\n2001;1{NN}234,5\n2002;12{NN}345,0\n", "Prix", [1234.5, 12345]),
    "swedish with hard spaces": (f"År;Antal\n2001;1{NB}234\n2002;1{NB}234{NB}567\n", "Antal", [1234, 1234567]),
    "polish with spaces": ("Rok;Liczba\n2001;1 234\n2002;950\n", "Liczba", [1234, 950]),
    "thin spaces and a point": (f"year,v\n2001,12{TH}345.5\n2002,1.5\n", "v", [12345.5, 1.5]),
    "swiss": ("Jahr;Franken\n2001;1'234.50\n2002;12'345.00\n", "Franken", [1234.5, 12345]),
    "swiss with a curly mark": ("Jahr;Franken\n2001;1\u2019234\n2002;12\u2019345\n", "Franken", [1234, 12345]),
    "indian": ('year,rupees\n2001,"12,34,567"\n2002,"1,23,456.50"\n', "rupees", [1234567, 123456.5]),
    # separators, quotes, line ends
    "bars": ("Jahr|Wert\n2001|3.5\n2002|4\n", "Wert", [3.5, 4]),
    "quotes round everything": ('"year","v"\n"2001","1.5"\n"2002","2"\n', "v", [1.5, 2]),
    "a space after the comma": ('year, v\n2001, "1,234,000"\n2002, 5\n', "v", [1234000, 5]),
    "a comma in a quoted name": ('place,v\n"Bonn, am Rhein",1.5\n"Köln",2\n', "v", [1.5, 2]),
    "a quote mark in a name": ('place,v\n"The ""old"" mill",1\nBern,2\n', "v", [1, 2]),
    "an inch mark in a name": ('part,v\n5" pipe,1.5\n7" pipe,2.5\n', "v", [1.5, 2.5]),
    "windows line ends": ("year,v\r\n2001,1.5\r\n2002,2.5\r\n", "v", [1.5, 2.5]),
    "no line end at the end": ("year,v\n2001,1.5\n2002,2.5", "v", [1.5, 2.5]),
    "empty lines between": ("year,v\n\n2001,1.5\n\n\n2002,2.5\n\n", "v", [1.5, 2.5]),
    "sep= on the first line": ("sep=;\nJahr;Wert\n2001;1,5\n2002;2,5\n", "Wert", [1.5, 2.5]),
    "a comma at the end of every row": ("year,v\n2001,1.5,\n2002,2.5,\n", "v", [1.5, 2.5]),
    "empty cells at the end of the header": ("year;v;;\n2001;1,5;;\n2002;2,5;;\n", "v", [1.5, 2.5]),
    "a header over two lines": ('year,"v\n(million)"\n2001,1.5\n2002,2.5\n', "v (million)", [1.5, 2.5]),
    "titles above": ("Rain, by year\nThe weather office\nyear,rain,sun\n2001,1.5,3\n2002,2.5,4\n", "rain", [1.5, 2.5]),
    "remarks above, with odd quotes": ('# made by, "a machine\n# on Monday\nyear,v\n2001,1.5\n2002,2.5\n', "v", [1.5, 2.5]),
    "remarks below": ("year,v\n2001,1.5\n2002,2.5\n# the end\n", "v", [1.5, 2.5]),
    "a column called #": ("#;town;v\n1;Bonn;1,5\n2;Bern;2,5\n", "v", [1.5, 2.5]),
    "years as columns": ("country,2019,2020\nPeru,1.5,2.5\nChad,3.5,4.5\n", "2020", [2.5, 4.5]),
    # percent, units, money
    "percent": ("year,v\n2001,14%\n2002,7.5%\n", "v", [14, 7.5]),
    "percent with a space": (f"Jahr;Wert\n2001;14,5{NB}%\n2002;7{NB}%\n", "Wert", [14.5, 7]),
    "kilometres": ("year,far\n2001,12 km\n2002,\"1,234.5 km\"\n", "far", [12, 1234.5]),
    "square kilometres": ("place,area\nA,12.5 km²\nB,3 km²\n", "area", [12.5, 3]),
    "dust in the air": ("year,dust\n2001,12.5 µg/m³\n2002,9 µg/m³\n", "dust", [12.5, 9]),
    "names of columns with a unit": ("athlete,100m,200m\nA,9.58,19.19\nB,9.9,20.5\n", "200m", [19.19, 20.5]),
    "names of columns with a percent sign": ("year,50%,90%\n2001,1.5,2.5\n2002,3.5,4.5\n", "90%", [2.5, 4.5]),
    "american dollars": ('year,price\n2001,"US$1,234.50"\n2002,US$12\n', "price", [1234.5, 12]),
    "euros in letters": ("Jahr;Preis\n2001;EUR 45,30\n2002;EUR 1.200,00\n", "Preis", [45.3, 1200]),
    "degrees": ("year,t\n2001,-3.5 °C\n2002,12 °C\n", "t", [-3.5, 12]),
    "dollars": ('year,price\n2001,"$1,234.50"\n2002,-$5.25\n', "price", [1234.5, -5.25]),
    "euros behind": ("Jahr;Preis\n2001;1.234,50 €\n2002;-5,25 €\n", "Preis", [1234.5, -5.25]),
    "millions": ("year,people\n2001,1.5M\n2002,12M\n", "people", [1.5, 12]),
    # gaps
    "gaps": ("year,v\n2001,\n2002,n/a\n2003,-\n2004,..\n2005,0\n2006,3\n", "v", [None, None, None, None, 0, 3]),
    "gaps of a spreadsheet": ("Jahr;v\n2001;#NV\n2002;#N/A\n2003;1,5\n2004;0\n", "v", [None, None, 1.5, 0]),
    "gaps of a statistics office": ("year;v\n2001;:\n2002;…\n2003;–\n2004;1,5\n", "v", [None, None, None, 1.5]),
    "west and south": ("place,lat,lon\nA,13.1N,78.6W\nB,38.2 S,12.5° E\n", "lon", [-78.6, 12.5]),
    "south alone": ("place,lat,lon\nA,13.1S,1\nB,38.2S,2\n", "lat", [-13.1, -38.2]),
    "watts are no west": ("year,power\n2001,13.5 W\n2002,38.2 W\n", "power", [13.5, 38.2]),
    "years before Christ": ("when,v\n500 BC,1.5\n400 BC,2.5\n", "v", [1.5, 2.5]),
    "rows that end early": ("year,a,b\n2001,1,5\n2002,2\n2003,3,7\n", "b", [5, None, 7]),
    # negative
    "minus": ("year,v\n2001,-1.5\n2002,+2.5\n", "v", [-1.5, 2.5]),
    "a true minus": (f"year,v\n2001,{MINUS}1.5\n2002,2.5\n", "v", [-1.5, 2.5]),
    "a dash as a minus": (f"year,v\n2001,{DASH}1.5\n2002,2.5\n", "v", [-1.5, 2.5]),
    "minus with thousands": ("Jahr;v\n2001;-1.234,5\n2002;-0,5\n", "v", [-1234.5, -0.5]),
    # very small and very large
    "very small": ("year,v\n2001,2.9e-8\n2002,3.1E-08\n", "v", [0.000000029, 0.000000031]),
    "very small with a comma": ("Jahr;v\n2001;2,9E-08\n2002;3,125E-08\n", "v", [0.000000029, 0.00000003125]),
    "very large": ("year,v\n2001,6.5e12\n2002,1.25E+13\n", "v", [6500000000000, 12500000000000]),
    "billions in full": ('year,v\n2001,"8,045,311,447"\n2002,"7,975,105,156"\n', "v", [8045311447, 7975105156]),
    # as a spreadsheet saves CSV on Windows in several languages
    "windows, german": ("Stadt;Einwohner;Fläche\r\nKöln;1.087.353;405,02\r\nGießen;93.317;72,62\r\n".encode("cp1252"), "Einwohner", [1087353, 93317]),
    "windows, french": ("Année;Température\r\n2001;-1,5\r\n2002;12,25\r\n".encode("cp1252"), "Température", [-1.5, 12.25]),
    "windows, french thousands": (f"Région;Prix\r\nRhône;1{NB}234,5\r\nIsère;950,0\r\n".encode("cp1252"), "Prix", [1234.5, 950]),
    "windows, spanish": ("Año;Población\r\n2001;1.234.567\r\n2002;1.300.000\r\n".encode("cp1252"), "Población", [1234567, 1300000]),
    "windows, polish": ("Miasto;Ludność\r\nŁódź;655.279\r\nKraków;1.003.783\r\n".encode("cp1250"), "Ludność", [655279, 1003783]),
    "windows, czech": ("Město;Počet\r\nPlzeň;175,5\r\nTřebíč;35,1\r\n".encode("cp1250"), "Počet", [175.5, 35.1]),
    "windows, russian": ("Год;Осадки\r\n2001;1,5\r\n2002;-2,5\r\n".encode("cp1251"), "Осадки", [1.5, -2.5]),
    "windows, greek": ("Έτος;Τιμή\r\n2001;1,5\r\n2002;2,5\r\n".encode("cp1253"), "Τιμή", [1.5, 2.5]),
    "windows, turkish": ("Yıl;Sıcaklık\r\n2001;1,5\r\n2002;2,5\r\n".encode("cp1254"), "Sıcaklık", [1.5, 2.5]),
    "windows, english with a mark at the start": (codecs.BOM_UTF8 + b'year,v\r\n2001,"1,234,567"\r\n2002,5\r\n', "v", [1234567, 5]),
    "unicode text": ("Jahr\tWert\r\n2001\t1,5\r\n2002\t2,5\r\n".encode("utf-16"), "Wert", [1.5, 2.5]),
    "an old macintosh": ("Année;Prix\r2001;1,5\r2002;2,5\r".encode("mac_roman"), "Prix", [1.5, 2.5]),
    "asian names": ("都市,v\n東京,1.5\n大阪,2.5\n", "v", [1.5, 2.5]),
}  # fmt: skip


def parse(raw):
    return T.parse("a.csv", raw if isinstance(raw, bytes) else raw.encode())


def test_there_are_enough_of_them():
    assert len(READ) + len(ASKED) + len(REFUSED) + len(TIMES) >= 60


@pytest.mark.parametrize("name", READ)
def test_read_as_by_hand(name):
    raw, column, want = READ[name]
    t = parse(raw)
    assert column in t.columns, t.columns
    assert [t.number(r, column) for r in range(len(t.rows))] == want
    assert t.column(column).ask is None and t.column(column).bad == {}


# the file, the column, the line and the cell it asks about, and the column with each answer
ASKED = {
    "american or not": ('year,v\n2001,"1,234"\n2002,"2,345"\n', "v", 2, "1,234", [1234, 2345], [1.234, 2.345]),
    "a comma and tabs": ("year\tv\n2001\t12\n2002\t1,234\n", "v", 3, "1,234", [12, 1234], [12, 1.234]),
    "a comma and semicolons": ("year;v\n2001;1,234\n2002;5,678\n", "v", 2, "1,234", [1234, 5678], [1.234, 5.678]),
    "german thousands or decimals": ("Jahr;v\n2001;1.234\n2002;2.345\n", "v", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "a point and commas": ("year,v\n2001,1.234\n2002,12.345\n", "v", 2, "1.234", [1.234, 12.345], [1234, 12345]),
    "a point elsewhere in a semicolon file": ("Jahr;Note;v\n2001;1.5;1.234\n2002;2.5;2.345\n", "v", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "places in a comma file prove nothing": ("name,lat,lon,v\nA,52.52,13.4,1.234\nB,48.1,11.5,2.345\n", "v", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "months prove nothing": ("month\tv\n01.2020\t1.234\n02.2020\t2.345\n", "v", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "places prove nothing": ("name;lat;lon;v\nA;52.52;13.4;1.234\nB;48.1;11.5;2.345\n", "v", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "codes prove nothing": ("Code\tLeute\n04.1\t1.234\n04.2\t2.345\n", "Leute", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "days prove nothing": ("Tag\tLeute\n28.11\t1.234\n30.11\t2.345\n", "Leute", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "hours prove nothing": ("Zeit\tLeute\n12.30\t1.234\n12.45\t2.345\n", "Leute", 2, "1.234", [1.234, 2.345], [1234, 2345]),
    "with a unit": ("Jahr;v\n2001;1.234 km\n2002;2.345 km\n", "v", 2, "1.234 km", [1.234, 2.345], [1234, 2345]),
    "negative": ('year,v\n2001,"-1,234"\n2002,5\n', "v", 2, "-1,234", [-1234, 5], [-1.234, 5]),
}  # fmt: skip


@pytest.mark.parametrize("name", ASKED)
def test_what_is_unclear_is_asked(name):
    raw, column, line, cell, point, comma = ASKED[name]
    t = parse(raw)
    ask = t.column(column).ask
    assert (ask["line"], ask["cell"]) == (line, cell) and cell in ask["text"]
    k = [r[t.columns.index(column)] for r in t.rows].index(cell)
    assert t.number(k, column) is None  # nothing is shown before it is answered
    assert (float(ask["point"]), float(ask["comma"])) == (point[k], comma[k])
    for mark, want in ((".", point), (",", comma)):
        told = t.told(mark)
        assert [told.number(r, column) for r in range(len(told.rows))] == want and told.column(column).ask is None


def test_an_answer_counts_more_than_another_column():
    t = parse("Note\tLeute\n1.5\t1.234\n2.5\t2.345\n")
    assert t.number(0, "Leute") == 1.234 and t.told(",").number(0, "Leute") == 1234


def test_an_answer_never_changes_what_was_clear():
    t = parse("Jahr;v\n2001;1,5\n2002;1.234\n").told(".")
    assert [t.number(r, "v") for r in (0, 1)] == [1.5, 1234]


REFUSED = {
    "a number split by its own comma": ("year,v\n2021,1,234\n2022,5\n", "Line 2 .*3 cells.*in quotes"),
    "split, with an empty cell at the end": ("year,people,note\n2020,950,\n2021,1,234,\n2022,1,310,\n", "Line 3 .*4 cells"),
    "a title that looks like names": ("Station,Kew\nyear,rain\n2001,1.5\n2002,2.5\n", "Lines 1 and 2 .*names of columns"),
    "two rows of names": ("place,2019,2020\nwho,Men,Women\nPeru,1.5,2.5\nChad,3.5,4.5\n", "Lines 1 and 2 .*names of columns"),
    "a first row of numbers without names": ("2001,1500,ok\n2002,1600,ok\n", "has to name the columns"),
    "all of them split": ("Land,Wert\nBerlin,1,5\nBonn,2,5\n", "Line 2 .*3 cells"),
    "a quote mark without an end": ('year,v\n2001,"1.5\n2002,2.5\n', "quote mark"),
    "a quote mark that takes in lines": ('year,v\n"2001,1.5\n2002",2.5\n2003,4\n', "Line 2 .*quote mark"),
    "no names above": ("Berlin,5\nBonn,7\nBern,9\n", "has to name the columns"),
    "a row that may be a remark": ("year,v\n2001,1.5\n#2002 new,2.5\n2003,5\n# old,7\n", "row or a remark"),
    "letters nobody can tell": ("Ort;v\nK\x81ln;1,5\n".encode("latin-1") + b"\x98\xfe\xd0;2\n", "UTF-8"),
}


@pytest.mark.parametrize("name", REFUSED)
def test_what_cannot_be_a_table_is_refused_with_its_line(name):
    raw, says = REFUSED[name]
    with pytest.raises(T.BadTable, match=says):
        parse(raw)


@pytest.mark.parametrize(
    "cell, says",
    [
        ("(12.5)", "-12.5"), ("12.5-", "-12.5"), ("12.5*", "no number"), ("about 12", "no number"), ("1.2.3", "no number"),
        ("12,5", "decimal mark"), ("12.5 km", "one unit"), ("12%", "one unit"), ("#DIV/0!", "no number"), ("inf", "no number"),
        ("-999", "nothing was measured"), ("9999", "nothing was measured"), ("999.9", "nothing was measured"), ("-999.0", "nothing was measured"),
        ("-9999.00", "nothing was measured"), ("99.99", "nothing was measured"), ("-9.99", "nothing was measured"), ("12½", "no number"), ("-99.99", "nothing was measured"), ("1e300", "too large"), ("12345678901234567", "too large"),
        ("1e-320", "too small"), ("0x12", "no number"),
    ],
)  # fmt: skip
def test_a_cell_that_is_no_number_is_named(cell, says):
    t = parse("year\tv\n" + "".join(f"{y}\t{y - 1999}.5\n" for y in range(2001, 2008)) + f"2008\t{cell}\n")
    col = t.column("v")
    assert col.kind == "number" and t.number(7, "v") is None and t.number(0, "v") == 2.5
    assert list(col.bad) == [7] and "Line 9 of a.csv" in col.bad[7] and says in col.bad[7]


def test_a_value_of_nines_can_be_confirmed():
    t = parse("year,v\n2001,1.5\n2002,-999.0\n2003,0.4\n")
    assert "-999e0" in t.column("v").bad[1]
    t = parse("year,v\n2001,1.5\n2002,-999e0\n2003,0.4\n")
    assert t.number(1, "v") == -999 and t.column("v").bad == {}
    assert parse("item,price\nA,9.99\nB,1.5\nC,2.5\n").column("price").bad == {}  # a price


def test_minus_99_among_its_like_is_a_value():
    t = parse("year,v\n2001,-99\n2002,-98\n2003,-120\n")
    assert t.column("v").bad == {} and t.number(0, "v") == -99


# the first column, its kind, where its rows stand (as years, months or days apart), how they are called
TIMES = {
    "seasons": (["2008-09", "2009-10", "2010-11", "2013-14"], "date", [0, 1, 2, 5], ["2008-09", "2009-10", "2010-11", "2013-14"]),
    "seasons that could all be months": (["2008-09", "2009-10", "2010-11"], "date", [0, 1, 2], ["2008-09", "2009-10", "2010-11"]),
    "seasons with a stroke": (["1998/99", "1999/00", "2000/01"], "date", [0, 1, 2], ["1998/99", "1999/00", "2000/01"]),
    "seasons in full": (["2008/2009", "2009/2010"], "date", [0, 1], ["2008/2009", "2009/2010"]),
    "months": (["2008-09", "2008-10", "2009-01"], "date", [0, 30, 122], ["September 2008", "October 2008", "January 2009"]),
    "no month 13": (["2008-09", "2008-13", "2009-01"], "text", [0, 1, 2], ["2008-09", "2008-13", "2009-01"]),
    "days": (["2012-10-29", "2012-10-31"], "date", [0, 2], ["29 October 2012", "31 October 2012"]),
    "no 30 February": (["2012-02-28", "2012-02-30"], "text", [0, 1], ["2012-02-28", "2012-02-30"]),
    "german days": (["31.12.2020", "02.01.2021"], "date", [0, 2], ["31 December 2020", "2 January 2021"]),
    "british days": (["31/12/2020", "02/01/2021"], "date", [0, 2], ["31 December 2020", "2 January 2021"]),
    "american days": (["12/31/2020", "01/02/2021"], "date", [0, 2], ["31 December 2020", "2 January 2021"]),
    "days nobody can tell": (["03/04/2021", "05/06/2021"], "text", [0, 1], ["03/04/2021", "05/06/2021"]),
    "months with a point": (["01.2019", "02.2019", "01.2020"], "date", [0, 31, 365], ["January 2019", "February 2019", "January 2020"]),
    "months by name, newest first": (["Mar 2021", "Feb 2021", "Nov 2020"], "date", [0, -28, -120], ["March 2021", "February 2021", "November 2020"]),
    "days by name": (["3 March 2021", "14 Sept 2021"], "date", [0, 195], ["3 March 2021", "14 September 2021"]),
    "american days by name": (["Mar 3, 2021", "Mar 14, 2021"], "date", [0, 11], ["3 March 2021", "14 March 2021"]),
    "days with one figure": (["2021-3-1", "2021-3-12"], "date", [0, 11], ["1 March 2021", "12 March 2021"]),
    "months in one number": (["202011", "202012", "202101"], "date", [0, 30, 61], ["November 2020", "December 2020", "January 2021"]),
    "six figures that are no months": (["201512", "350111"], "number", [0, 148599], ["201512", "350111"]),
    "months in one number, one missing": (["202011", "202012", "202102"], "date", [0, 30, 92], ["November 2020", "December 2020", "February 2021"]),
    "quarters in one number": (["202009", "202012", "202103"], "date", [0, 91, 181], ["September 2020", "December 2020", "March 2021"]),
    "days in one number": (["20201230", "20201231", "20210101"], "date", [0, 1, 2], ["30 December 2020", "31 December 2020", "1 January 2021"]),
    "rates of exchange": (["1.1950", "1.1932", "1.2010"], "number", [0, -0.0018, 0.006], ["1.1950", "1.1932", "1.2010"]),
    "months without a zero": (["11.2020", "12.2020", "1.2021"], "date", [0, 30, 61], ["November 2020", "December 2020", "January 2021"]),
    "days and months": (["30.11", "01.12", "02.12"], "text", [0, 1, 2], ["30.11", "01.12", "02.12"]),
    "before Christ": (["500 BC", "400 BC"], "number", [0, 100], ["500 BC", "400 BC"]),
    "french months, newest first": (["mars 2021", "février 2021", "janvier 2021"], "date", [0, -28, -59], ["mars 2021", "février 2021", "janvier 2021"]),
    "german months": (["Jan 2021", "Feb 2021", "Mrz 2021"], "date", [0, 31, 59], ["Jan 2021", "Feb 2021", "Mrz 2021"]),
    "days with strokes between": (["01-11-2012", "30-10-2012", "29-10-2012"], "date", [0, -2, -3], ["1 November 2012", "30 October 2012", "29 October 2012"]),
    "days without a year": (["30 Jan", "31 Jan", "1 Feb"], "text", [0, 1, 2], ["30 Jan", "31 Jan", "1 Feb"]),
    "hours": (["10 AM", "11 AM", "1 PM"], "text", [0, 1, 2], ["10 AM", "11 AM", "1 PM"]),
    "years": (["2001", "2003"], "number", [0, 2], ["2001", "2003"]),
    "quarters": (["2020 Q1", "2020 Q2", "2020 Q4"], "date", [0, 1, 3], ["2020 Q1", "2020 Q2", "2020 Q4"]),
}  # fmt: skip


@pytest.mark.parametrize("name", TIMES)
def test_when_a_row_is(name):
    cells, kind, at, called = TIMES[name]
    t = parse("x;v\n" + "".join(f"{c};{n}\n" for n, c in enumerate(cells)))
    col = t.column("x")
    assert (col.kind, list(col.names)) == (kind, called) and [p - col.places[0] for p in col.places] == pytest.approx(at)


@pytest.mark.parametrize(
    "cells, many, unit",
    [
        (["2.9e-8", "3e-8"], 9, ""), (["14%", "7%"], 0, "%"), (["14%", "7.5%"], 1, "%"), (["1.28E+05", "2E3"], 0, ""),
        (["1.50", "2"], 2, ""), (["12 km", "3.5 km"], 1, " km"), (["14.299999999999999", "3.1"], 6, ""), (["1.5e3", "2.25e1"], 1, ""),
    ],
)  # fmt: skip
def test_as_many_decimals_as_are_written(cells, many, unit):
    t = parse("x\tv\n" + "".join(f"a{n}\t{c}\n" for n, c in enumerate(cells)))
    assert (t.decimals("v"), t.column("v").unit) == (many, unit)


# the bytes, how the name can read, and with each answer
@pytest.mark.parametrize(
    "name, page, others",
    [
        ("Wałbrzych", "cp1250", {"cp1257"}), ("Gdańsk", "cp1250", {"cp1257"}), ("Plzeň", "cp1250", {"cp1252"}), ("Győr", "cp1250", set()),
        ("Genève", "cp1252", {"cp1250"}), ("Köln", "mac_roman", {"cp1250"}), ("Rīga", "cp1257", {"cp1252"}), ("Málaga", "cp1252", set()),
    ],
)  # fmt: skip
def test_a_name_in_old_letters_is_sure_or_asked(name, page, others):
    """Never a wrong name in silence: when more than one reading fits, the right one is among the ones that are offered."""
    t = parse(f"Ort;v\r\n{name};1,5\r\nBonn;2,5\r\n".encode(page))
    ways = t.spelled(["Ort"])
    doc = {"kind": "bars", "file": "a.csv", "title": "x", "source": "nobody"}
    if ways:
        assert name in ways.values()
        assert "read in several ways" in D.problems(doc, t)[0]
        right = next(k for k, v in ways.items() if v == name)
        assert D.resolve({**doc, "letters": right}, t).names[0] == name
    else:
        assert t.text(0, "Ort") == name
    assert t.number(0, "v") == 1.5  # the numbers do not wait for it


@pytest.mark.parametrize(
    "page, text",
    [("shift_jis", "都市;v\n東京;1\n大阪;2\n"), ("gbk", "城市;v\n北京;1\n上海;2\n"), ("euc-kr", "도시;v\n서울;1\n부산;2\n")],
)
def test_letters_of_asia_in_an_old_file_are_never_shown_wrong(page, text):
    try:
        t = parse(text.encode(page))
    except T.BadTable as e:
        assert "UTF-8" in str(e)
    else:
        assert t.spelled(list(t.columns))


def test_ten_thousand_rows_are_read():
    t = parse("n,v\n" + "".join(f"{n},{n / 10}\n" for n in range(10_000)))
    assert len(t.rows) == 10_000 and t.number(9_999, "v") == 999.9


def test_the_values_read_are_shown_before_anything_is_drawn():
    about = parse("Jahr;Anteil;Leute;Ort\n2001;1,5 %;1.234;Bonn\n2002;;2.345;Bern\n").about()
    assert about["columns"][1] == {"name": "Anteil", "kind": "number", "least": 1.5, "most": 1.5, "gaps": 1, "unit": "%"}
    assert about["columns"][2] == {"name": "Leute", "kind": "number", "least": 1234, "most": 2345, "gaps": 0}
    asks = parse("Jahr;Leute\n2001;1.234\n2002;2.345\n").about()["columns"][1]
    assert asks == {
        "name": "Leute", "kind": "number",
        "asks": {"line": 2, "text": "2001;1.234", "cell": "1.234", "point": "1.234", "comma": "1234"},
    }  # fmt: skip


def test_the_first_cell_of_a_pasted_table_may_be_empty(tmp_path):
    t = T.pasted(tmp_path, "\t2019\t2020\nPeru\t1.5\t2.5\n")
    assert t.columns == ("column 1", "2019", "2020") and t.number(0, "2020") == 2.5


@pytest.mark.parametrize(
    "name, cells, values, unit",
    [
        ("latency", ["120 s", "150 s"], [120, 150], "s"), ("Longest use", ["5 W", "7 W"], [5, 7], "W"), ("lateral load", ["120 N", "90 N"], [120, 90], "N"),
        ("lat", ["30 s", "40 s"], [30, 40], "s"), ("long", ["5 s", "7 s"], [5, 7], "s"), ("lat", ["120 S", "150 S"], [120, 150], "S"), ("lon", ["200 W", "3 W"], [200, 3], "W"),
        ("lat", ["33.4S", "12 S"], [-33.4, -12], ""), ("Longitude", ["78.6W", "160 W"], [-78.6, -160], ""), ("lng", ["78.6\u00b0 W", "3\u00b0 W"], [-78.6, -3], ""),
        ("Lat.", ["12N", "7S"], [12, -7], ""), ("Breite", ["12N", "7S"], [12, -7], ""), ("L\u00e4nge", ["12W", "7E"], [-12, 7], ""),
    ],
)  # fmt: skip
def test_seconds_and_watts_are_no_side_of_the_globe(name, cells, values, unit):
    col = T.parse("a.csv", f"{name},v\n{''.join(f'{c},1{chr(10)}' for c in cells)}".encode()).column(name)
    assert list(col.values) == values and col.unit.strip() == unit


def test_a_side_beyond_the_globe_is_never_a_minus():
    for name, far in (("force", "200 S"), ("wind (kn)", "15 S"), ("reading", "15 s"), ("lat", "95 S")):
        col = T.parse("a.csv", f"{name},v\n50 N,1\n{far},2\n40 N,3\n".encode()).column(name)
        assert min(v for v in col.values if v is not None) > 0 and far in col.bad[1], name
