# Undo anything, in any order, and remake only what changed (#850)

Notes written before the work: how it is now, found by reading and by small tests, then the smallest design that gives
what #850 asks for.

## How it is now

### Where an edit is stored

| Place | What it holds | Undo there is |
| --- | --- | --- |
| `<take>/edits.json` | The decisions the stages read. Written by `feedback.apply_to_run`, `history.revert`, `conversation._undo`, or by hand. | None. |
| `<take>/edit-log.ndjson` | One line per storyboard edit; a change somebody made to `edits.json` is only noticed. | Any storyboard edit, in any order. A change of `edits.json` is refused: nothing writes that file from the log. |
| `<run>/feedback_log.json` | Which feedback entries were applied, so none is applied twice. Holds the reversal of co-pilot suggestions. | Co-pilot suggestions only. |
| `<take>/feedback.json`, `feedback_by.json` | Decisions that wait for Apply, and who made them. | In the studio, until Apply. |
| Receipts beside `<take>/thread.json` | What one message in the conversation changed. | That message, while nothing later touched the same value. |
| `<run>/history.json`, `<run>/versions/<n>/` | Copies of the finished files and of `edits.json`, ten at most. | Going back to a whole version. |
| Memory of the studio page | Up to 200 decisions not yet applied. | Until Apply or a reload. |
| `<config>/profiles/.history/` | Earlier versions of a style that several videos share. | Its own page. |

So an applied cut cannot be undone on its own, and what can be undone depends on where it was made.

### What is made again too often

A stage runs again when its cache key changes. Seven stages (`plan`, `cut`, `scan`, `graphics`, `render`,
`thumbnails`, `shorts`; also `retakes` with a script) put the whole `edits.json` in their key, without its `moves`,
`broll`, `cards` and `layout`. Measured with the talking-head profile, by changing one section and computing every key:

| Edit | Stages whose own key changes | Stages that run again with the ones after them |
| --- | --- | --- |
| a caption's words, a thumbnail's words, a short, a hidden area, a graphic, a take choice | the seven above | 21 of 26 |
| a sentence cut or kept, a word kept, the opening | the seven above | 21 of 26 |
| a camera move | `moves` | 14 |
| a clip over the voice | `broll` | 16 |
| the layout | `layout` | 15 |

- `render` and `shorts` do not read the file at all, apart from the question whether anything is hidden.
- A missing `edits.json`, an empty one and one with an empty list are three different keys.
- Any style value of this video (`profile`) is in the same file, so it changes all seven keys as well.

### Why undo is slow

`state.json` holds one result per stage. Undo gives a stage its earlier key back, but the earlier files were written
over, so the stage runs again. Only `ingest`, `analyze` and `transcribe` keep earlier results
(`<take>/_rushes/.stages`). Matte, skin, blur and the camera view keep single pieces in the range cache.

## The design

1. **One history: the edit log that is there.** Every writer of `edits.json` goes through it. A line may undo several
   earlier ones (`undo` takes a list), so "go back to here" and "undo both" are one step and can themselves be undone.
   A line may be a name: a named version is a place in the log and holds no copy of anything. Old logs stay valid.
2. **`edits.json` is made from the log.** After every change the log writes the part the stages read. A line `wrote`
   says that the file holds everything above it. A crash between the two is finished by the next reader. While a run
   holds the file the log goes ahead, and the file follows when the run ends or the next one starts.
3. **Never a silent guess.** `needs` is worked out when an edit is recorded: an edit on a sentence that was brought
   back needs that sentence. Before an undo, the later edits that need the older one, or changed the same thing again,
   are named, and nothing happens until the person agrees to undo them together.
4. **A stage names the sections it reads** (`@stage(edits=...)`), and only these are in its key. Absent and empty are
   the same. A test compares the declaration with what the stage really reads.
5. **Earlier results are kept for every stage.** Just before a stage writes over a result, the result is copied to
   `<run>/.stages` in the format of the take store. Before a run chooses devices or models, it brings back every
   result whose key is there. A missing or damaged copy only means that the stage runs.
6. **What an edit makes again** is worked out from the declarations and the stage graph, the time from the seconds
   `state.json` measured in this project, otherwise "not known yet". The table in the docs is printed by the same code.

Left as it is: the finished versions of `history.py` (they copy media, and old projects have them; going back to one
becomes an edit in the log), the undo of decisions that were not applied yet, and the history of a shared style, which
belongs to all videos that use it.

## Order of work

Engine and its tests, then the routes, then the studio. Each part works without the next.

## As built

- Engine: `edit_log.py` (rows, writing `edits.json`), `edit_history.py` (the steps), `kept.py` (earlier results),
  `edit_effects.py` (what is made again), `rushes edits`.
- Routes: `serve/history.py`, `GET` and `POST /api/takes/{take}/edits`, `GET .../edits/compare`. `feedback/apply` takes the
  pending decisions with `dry_run` and answers with their effect.
- Studio: `EditHistory.svelte` in the inspector, `lib/editHistory.svelte.ts`. Undo and redo go through
  `Session.undoAny` and `redoAny`: decisions not applied yet first, then the history.

Stages whose key a change alters, with everything after them, now: a caption's words 4, a thumbnail or a short 1, a
graphic 9, a camera move 14, the layout 15, a clip 16, a sentence cut 20. After an undo none runs.

## The storyboard

The full edit follows the approved storyboard, so its edits make stages again as well. `edit_effects.py` compares what the
storyboard asks of each stage before and after an edit (`storyboard/pins.py`); the table has a row for each kind.

- `state.json` keeps the pins out of a stage's own record: the key holds them, so a kept result never belongs to other pins.
- `kept.py` remembers which decisions made which results (`states.json`): the edits, the settings, what the storyboard asks
  and the version of Rushes. Only when all four are the same does the studio say that nothing is made again.
- An undo of a storyboard edit is a change of the storyboard. Before a new approval it gives back the approved one, and
  nothing is left to do. After one it needs an approval as well; the run then brings the earlier results back and starts
  no step.
- **Put back** names one change. The steps that took it away are undone, and what else they had undone is undone on its own
  just before, so nothing else returns and Redo can still bring the rest (`edit_history.put_back`, and `putBack` on the
  storyboard page, held to the same cases).
- Two things at one place (two graphics on one sentence) are told apart by what they hold, not by where they stand in the
  list, and a new one never takes the key of one that was undone (`edit_log._entries`).
- `cut_spans` and `keep_spans` (a dragged edge of a piece without words) are two entries of one change. Two drags that meet
  each other are undone together.
