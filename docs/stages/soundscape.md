# Soundscape: music bed, room ambience and sound design (`audio` + `sfx`)

## What it does

The soundscape is three layers under the finished voice. Each layer is a reviewable choice, and each asset carries a
licence on record.

With a readable, empty `work/words.json` and no words in the edit, both `simple` and `voice` mix requested beds.
Music sits `sound.music_gap_db` below the loudness target, before the master gain, and ambience stays at `sound.ambience_db`. Neither ducks
under wind or trail noise. Fades, beat alignment and the dip before a peak still apply when configured.
With speech, use `audio.chain = "voice"` for soundscape beds. The simple chain reports skipped beds in QA notices.

The default taste rule is **sound supports, never distracts**. Beds disappear beneath the voice, and sound design is
reserved for a rare, meaningful graphic beat—not routine camera motion.

- **Music bed** (mixed in `audio`). The edit is split into intro, body and outro. Edits under 60 s, or with
  `sound.music_sections = false`, get one section. Each section scores the licensed tracks on mood and tempo. The body
  is chosen first, and the intro and outro get a bonus for keeping the body's track, so the track changes only when
  another one clearly fits better. `none` is always a candidate.
  - **Level.** The bed sits `sound.music_gap_db` (12 dB) under the voice's loudness between phrases, and
    `sound.music_under_db` (20 dB in base; 24 dB for talking-head and screen-tutorial, usual range 18-25) under it
    while the voice speaks.
  - **Duck.** The duck uses the voice chain's `audio.duck_attack` / `duck_release`. It holds through pauses shorter than
    `audio.duck_hold`, and starts four attack constants before each word, so the bed is fully down when the word
    starts.
  - **Dip before the peak.** With `sound.peak_dip_db` (0 in base; 8 for talking-head, screen-tutorial and
    voiceover-essay), the bed steps back that many dB over the 1.5 s before the top-salience moment (the kept sentence
    with the highest `work/salience.json` score, at least 0.5), going down over 0.25 s and back over 0.5 s once the
    moment lands. It works on an explicit `audio.music` bed too. The audio stage measures the dip on the bed it mixed
    (`work/audio.json` `dip`); `qa` reports it as `info.bed_dip_before_peak_db`.
  - **Section changes.** A change is an equal-power crossfade inside a word gap of at least 0.5 s (at most 2 s long,
    50 ms clear of the words). The head fade ends at the first word, and the tail fade starts after the last word.
    The bed runs on past the edit through the held last picture under the end card (`edl.json` `tail_pad_s`) and
    fades out over the master's last 3 s, starting no earlier than the last word, so the music resolves under the card
    instead of stopping with the speech (`qa`'s `end_card_music` gate checks it).
  - **Bookends.** With `sound.music_where = "bookends"`, only the intro and the outro get music, and the body gets
    `none` (its decision says why). The intro and the outro last at most `sound.bookend_max_s` (20 s). The bed fades out
    with an equal-power fade in the word gap that ends the intro, and fades back in the same way in the gap before the
    outro. Edits under 60 s get no music in this mode, but the ambience stays.
  - **Beat alignment.** With `sound.beat_align`, the incoming track starts on the phase that puts one of its beats on
    the crossfade centre. The beats come from the licence file's `bpm` and `beat0`, or from a small built-in tracker
    (spectral flux onset envelope, autocorrelation tempo, comb phase).
  - **Cuts on the beat.** When the cut was laid on the music (`cut.on_beat`, [cut](cut.md#cuts-on-the-beat)), the bed is
    the one track recorded in `work/music.json`, for the whole edit, started at the recorded place without a fade in. The
    first frame of the edit is then a beat. Otherwise a `sound.music_start` of 0 or more is where the first track starts.
- **Room ambience** (mixed in `audio`). A continuous stereo bed at `sound.ambience_db` (-58 dBFS RMS per channel in
  gaps), ducked a further 24 dB under actual speech with a fast envelope. This is just below the `pause_floor`
  ceiling of -55 dBFS: enough to keep a gap or cut above digital silence without sounding like a bed.
  - `auto` uses the take's own room tone (`chain.room_tone`: its quietest pause frames, two decorrelated loops) when at
    most 12 dB of gain reaches the level. Otherwise it uses the starter pack's `room-air`.
  - `roomtone` and `pack` force one source; `none` turns the bed off.
- **Sound design** (the `sfx` stage, after `captions`). `sound.sfx_on` chooses which event groups may carry sound.
  The shipped default is `["graphics"]`: camera moves and camera-overlay transitions are silent. Opt-in `moves`
  permits punch-ins with `subtle`; `energetic` also permits push-ins, a little louder.
  Opt-in `jokes` puts a soft pop in the pause right after each punchline (`work/salience.json` reason `punchline`):
  the sound starts on the frame after the line's last word, and the event records the line as its `reason`.
  Opt-in `moments` reads `impact`, `hit`, `fail`, `win`, `reveal` and `scene-change` from an optional
  `work/moments.json`. The `jokes` group reads `laughter` from the same file. Supply marks before running
  the SFX stage. This version has no automatic detector.

  ```json
  {"moments": [{"id": "goal", "kind": "win", "t": 12.4, "reason": "winning point"}]}
  ```

  Use take seconds for `t` (or `t0`). Rushes ignores marks in removed footage and snaps each remaining peak to
  the nearest edit frame. If the sound cannot fit there clear of words, it is skipped. With moments or laughter
  and at lively or energetic density, `work/sfx.json` records the zero-based peak `frame`, event `ref`, `kind`,
  `reason` and `asset`. Legacy sparse runs keep their existing records. QA checks frame-tagged effects for changes
  between the pre-effects and effects mixes during words within 300 ms of a sound. In the 300–3400 Hz band,
  changes above −60 dBFS must be at least 12 dB below the pre-effects audio for that word. With a family,
  the reference is the voice alone.
  - **Limits.** The shipped profiles allow at most one sound in any 60 s, and never two within 1.5 s. Priority is
    graphic, then transition or content, then punch-in, then move. A plain cut never gets a sound.
    `sound.sfx_density` raises the limits for energetic formats: `lively` 6 a minute and 1 s apart, `energetic` 12
    a minute and 0.6 s apart. `sparse` (the default) keeps the limits above and the same output. Without a family,
    sounds stay off the words at every density.
  - **Sounds that belong together.** `sound.sfx_family` (`off` by default) gives the edit one family of sounds: `soft`,
    `clean` or `deep`. Each kind of moment has one sound, and it comes back for the same kind of moment. The sounds are
    made for their place and replace the pack and generated ones.

    | Kind of moment | Sound | When |
    |---|---|---|
    | contact: a small thing appears, a punch-in, a hit | click | within 1 frame |
    | answer: a number, a punchline, a group of large words | soft pop | within 1 frame |
    | movement: a card, the camera picture, the start of a drawn scene, a reveal | low sweep | starts 4 to 8 frames early, arrives within 2 frames of the picture |
    | change: one drawn thing turns into another | growing texture | the same |

    - A movement is heard when it arrives, not when it starts. For cards, camera cards and drawn changes Rushes measures
      that on the drawn clip: a card stands about 4 frames after its cue at 30 fps, the end card about 8. For the large
      words and quick camera moves it is worked out from the plan.
    - Each moment has a weight from 0 to 1, by its kind and, for a card, its size. The heavier moment is placed first.
      If less than 30 ms would pass between two sounds, only the heavier one plays.
      A small layout sweep aims for 11 dB below the main reveal. If speech would put the gap outside 8 to 12 dB,
      Rushes leaves out the small sweep and records the gap in `work/sfx.json`.
    - The most important sentence (highest score in `work/salience.json`) is the main message. Of the moments at it, one gets
      the full weight. After it 0.6 s pass before an important change is heard, and 1.5 s before any other.
    - An important click or pop has 4 frames of quiet before it: the music goes down 12 to 20 dB and the room stays.
      Where a word, another sound or a loud beat is in the way, the sound is played as a small one.
    - A list or a counter (three or more like changes in a drawn scene) rises by a semitone a step, at most 12. It
      counts as one sound for the limits. Other repeats vary a little in pitch and level.
    - Changes less than 3 frames apart are one sound.
    - Speech comes first. A sound goes into a pause if there is one within its frames. Else it lies under the words, at
      least 12 dB below each word on the voice track alone. If Rushes cannot measure the voice separately, it
      leaves out the sound and says why. It never touches the first 2 frames
      (60 ms) of a stressed word. A word is stressed when it is long enough and as loud as most words around it. Without
      such a place, or under words that are too quiet, the sound is left out. Punchlines and laughter keep to a pause.
    - `scenes` and `type` in `sound.sfx_on` add the changes of the drawn scenes and the large spoken words.

    `qa` measures these rules on the finished mix (`sfx_family`, with the numbers of every sound in `qa.json`
    `info.sfx_family`). `sound.sfx = "off"` stays without any sound, and without a family nothing changes.

    In one blind comparison, all three families played the same cues alone and alongside the sample take's voice.
    `soft` was the preference under speech. Its clicks and pops stayed distinct. `clean` sounded sharper, and
    `deep` had a fuller sweep but less distinct short sounds.
  - **Mix.** The sounds go in centred, then the master true-peak limiter runs again. The result is `work/mix_sfx.wav`,
    which the render muxes. With nothing placed, the render keeps `work/mix.wav` itself.
  - **Generated sounds (optional).** With a sound-effect provider installed, such as the optional earshot provider
    ([generate.md](../generate.md#sound-effects)), `sound.sfx_source = "auto"` generates each placed sound from a
    plain-words prompt in the profile's `sound.sfx_character`. It is as long as the pack sound, or shorter to fit the
    pause around its event, and it is placed inside that pause. The event and `assets` in `work/sfx.json` record the
    provider, its version, prompt, seed and length. Without a provider, or with `sound.sfx_source = "pack"`, the pack
    sounds are used exactly as before.

The master stays at the platform's loudness: the beds are mixed before the gain solve and the true-peak limiter, so
-14 LUFS / -1 dBTP holds with them in. With a bed on, the `pause_floor` gate measures the voice's own floor, because
the beds fill the pauses by design.

Why SFX run in their own pass after the picture layers: [ADR 0017](../design/adr/0017-sound-design-after-the-picture.md).

## Assets and licences (Content ID safety)

Assets come from two places:

- **The bundled starter pack.** Four beds (calm-pad 72 bpm, warm-keys 84, upbeat-pulse 112, focus-drone 60), a room
  ambience (`room-air`) and five SFX (`whoosh-soft`, `swish-soft`, `click-soft`, `pop-soft`, `whoosh-low`). The code in
  `rushes.audio.soundpack` synthesises them. They are CC0-1.0 and made by the project, so no third-party recording is
  in them. They are rendered once into the user cache (`<cache>/sound/pack-<version>/`), with a licence file and the
  sha256 per asset. No audio is stored in the repository.
- **Your library** (`sound.library`, a folder searched recursively). A library asset with the same id as a pack asset
  replaces it.

Every audio file needs a licence file next to it, `<name>.licence.json`:

```json
{"id": "my-bed", "title": "My bed", "kind": "music", "licence": "CC0-1.0", "source": "https://...",
 "author": "...", "mood": "calm", "bpm": 90, "beat0": 0.12}
```

`kind` is `music`, `ambience` or `sfx`. `mood` is one of calm, warm, upbeat and focus. `bpm` and `beat0` (the first
beat, in seconds) are optional.

### Import a library folder

Writing a licence file per file is slow for a pack of hundreds of sounds. Instead, `rushes style audio <folder>` imports
the whole folder:

- **One licence declaration per folder.** A `licence.json` (`licence`, `source`, `author`, optional `terms`) covers
  every audio file under its folder. A deeper `licence.json` or a file's own `<name>.licence.json` wins.
- **Auto-tags.** The kind comes from the length (under 6 s: sfx), a beat or a changing level (music), or a steady level
  (ambience). BPM and the first beat come from the beat tracker, refitted to the onset peaks, and the first downbeat
  from the bar phase with the strongest onsets. The mood comes from the tempo: under 64 bpm focus, 64-85 calm,
  85-100 warm, 100 and over upbeat. A tag the tagger is unsure of stays blank.
- **Sound classes (optional).** With the `audiotag` extra (`pip install "rushes[audiotag]"`) and the model
  (`rushes models fetch ced-base-onnx`), an audio tagger scores each file against AudioSet's 527 sound classes.
  The tagger is CED-Base: Apache-2.0 weights, run locally with ONNX Runtime.
  - A confident class vote sets the kind. Music labels, sound-effect labels such as Whoosh or Plop, and ambience
    labels such as Rain, Inside or Pink noise each speak for one kind.
  - For music it also sets the mood, from genre and mood labels: Happy and Exciting are upbeat, Tender and Ambient
    are calm, Soul and Folk are warm, Electronic and Background are focus. This gives a beatless pad a mood.
  - BPM and the beat grid still come from the beat tracker.
  - The top three classes go in the `classes` column. `--classes off` skips the tagger, and without it the tags come
    from DSP alone. The command says which.
- **`rushes-tags.csv`**, one row per file, in the folder. Edit a row to correct it. A row that differs from what the
  tagger wrote is yours: it is marked `by = creator`, it wins over the tagger, and a re-import keeps it. Music uses
  the first downbeat as its beat grid.
- **Untagged and unlicensed files** are listed by the command. A file with no kind, or music with no mood, is untagged:
  in a folder with a table, the soundscape treats it like an unlicensed file and never chooses it.

Then set `sound.library` to the folder.

Accepted licences are CC0, public domain, or any other licence with its `terms` written out (a purchased or written
grant). A licence marked `NC` (non-commercial) is refused.

How each kind of track is treated:

| Track | What happens |
|---|---|
| Unlicensed, chosen automatically | Never chosen. |
| Unlicensed, chosen by `sound.music = <id>` | Mixed, but the qa gate `sound_licence` fails the master. `out/qa.json` names the asset and the fix. |
| `audio.music` (an explicit file) | Needs the same licence file. |

Every asset used is recorded as the provenance: file, sha256, licence, source, author. The records go in
`work/audio.json` (`sound.assets`), `work/sfx.json` (`assets`) and `out/qa.json` (`info.sound_assets`).

**AI music is opt-in only.** Most open music models are non-commercial, so Rushes ships no music model.
`audio.music_generate` asks a music provider you set up yourself ([generate.md](../generate.md)). A plugin may also
write a track and its licence file into your library, with `"source": "plugin:<id>"` and the model's `terms`. Such a
track is refused unless `<id>` is in `plugins.allow`. Its terms are then recorded with the asset.

## Reviewable choices

Every choice is an R2 decision with a stable id and a reason:

| Decision | Id |
|---|---|
| Music, per section | `music:<hash of ["music", section]>` |
| Ambience | `ambience:<hash of ["ambience"]>` |
| Each SFX | `sfx:<hash of [event kind, rush, take time of the event in ms]>` |

They appear in the review pack's `sound` section and in the agent-mind events:

- `considering` lists the candidates with their scores, for example calm-pad 2.0 / warm-keys 1.5 / none 0.25.
- `decided` gives the choice, the reason, what was rejected, the confidence and the decision id. Sections read as "the
  intro", "the main section" and "the outro" ("music under the main section"; the data keeps `section: "body"`). The
  reason says what the choice weighed and the speech pace under the section, for example "calm track at 72 bpm, inside
  the 60-95 range, under speech at 148 words a minute".

To change a choice, set a profile key: from the command line with `--set`, or from an agent or the GUI (every `sound.*`
key except `sound.library` and `sound.sfx_source` is in the safe-set allowlist). Only `audio` and `sfx` read these keys (and the cut,
when it is laid on the music), so a swap re-runs audio, sfx, render and what follows the master, and a picture stage only when
the cut comes out different.

Rejecting an effect in the review pack adds its `sfx:` id to `sound.sfx_mute` and leaves its place quiet.
Rejecting `music:` sets `sound.music = "none"` and rejecting `ambience:` sets `sound.ambience = "none"`
([feedback](../how-to/feedback.md)). Feedback writes the
take's `edits.json`, which every stage from `plan` on reads, so a feedback veto re-runs more than a `--set` does.

```sh
rushes run <take> --profile talking-head --set sound.music=warm-keys        # one track for the whole video
rushes run <take> --profile talking-head --set sound.music=none             # no music
rushes run <take> --profile talking-head --set sound.sfx=off                # no SFX
rushes run <take> --profile talking-head --set 'sound.sfx_mute=["sfx:0123456789"]'   # drop one sound
```

## The sound of one video

A storyboard can decide the sound of its video (`sound` in the approved storyboard): `music` is `none` or a mood, and
`place` is `up` or `down`. It goes over the profile's `[audio]` and `[sound]` for that video only.

- A mood picks a track as `sound.music_mood` does, and replaces a track the profile names. When no track fits it, the
  nearest one plays and the record says `adjusted`.
- `place: up` plays the take's own room tone 10 dB louder in the gaps, between -48 and -40 dBFS. It needs a second of it and at
  least 3 dB more than the profile's bed; otherwise the usual bed plays and the record says why. `down` plays none.
- Where nobody speaks, `place` moves the music instead: 6 dB down to hear the place, 18 dB up to cover it.

The stage writes what it did to `work/followed/audio.json`, and the comparison with the storyboard reads it.

## Loudness with beds

The voice bus sits at the platform target; the beds are added to it, then one master gain and the true-peak limiter
make the master. The beds lift the pauses over the loudness gate's relative threshold, which pulls the gated
loudness down, so the gain solve would push the limiter hard to win it back. With beds on, the master gain is bounded
at what the voice alone needs plus 1 dB (`capped_at_db` in audio.json's master stage when the bound holds): the
master can end a few tenths of a LU under the target, never with the limiter pumping.

## Profiles

| Profile | Music | Ambience | SFX |
|---|---|---|---|
| base | none | none | off |
| talking-head | auto (light bed, 24 dB under speech) | auto at -58 dBFS, ducked under speech | subtle, graphics only, max 1/min |
| screen-tutorial | auto, focus mood, one track, 24 dB under speech (very light) | auto at -58 dBFS, ducked under speech | subtle, graphics only, max 1/min |
| podcast-2cam | none | none | off |
| news-explainer, gameplay | none | none | off |
| voiceover-essay | auto, calm mood, 22 dB under speech | auto at -52 dBFS | off |
| vlog, short-vertical | as talking-head | as talking-head | as talking-head |

## Profile keys

| Key | Default (base) | What it does |
|---|---|---|
| `sound.library` | `""` | Your folder of licensed music, ambience and SFX (not settable by agents: a path). |
| `sound.music` | `"none"` | `auto`, `none` or a track id. |
| `sound.music_mood` | `"auto"` | auto (upbeat intro, calm main section, warm outro), calm, warm, upbeat, focus. A mood you name also sets the tempo it looks for: focus up to 64 bpm, calm 64-85, warm 85-100, upbeat from 100. |
| `sound.music_sections` | `true` | Allow the intro and outro their own track. |
| `sound.music_where` | `"all"` | `all` = music under the whole video; `bookends` = under the intro and outro only. |
| `sound.bookend_max_s` | `20.0` | With bookends, the longest the intro and the outro may be (s, 8-60). |
| `sound.music_under_db` | `20.0` | Music under the voice while it speaks (dB). |
| `sound.music_gap_db` | `12.0` | Music under the voice's loudness between phrases (dB). At least 10 keeps the gaps under the loudness gate's relative threshold; more than `music_under_db` is clamped to it, with a notice. |
| `sound.music_start` | `-1` | Where in its track the music starts (s). -1: an energetic bar when the cuts are on the beat, else the start of the track. |
| `sound.beat_align` | `false` | Section changes on a beat of the incoming track. |
| `sound.ambience` | `"none"` | auto, roomtone, pack, none. |
| `sound.ambience_db` | `-58.0` | Ambience level in gaps, dBFS RMS per channel; ducked another 24 dB under speech. |
| `sound.peak_dip_db` | `0.0` | Dip the music bed this many dB over the 1.5 s before the top-salience moment; 0 off, 3-15 on. Music profiles set 8. |
| `sound.sfx` | `"off"` | subtle, energetic, off. |
| `sound.sfx_on` | `["graphics"]` | Event groups allowed to carry sound: graphics, transitions, moves, jokes, moments. |
| `sound.sfx_density` | `"sparse"` | sparse, lively, energetic: the cap per 60 s and the minimum gap. |
| `sound.sfx_max_per_min` | `1` | Cap per 60 s at sparse density (0 = the style's). |
| `sound.sfx_mute` | `[]` | SFX decision ids to leave out. |
| `sound.sfx_source` | `"auto"` | `auto`: a local sound-effect generator when one is installed, else the pack; `pack`: always the pack sounds; or a provider id. |
| `sound.sfx_character` | `"neutral"` | The character a generated sound is asked for in. |

## Inputs and outputs

- `audio`: also reads the library's files, which are hashed, so a changed track re-runs the stage (and the cut, when the
  cuts are laid on the music), and `work/music.json`. It writes the beds'
  levels, decisions and assets under `sound` in `work/audio.json`.
- `sfx`: reads `work/mix.wav`, `work/audio.json`, `work/words.json`, `work/edl.json`, `work/graphics.json`,
  `work/camoverlay.json` and `work/moves.json`, and for `jokes` and `moments` the files named above. It writes `work/sfx.json` (`rushes.sfx/1`), plus `work/mix_sfx.wav` when it placed a sound.

## Why no librosa

librosa is ISC, but since 0.10 it depends on `soxr` (LGPL-2.1). The licence rules keep LGPL code out of core and out
of extras. aubio is GPL-3. The built-in tracker covers what the beds need: steady-tempo music with a licence file that
usually gives `bpm` anyway.
