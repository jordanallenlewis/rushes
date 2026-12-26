# Draw a page beside the speaker

Run `rushes run my-take --profile paper-panel`. A page slides in as you explain a change, give a
number or name the steps in order. It leaves when the thought ends. Plain talk stays on camera.
For a screen demonstration, use separate recordings such as `screen.mp4` and `cam.mp4` as in a
[screen tutorial](../stages/layout.md). Keep the caption files alongside the video.

The rules read English. For example, “A seed becomes a tree” draws two boxes and an arrow.
“First dig a hole. Second plant the seed. Third water it.” makes one list. A short sentence
starting with “Chapter”, “Section” or “Part” can open a chapter. The title rises over the picture
and cuts away. The voice continues as recorded.

## Change the look

To put the page on the right, add `--set scenes.side=right`. To swap the paper and ink, add
`--set scenes.dark=true`. For a lasting change, save a profile that extends `paper-panel`.

```toml
extends = "paper-panel"

[scenes]
paper = "#f7f7f5"
ink = "#090909"
accent = "#163e63"
fonts = "clean"
side = "auto"
share = 0.66666667
most = 12
max_camera_s = 50.0
chapter_page = true
dark = false
```

The share is the fraction of the picture given to paper. Auto puts it opposite the face.
For 9:16, set `render.width=1080` and `render.height=1920`. The page goes above the speaker.
If a close shot needs more room for the face, the page takes a little less space.
Without a face track the crop uses the centre. The time on camera is a target. A page still needs
something to show. With a local model set up, `--set scenes.llm=true` asks it to improve the
drawing. The same checks apply. An unreadable or slow page is left out with its reason in
`work/scenes.json`.

## Change a page

Find its start `t` in `work/scenes.json`. Copy its `t`, `words` and `scene` to the
`scenes` list in the recording's `edits.json`. A connected agent can make the same edit.
For “Dig a hole. Plant the seed. Water it.” use a page like this.

```json
{"schema":"rushes.edits/2","scenes":[
  {"t":12.4,"words":8,"scene":{
    "page":{"side":"left","layout":"panel","subject":"Planting","topic":"The garden"},
    "steps":[
      {"do":"check","word":0,"label":[0,2]},
      {"do":"check","word":3,"label":[3,5]},
      {"do":"check","word":6,"label":[6,7]}
    ]
  }}
]}
```

Change `t` to the time of another word in the recording to move the drawing. Replace the row with
`{"t":12.4,"hide":true}` to leave out an automatic page. Change a step's `word` to move it,
or remove the step. Count the kept words from zero. A label or number includes both ends of its
pair. A number starts on the last word of the number. You can give your own wording with `text`
in place of `label`.

| Step | What to give it |
|---|---|
| `heading` | A label. A second heading takes its place. |
| `grid`, `flow`, `list`, `check` | One step with a label for each item. A flow joins the items with arrows. |
| `type` | The span to type, one word at a time. |
| `bars`, `counter` | A `number` and an optional label. Each bar takes a percentage. |
| `split`, `row` | A number like “three of ten” for a split or “six” for a row. |
| `frame` | A label and a `file` from the project's `pictures` folder. It shows a photo or the first frame of a clip. |
| `device` | Set `state` to `open` or `closed`. |
| `clear` | Fade out the group before drawing another. |
| `full`, `screen`, `panel` | Widen the page, bring in the screen recording or return to the speaker beside the page. |

Steps of one kind share a block. Give separate blocks different `of` names. Up to six fit together.
For a whole page set `layout` to `full`. For a chapter set it to `chapter` and give it one heading.
