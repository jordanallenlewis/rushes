# Make Shorts from a long video

Cut vertical 9:16 clips from a long recording on your own computer. Rushes finds self-contained moments in the edited
video, crops them on the speaker's face, re-places captions and graphics for a phone screen, and levels the audio.

## You need

- A recording with speech (talking head, podcast, tutorial).
- Rushes installed for your own footage ([install](../how-to/install.md#pick-your-install)).

## Steps

1. Run a long-form profile and ask for clips. The base setting is one clip, so raise the count:

   ```bash
   rushes run ./my-talk --profile talking-head --set shorts.count=4
   ```

2. Pick the target platform's safe zones with `platforms`, for example a profile with
   `platforms = ["youtube", "shorts"]` (built-in platform files: `shorts`, `tiktok`, `reels`, `youtube`, `linkedin`,
   `vimeo`). Caption bands and cards then keep clear of each platform's bottom and side interface.
3. Make a vertical-first video instead? The `short-vertical` profile renders the whole master at 1080x1920 with
   word-highlight captions and sets `shorts.count = 0`:

   ```bash
   rushes run ./my-clip --profile short-vertical
   ```

## How a clip is found

The window finder is deterministic. It works on the kept sentences of the edited master, in output time:

- a window is a run of whole sentences between `shorts.min_s` and `shorts.max_s`;
- it starts on a sentence that does not begin with a connective (and, so, but, this, that, it, which, also, then,
  or, because) and ends on a sentence that ends with `.` or `!`;
- it scores higher for a strong opener (I, my, here's, the, you, what, why, how, a digit), low filler density, no
  back-references ("as I said", "earlier") and a length near the middle of the range;
- chosen windows never overlap, and the best `shorts.count` are cut.

With saved [job choices](../models.md#choosing-services-by-job), a text model may pick the first clip from the candidates. It sees the edited words of each candidate.

## What you get

```text
my-talk/_rushes/talking-head/out/
  short_1.mp4 short_2.mp4 ...   vertical clips, a little longer than their window
  shorts.json                   per clip: window, times, score, text, file, loudness, crop holds, skipped overlays
```

Each clip is normalised to `shorts.target_lufs` (-14) under `shorts.true_peak` (-1 dBTP) and carries a review id
(`short:<h>`), so feedback can name it ([feedback.md](../how-to/feedback.md)).

## Steer it

Real keys, all under `[shorts]`:

| Key | Default | Effect |
|---|---|---|
| `count` | 1 | Number of clips (0 to 10; 0 writes none) |
| `min_s`, `max_s` | 20, 60 | Length range of a window in seconds |
| `fit` | `reframe` | `reframe` (face-centred crop), or `blur`, `crop`, `pad` from the source |
| `group_s`, `move_s`, `max_speed` | 6, 0.5, 0.6 | How the crop holds and eases between groups |
| `enabled` | true | `false` makes none, even with saved choices |

```bash
rushes run ./my-talk --profile talking-head --set shorts.count=3 --set shorts.min_s=25 --set shorts.max_s=45
```

The windows follow the master, so cutting a sentence with `{"cut": [id]}` in `edits.json` changes what is available.
Check `shorts.json` and run `rushes review` before posting.

## Limits today

- No profile key names a window or ranks by topic; [choose the passage yourself](../stages/shorts.md#choose-them-yourself)
  by its first and last sentence.
- The selection looks at wording, not at how the moment looks or sounds.
- `reframe` follows one face; with several people it may crop to one.
- The platform files carry safe zones for the interface; confirm them with a test upload.
- Posting is separate and private by default (`rushes publish`).

## Related

- [choose the Shorts yourself](../stages/shorts.md#choose-them-yourself), by their first and last sentence
- [shorts stage](../stages/shorts.md) for every key and output
- [short-vertical and other profiles](../profiles.md)
- [podcast-clip.md](podcast-clip.md), [screen-recording-tutorial.md](screen-recording-tutorial.md)
