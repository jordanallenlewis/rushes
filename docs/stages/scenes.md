# scenes

**Layer:** picture, after the chapter label and before captions. Off by default (`[scenes] enabled = false`).

## What it does

While something is explained, Rushes draws it. The picture is one drawing over the whole frame that keeps changing: a
thing is drawn, turns into the next, multiplies into a crowd, is counted, shared out, joined by an arrow, placed on a
map or measured in a chart. Every change starts on its word, and each new thing comes out of one that is already there.

It works from the words alone, by rule and with no AI service. Stretches that name things, numbers or places get a
scene, up to `most` in a video. Plain talk gets none. A scene never lies over a card, a graphic or a clip, and it leaves
the captions their strip.

Numbers, names and places are never written into a scene. They are *pointed at* in the transcript, so a number nobody
said cannot appear. A person can add one with a named source, and the source is then written into the picture.

## What is checked

Each scene is drawn from a small plan, and every one of its frames is checked before it is rendered:

- a change starts within 3 frames of its word, and no word of a label shows before it is said;
- no text lies over another text, leaves the frame or is smaller than `qa.min_text_px`;
- the text's contrast is at least 4.5 : 1;
- nothing is suddenly there or gone, and whatever moves fast has motion blur.

A scene that breaks a rule, cannot be drawn or takes too long is left out. The reason is in `work/scenes.json` under
`skipped`, and the edit goes on.

## In the storyboard

The storyboard plays the scenes at once, before anything is rendered. They follow their words when you cut or move a
part. The browser paints them without motion blur; the render adds it.

## Change one by hand

`work/scenes.json` lists each scene with its time in the recording (`t`), how many words it covers and its document
(`scene`). Put a changed document in `edits.json`, or leave a scene out:

```json
{"scenes": [
  {"t": 12.4, "words": 14, "scene": {
    "objects": {"tree": {"icon": "tree"}, "acorn": {"icon": "acorn"}},
    "steps": [
      {"word": 3, "do": "show", "of": "tree", "label": [3, 3]},
      {"word": 5, "do": "become", "of": "acorn", "from": "tree"},
      {"word": 6, "do": "count", "of": "acorn", "number": [5, 6], "label": [7, 9]}]}},
  {"t": 80.1, "hide": true}
]}
```

`word` and the pairs `[first, last]` count the scene's words from 0. The steps:

| `do` | What happens |
|---|---|
| `show` | the first picture is drawn |
| `next` | another one beside it, out of `from` |
| `become` | one in its place, out of `from` |
| `count` | as many of them as the number says |
| `share` | "nine out of ten" of them stay, the rest step back |
| `number` | a number that does not count the picture |
| `label` | words for it |
| `map`, `place` | a map with the first place, and each next one (an object with `"kind": "map"`) |
| `bar` | one more value of a chart (`"kind": "chart"`), with its year as the label |

A scene written here is drawn even with `enabled = false`. The same check applies to it. A connected agent changes a
scene the same way.

## Profile keys

```toml
[scenes]
enabled = true
most = 3            # scenes in one video
apart_s = 20.0      # least time between two
llm = false         # let the AI service of [llm] improve each scene; its answer is checked, the rules' scene stands in
paper = "#f4efe4"
ink = "#1b1813"
accent = ""         # empty: brand_values.accent_color, else a gold
fonts = "contrast"  # editorial, contrast, clean, poster
```

## Limits

- The rules read English.
- The pictures are 642 icons and a world map. A thing without a fitting icon gets no picture.
- Scenes are not carried into Shorts.

The icons come from [Phosphor](https://phosphoricons.com) (MIT), the map from [Natural Earth](https://www.naturalearthdata.com)
(public domain). `scripts/scene_data.py` builds both files.
