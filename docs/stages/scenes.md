# scenes

**Layer:** picture, after the chapter label and before captions. Off by default (`[scenes] enabled = false`).

## What it does

While something is explained, Rushes draws it. The picture is one drawing over the whole frame that keeps changing: a
thing is drawn, turns into the next, multiplies into a crowd, is counted, shared out, joined by an arrow, placed on a
map or measured in a chart. Every change starts on its word.

The drawing claims only what the words say:

- One thing turns into the next, or gets an arrow to it (icons only), only where the words say that it gives, makes, becomes or holds
  it. Otherwise the two stand side by side, or the stage is cleared.
- A crowd has as many copies as its number says. Too many to see are not drawn one by one: with icons (over
  2,500, or over 120 beside another picture) one picture stands there with the number, with made pictures (over 100) a heap.
- A ship follows a way over the sea, found on the map. A train or a car goes only where there is land. Where a vehicle
  cannot go, a plain line joins the places.
- A country lights up when it is named itself. A city in it is only a spot.

It works from the words alone, by rule and with no AI service. Stretches that name things, numbers or places get a
scene, up to `most` in a video. Plain talk gets none. A scene never lies over a card, a graphic or a clip, and it leaves
the captions their strip.

Numbers, names and places are never written into a scene. They are *pointed at* in the transcript, so a number nobody
said cannot appear. A person can add one with a named source, and the source is then written into the picture.

These charts come from what you say, by themselves. **To add a chart or a map of your own numbers there is one way: a
[data picture](data-pictures.md)**, with **Show numbers here** in the studio, or the change `numbers` on the command line and for an agent. The same
step draws it, in the same look.

## Made pictures or icons

`style` says what the scenes are made of:

| `style` | The picture |
|---|---|
| `paper` (default) | layered cut paper: a picture of each thing on one long stage that a camera travels along, with hills, shadows and depth |
| `ink` | the same, in shaded ink and gouache; a scene with a map is drawn with icons |
| [`paper-panel`](../how-to/paper-panel.md) | a page beside the speaker, with a full page, chapter and screen layouts |
| `icons` | line icons on a plain ground; needs no service |

The pictures come from the image service of [`[generate]`](../generate.md), local or hosted: any that draws what a prompt
describes. Rushes asks for one plain thing per picture, in the words of the speaker and with one sentence for the style. It
sends the first picture along as the style of the others where the service takes one. A crowd is made from a sheet with
four different ones: up to 100 are that many separate pictures, more than that is a heap beside the number.

**Maps.** The ground of the scene becomes the map: a ship starts on water, a plane in the air, and the camera rises with it,
its water or ground goes on to the horizon, the hills sink behind that, and the coasts grow out of it. The camera follows its
way from place to place. The coasts are real, so are the heights that shade the land. Borders are drawn very faintly, and
only when a country was named. Rushes makes ships, planes, trains, trams, buses, lorries, vans and cars itself, as small solid models: the same
vehicle is seen from its side on the stage and from above on the map, and bow and stern both stay on the line, so it turns as
the way turns. Anything else that travels stands on the map as its picture. When that has a front (a bicycle, a motorcycle, a bird, a
rocket), Rushes shows the picture to the AI service of `[llm]` and asks which way it points. This needs
`llm.frames = true` and a model that sees pictures; without an answer the scene is drawn with icons. A longer leg takes longer, as far as the words
leave room, and no place is left before its name could be read. The vehicle starts and stops beside a place, not on top of
it. Names stay sharp while the map moves. A ship sails only over water, on the same coasts that are drawn; canals, straits
and a few river mouths are opened by hand. Where no way over the sea is known, the ship stays behind and only a line joins
the places. Where the way found would cross land that is drawn, the scene is drawn with icons. A name that finds no room beside its
place is joined to it by a thread. In an upright video the map is turned when the way then fills the picture better.

**Charts, shares and pairs.** A chart says what its values are of ("solar, % of the town's power"), in the words of the
sentence; without such words there is no chart. Its columns start at zero, share one scale and have the values that were
said, and the camera goes back when one of them becomes too high for the picture. Of "three of the ten" three come forward
and the others go aside and turn pale; up to 14 (12 in an upright video) stand in rows, so that they can be counted.
What the sentence says of them ("were already broken") stands under the number, on its word.

When the same kind of number is said of two things ("a bus costs ..., a car costs ..."), each is lifted by a stack as high as
its number, both on one scale: thirteen times the price is thirteen times as high. The things themselves are about equally
large, which says nothing about their size. Cars, buses and lorries are drawn by Rushes here and drive in on turning wheels.
Things with unlike numbers stand side by side without stacks.

**Upright videos (9:16)** get the same scenes with the words above the picture.

Names that were said are left out of the prompts, and a scene that shows people is drawn with icons.

