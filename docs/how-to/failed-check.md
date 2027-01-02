# Find out why a check failed

After the last render, Rushes measures the finished video: the sound, the pauses, the first and last word, the captions,
the pictures. When something is outside its limits the run ends with exit code 1. The video stays in `out/`, so you can
look at it, but `rushes publish` refuses it.

## Read the end of the run

The last lines say what is wrong, where, and what to do next. This is a pause that nobody planned:

```text
The final check failed
There is a long pause between words that the edit did not plan at 0:04.
Watch the video: my-take/_rushes/talking-head/out/master.mp4
Next step: Listen to the pause of 0.22 s at 0:04, between "show you how" and "a raw recording". To have it cut, lower
cut.max_pause; [...] To allow it, raise qa.max_pause, the limit for a pause that was not planned.
Full report: my-take/_rushes/talking-head/out/qa.json
```

Start with the first sentence. Later ones often have the same cause.

## Ask again later

```bash
rushes qa my-take --taste talking-head
```

This reads the last result and measures nothing:

```text
qa FAIL (my-take/_rushes/talking-head/out/qa.json); warned ['shot_rhythm']
There is a long pause between words that the edit did not plan at 0:04.
```

It prints the names after `warned` too. A warning never stops a video. Look at the part it names, and leave it when you
like what you see.

For a page per cut with pictures and sound waves, and a table of every check, run `rushes review my-take`. It writes
`out/review/`; `gates.md` is the table ([more](../review.md)).

## Find the numbers

`out/qa.json` in the run folder holds everything:

| Field | What it has |
|---|---|
| `failed`, `warned` | the names of the checks |
| `failed_checks` | per failed check: the sentence, the time in the video, the value, the limit, the setting and the fix |
| `info` | the measurements, for example `info.pauses.over` with the words around each pause |
| `notices` | things to know that are no fault, such as a tool that is not installed |

What each name means is in the table on [the qa page](../stages/qa.md#why-this-tool).

For older reports with a missing cut-out measurement, `rushes qa` reads it from `info`. It can also show the
time and engine if the original cut, cut-out and render records are still available. The saved report stays unchanged.

## Fix the usual ones

Change the setting in your taste, or with `--set` for one run, and run again. Only the steps that read it, and
the ones that use their results, are made again.

| Name | What to do |
|---|---|
| `pauses` | Lower `cut.max_pause`, or raise `qa.max_pause` when the pause is right. |
| `edges_clean` | The video starts or ends in a word. Raise `cut.lead_in` or `cut.tail`. When the recording stops in the middle of a sentence, leave that sentence out. |
| `loudness`, `limiter` | Lower `audio.target_lufs`, for example to -16. |
| `crest` | The voice sounds squashed. Use the raw microphone track (`ingest.audio_track`), or set `audio.compress = false`. |
| `sound_licence` | Add a [licence file](sound.md#use-your-own-music) for your music, or choose another track. |
| `captions_no_fillers`, `edit_no_repeats` | An "um" or a repeat is left. Take the word out in the [studio](gui.md), or keep it on purpose. |
| `captions_clear_of_faces` | Move the captions: `captions.position` ([captions](captions.md#move-them)). |
| `matte_interior_dips` | Look for see-through patches on the person at the time shown. If you see one, try another installed `matte.engine` and run again from `matte`. |
| `scan_clean` | Something private was found. Read `work/scan.json`, then follow [hide secrets](hide-secrets.md). |
| `platform_shorts` and others | The video is too long for that platform. Shorten it, or take the platform out of `platforms`. |
| `first_choice` | A better tool was ready but another one did the job. The text names the job and the setting. |

Some checks point at a fault in the making, such as `frame_count` or `audio_offset`. Run the last steps again:

```bash
rushes run my-take --taste talking-head --from render
```

For `join_sync` (at a cut the sound or the picture does not change where the edit plans it) use `--from audio`.

If the same check fails again, report the check name and its measurements from `out/qa.json`. Review any text before sharing it.

## Let a check warn instead of fail

Do this only for a check you have looked at and accept. `qa.warn_only` lists the names that warn. Your list replaces the
default one, so repeat the two names it holds:

```bash
rushes run my-take --taste talking-head --set 'qa.warn_only=["pause_floor", "screen_readable", "pauses"]'
```

Or for every video, in [your own taste](first-run-profile.md#make-a-profile):

```toml
[qa]
warn_only = ["pause_floor", "screen_readable", "pauses"]
```

The check still runs and its name moves to `warned`. The video counts as passed, and `rushes publish` takes it. Often it
is better to change the limit itself: `qa.max_pause = 2.0` lets longer pauses through but still finds a hole of five
seconds.

## Where next

- Every check and its limit: [the qa stage](../stages/qa.md)
- Change the cut or a caption by hand: [gui.md](gui.md)
- Give notes on what you saw: [feedback.md](feedback.md)
- Upload the finished video: [publish.md](publish.md)
