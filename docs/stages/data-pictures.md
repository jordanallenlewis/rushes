# Data pictures

**Layer:** picture. A kind of [drawn scene](scenes.md), drawn by the same step (`scenes`), also when `[scenes] enabled = false`.

## What it does

You have numbers in a file and say something about them. Rushes draws that one thing over the whole frame, in the colours of your
style, on the word that says it. It needs no other program, no AI service and no script.

This is the one way to add a chart or a map of your own, in the studio, on the command line and for an agent. With
`[scenes] enabled = true` Rushes also draws charts by itself, from numbers you *say* ([scenes](scenes.md)). Both have
[the same look](#how-it-looks) and keep to the same rules: no number that is neither in the file nor said, and a source on the picture for every
number you did not say. Where you put a picture of numbers, it takes the place of one Rushes would have drawn there.

| Kind | The picture |
|---|---|
| `bars` | a bar for each row, above and below a zero line |
| `record` | the highest value so far: stairs that climb when a row is higher than all before it, with a large counter |
| `averages` | two stretches of rows compared: every row as a quiet bar, and the average of each stretch as a level line with its value |
| `lines` | up to four columns as lines on one scale; two and more are named at their ends |
| `map` | a dot for every place; they come and go while the year (or the day) runs |
| `globe` | the same on a globe that turns with them, and the area each one reaches |

## In the studio

Open the storyboard, choose a part and press **Show numbers here**.

1. Choose a file, or paste a table.
2. Say what it should show, for example "the yearly change as bars, mark 2024, source NASA", and press **Make the picture**. Or press
   **Fill in the fields**.
3. The picture plays at once. Change any field and it is drawn again; when something does not work, it says why. There is a field
   for everything in [the document](#the-document).
4. Press **Show it** to save the picture and its table. Cancel saves neither in the project. Undo removes the picture and leaves its table in the project.

When you press **Make the picture**, a service outside this computer may read your request, the words in this part and the
first version of the picture. It gets every column’s name and kind, but sample values only from columns you name or the picture
uses, from the first five rows. Cancel cannot take back that request. **Fill in the fields** works without a service.

The rest of this page does the same on the command line. An agent has the same change.

## Give Rushes the file

A table in plain text (`.csv` or `.tsv`): the first line names the columns, every other line is a row. Commas, semicolons, tabs and
bars work between the cells, and so does what a spreadsheet saves on Windows in another language (when a name can be read in two ways, Rushes asks; "CSV UTF-8" is always sure). At most 2 MB, 20,000 rows and 60 columns.

- **Numbers** may have a decimal point or a decimal comma, thousands with a comma, a point, a space or an apostrophe, an exponent
  (`2.9E-08`), and one unit for the whole column (`14%`, `12 km`, `$1,200`), which is then shown. Rushes can show up to 12 decimal places and asks for a change if a value would lose digits.
- **`1,234` can be two numbers.** Rushes reads it from the rest of the file. When nothing settles it, it asks: it shows the line and
  both readings, and draws nothing before you have answered.
- **Dates** like `2012-10-29`, `2012-10`, `29.10.2012`, `Mar 2021`, `01.2020` or `2021 Q2`, years, and seasons like `2008-09`. `2021-05` is a
  week in a column that is called week, and `2021-W05` everywhere. Lines need rows in their order: months by the alphabet are asked about, and so are dates like `03/04/2021`,
  unless they stand in even steps. Weeks, months, days or hours that are written as numbers (up to 366, or as times of a clock) without their year and go up and down (51, 52, 1, 2, or by the clock 2200, 2300, 0, 100) are asked about in
  every kind. So are the numbers of any other column that look like one run cut in two, with two rows and more on either side (30, 40, 10, 20, or from high to low 20, 10, 40, 30). Three rows and more that only fall count as from new to old and are
  turned round. Other whole numbers are sorted, also the years of a column that is called year, `TIME` or `TIME_PERIOD` (from 1500 on; in one called "time", 1800, 1930, 2115 can be read on a clock: Rushes asks); ones with decimals that go up and down are asked about, but for maps, since 30.11 can be a day. Names and times like `22:00` stay as they stand in the file; `lines`, `record` and `averages` ask when those are not in their order.
- **Places** as `-78.6` or `78.6W`, in columns called `lat` or `latitude`, and `lon`, `lng`, `long` or `longitude`. Small letters (`25.1n` beside `78.6w`) are read when both columns have them;
  in a column that stands alone they are asked about. A short name like `long` is a place only beside its partner (`lat`) and with values on the globe: "Long" beside "Short" is none.
  Rows that have no place, no reach or no value for the size of their dot are refused with their lines, and so are ones whose dot would be too small to be seen beside the largest, also
  a true 0: take those lines out. One with nothing beside its year is passed over. A reach is counted in km from the middle, and its column says so: `reach (km)`.
- **Empty cells**, `n/a` and `#N/A` are gaps, not zeros: a year between others keeps its empty place, and empty years at either end are not shown. A name without a value (a country, a team, Q2) is refused with its line; only a line stays open above it. So is a row that is filled in, but has nothing in the column that orders the rows. A cell that is no number among numbers is refused with its line.
- The page and `rushes storyboard view` show the least and the most of each column as they were read: look at them once.

```bash
rushes project add talks/climate --file temperature.csv     # copied to talks/climate/data/
```

## Show it

On a part of the storyboard, by its number or its id:

```bash
rushes storyboard view talks/climate                        # the parts, and the tables with their columns
rushes storyboard edit talks/climate --do '[{"do": "numbers", "part": 2, "data": {
  "kind": "bars", "file": "temperature.csv", "y": ["change"],
  "title": "The world is getting warmer",
  "note": "Global yearly temperature against the 1951 to 1980 average",
  "unit": " °C", "source": "NASA GISTEMP v4",
  "marks": [{"x": 2024, "label": "the warmest year", "word": "2024"}]}}]'
rushes look talks/climate --of storyboard --part 2          # how it ends, as a picture
```

The `word` of a mark has to be one you say in that part, or Rushes says so; say what to show [in words](#say-it-in-words) and it finds one.
`word` and `until` (beside `part`) are the first and the last word it is shown on; without them it is the whole part. `no_numbers` takes it away.
An agent sends the same change with `rushes_storyboard_edit`, and gets the file into the project with `rushes_project`.

The storyboard plays it at once, before anything is rendered.

## Say it in words

`text` instead of `data` writes the document for you:

```bash
rushes storyboard edit talks/climate --do '[{"do": "numbers", "part": 2, "file": "temperature.csv",
  "text": "show the yearly change as bars and mark 2024, source NASA GISTEMP v4"}]'
```

Rules read the request, in English:

| You want | Say, for example |
|---|---|
| a kind | "as bars", "as a line", "the record so far", "on a map", "on a globe", "compare the average of 1900 to 1930 with 1990 to 2020" (two stretches compared are always their averages) |
| columns | their names: "births and deaths", "the yearly change"; "by latitude" when a place orders the rows, also when its column is called `lat` |
| a stretch | "from 1950 to 2025", "since 1950", "after 2000", "in the 1990s", "the last 10 years", "the last 3 months" |
| rows pointed out | "mark 2024", "mark Germany and Peru", "mark the highest and the last", `mark 1998 as "a dry year"` |
| the rest | `title "Up and up"`, "with 1 decimal", "source NASA" |

**Every word counts.** Small words ("show", "the", "please") are passed over. Any other word, figure or sign that Rushes did not use is
asked about, and nothing is drawn: "leave out 2020", "as a pie", "the total", "births over deaths". A row cannot be left out in words, and
a year or a country named by itself is asked about too: say "mark 2020" to point it out. A column is named by its whole name. A stretch that goes further than the table ends where the
table does. "The last 3 months" is counted in time, also when
each row is a day.

**The source** has to be in your request, or in the file as a line `# source: ...`. A name of several words needs capitals (source World Bank) or
quotes (source "the harbour office"), so that no wish is taken for a part of it.

With an AI service in `[llm]` (a local model, an API or a signed-in program) a better title, note and better words are written; it passes
the same check. It cannot change what you asked for, and it never fills in the source, a unit that the file does not say, or a value. It chooses only between bars and lines when you named no kind. Whether the title and
note it writes are true is for you to read before you press **Show it**. Without one, or with an answer that
does not hold, the rules' document is used. The rules read first, so a request in another language is asked about, also with an AI service.

A row that is pointed out comes on the word that says it. When nobody says it, it comes late in the part: look, and choose another word.

## The document

| Field | What it says |
|---|---|
| `kind`, `file` | the picture, and the table in the project's `data` folder |
| `title` | the one idea, in a few words |
| `source` | who measured it: always shown |
| `x`, `y` | the column that orders the rows, and the one that is drawn (a list; `lines` takes up to four). Left out: the year, a date or the first column, and the first column of numbers. A column of latitudes or longitudes is never taken for either. When a short name like "Long" or "lat" leaves open whether it is one, Rushes asks, unless it is the only column of numbers beside the one that orders the rows; it also asks when the title names another column. A title that says how one column's name begins chooses that column: "Deaths are falling" draws "deaths per 1000 people". When two names begin so, Rushes asks. What was taken is written into the document |
| `from`, `to` | the first and the last row, by their `x` |
| `note`, `unit`, `decimals` | what is measured, what is written after a value (left out: the unit in the file; several lines: a list, one for each, such as `[" °C", " mm"]`), fewer decimals than the file has. An average has one more than the file |
| `decimal` | `","` or `"."`: which mark has the decimals in the file. Only needed when Rushes asks. In words: "with a decimal comma" |
| `letters` | which kind of letters an old file has. Only needed when Rushes asks which of two names is right |
| `marks` | up to three rows that are pointed out (`globe`: one): `x`, `label`, and the `word` it happens on; on a map also a part of the `name`, when an `x` has several rows |
| `groups` | `averages`: two stretches, each with `from`, `to`, the `word` it comes on and a `label`. Rushes works the average out. Both stretches must fit inside the rows you chose to show |
| `lat`, `lon`, `name` | `map`, `globe`: the columns of the place and of what it is called. `lat` and `lon` are found by their names |
| `reach` | `globe`: the column of how far each place reaches, in km |
| `stay`, `trail` | `map`, `globe`: how long a dot stays, counted in `x` (years, days; 0: to the end), and whether a small one is left |
| `start` | the `word` on which the rest of the numbers begins to come in; without it, at once. The first ones stand from the start |

It is kept in `edits.json` under `scenes`, with the times of its words and the checksum of the file, so every change can be
undone and the picture can be made again.

## How it looks

It has the look of the drawn scenes of your style (`[scenes] style`):

| `style` | Paper and letters | Pointed out | Below zero, or before |
|---|---|---|---|
| `paper` (default) | the cut paper and the letters of made scenes | red | the green-blue of its water |
| `ink` | the warm paper and the letters of an old plate | crimson | grey-blue |
| `icons` | `paper`, `ink` and `fonts` of `[scenes]` | `accent` | blue |

An `accent` in `[scenes]`, or the accent colour of your brand, takes the place of the red everywhere, also in the charts Rushes draws from what you say. It is made
darker where it could not be told from the paper. A name with letters that the display face lacks is set in the plain letters of `[scenes] fonts`, with all of its page.
The storyboard plays the picture in flat colours; the video adds the grain of the paper and soft shadows.

## How it moves

The first frame has values on it already. The others come in for as long as you talk: until the word of the first row that is pointed
out, then on to the next. With nothing pointed out the last value comes with your last words. It stays long enough to read, and
something always moves a little while you speak. Bars with names are all named, or the picture is refused when there is no room for them; a year without a value between others keeps its empty place.

## What is checked

A picture that breaks a rule is refused where you ask for it, with the reason:

- every bar, point, dot and figure is measured in the finished drawing and has to be the value of the file. Each bar must stand over its own row;
- a number in a title must match a value or label in the columns shown, including its sign. You can write “down 5” for −5.
  A dash with a space after it separates words from numbers, as in “Sales – 2023”. Rushes checks individual rows in
  `label: value` and `label = value` pairs, including lists. In a note or label you can also use a number you said.
  The `unit` and the `source` are yours;
- the file is the one you looked at. When it was changed, look at the picture again;
- a unit is the one the file gives its column, beside the values or in the name (`rain (mm)`): °C there is refused, and so are figures in a unit;
- text is readable (4.5 : 1, at least `qa.min_text_px`), stays in the frame, keeps clear of other text and of the captions;
- the source is on every frame, and the finished picture stands long enough to read.

It follows its words. When you cut or move a part, the picture moves with it; when the word of a mark is cut, the mark comes
on the next one. When all of its words are cut it is not shown, and the storyboard says so.

## The example

[`examples/numbers`](../../examples/numbers) holds small public tables from NASA, NOAA and USGS, with their sources in
`MANIFEST.md`. The command above draws the first of them.

## Limits

- One picture at a time, over the whole frame. If two pictures leave too little time to read either one, Rushes says so before saving. Pictures do not carry over into Shorts.
- It has to stand on words: a part in which nobody speaks shows no numbers.
- No spreadsheet files (`.xlsx`): save them as CSV.