Each picture is checked: one thing (or four), on an even ground, nothing touching the edge, large enough, and no writing on
it (needs the `ocr` extra). One that fails is made again once.

**The whole scene is drawn with icons, never a mix,** when it needs a picture and there is no image service (a chart,
a map, and a vehicle Rushes makes itself for a map or a comparison need none), when a picture fails twice, when nobody can tell which way a thing
that travels points, when the
video is neither 16:9 nor 9:16, when its words or its map find no clear place, or when the scene has a sign, people, a
number you gave a source yourself that is no value of a chart, more than six pictures, a share of more than 100, a crowd that would travel, or goes on with another
thing after its map or chart. A made chart
writes the source under what it is of; one whose name has no room there is drawn with icons too. Rushes says so once, and `work/scenes.json` has the reason in `style_why`.

Made pictures are kept beside the recording in `_rushes/.scene-pictures`, under what they show and their style. Another cut
or another render uses the same ones. Delete the folder to get new ones. `work/scenes.json` names every picture under
`pictures`, with service, prompt and checksum; the decisions list them as generated.

A number said to be below zero ("minus five percent") is not drawn here, and a chart with one is left out: its columns stand on zero.
A data picture shows such values.

## What is checked

Each scene is drawn from a small plan, and every one of its frames is checked before it is rendered:

- a change starts within 3 frames of its word, and no word of a label shows before it is said;
- no text lies over another text, leaves the frame or is smaller than `qa.min_text_px`;
- with icons, the copies beside a number are as many as it says, or a single one;
- no ship's way crosses land outside its ports and the canals, no route runs through a name, and every name is nearest to its own place;
- the text's contrast is at least 4.5 : 1;
- nothing is suddenly there or gone, and whatever moves fast has motion blur.

In a scene with made pictures every frame is checked for its words: they start on time, are large enough, stay in the
frame and above the captions, and nothing flies past them. The way of each thing is chosen around the words.

A scene that breaks a rule, cannot be drawn or takes too long is left out. The reason is in `work/scenes.json` under
`skipped`, and the edit goes on.

## In the storyboard

The storyboard plays the scenes at once, before anything is rendered. They follow their words when you cut or move a
part. The browser paints them without motion blur; the render adds it.

With `style = "paper"` or `"ink"` the pictures are made while the storyboard is made. The scene then plays as a small film as
soon as that is painted, and with icons until then. Looking at a storyboard never asks an image service.

## Change one by hand

`work/scenes.json` lists each scene with its time in the recording (`t`), how many words it covers and its document
(`scene`). Put a changed document in `edits.json`, or leave a scene out:

```json
{"schema": "rushes.edits/2", "scenes": [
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
| `next` | another one out of `from`; the words have to say so. With icons it stands beside it with an arrow; with made pictures it comes out of the thing that holds it, takes in the crowd it is made from, or gets a place of its own |
| `become` | one in its place, out of `from`; the words have to say so |
| `beside` | another one beside it, with no arrow (rules only) |
| `fresh` | the stage is cleared and a new one drawn (rules only) |
| `count` | as many of them as the number says |
| `share` | "nine out of ten" of them stay, the rest step back |
| `number` | a number that does not count the picture |
| `label` | words for it |
| `map`, `place` | a map with the first place, and each next one (an object with `"kind": "map"`) |
| `bar` | one more value of a chart (`"kind": "chart"`) that was said, with its year as the label. For numbers from a file: a [data picture](data-pictures.md) |

`beside` and `fresh` appear in the scenes the rules make. `edits.json` does not take them yet: a file with one of them
is refused and the run stops with the reason.

A scene written here is drawn even with `enabled = false`. The same check applies to it. A connected agent changes a
scene the same way.

## Profile keys

```toml
[scenes]
enabled = true
most = 3            # scenes in one video
apart_s = 20.0      # least time between two
style = "paper"     # paper, ink, icons or paper-panel
llm = false         # let the AI service of [llm] improve each scene; its answer is checked, the rules' scene stands in
paper = "#f4efe4"   # paper, ink and fonts: for icons
ink = "#1b1813"
accent = ""         # empty: brand_values.accent_color, else a gold (icons) or the red of the material (its newest column)
fonts = "clean"     # or poster
```

## Limits

- The rules read English.
- The pictures are 642 icons and a world map. A thing without a fitting icon gets no picture.
- Made pictures are for 16:9 and 9:16 videos. A made scene does not go on after a chart, and a crowd does not travel.
- Scenes are not carried into Shorts.

The icons come from [Phosphor](https://phosphoricons.com) (MIT), the map from [Natural Earth](https://www.naturalearthdata.com)
(public domain), the heights of made maps from [ETOPO1](https://doi.org/10.7289/V5C8276M) (NOAA). `scripts/scene_data.py`
builds these files. The words of made scenes are set in Chau Philomene One (paper) and
Abril Fatface (ink), both OFL-1.1.
