# audio

**Layer:** picture

## What it does

Cuts the master audio to the edit list, finishes the voice, optionally mixes a ducked music bed and room ambience, and brings the result to a loudness target under a true-peak ceiling. It then measures the output and applies the gates. The result is `work/mix.wav`, which `render` muxes into the master with the one AAC encode.

**Long recordings.** Rushes uses RF64 when a working WAV would exceed the 4 GiB size limit. For a 48 kHz stereo
mix in 32-bit float, that happens about 186 minutes in. The file keeps its `.wav` name. Rushes reopens the mix
and checks the number of samples per channel. If the file ends early, check free disk space and run the edit again.

**Joins** (`audio.joins`, both chains). `crossfade` (default): at every join between pieces that do not touch in the source, the outgoing piece runs on into its handle and the incoming one starts early in its own. They overlap for `audio.crossfade_ms` (10 ms) around the cut with equal-power (quarter-sine) gains. The room tone on the two sides is uncorrelated, so its power stays constant: a cut never drops to digital silence. Every piece keeps exactly its own sample count, so picture timing and the frame-count and A/V gates do not move. Handles clamp to a third of each piece, and pieces that touch in the source pass through untouched. Where no handle fits (a piece at the very start or end of the source), that join gets short in-piece fades instead of a butt splice. The same in-piece fades replace the crossfade where a handle would read a prohibited source interval (a sentence the scan dropped, or a redaction span; `prohibited` in `work/scan.json`), so nothing from it reaches the mix; `roomtone` joins never take a room-tone grain from one either. Ordinary cut gaps keep the crossfade. `roomtone`: the `cut.fade_ms` fades, with the take's own room tone laid under each fade at the complementary power. The room tone is the quietest pause frames, at least 120 ms from any word, joined by sine-window overlap-add (`rushes.audio.chain.room_tone`). `fade`: short fades to and from silence. The head and tail of the edit fade from and to silence in every mode.

The sound of a join can change some frames away from its picture (`split` in `work/edl.json`: a word that sounds on over a cut in the
recording, or a J-cut or an L-cut, see [cut](cut.md)). The join is then made where the sound changes, by whole samples, and what one piece
gives the other one loses, so the length stays the same.

**Edits without speech.** Rushes uses this mode when a readable `work/words.json` shows that the recording
has no words or the edit kept none of them. Missing or unreadable timing data leaves the usual voice processing and tone checks in place.
Both chains use the stereo master bus in this mode. Rushes keeps `audio.highpass`, explicit `audio.eq` bands,
the loudness target and true-peak limiting. It skips voice cleanup, shaping and dynamics and records the reason in
`work/audio.json`. Wind and other location sound leave music and ambience at their between-phrases levels.
With music, the music carries the film: it is placed against the loudness target, so a completely silent voice track
works, and the footage's own sound is raised by at most 20 dB, so faint noise is not brought up like a voice. The
`crest` and `pause_floor` gates judge a voice and are left out here, in `qa` too; loudness, true peak, limiter share
and clipping are always gated. A film with neither speech nor music nor sound (no peak over -60 dBFS) has no loudness to reach: its loudness is not checked.

**Sparse speech** (`audio.chain = "voice"`). A line here and there in a film needs two things that a talking recording
does not:

- *Voice levels are read near the words* when words cover under 25 % of the edit (`stages.sparse_speech` in
  `work/audio.json`). The de-plosive, de-esser and parallel compressor take "loud speech" as a percentile. Over a track that is mostly silence
  that percentile is silence, and every word was treated as a burst. The final voice crest check uses only the timed words. A
  word or two too short to reach the target gets as much level as its peaks allow, never more through the limiter.
- *The music carries the level between the lines* (`stages.music_carry` in `work/audio.json`). Loudness is integrated over the whole film,
  so music at its usual distance under the voice pulls the film under the target, and raising the master would push the
  voice into the limiter. When the finished mix would miss the loudness or the limiter gate, the music is lifted
  between the lines by just enough (`lift_db`), at most until it is as loud as the voice there. The music under a line
  stays where it was. This overrides `sound.music_gap_db` or `audio.music_duck_db` between the lines. In films under
  20 s the closing fade gets shorter (15 % of the film, at least 0.5 s). A mix that already passes is never changed.

