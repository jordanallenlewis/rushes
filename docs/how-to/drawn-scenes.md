# Add drawn explanations and large words

Rushes can draw what you explain: a flower, a hundred flowers, an arrow to the drop they give. It can also set your key
sentences as large type beside you. Both work from your words, and both are off until you turn them on.

## Turn on drawn explanations

```bash
rushes run my-take --profile talking-head --set scenes.enabled=true
```

Or in [your own profile](first-run-profile.md#make-a-profile):

```toml
[scenes]
enabled = true
most = 3            # at most this many in one video
apart_s = 20.0      # seconds between two of them
style = "icons"     # paper, ink or icons
```

Each drawing fills the picture for a few seconds and changes on your words. The captions stay below it. The rules read
English. They look for things, numbers and places; plain talk gets no drawing. The log says how many there are, for
example `scenes: 1 drawn, 0 left out`. `work/scenes.json` in the run folder has the reason for each one, and for each
one that was left out.

## Choose icons or made pictures

`paper` (the default) and `ink` use pictures from an image service, one for each thing. Rushes draws maps
and charts itself, and most vehicles that travel over a map or are compared by a number. Set a service up as [generate.md](../generate.md) says. Without one, a scene that needs
such a picture is drawn with line icons instead and the log says why:

```text
scenes: the scene at 9.7 s is drawn with icons: no service that makes pictures is ready (generate.enabled is false)
```

With `style = "icons"` no service is asked and there is no such line. Made pictures are for videos in 16:9 and
9:16. With `ink`, a scene with a map is drawn with icons. A scene that shows people always is
([all cases](../stages/scenes.md#made-pictures-or-icons)).

A video with pictures from an image service is marked as containing generated media when you publish it. Icons, and the
maps, charts and vehicles that Rushes draws, do not count.

## Drop one drawing

Look up its time `t` in `work/scenes.json`. Then write `edits.json` into the folder of the recording:

```json
{"schema": "rushes.edits/2", "scenes": [{"t": 12.9, "hide": true}]}
```

Any time inside the drawing will do, counted in the recording and not in the finished video. Run again and it is gone.

## Change a drawing, or write one yourself

A scene is a list of things and steps. Each step starts on a word, counted from 0 at the first word of the scene. This
one covers "The flowers give the bee a drop of nectar", which starts at 31.0 s:

```json
{"schema": "rushes.edits/2", "scenes": [
  {"t": 31.0, "words": 9, "scene": {
    "objects": {"flower": {"icon": "flower"}, "drop": {"icon": "drop"}},
    "steps": [
      {"word": 1, "do": "show", "of": "flower", "label": [1, 1]},
      {"word": 6, "do": "next", "of": "drop", "from": "flower", "label": [6, 8]}]}}
]}
```

The flower comes on "flowers", the drop on "drop"; with icons an arrow joins them. A label is never typed: it points at words you
said. Rushes refuses a step your words do not support. The drawing is then left out, the video is still made, and the
reason is under `skipped` in `work/scenes.json`. A scene in `edits.json` is drawn even while `scenes.enabled` is off.
The list of steps is on [the scenes page](../stages/scenes.md#change-one-by-hand).

## Turn on large spoken words

```bash
rushes run my-take --profile talking-head --set graphics.type.where=key
```

Or in a profile:

```toml
[graphics.type]
where = "key"          # the sentences that matter most, at most a third; "all": every sentence; "off"
fonts = "editorial"    # editorial, contrast, clean or poster
size = 1.0             # times the usual size
side = "auto"          # left or right: where the words stand
```

You are moved to one side and the other side gets darker. Each word appears as you say it, and one word of a block can
be much larger. The captions leave out these words meanwhile; the caption files keep them. No sentence is shown large
during a card, a drawn scene or a screen recording.

Rushes looks for a place that is free of people. For that it needs the models that find faces and people: run
`pipx install --force "rushes[asr,align,face,serve]"` ([extras](install.md#extras)) and `rushes models fetch --core`. Without them it works from what moves in
the picture, and the check cannot look for faces under the words.

## Change or drop a block of large words

`work/type.json` lists the blocks; `at` is the time of the first word. Use it as `t` in `edits.json`:

```json
{"schema": "rushes.edits/2", "type": [
  {"t": 0.56, "text": "Welcome to this sample", "big": 3, "lines": [3, 1]},
  {"t": 84.21, "off": true}
]}
```

`big` is the word to set large, counted from 0; `-1` is none. `lines` is the number of words on each line. `off` gives
the block back to the captions.

## Where next

- All rules and settings: [drawn scenes](../stages/scenes.md) and [spoken type](../stages/spoken-type.md)
- Cards with names, numbers and links: [graphics.md](graphics.md)
- Drawings for a whole storyboard, before the render: [gui.md](gui.md)
- The check failed on `large_type`: [failed-check.md](failed-check.md)
