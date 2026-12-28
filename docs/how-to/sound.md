# Set the voice, music and sound effects

This guide shows how to set the loudness, clean the voice, choose the music under it, and add or remove sound effects.
Each part can be turned off on its own.

The examples use `--set` for one run. The next run without it uses your profile again. To keep a setting, put it in
[your own profile](first-run-profile.md#make-a-profile). A run makes only the steps again that your change touches:
the sound, the sound effects, the last render, the check and the Shorts, not the picture work. There are two exceptions.
A change of the music or of the folder it comes from can move cuts that lie on its beat, so the cut is worked out again,
and every step after it when the cut comes out different. Another sound track of the recording (`ingest.audio_track`)
starts from the beginning.

## Set the loudness

Loudness is measured in LUFS; a number closer to 0 is louder. The finished sound goes to -14 LUFS, YouTube's level, in most built-in profiles. For a quieter video with more room for
loud moments:

```bash
rushes run my-take --profile talking-head --set audio.target_lufs=-16
```

The log then ends the sound step with a line such as `-29.6 -> -16.0 LUFS`: before and after. The check allows
1 LU to either side (`qa.loudness_tolerance`).

A quiet recording can have peaks that would be flattened too often at the built-in target. If that is the only
check that stops the voice mix, Rushes tries quieter targets in steps of 0.5 LU, down to -18 LUFS. It keeps the
first mix that passes, tells you the level and why it changed, and checks the finished video against that target.
A number you set in your profile or with `--set` stays fixed. If no target works, the run still stops.

## Get a cleaner voice

Noise is taken out when the room is loud enough to need it. The built-in filter does this without anything extra. A
better one is a separate program of about 27 to 39 MB:

```bash
rushes tools install deepfilternet
```

After that Rushes uses it by itself. Without it the run says once which filter did the work. These lines of a profile
change the rest:

```toml
[audio]
denoise = "auto"       # "off": no noise removal
breaths_db = 9.0       # breaths and clicks between words, lowered by at most this; 0 leaves them (6 to 12)
warmth = false         # no added body (on by default)
deesser = false        # leaves sharp "s" sounds as recorded (on by default)
compress = false       # keeps more of the difference between loud and soft (on by default)
```

When your recording has several sound tracks, the raw microphone is the better source. Name it with
`ingest.audio_track`; `work/ingest.json` lists the tracks.

## Choose the music

`talking-head`, `screen-tutorial`, `short-vertical`, `vlog` and `voiceover-essay` play quiet music by default: four beds come with Rushes. Name one, or turn it off:

```bash
rushes run my-take --profile talking-head --set sound.music=warm-keys
rushes run my-take --profile talking-head --set sound.music=none
```

The beds are `calm-pad`, `warm-keys`, `upbeat-pulse` and `focus-drone`. With `sound.music = "auto"` Rushes picks by mood
and tempo and writes the reason into `work/audio.json`. More lines for a profile:

```toml
[sound]
music = "auto"
music_mood = "calm"        # calm, warm, upbeat, focus
music_where = "bookends"   # only under the opening and the end, in videos of a minute or more
music_under_db = 26        # quieter under the voice (24 in talking-head)
ambience = "none"          # no sound of the room between the words
```

The ambience is your own room tone, very low, so that a cut never drops into silence.

## Use your own music

```bash
rushes run my-take --profile talking-head --set audio.music=music/theme.wav
```

The path starts at the folder you run the command in; in a profile, write the whole path. The track is repeated to the
length of the video and gets quieter while you speak. It needs a small file beside it that says you may publish it,
here `music/theme.licence.json`:

```json
{"title": "Theme", "kind": "music", "licence": "CC0-1.0", "source": "https://example.com/theme", "author": "A name"}
```

For a track you bought, write the licence and its `terms` in your own words. Without this file the video is made, but
the check `sound_licence` fails and `rushes publish` refuses the video.

## Use a folder of music and sounds

Put one `licence.json` with `licence`, `source` and `author` into the folder, then let Rushes sort it:

```bash
rushes style audio music
```

It prints how many files were tagged and which ones lack a licence. It also writes `rushes-tags.csv`, where you can
correct the kind and the mood of a file. Then set `sound.library = "music"`. A file with the name of a built-in sound,
such as `pop-soft.wav`, takes its place.

## Add or remove sound effects

Effects are on in `talking-head`, but only where a card comes in, at most once a minute. With no
[cards](graphics.md) there are none, and the log says `nothing placed (no picture event to sound)`.

```toml
[sound]
sfx = "subtle"                     # "off": none; "energetic": louder
sfx_on = ["graphics", "jokes"]     # also: transitions, moves, moments
sfx_density = "lively"             # up to 6 a minute; "energetic": up to 12
```

A sound never lies on a word: it moves into a pause close by or is left out. `work/sfx.json` lists each one with an id.
To drop one of them:

```bash
rushes run my-take --profile talking-head --set 'sound.sfx_mute=["sfx:23cbe9c4fe"]'
```

## Where next

- All sound settings: [audio](../stages/audio.md) and [soundscape](../stages/soundscape.md)
- Music made on your own computer: [wangp.md](wangp.md)
- Cuts on the beat of the music: [the cut stage](../stages/cut.md#cuts-on-the-beat)
- The check failed: [failed-check.md](failed-check.md)