For edits with speech, `audio.chain` selects one of two chains.

**`voice`** (default): the measured voice finish chain in `rushes.audio.chain`, written in numpy/scipy. Every threshold is relative to the take, so a quiet take and a hot take are treated the same:

1. Pre-gain to a -23 LUFS working level. Float input that peaks over full scale (a hot track recorded in float keeps its overs) is first scaled down to peak 1.0; this is a pre-scale, not a declip, so clipped tops are not rebuilt. Clipped input is listed under `warnings` in `work/audio.json`, which points to a raw microphone track (`ingest.audio_track`).
2. High-pass at `audio.highpass` Hz (3rd-order Butterworth, 18 dB/octave).
3. De-plosive (`audio.deplosive`): only the band under 150 Hz is turned down, and only when it bursts 6 dB over its own 95th percentile, by at most 10 dB. The voice's fundamental also lives in that band, which is why the band's own level is the reference.
4. Denoise, planned from the pause-floor gate. The chain works out how far the room tone in the pauses must come down so that, after the gain to the target, it lands under `qa.max_pause_floor`. Denoise runs when that is needed, or when the room tone at the working level is above -62 dBFS. It uses DeepFilterNet when its `deep-filter` binary is installed, else ffmpeg `afftdn`, and takes 4-12 dB. The room tone is measured again afterwards, and the denoiser's latency is measured and removed so the voice stays on its words.
4b. Breaths, mouth clicks and mic bumps (`audio.breaths_db`, off in base; talking-head, podcast-2cam and screen-tutorial set 9): in every word gap, between and inside sentences, a run of the 10 ms RMS more than 10 dB over the room tone and at least 40 ms from any word is lowered, not cut, to 3 dB over the room tone, by at most `audio.breaths_db` dB (6-12), with 10 ms fades inside the gap. A run with more than half its energy under 200 Hz counts as a mic bump, one of at most 30 ms as a click, the rest as breaths; a longer sound with a strong spectral line (a hum, a voiced sound the words missed, a tone) is not a breath and stays as it is (`tonal_left`). Words and the 40 ms around them are never touched, so word onsets and speech loudness stay. `work/audio.json` `stages.breaths` reports the counts and the total dB removed. Without word timings the step is skipped.
5. Downward expander (`audio.expander`): 2:1 below a threshold 12 dB over the measured room tone, kept between the take's loudness -30 and -18 dB so that quiet speech on a noisy take is never expanded. At most -8 dB. It opens 6 ms early, holds 50 ms and closes over about 60 ms, so pauses get quieter without a gate's chop.
6. Static EQ (`audio.eq`, flat by default): peaking bells `[Hz, Q, gain dB]`.
6b. Warmth (`audio.warmth`, **on by default**; saturation and parallel compression stay opt-in). The A/B/C listening test on the NASA excerpt (A neutral, B bell + mud cut, C B + saturation) picked B, which is the default. These steps run in order:
   - A broad bell (Q 0.8) of `audio.warmth_shelf_db` (2 dB) on the chest. It is centred at 1.25 times the voice's own median pitch, clamped to 160-200 Hz (above qa's boom band), so a low voice gets it lower and a high voice higher. With `audio.warmth_guard` (on by default), the bell is eased only when the measured voice is at risk of boom: its median pitch is below 110 Hz, its 150-400 Hz energy share is above -3 dB relative to the whole, or its share under 150 Hz is over `qa.max_boom` or would rise about 1 dB over the source's. A normal 145 Hz voice keeps the configured 2 dB bell; setting the guard to false always keeps the configured gain. The pitch is a deterministic autocorrelation estimate over the loud voiced frames (`chain.voice_f0`). With no measurable pitch (fewer than 5 voiced frames), the bell sits at 160 Hz and `bell_reason` says why.
   - With `audio.warmth_mud_cut`, a bell at 300 Hz removes any 150-400 Hz share that sits more than 1 dB over the source's, at most 4 dB. It never cuts a voice that is not muddy.
   - `audio.warmth_saturation` (0-1, default 0, opt-in): light tube-style saturation, an asymmetric tanh run at 4x oversampling, so no harmonic folds back.
   - `audio.warmth_parallel` (0-1, default 0, opt-in): parallel compression, a fast 4:1 copy mixed under the voice.

   The high-pass (`audio.highpass`, 70 Hz) still removes rumble under the bell. qa's `lowmid` and `boom` gates (below) keep warmth from turning boxy or boomy, and tone match and `harshness` catch any brightness the saturation adds.
