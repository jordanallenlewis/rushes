# Data pictures: charts and maps from a file (#1098)

Status: built. The user's page is [docs/stages/data-pictures.md](../stages/data-pictures.md).

## The idea

A person has numbers and says something about them. The picture shows that one thing, on the word that says it.

A data picture is a **kind of scene**, not a second system. The `scenes` step already has what it needs: a small document,
a *score* built from it, rules that look at every frame, a player in the storyboard and a painter for the render that
work from the same score. A scene's document is now one of two things:

```json
{"objects": {"...": {}}, "steps": []}
{"data": {"kind": "bars", "file": "temperature.csv", "...": "..."}}
```

Everything after the document is shared: `edits.json`, the history and its undo, `work/scenes.json`, the overlay, the
storyboard's canvas, the captions' strip.

## The document

It stands in a row of `scenes` in `edits.json`:

```json
{"scenes": [{
  "file": "talk.mp4", "t": 12.4, "until": 21.0,
  "scene": {"data": {
    "kind": "bars",
    "file": "temperature.csv",
    "sha256": "ad95...",
    "x": "year", "y": ["change"],
    "from": 1880, "to": 2025,
    "title": "The world is getting warmer",
    "note": "Yearly temperature against the 1951 to 1980 average",
    "unit": " °C",
    "source": "NASA GISTEMP v4",
    "marks": [{"x": 2024, "label": "the warmest year", "word": "2024", "t": 18.31}]
  }}
}]}
```

| Field | What it says |
|---|---|
| `kind` | `bars`, `record`, `averages`, `lines`, `map` or `globe` |
| `file`, `sha256` | a table in the project's `data` folder, and its checksum when the picture was made |
| `x`, `y` | the column that orders the rows, and the columns that are drawn (`y`: one, for `lines` up to four) |
| `lat`, `lon`, `reach`, `name` | `map` and `globe`: the columns of the place, of how far it reaches (km) and of its name |
| `from`, `to` | the first and the last row, by their `x`; without them, all |
| `title`, `note`, `source` | the one idea, what is measured, and where it comes from (`source` is required) |
| `unit`, `decimals` | written after a value; fewer decimals than the file has |
| `marks` | what is pointed out: a row by its `x`, a label, and when |
| `start` | the moment the numbers begin to come in; without it, at once |
| `groups` | `averages`: two stretches `from` .. `to`, each with a label and when |
| `stay`, `trail` | `map` and `globe`: how many values of `x` a dot stays (0: to the end), and whether a small one is left |

**When.** A moment is a word *and its time in the recording* (`word`, `t`), the way the storyboard's pictures have it.
The steps of an icon scene count words; that breaks as soon as a word in the middle is cut. A time does not: when its word was cut, the
moment is the next word that is still there. The row's `t` and `until` are the first and the last word it covers.
`file` (of the row) names the recording those times belong to; without it they are the take's.

**What may be written.** A value is never written into the document. It says which row; the figure is read from the file.
A number inside the title, the note or a label must be in the file or be said in the words the picture covers. The checksum has to match: a file that was changed is a
picture somebody has to look at again.

## From the document to frames

`rushes.scenes.numbers`:

1. `table`: reads the file. No spreadsheet library, no formula, nothing is run. Limits: 2 MB, 5,000 rows, 60 columns.
2. `doc`: the schema and what is wrong with a document, in words.
3. `base`, `series`, `places`: the page (title, note, source) and the six kinds, as a score.
4. `check`: the rules on every frame.
5. `write`: a request in plain words to a document, by rule or with a model. A model never names a source, a value or a time.

The score needs two things it did not have: a sign and steps for a running number, and one new node, `globe`: a ball
with land, dots and reach that turns. Both are in `play.py`, `draw.py` and `scenePlayer.ts`, held together by the same
test as the others.

## How it looks

- One idea in large calm type, top left. The picture has the rest of the frame.
- No grid, no ticks, no box, no legend. The first and the last `x`, a zero line where there is one, and the value that is talked about.
- Colours come from the profile's `[scenes]`: paper, ink and accent. A second colour stands for "below" or "before".
  A mark's colour is at least 3 : 1 on the paper; text is always ink or a quiet ink of at least 4.5 : 1.
- What is not talked about steps back when something is.
- Everything eases. A running counter only ever stands on values of the file.

## What is checked

A picture that breaks a rule is not drawn, and the reason is said where it was asked for:

- the shared rules of a scene (text in the frame, never on text, nothing sudden, everything on its word);
- the source is on every frame, from the first to the last;
- every bar, point, dot, level and figure, measured *from the finished score*, is the value of the file, which is read again for it;
- the last picture rests long enough to read.

## Where it is made

One change, `numbers`, in `rushes storyboard edit` (the command line), `rushes_storyboard_edit` (MCP) and the storyboard's page.
All three write the same row. It takes a finished document, or a request in words. No picture needs a model.

## Not in this version

Shorts, spreadsheets (`.xlsx`), more than one picture at a time, and a projection to choose.
