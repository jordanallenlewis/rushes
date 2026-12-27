# Set the title, the description and the thumbnails

Every full run writes a title, a description, tags and up to three thumbnails next to the video. This guide shows how to
use your own words, change the look of the thumbnails and choose which one comes first.

## See what the run wrote

The files are in the run folder (`my-take/_rushes/<profile>/out/`). The studio shows them under **Outputs**.

| File | What it holds |
|---|---|
| `description.txt` | title and description, to read or copy |
| `meta.json` | the same with the tags, as `rushes publish` sends it |
| `thumbnail_1.jpg`, `thumbnail_2.jpg`, ... | the thumbnails, 1280x720 |
| `thumbnails.json` | per thumbnail: its words, its frame, its checks and what needs a look |

Without a text model the title is a phrase from your talk. It can be a poor one: the sample take gets "Lands on a word".
Write your own, or let a [text model on your computer](../models.md#text-model-tier) propose some.

After a change to the edit, make them again before you [publish](publish.md#upload-it-as-private): a run that stops at the
check (`--to qa`) leaves all of them as they were.

## Use your own title, tags and links

Put them in your profile:

```toml
[package]
title = "From raw footage to a finished video"
tags = ["editing", "open source"]
hashtags = ["#editing"]          # at most 3 are used
```

Links and credits come from the brand file, so every video of the channel gets them. Name the file at the top of the
profile, before the first `[section]`, with the line `brand = "brand.toml"`:

```toml
[brand]             # brand.toml, beside the profile
name = "Example Show"
credits = "Filmed in the workshop."

[brand.links]
Website = "https://example.org"
```

Then make the text again. This takes seconds and does not touch the video:

```bash
rushes run my-take --profile my-show --only package
```

`description.txt` now reads:

```text
From raw footage to a finished video

Welcome to this short sample take. Today I want to show you how a raw recording becomes a finished video.

Links
Website: https://example.org

Filmed in the workshop.

#editing
```

A title is often for one video only. Then leave it out of the profile and give it to the run:
`--set 'package.title=From raw footage to a finished video'`. `{topic}` and `{take}` in it stand for the subject Rushes
found and the name of the folder.

Your tags come first, then words from the talk.

## Write your own description

`package.description` is a template. Text of your own stays as it is; the names in braces are filled in:

```toml
[package]
description = "How I edit a talk at home.\n\n{lead}\n\n{chapters}\n\n{links}\n\n{credits}\n\n{hashtags}"
```

`{lead}` is the opening text, by default the first two sentences of the video. Leave out a name to leave out that part.

The step fails when the title is longer than 100 characters, when the text holds `<` or `>`, or when it has a word from
`lint.banned`. The message names the reason.

## Choose the look of the thumbnails

```toml
[thumbnails]
style = "poster"
count = 2                        # default 3, at most 12

[thumbnails.poster]
text = "THE *FINAL* CUT"         # accent words in *asterisks*
look = "outline"                 # bold, outline or thin
number = "3"                     # a badge, for a series; leave out for none
```

```bash
rushes run my-take --profile my-show --only thumbnails
```

| `thumbnails.style` | What you get |
|---|---|
| `face` (default) | the presenter cut out in front of a background, with a headline |
| `band` | one full picture with one band of text; `thumbnails.band.series_text` fixes the words |
| `poster` | one full picture with one to three big words on it |

When nobody presents the video, `face` uses the poster style. `face` also needs the `face` and `matte` extras and the models
from `rushes models fetch --core` and `rushes models fetch birefnet-general-lite`. Without them you get plain pictures.

You can get fewer than `count`: Rushes does not repeat a picture or keep one that is far weaker than the best.
`summary` in `thumbnails.json` and the studio say why.

## Edit one thumbnail

Under **Outputs → Thumbnails**, select a picture. Change the words, pick a layout or try another idea from
the finished edit. Choose one of the **Suggested frames** or enter a time in seconds from the recording.
The preview changes as you type or choose a frame. It shows a draft of the frame and words. Rushes checks
the final composition when you press **Remake thumbnail**.

The other thumbnails stay in place. **Restore original** brings back the automatic choice for that slot.
Remaking and restoring appear in the edit history. Trying a preview leaves the history alone.
Changing just the words keeps the band or poster style and reuses the frame measurements.
If the new words no longer fit an automatic number layout, Preview and Remake both adapt the layout.
If the finished picture fails a check, your previous edit stays in place.
The default limit is three words. You can set it with `thumbnails.score.max_words`.

Rushes uses the original recording for a new composition. Choose a moment inside a kept shot, clear of private
material. If Studio refuses a change, it tells you why and keeps the last saved edit. You can also put
individual changes in `edits.json` and run `--only thumbnails`. This example changes the second picture alone.

```json
{"schema":"rushes.edits/2","thumbnail":{"items":{"2":{"frame":12.0,"text":"THE HINGE","layout":"detail"}}}}
```

## Choose the frame

`thumbnail_1.jpg` is the one that `rushes publish` uploads. To choose its picture, name the second of the recording in
`edits.json` in the take folder (add the entry when the file is already there). `text` is optional and sets the words:

```json
{"thumbnail": {"frame": 12.0, "text": "CUT ON WORDS"}}
```

Run `--only thumbnails` again: the picture at 12 seconds comes first. `text` is on every thumbnail of the run.

## Turn them off

`thumbnails.count = 0` makes no thumbnails and removes older ones from `out/`. `package.llm = false` keeps text models
away from the title and the description: they then come from your talk or your profile.

## Where next

- [The package stage](../stages/package.md) and [the thumbnails stage](../stages/thumbnails.md): every rule and key.
- [Publish to YouTube](publish.md).
- [Profiles](../profiles.md) and the brand file.