7. De-esser (`audio.deesser`, on by default): a split band, **adaptive, not a fixed 5-9 kHz**. The band is centred on the spectral centroid (3-12 kHz, clamped to 4.5-8 kHz) of the take's own most sibilant frames, ±0.43 octave, so it spans from 4.5 kHz up to about 10.8 kHz (at most 0.45 x the sample rate). Its lower edge never goes under 4.5 kHz, so a voice with few sibilants keeps its presence band. Only that band is turned down; the rest of the spectrum passes untouched. It acts where the band exceeds loud speech minus 6 dB, or comes within 3 dB of the broadband level at that moment (the band dominating the voice: an "s", however quiet the take). Ratio 3:1, at most -8 dB.
8. AIR (`audio.air_db`, off by default): after de-essing, an optional 10 kHz high shelf adds 1-2 dB in the top octave. It does not boost the 2-5 kHz presence band. Tone match treats this explicit top-octave lift as intentional while continuing to correct accidental brightness elsewhere.
9. Speech leveller (`audio.level_lra`): slow gain riding before the compressor. It measures K-weighted three-second windows of timed speech and reduces excess variation toward the target LRA. Words separated by at most 0.5 s form one phrase, so the gain builds to the intended correction instead of returning to unity at every ordinary word gap. Gain is capped at ±6 dB and moves no faster than 3 dB/s (0.6 s attack, 1.5 s release); it returns to unity inside each phrase edge, and samples outside timed phrases are unchanged. Without word timings the leveller is skipped with a warning rather than treating arbitrary loud audio as speech. `0` is off; spoken-format tastes use `4.0` LU because it makes phrase levels even while the existing crest, limiter-share, pause-floor and tone gates still pass.
10. Compressor (`audio.compress`): RMS 2:1 at the working level (20 ms attack, 300 ms release, soft knee). This catches syllable-scale variation after the slower phrase riding.
11. Tone match (`audio.tone_match`, on by default): compression and peak catching lift consonants against vowels, which can make the voice brighter than its source. When the processed voice's energy above 5 kHz, relative to the whole band, is more than 0.5 dB over the source (plus any explicit AIR shelf), a high shelf at 4 kHz takes the excess back (at most 4 dB). It never boosts.
12. Peak catcher: a look-ahead limiter set so that peaks end 16 dB over the loudness that is left, or less where the true-peak ceiling needs it (at -14 LUFS and -1.5 dBTP, about 14.9 dB). Its gain reduction is reported (`gr_max_db`, `gr_p99_db`). When the voice would still fail the `boom` gate, a low shelf at 150 Hz takes back at most 3 dB (`stages.boom_match`) and the peaks are caught again, at most twice. Rushes checks brightness again (`stages.bright_match`). Above the `harshness` limit it tries a high shelf at 4 kHz, catches peaks and checks the bass again. It keeps the change only if the result is less bright. Both high shelves together take at most 4 dB. Set `audio.tone_match = false` to turn both off.
13. Linear gain to `audio.target_lufs` (no dynamic loudness normalisation, so nothing pumps).
14. Music bed (`audio.music`, kept stereo; a mono file goes on both channels): looped to length, sitting `music_duck_db - duck_db` under the voice. It ducks another `duck_db` while the voice speaks, using the words as the speech mask. Pauses between words shorter than `duck_hold` (1.2 s, measured between the words, not the padded speech mask) are held ducked, so the bed does not swell in every breath; it rises only in real gaps. Then the `duck_attack` and `duck_release` ballistics. With a held tail after the edit (`edl.json` `tail_pad_s`, the end card's room) the mix runs on through it: the bed carries under the end card and fades out over the master's last 3 s, after the last word (in both chains; without a bed the mix ends with the edit and the render fills the hold with room air).
15. SFX bus: silent here. The later `sfx` stage measures each sound on its own (max momentary loudness) and places it a set distance under the voice's 95th-percentile momentary loudness.
16. Master: a stereo bus, with the mono voice centred at -3 dB per channel (the same pan law ffmpeg uses, so loudness is unchanged) and the beds as they are. Then a linear gain solved with the limiter in the loop, so it lands within 0.05 LU of the target, then a linked 4x-oversampled look-ahead true-peak limiter at `audio.true_peak` - 0.1 dB as a safety that should rarely act.

Loudness is measured with ITU-R BS.1770-4 in numpy and checked against pyloudnorm in the tests.

No step may produce a sample that is not a number. Every step's output is checked. A few stray NaN or Inf samples (at most 1 in 1000) are set to 0, logged, and listed under `stages.nonfinite`; more than that stops the stage with a plain message that names the step. Before any gate, the stage also checks every bus it wrote (`voice_bus`, `fx_bus`, `mix`). In v0.3 a de-esser NaN on a hot OBS mic track (loud speech, then digital silence) turned the whole mix into full-scale noise. The cause was the running mean square going slightly negative after loud audio; it is now clamped at 0.

**`simple`**: a shorter chain. The latency of its denoiser and limiter is taken back, so the audio stays on the picture. It runs high-pass, denoise (only when the room tone needs it), the optional ffmpeg de-esser (`audio.deess`), a gentle 2:1 leveller (`audio.compress`; the voice stays as bright as it was), an optional music bed with sidechain ducking, and two-pass loudness normalisation. The mix is centred in stereo first (-3 dB per channel, loudness kept), so its levels are per channel like qa's. The whole edit gets one gain, so the volume never follows the sound. Where that gain lifts a peak over `audio.true_peak`, a limiter takes at most 3 dB off. If that is not enough and `audio.compress` is off, the voice is levelled anyway and mixed once more, and `work/audio.json` says why (`levelling.why`, `limiter_max_db`). Its music bed is a simple sidechain duck: mono, no hold. With speech, the stereo bed and the duck hold (PF8) need `audio.chain = "voice"`.

**Music of your own, or generated** (`audio.music`, `audio.music_generate`): its loudness is measured over its whole
length before it is used, because the length of a file says nothing about what is in it.

- A silent start or end is not played, and a silent stretch of 3 s or more is cut out from bar to bar. In a generated
  track that is anything 24 dB under its loud parts; in your own file only real silence (40 dB), so a soft passage stays.
- A generated track that falls silent in the middle is made again first, at most twice. The one with the least silence is
  used. When less than 10 s of it can be heard, the video gets no generated music.
- A generated or repaired track that is shorter than the video repeats from bar to bar. Your own file, when nothing is
  wrong with it, plays and repeats exactly as it is.
- `audio.music_end = "last_sentence"` finds the last loud hit of the track and starts the music late enough for that hit
  to fall just before the last sentence, at most a beat early, since the music also starts on a beat. A track without a
  clear last hit ends with the video instead. This needs a track that is longer than the video; else the music fades out
  as usual and the report says why.
- When the cuts lie on the beat of the music (`cut.on_beat`), the track is left as the cut counted it.

`audio.json` `music_bed` says what was done and where the track starts and ends, and `generated_music` which attempt was
used. `qa` gives a notice when the music disappears for more than 3 s and nobody asked for it. In Review, select the music
to see the track and move its start.

**Soundscape** (`[sound]`): the music bed by section (intro / body / outro), the room ambience under the whole
voice, and the licence records are planned and mixed here through `chain.finish(beds=...)`, before the gain solve.
SFX are mixed later by the `sfx` stage. See [soundscape](soundscape.md).

## Gates

With the voice chain, `audio` gates the finished mix (and `qa` gates the delivered AAC again). The simple chain checks `integrated`, `true_peak` and `no_clipping` here:

| Gate | Passes when | Key |
|---|---|---|
| `integrated` | Integrated loudness is within the tolerance of the target. | `qa.loudness_tolerance` |
| `true_peak` | True peak is at or below the limit. | `qa.max_true_peak` |
| `crest` | Voice crest (sample peak, and the median over 400 ms windows, against speech RMS) is at least the minimum. Natural speech is 13-16 dB; limiter-flattened speech is 8-10 dB. | `qa.min_crest` |
| `limiter` | The master limiter takes more than 0.5 dB off for less than this share of the time. | `qa.max_limiter_share` |
| `pause_floor` | Room tone in the pauses (10th percentile of 50 ms frames at least 120 ms from any word) is at or below the limit. Pauses of digital silence count as -100 dBFS. | `qa.max_pause_floor` |
| `no_clipping` | No sample reaches full scale. | |

Both chains use the kept words to decide whether to adjust the tone of the voice.
The final check compares the same words in the cut recording
(`work/voice_edit.wav`) and the finished voice before music and effects (`work/voice_bus.wav`). It also reports
what those words sound like in the delivered mix under `info.tone.mix`. Music and effects can change those
numbers, so only the voice comparison can fail the tone checks.
For each word with only a start time, Rushes uses up to 50 ms from that start. It stops at a loud passage
or an inserted intro and skips words marked as unheard. If timings are missing or
unreadable, the tone check estimates speech from sound levels as before.

The voice level and peak checks use the timed words. The peak check starts its 400 ms windows after any
opening intro and counts only windows that fit inside continuous speech. A passage kept for its sound and
marked `loud` in the edit counts toward overall loudness, true peak
and clipping. It cannot supply a voice peak or a sample of background noise between words.

- `harshness`: the voice may be at most `qa.max_harshness` (1 dB) brighter than its source. Brightness is the speech frames' energy above 5 kHz relative to the energy from 150 Hz up (`audiolab.tone_ratios`). A voice more than 2.5 dB darker than its source gets a notice ("may sound dull", naming `audio.deesser` and `audio.eq`), never a failure.
- `lowmid`: the 150-400 Hz share within `qa.max_lowmid` (3 dB) of the source's, either way.
- `boom`: the share under 150 Hz at most `qa.max_boom` (-6 dB), or no more than 1 dB over the source's. The latter
  admits the normal spectral rise from the default 2 dB warmth bell when the warmth guard finds no boom risk.

With less than 1 s of timed words, up to 2 dB over the `harshness` limit gives a warning. This exception needs at least one word and every word must last more than 0.06 s.

`out/qa.json` `info.tone` holds the source, voice and mix ratios and the deltas; `info.harshness` holds the harshness numbers.

`info.voice_dynamics` describes [voice consistency](qa.md). It measures the level of the words in 100 ms
steps and excludes the pauses. Without word timings the report says `not measured`.

For `audio_offset`, Rushes lines up the first 30 seconds of timed words in the delivered sound with those same
words in the cut recording. It skips any opening intro or held picture. The limit is half a frame or
`qa.av_sync_ms`, whichever is smaller. In a video with music and no speech it checks the music against
`work/mix.wav`. When too little speech remains to measure voice timing, tone or levels, the report says
`not measured` and explains why.

A failing gate stops the run with a plain-language cause and a concrete fix (`rushes.gatehelp`), then the gate names and the measured values. For example, a NaN crest reads: "The voice track is clipped or corrupted (crest factor not a number)", with the fix "Try ingest.audio_track = 1 ('Mic raw (edit)'), or turn the de-esser off with audio.deesser = false". The other track it suggests comes from the track choice in `work/ingest.json`. The cause and the fix go to the JSON envelope, state.json and the `error` event. Gate names listed in `qa.warn_only` only warn; the simple chain's own checks in this stage do not read that list.

`pause_floor` is in `qa.warn_only` by default until real takes show how often the gate is reachable. When denoise and the expander cannot reach it, `work/audio.json` carries `pause_floor: "unreachable (needs X dB, chain max Y dB: ...)"` with a fix: record in a quieter room or closer to the mic, install deep-filter, or raise `qa.max_pause_floor`. A value that could not be measured is recorded as `not measured` and fails its gate: a pause floor without words, or a missing limiter share in `qa`.

## Status

**Full.** The voice chain and its gates are in place, and a shorter chain is available as `simple`. Planned: Silero VAD for the speech mask when word timings are unknown (until then the voice level is used), and LSP Plugins as an optional plugin chain.

## Why this tool

- **FFmpeg filters** (`highpass`, `afftdn`, `deesser`, `sidechaincompress`, `loudnorm`) give a deterministic chain with no extra install.
- **DeepFilterNet** (MIT or Apache-2.0, code and weights) removes steady noise without chopping speech. It runs far faster than real time on one CPU core.
- **ffmpeg-normalize** (MIT) does the two-pass EBU R128 normalisation when installed. Without it, a two-pass ffmpeg `loudnorm` run is used. Both only ever apply one linear gain.

Denoise `auto` measures the room tone. In the voice chain it is measured in the pauses at the -23 LUFS working level, and denoise runs only above -62 dBFS. In the simple chain it is measured relative to speech loudness, and denoise runs only above -45 dB. Either way, DeepFilterNet is used when present, else ffmpeg `afftdn`.

- **numpy/scipy** (BSD-3-Clause) carry the voice chain: zero-phase band splits, envelopes and ballistics at 1 ms, and a look-ahead limiter on 4x-oversampled peaks. Each stage is a small function you can read and test.

Loudness target: `audio.target_lufs = "platform"` (the base default) takes the first listed platform's `loudness_reference_lufs`, and `qa.max_true_peak = "platform"` takes its `true_peak_dbtp`. For `youtube` that is -14 LUFS / -1.0 dBTP. YouTube turns loud audio down to about -14 but never turns quiet audio up, so a -16 master plays 2 dB quieter than its neighbours. `rushes taste explain` names the platform file as the source. A number in the taste wins; set `audio.target_lufs = -16` to keep more dynamics. `audio.true_peak` (-1.5) is the mix's limiter ceiling. It sits 0.5 dB under the delivered ceiling, as headroom for the AAC encode's inter-sample overshoot; qa gates the delivered master at `qa.max_true_peak`.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| ffmpeg `arnndn` (RNNoise) | BSD-3-Clause | Lighter denoise option. |
| LSP Plugins | LGPL-3.0 | Plugin only, roadmap (via `lv2apply`). |
| pedalboard | GPL-3.0 | Plugin only; never imported by core. |
| pyloudnorm | MIT | Loudness measurement. |
| Silero VAD | MIT | Roadmap: speech mask for music ducking. |
| python-audio-separator | MIT code; weights vary | Plugin only (separating game or desktop audio). |

### Installing DeepFilterNet

Run `rushes tools install deepfilternet` once. Rushes checks the official v0.5.6 program against the byte count
and SHA-256 in the component registry before making it executable. The supported builds cover Linux and macOS
on x86-64 and Arm64, and Windows on x86-64. The download is about 27–39 MB.

Both voice chains, `rushes doctor` and the first-choice check look in the Rushes user data folder alongside the
private Node installation first, then on `PATH`. Use `rushes tools status deepfilternet` to see which copy will run.
Only installation needs the network.

With `audio.denoise = "deepfilternet"`, a missing program stops the audio stage. With `auto`, Rushes warns before
the edit and uses `afftdn` when the room needs cleaning. A quiet room needs no filter. If the program was ready
but the edit unexpectedly used `afftdn`, the `first_choice` check fails. Choosing `afftdn` or `off` stays quiet.

## Profile keys it reads

`[audio]`, `cut.fade_ms`, `qa.loudness_tolerance`, `qa.max_true_peak`, `qa.min_crest`, `qa.max_limiter_share`, `qa.max_pause_floor`, `qa.max_boom`, `qa.warn_only`, the music and ambience keys of `[sound]` ([soundscape](soundscape.md#profile-keys)), and `intro.place` with `render.intro` for a sting inside the edit.

| Key | Default | Meaning |
|---|---|---|
| `audio.target_lufs` | `"platform"` | Integrated loudness of the master (LUFS); `platform` = the platform file's (youtube: -14). |
| `audio.true_peak` | `-1.5` | True-peak ceiling of the mix (dBTP), under the delivered ceiling. |
| `audio.joins` | `"crossfade"` | `crossfade`, `roomtone` or `fade`: how pieces join. |
| `audio.crossfade_ms` | `10.0` | Equal-power crossfade length at each join (ms, 2-30). |
| `audio.highpass` | `70.0` | High-pass filter in Hz for rumble; 0 is off. |
| `audio.chain` | `"voice"` | `voice` (measured finish chain) or `simple` (shorter). |
| `audio.denoise` | `"auto"` | `auto`, `off`, `deepfilternet` or `afftdn`. |
| `audio.compress` | `true` | Gentle 2:1 speech compressor (both chains). |
| `audio.deess` | `false` | simple chain: ffmpeg de-esser on the voice. |
| `audio.deplosive` | `true` | voice chain: dynamic dip under 150 Hz on pops. |
| `audio.expander` | `true` | voice chain: downward expander for quieter pauses. |
| `audio.breaths_db` | `0.0` | voice chain: lower breaths, mouth clicks and mic bumps in word gaps by at most this (dB); 0 off, 6-12 on. Spoken-format tastes set 9. |
| `audio.eq` | `[]` | voice chain: static EQ bells `[Hz, Q, gain dB]`; flat by default. |
| `audio.deesser` | `true` | voice chain: split-band de-esser on the take's own sibilance band. |
| `audio.level_lra` | `0.0` | voice chain: speech-only LRA target for slow gain riding before compression; 0 off, 3-5 on. Spoken-format tastes set 4.0. |
| `audio.air_db` | `0.0` | voice chain: 10 kHz AIR shelf after de-essing; 0 off, 1-2 dB on. |
| `audio.warmth` | `true` | voice chain: chest bell from the voice's pitch + mud cut on measured excess. |
| `audio.warmth_guard` | `true` | voice chain, with warmth: ease the bell only below 110 Hz f0 or above -3 dB in the 150-400 Hz share. |
| `audio.warmth_shelf_db` | `2.0` | voice chain, with warmth: chest bell gain (dB, 0-4). |
| `audio.warmth_mud_cut` | `true` | voice chain, with warmth: cut 300 Hz only on measured excess over the source. |
| `audio.warmth_saturation` | `0.0` | voice chain, with warmth: oversampled tube-style saturation (wet share 0-1). |
| `audio.warmth_parallel` | `0.0` | voice chain, with warmth: parallel compression (share 0-1). |
| `audio.tone_match` | `true` | voice chain: a high shelf takes back any brightness the chain added (never boosts). |
| `audio.duck_db` | `12.0` | voice chain: how far the music dips while the voice speaks. |
| `audio.duck_attack` | `0.05` | voice chain: ducking attack (s). |
| `audio.duck_release` | `0.5` | voice chain: ducking release (s). |
| `audio.duck_hold` | `1.2` | voice chain: pauses shorter than this (s) keep the music ducked. |
| `audio.music` | `""` | Path to a music bed; empty is none. Record its licence yourself. |
| `audio.music_start_s` | `-1` | Where in your own or a generated track the music starts (s). -1: at its beginning. |
| `audio.music_end` | `fade` | `last_sentence` lets the track close the video with its own ending (see below). |
| `audio.music_duck_db` | `18.0` | Music level under speech, in dB below the voice. |
| `audio.music_generate` | `""` | A style in words: a bed is made by a music provider of [`[generate]`](../generate.md). Without one there is no bed, and the log says so. |
| `audio.music_generate_s` | `60.0` | Length of that bed in seconds; it loops. |
| `cut.fade_ms` | `30` | Fade at every cut with `audio.joins` `roomtone` or `fade`. |
| `qa.loudness_tolerance` | `1.0` | Output must be within this many LU of the target. |
| `qa.max_true_peak` | `"platform"` | Delivered true peak must be at or below this (youtube: -1.0). |
| `qa.min_crest` | `9.0` | voice chain: minimum voice crest (dB). |
| `qa.max_limiter_share` | `0.05` | voice chain: most time the master limiter may be in gain reduction. |
| `qa.max_pause_floor` | `-55.0` | voice chain: loudest allowed room tone in the pauses (dBFS). |
| `qa.max_lowmid` | `3.0` | Finished voice 150-400 Hz share within this many dB of the source's. |
| `qa.max_boom` | `-6.0` | Finished voice share under 150 Hz at most this (dB), unless no boomier than the source. |
| `qa.max_harshness` | `1.0` | Finished voice (voice bus) at most this many dB brighter than its source (energy above 5 kHz). |

## Inputs and outputs

- Input: `work/voice.wav`, `work/edl.json`, `work/scan.json` (what must not be heard), `work/sentences.json` and `work/salience.json` (the dip before the peak), `work/music.json` when the cut was laid on the music (the track to play and where it starts), and `work/words.json` if present (used to measure room tone in pauses).
- `work/mix.wav`: the finished audio, 48 kHz; stereo, the voice centred at -3 dB per channel (both chains). `render` delivers stereo AAC (`-ac 2`, `render.audio_bitrate` 384k); any mono audio is upmixed at -3 dB per channel, so its loudness is kept.
- `work/audio.json`: measurements before and after (integrated loudness, true peak, loudness range, crest, crest999, window crest, band balance, room-tone floor, clipped samples), every chain stage's numbers (`stages`, including the speech leveller's before/after LRA, gain range and maximum slope), the master limiter's share of time in gain reduction (`limiter_share`), the steps applied, and the gate results.
- Intermediate files: `work/voice_edit.wav`; voice chain: `work/voice_bus.wav`, `work/fx_bus.wav`; simple chain: `work/voice_clean.wav`, `work/voice_music.wav`.

## GPU and hardware

CPU only. The hardware table lists `cpu` as the single backend for this stage.

## How to drive it

```
rushes run <take> --taste talking-head --only audio
rushes run <take> --taste talking-head --set audio.target_lufs=-16 --only audio
rushes run <take> --taste talking-head --set audio.denoise=deepfilternet --only audio
rushes run <take> --taste talking-head --set audio.level_lra=4 --set audio.air_db=1.5 --only audio
rushes run <take> --taste talking-head --set audio.chain='"simple"' --only audio
rushes run <take> --taste talking-head --set audio.music=./bed.wav --set audio.music_duck_db=16 --only audio
```

Changing an audio key re-runs `audio`, `sfx`, `render` and what follows them. `audio.music`, `audio.music_generate`,
`audio.chain`, `audio.joins` and `audio.crossfade_ms` are also read by the cut: when
the cut comes out different, everything after it runs too.

## How to update the tool

Registry ids: `ffmpeg-voice-chain`, `deepfilternet3`, `ffmpeg-normalize`, `pyloudnorm`, `silero-vad` (roadmap), `lsp-plugins` and `pedalboard` and `python-audio-separator` (plugins).

```
rushes deps check deepfilternet3 ffmpeg-normalize
rushes deps bump ffmpeg-normalize
```
