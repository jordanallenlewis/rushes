# package

**Layer:** derived

## What it does

Builds the upload metadata from the edit, without reading the master: a title (chosen from scored variants), a description with chapters and links, tags, and the status block with privacy set explicitly. Every string is checked against platform rules and your banned-word list before the stage succeeds.

## Status

**Simple.** Deterministic title fallback, scoring, chapters, tags and validation are complete. The model tier (a local server first, then a hosted provider only when configured; see [models](../models.md#text-model-tier)) writes title variants, a description lead and tags, and its output is validated by code.

### Title without a model

The deterministic title, in order:

1. `package.title`, when set.
2. The plan topic, when it is a phrase (see [plan](plan.md#rules-titles-are-real-phrases)), keeping the tier that
   produced it, else the best transcript phrase.
3. Only when the transcript gives no phrase: the take folder name, when it reads like a title a person chose (spaces
   and some capitals, two or more words, no label word such as test, take, untitled, draft, raw, final, clip, copy or
   export, no date or version number). `take_03` or `Project test` never becomes a title.
4. `Untitled video`.

A title approved in the storyboard comes before all of these and is used as it is. Only two things win over it, and
Review then gives the reason: a different `package.title`, and a title longer than `package.title_max`.

Model titles are scored together with it; `Untitled video` is only a candidate when there is nothing else.

## Why this tool

- Code builds everything that has a rule: chapters (the model never supplies timestamps), field limits, the privacy field, proper-name spelling.
- Titles are scored by code: length (40 to 70 characters is best), a transcript keyword in the first 40 characters, no question-mark ending, no shouting caps, no weak patterns such as "tutorial", "update", "part 2" or a year. The highest score wins.
- The model, if a tier answers, must return JSON that fits a schema with at least one usable title and no banned text. Each title must be 3 to 14 words within `title_max`, end on a content word, and hold no `<`, `>` or URL. Bad items are dropped and listed in `copy.json` `dropped_titles`. The angle of a title (curiosity, result, search, contrarian, plain) has its own field; a leading label, number or quotes in a title, the description or a tag are taken off, unless the transcript or your own words say them. A place, person or company that neither the transcript nor your own words name is not used: titles and tags with one are dropped, so are description sentences, and `copy.json` lists them in `unsaid_names`. A reply with no usable title is repaired once, then the next tier, or deterministic copy, is used.
- YouTube field rules enforced: title 1 to 100 characters, description at most 5,000, tags at most 500 characters in total, no `<` or `>`. The stage fails when a rule or a banned word is hit.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| Local LLM through llama.cpp server | MIT runtime; weights per model | Optional, any OpenAI-compatible endpoint. |
| YouTube search-suggest endpoint | unofficial | Possible keyword hint on the roadmap; use only as a hint. |
| Paid keyword tools | commercial | Not used. |

## Profile keys it reads

`[package]`, `[llm]`, `brand_values`, `publish`, `lint`, `platforms`.

| Key | Default | Meaning |
|---|---|---|
| `package.llm` | `true` | Let the model tier propose title variants, a description lead and tags (all validated). With nothing detected or configured, deterministic copy is used. |
| `package.title` | `""` | Fixed title; overrides generated titles. `{topic}` and `{take}` are substituted. |
| `package.description` | `"{lead}\n\n{chapters}\n\n{links}\n\n{credits}\n\n{hashtags}"` | Description template. |
| `package.tags` | `[]` | Tags always added. |
| `package.hashtags` | `[]` | Hashtags always added (at most 3 are used). |
| `package.category` | `"22"` | Platform category id (22 People and Blogs, 27 Education, 28 Science and Technology, 20 Gaming). |
| `package.language` | `"en"` | Default language of the metadata. |
| `package.title_max` | `100` | Maximum title length. |
| `publish.privacy` | `"private"` | Written to the status block. |
| `publish.made_for_kids`, `publish.paid_placement` | `false` | Declarations written to the metadata. |
| `publish.synthetic_media` | `"auto"` | `auto` answers whether the video has [generated media](#generated-media); `true` or `false` is written as it is. |
| `publish.publish_at` | `""` | ISO 8601 time for a scheduled publish. |
| `publish.playlist` | `""` | Playlist id. |
| `brand_values.links`, `brand_values.credits` | from the brand file | Fill `{links}` and `{credits}`. |
| `lint.banned`, `lint.proper` | `[]`, `{}` | Banned text fails the stage; `proper` fixes spelling in title and description. |

## Inputs and outputs

- Input: `work/edl.json`, `work/words.json`, `work/trims.json`, `work/plan.json`, `work/graphics.json`. Not the master or its qa verdict.
- `out/meta.json`: the upload body (snippet, status, paid placement declaration, playlist, chapters, file paths, and `end_screen` when the graphics stage drew one).
- `out/description.txt`: title and description as plain text for review.
- `work/titles.json` (`{schema, items: [...]}`): every title candidate with its score, reasons and `tier` (`local`, `hosted`, `rules`, `folder`, `profile`, `storyboard` or `neutral`).
- `work/copy.json`: always written. The validated model answer when one was used, plus `text_tier` (`{tier, why, attempts}`) and `title_source`: which tier produced the text and why.
- Events: a `decided` event for the title with every candidate and score.
- Log: which server and model wrote the copy, or why the rules title was used.

When Rushes writes the description, it quotes whole sentences that play in the video. Names, dates and amounts such as “Dr. Lee”, “Feb. 12” and “approx. 30 seconds” stay with their sentence.
Export keeps required footage credits when you edit, copy or save the description. They also appear separately in
`meta.json` as `footage_credits`. If a chosen thumbnail is missing from this build, the package uses the first picture
when available and keeps the original choice for future builds.

The stage key holds the resolved local endpoint when `package.llm` is on, so starting a local server re-runs `package`.

## Generated media

Video sites ask whether a video holds generated media. With `publish.synthetic_media = "auto"` Rushes answers by itself, with one of three answers:

| Answer | When | `status.containsSyntheticMedia` |
|---|---|---|
| yes | the finished video shows a generated picture or clip, or has a generated voice, or the thumbnail chosen for upload shows a generated picture | `true` |
| no | Rushes looked at everything that went into both files and found nothing generated | `false` |
| not known | something could not be read, found or matched, or the run has not finished | left out; `rushes publish` asks you and uploads nothing |

**When it looks.** Once, when a file is finished: the render notes it in `out/master.json`, the Shorts step in `out/shorts.json` and the thumbnail step in `out/thumbnails.json`. Later only these notes are read. Switching a step off, moving the take or cleaning `work/` changes nothing about a video that is already made. If you replace one of the finished files yourself, the answer is "not known" (a video is told apart by its size).

**What it looks at.** Your recordings and the separate sound file, B-roll (made from a prompt, put in by hand or placed by the storyboard), drawn scenes with made pictures, the intro and outro, the mark in the corner, source cards, your own card templates, your own music, and for a thumbnail its frames, background and photo of the presenter. A file that Rushes generated is known by the `<file>.json` or `voiceover.json` beside it. It is still known under a new name in the same folder. A narrated video, a generated PNG, clip, voice or music file also carries a note inside, and so do a sting and a montage with something generated in them. A shorter or converted copy of a video or sound file keeps that note when the program that made it does (ffmpeg does for most formats, such as MP4, MOV, MP3 and WAV; many video editors do not); a picture saved as JPEG loses it.

**A changed copy without that note.** A cut, resized or converted copy cannot be matched with its original. When a picture, clip, sound or voice that Rushes generated lies in the same folder (or its record is left there), another file of the same type that you put into the video is "not known", and so is a picture beside a generated clip. A recording that plays longer than a generated clip is not asked about because of it, and no recording is because of generated music. Beside a generated voice, any file whose sound is used is "not known", because the voice may be mixed into it.

**What does not count.** Drawn graphics, the backgrounds Rushes draws itself, a shader backdrop behind a card, and sound effects. A shader picture as the background of a thumbnail does count. Generated music gives "not known", because video sites do not agree on it.

**What it cannot see.** These look like your own:

- a file from another program;
- a generated picture that was saved in another format or edited, and lies in another folder than its original;
- a generated clip, voice or music file that lies in another folder without its `.json`, if it has no note inside: it was made before Rushes left one, it came with signed content credentials (Rushes then leaves the file as it is), or a program removed the note;
- a video that another program made from a generated picture or with a generated clip in it, and a sound taken out of a generated clip;
- a finished Rushes video copied into another project.

Set `publish.synthetic_media = true` for those. A `.json` that you put back later counts once the B-roll, the video and the thumbnails are made again: `rushes run ./take --from broll --force`.

**Your own choice comes first.** `true` or `false` in the profile, or `rushes run --set publish.synthetic_media=true`, is kept in `out/meta.json`, and `rushes publish` sends it without being told again. It lasts until the title and description are made anew or an earlier version of them is brought back: a later full run without it starts from the profile again, and the log says so. `rushes publish --set publish.synthetic_media=true`, `false` or `auto` decides for that upload. With `--short N` the answer is about that Short alone. If you change `status.containsSyntheticMedia` in `out/meta.json` by hand to `true` or `false`, that counts too, before the profile, and lasts as long as a choice given to `rushes run`.

`out/meta.json` `generated` holds the answer, your choice and one plain sentence, for example "Marked as containing generated media: it has a generated clip and a generated picture in the thumbnail." The Studio shows it under "Title, description, tags", and `rushes publish --dry-run` prints it. A video from before Rushes looked is "not known" until you run it again, unless you had set the mark yourself.

## GPU and hardware

CPU only. The optional LLM runs wherever you host it.

## How to drive it

```
rushes run <take> --profile talking-head --only package
rushes run <take> --profile talking-head --set package.title='How I set up {topic}' --only package
rushes run <take> --profile talking-head --set llm.provider=openai-compatible --set llm.base_url=http://127.0.0.1:8080/v1 --only package
rushes run <take> --profile talking-head --set 'package.tags=["home server","self hosted"]' --only package
```

Review `out/description.txt` before you publish. `package` never uploads anything.

## How to update the tool

Registry ids: `local-llm-via-llama-cpp-server`, `chapter-copy-generator` (built into Rushes), `youtube-search-suggest-keyword-probe` (roadmap).

```
rushes deps check local-llm-via-llama-cpp-server
```
