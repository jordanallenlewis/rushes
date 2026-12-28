# Cut Shorts from your video

Every full run can also make upright clips from the finished edit. Each one is a run of whole sentences, cropped 9:16
around the speaker, with its own captions and loudness. This guide shows how to set how many you get and how long they
are, and what you can and cannot choose.

The commands use the built-in profile `talking-head`. With `--set` a value holds for one run. To keep it, put it in
[your own profile](../profiles.md).

## Make one with every video

You need to do nothing: `shorts.count` is 1.

```bash
rushes run my-take --profile talking-head
```

The clip is `out/short_1.mp4` in the run folder (`my-take/_rushes/talking-head/`). `out/shorts.json` lists each clip
with its words, its start and end in the edit, and its score. In the studio, open **Outputs** to watch it.

These profiles ask for another number: `gameplay` 2, `podcast-2cam` and `voiceover-essay` 3, `short-vertical` 0
(there the whole video is upright already).

## Set how many and how long

```toml
[shorts]
count = 3        # 0 to 10
min_s = 20.0     # shortest clip, in seconds
max_s = 45.0     # longest clip, in seconds
```

When Rushes picks the clips, you can get fewer than `count`. The clips never overlap, and each must fit whole sentences
between `min_s` and `max_s`. When nothing fits, the run goes on and the log says:

```text
shorts: no window of whole sentences between 20.0 and 45.0 s
```

A short take needs a lower `min_s`. The edited sample take is about 33 seconds long. It gives one clip with the defaults and
two with these values:

```bash
rushes run my-take --profile talking-head --set shorts.count=3 --set shorts.min_s=8 --set shorts.max_s=20 --only shorts
```

When a run makes fewer Shorts, Rushes deletes the clips with higher numbers from `out/`. For example, going from two
to one deletes `short_2.mp4`. Copy any clips you want to keep elsewhere first. The new list is in `out/shorts.json`.

## Steer which moment is picked

Rushes picks the moments by rule. A clip:

- does not start with a joining word, such as "and", "so", "but" or "this";
- ends on a sentence with a full stop or an exclamation mark;
- scores higher with a strong first sentence, few filler words, no "as I said" or "earlier", and a middling length.

To choose the moment yourself, open **Outputs**, **Choose the Shorts** in the studio, or run `rushes edits shorts my-take`
to see the sentences with their numbers and `rushes edits shorts my-take 3-10` to choose
([details](../stages/shorts.md#choose-them-yourself)). While Shorts are on, each choice makes one clip, even if you
choose more than `count`. Run `rushes edits shorts my-take auto` to let Rushes pick again. To steer the automatic choice:

- Change `min_s` and `max_s`: other lengths give other moments.
- Ask for more clips with `count` and use the one you like.
- Take a sentence out of the edit ([feedback](feedback.md)). It is then in no clip, and not in the long video either.

With saved [job choices](../models.md#choosing-services-by-job) a text model may choose the first clip from the moments
that pass the rules.

## Choose the framing

| `shorts.fit` | What you see |
|---|---|
| `reframe` (default) | the finished picture cropped to 9:16 on the face; without a face, on the middle |
| `blur` | the whole wide picture on a blurred copy of itself |
| `pad` | the whole wide picture with bars |
| `crop` | the middle of the picture |

Only `reframe` keeps retouched skin, a blurred background and your graphics. The others are made from the recording.
Following a face needs the `face` extra and its models: `pipx install --force "rushes[asr,align,face,serve]"`
([extras](install.md#extras)), then `rushes models fetch --core`.

When a camera was recorded beside the screen and its face was found, the clip shows the camera. For the screen, set
`shorts.base = "main"`, best with `shorts.fit = "blur"`, because a 9:16 crop shows only a part of a screen.

## Change the captions

With Automatic, Shorts show subtitles even when the wide video has none. `captions.subtitles = "off"` takes them out of
both ([how to choose](captions.md#turn-the-subtitles-on-or-off)). `captions.mode` says which kind: `running` shows one line
with the spoken word highlighted, `emphasis` only the chosen words. For one run with bare Shorts:

```bash
rushes run my-take --profile talking-head --set captions.subtitles=off --only shorts
```

The line sits above the buttons and the title that the upright platforms draw.

## Make only Shorts

Run the steps up to the captions, then the Shorts. The long video is not rendered:

```bash
rushes run my-take --profile talking-head --to captions
rushes run my-take --profile talking-head --only shorts
```

`out/` then holds the clips and no `master.mp4`. `rushes publish --short 1` refuses such a run, because it asks for a
finished and checked long video first. Upload the file yourself, or do the full run.

## Turn them off

```toml
[shorts]
enabled = false
```

For one run use `--set shorts.enabled=false`. Setting `count = 0` also turns Shorts off. Either setting keeps your
choices in `edits.json` for later. When the Shorts step runs with either setting, it deletes the numbered clips
in `out/` and writes an empty list. To leave earlier clips alone, skip the step with `stages.skip = ["shorts"]`.

## Where next

- [The shorts stage](../stages/shorts.md): the crop, the safe zones, every key.
- [Publish to YouTube](publish.md#upload-a-short).
- [Shorts from a long video](../use-cases/shorts-from-long-video.md).
- [Give feedback on an edit](feedback.md).
