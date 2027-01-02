# transcribe

**Layer:** words

## What it does

Produces a transcript in master-audio time and groups words into sentences. A sentence ends at punctuation
such as `.`, `?`, `!`, `؟`, `।` or `。`, or at a long pause after at least four words.
Later stages cut, caption and chapter by sentence id.

## Language of each recording

New projects use `transcribe.language = "auto"`. Rushes listens for the language of each file with a
multilingual model, starting near the first speech when it can find it. This first pass has no language
prompt. Rushes then chooses the transcription prompt and checks whether English alignment can run.
A cached English-only model such as `small.en` cannot perform detection.

An explicit tag such as `es-MX` takes precedence. The recogniser gets the base code `es` and the recording
keeps its full tag. A confidence score below 0.8 or a conflicting detection leaves the language unconfirmed.
Only confirmed English gets the voice check, name correction and automatic speech cuts described below.
See [how to check a language](../how-to/languages.md) for Studio controls and the recordings tried.

The [speech model you choose in Settings](../models.md#which-model-edits-the-video) applies to both detection
and transcription. A choice of multilingual Small stays multilingual even for English. The `english_only` rule
below applies when the profile or default chooses the size. Changing the model or its files invalidates a previous
hearing of the same sound. Check `model`, `revision` and `digest` in `work/transcribe.json` for the faster-whisper
package that ran.

## Camera signs

Rushes skips the picture pass unless speech contains repeated candidates and RapidOCR is installed.
It samples the separate camera or, for a single recording, the main picture unless
`screen.source = "screen"`. It skips the bottom 26% to exclude burned captions. One decode pass supplies up to
108 small frames. Rushes detects scene changes on those samples and reads the sharper frames in each scene,
up to 36 OCR calls per take. Brief signs can be missed, especially on long recordings.

A spelling needs two distinct frames, at least 95% confidence and letters at least 6.5% of the frame height.
Rushes looks for two or more similar-sounding mentions within 25 seconds of a sighting. A word before “sign”
can count when another mention looks like a name or has low speech confidence. An ordinary use such as
“watch telly tonight” stays as spoken. Conflicting signs and spellings reserved by your vocabulary or
`lint.proper` are skipped. Short or vowelless capitals are treated as acronyms. Possessives keep their suffix.

The run notice points to `work/signs.json`, which caches repeated readings with take times, camera frame numbers
and scores. `work/transcribe.json` records each change. Corrections go into `work/words.json` before sentence
grouping, so captions, chapters, titles and descriptions share the spelling. Supplied transcripts bypass the
pass and manual caption edits still apply last. Without RapidOCR the transcript follows the usual speech-only path.

## Status

**Full.** Three engines work: whisper.cpp, faster-whisper, and a sidecar transcript you supply. English words can be force-aligned on the audio for tighter boundaries (`transcribe.align`, below). Planned: speaker labels, and Parakeet through onnx-asr (a CPU-friendly engine that leaves the GPU free).

## Why this tool

- **whisper.cpp** (MIT, Whisper weights MIT) runs on every hardware profile and is the default when a model is configured. `large-v3-turbo` is the recommended model. When the words will not be CTC-aligned (`transcribe.align` resolves to `none`), Rushes asks whisper-cli for DTW token times (`-dtw <preset>` from the model file name, with `-nfa`, since whisper.cpp v1.9.6 turns DTW off when flash attention is on): on 120 s of the public-domain NASA interview (small.en) word starts moved from a median 320 ms (p90 965 ms) to 160 ms (p90 370 ms) off the CTC onsets. A model file whose name does not say which Whisper it is (no `ggml-small.en.bin`-style name) keeps the heuristic times, with a log line.
- **faster-whisper** (MIT) is the Python fallback: CPU int8, or CUDA float16. A remainder window under 2 mel frames at the end of the audio (left when a segment ends just before the end) is too short to align and gets no words.
- **Sidecar** lets you reuse a transcript you already trust.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| WhisperX | BSD-2-Clause (alignment models vary) | Not used: Rushes has its own word alignment (`transcribe.align`). Candidate for speaker labels. |
| Parakeet TDT 0.6B v3 via onnx-asr | MIT code; weights CC-BY-4.0 | Roadmap: CPU ASR. Weights need attribution. |
| CrisperWhisper | Code MIT; weights CC-BY-NC-4.0 | Plugin only (non-commercial weights). Keeps verbatim fillers ("um"). Opt-in on the roadmap, never a default. |

Whisper models tend to drop fillers and repeats, so filler handling does not rely on the text alone. See [retakes](retakes.md).

## One transcript for the storyboard and the edit

The storyboard and this stage listen with the same function (`rushes.stages.transcribe.hear`): the same sound, recogniser,
model, prompt, alignment and checks. The storyboard keeps what it heard in
`<take>/_rushes/.look/<file>/words-<key>.json`. With [saved recordings](ingest.md#saved-recordings), each microphone
track has its own folder. This stage looks up the track recorded at ingest for each file. It takes that transcript
when the sound and the settings are the same (`transcribe.json` `from: "storyboard"`). Otherwise it listens itself.
The storyboard always listens on this computer,
never on a worker. Either way it names the words the storyboard
does not have, apart from an "uh" or a word heard as another one, in a notice and in `transcribe.json` `heard_more`.

- **What counts as the same sound.** Mono, stereo and 5.1, at any sample rate; the level does not matter. A clip of a joined
  take is looked for to a hundredth of a sample, up to 0.2 s from its place after the clips before it, or from the end of
  their sound (which can be shorter than their picture). Its words get the times of the joined sound. Another microphone or
  another sound track is another sound.
- **Joined clips.** Each clip's transcript is taken on its own. A clip nobody speaks in, or without a sound track, has an
  empty one. If one clip has no saved transcript or its file is damaged, only
  that clip is listened to here; `listened_to` names it. If the sound of one clip is not found, the whole take is listened
  to. So is a take in which the storyboard heard nobody.
- **A storyboard made after the edit.** When a person or an agent approves a storyboard that heard other words than the finished
  transcript, the next run takes the storyboard's words, so the parts fit what was approved. With the same words nothing is
  made again; a joined take of which the storyboard skipped a clip is transcribed once more, because the two cannot be
  compared.
- **What was not understood** and was shown in the storyboard counts as left out knowingly once somebody approved it. A
  stretch the storyboard did not show is checked by the cut as without one.

Random second tries start from a fixed seed, and the number of processor threads does not change the words.

The storyboard and the cut can both recognise a short countdown as speech.
A recogniser can make up words over an engine or music. Rushes can check a line again when it hears no voice or the
voice lasts less time than the words. One or two words that continue a sentence can stay even across a pause.

The English voice check drops a line only if all three conditions hold.

- The aligner did not confirm a majority of the words.
- After adjusting the volume and filtering out rumble, the detector still hears too little speech.
  Confirmation takes at least 0.3 s in total and at least 0.06 s per word.
- There is another clue. For example, the words repeat, the timing is implausible, alignment failed or the sound
  is at least 1 dB louder than the median speech level.

A notice gives the time of the first omission. You can check the words in `no_voice` in `transcribe.json`.
They can include speech masked by noise. Without the detector (part of faster-whisper), Rushes skips this voice check.

Earlier measurements without the aligner on 15 voices (the sample take, readers, telephone and meeting recordings) in 19 versions each, as
they are and after a nearer voice, 35,910 words in all. Words of real speech left out:

| Version | By the detector alone | With a second check |
|---|---|---|
| as recorded | 16 | 3 |
| 20 to 45 dB quieter | 1059 | 22 |
| 55 dB quieter | 1420 | 25 |
| far away in a hard room, and with a fan in it | 1253 | 37 |
| beside an engine, a fan or a roar up to as loud as the voice | 1078 | 36 |
| beside one 5 dB louder than the voice | 1312 | 256 |

Of 46 made-up words at an ordinary pace over 20 s of engine, fan, crowd, music, roar or launch, each louder than the voice,
none stayed. Not every real word is safe: 379 of the 35,910 are lost
(6,138 by the detector alone), most of them under noise louder than the voice, and none that the detector alone kept. And
without the aligner, made-up words over a sound that is no louder than the voice are mostly kept, because a far-away voice
looks the same to the detector; before, they were left out. With the aligner (`rushes models fetch --core`) they go.

Speech without words is listened to again (this too needs the detector), in short pieces and with the clean prompt: first with a few seconds of sound
around the piece, then, where that did not help, the piece on its own. Words with impossible times (one that lasts 2 s,
several squeezed together) are heard again once. A piece that brings back missed speech is taken even if an "uh" in it is
lost; a word at its edge is not written twice. There are at most four tries of each kind, or one per minute of a recording
longer than four minutes. What is still wrong is a warning ("Check the transcript at ... seconds", at most five), and speech without words is in
`transcribe.json` `speech_gaps`. The storyboard shows it among
the parts it leaves out ("Speech not understood"), where it can be brought back; a loud moment inside it is a part of its own.

| Heard (small.en, CPU) | Storyboard | Full transcript |
|---|---|---|
| Sample take (script of 107 words) | 107 | 107 |
| NASA interview, 5:00 to 6:04 | 176 | 176 |

## Profile keys it reads

`[transcribe]`, `hardware.accel`, and `lint.proper`. Also `cut.fillers`, `cut.repeats` and `cut.false_starts` (they switch `verbatim` and `align` on), `screen.source`, and the texts the names are taken from (`transcribe.vocabulary`, below).

| Key | Default | Meaning |
|---|---|---|
| `transcribe.engine` | `"auto"` | `auto` uses a sidecar file if present, else whisper.cpp (when `whisper-cli` and a model are configured), else faster-whisper, else none. Also `whisper.cpp`, `faster-whisper`, `sidecar`, `none`. |
| `transcribe.model` | `"small"` | faster-whisper model name (tiny, base, small, medium, large-v3, large-v3-turbo, distil-*). |
| `transcribe.english_only` | `true` | With `transcribe.language = en`, faster-whisper loads the English-only model of `tiny`, `base`, `small` or `medium` (`small` -> `small.en`; on a generated names-heavy clip with the same vocabulary its word error rate was 0.214 against 0.286). `false`: the multilingual model as named. `transcribe.json` `model` says which ran. Every model name the built-in tastes load is pinned to a Hugging Face commit, so a run gets the weights Rushes was tested with. |
| `transcribe.whisper_cpp_model` | `""` | Path to a ggml model for whisper.cpp. The environment variable `RUSHES_WHISPER_MODEL` overrides it. |
| `transcribe.language` | `"auto"` | Detect the language of each recording or set one spoken language for the whole take. |
| `transcribe.sign_names` | `true` | Use camera signs for English names with `rushes[ocr]`. Set to `false` to skip the picture pass. |
| `transcribe.vocabulary` | `[]` | Names and terms the recogniser should spell right. Sent with the `lint.proper` spellings and the run's own names (those in `package.title`, the cards, `graphics.callouts` and the `broll.inserts` phrases) to every 30 s window (faster-whisper `hotwords`, whisper.cpp `--prompt` with `--carry-initial-prompt`); at most 40 terms. Listed in `transcribe.json` `vocabulary`. |
| `transcribe.batched` | `"auto"` | faster-whisper batched decoding (`BatchedInferencePipeline`) over speech clips of at most 30 s, found with faster-whisper's own VAD and padded by 400 ms so short fillers stay in. `auto`: on CUDA only (on a CPU it was slower than decoding one window after another); `on`; `off`. `transcribe.json` `decode` says which ran. |
| `transcribe.sentence_gap` | `1.6` | A pause longer than this (seconds) also ends a sentence once it has 4 or more words. |
| `transcribe.verbatim` | `"auto"` | `on` asks for fillers such as "uh" and "um". `auto` asks for them when word cuts need aligned times and alignment can run. `off` uses a clean primer where available. Language detection always runs without a prompt. |
| `transcribe.align` | `"auto"` | `ctc`: force-align the words on the audio (wav2vec2-base-960h, Apache-2.0, on onnxruntime; English), 20 ms word onsets. `none`: the recogniser's times. `auto`: `ctc` when word-level trims are on and the model is fetched (for a `.srt`/`.vtt` sidecar too; a JSON sidecar's times are taken as exact). |
| `hardware.accel` | `"auto"` | Used to pick the faster-whisper device. |
| `lint.proper` | `{}` | Spelling fixes applied to words: lower-case word to correct form. The correct forms also go to the recogniser as vocabulary. |

Environment: `RUSHES_WHISPER_BIN` (path to `whisper-cli`), `RUSHES_WHISPER_MODEL`, `RUSHES_MODELS` (faster-whisper model download folder).

## Inputs and outputs

- Input: `work/voice.wav`, and a sidecar file in the take folder if present. Sidecar names, in order: `transcript.json`, `words.json`, `transcript.srt`, `transcript.vtt`.
- `work/words.json`: `{schema, words: [{i, w, t0, t1}]}` (more fields when the words were aligned, below).
- `work/sentences.json`: `{schema, sentences: [{id, w0, w1, t0, t1, text}]}`.
- `work/transcript.txt`: one line per sentence, `[id] start-end text`. Use this to read sentence ids for `edits.json`.
- `work/transcribe.json`: engine used, counts, `timing` (`aligned`, `asr`, `sidecar`, `none`), `verbatim`, `dtw` (the whisper.cpp DTW preset used, or null for heuristic times; only when not CTC-aligned) and, when aligned, `alignment` (`words`, `aligned`, `coverage`, `unaligned_s`, `spread_s`). Aligned words keep the recogniser's times in `asr_t0`/`asr_t1`. `unheard` lists words the recogniser wrote that the audio does not hold (alignment found no letters for them where they would be, and every word around them aligns without them; a misheard word is never dropped; a broken-off word such as "fi-" before "fifth" is listed too when no letter of it is heard and there is no time for it between the words around it, a drawn-out word before it not counted as time, #1064): they stay in `words.json` and the sentences, marked `unheard: true`, so the cut protects the sound under them, and captions, false-start trims and the description leave them out. `speech_gaps` lists speech with no words under it. `work/voice16.wav` is the 16 kHz copy fed to the engine.

`work/transcribe.json` records `requested`, `detected`, `confidence` (when available) and `confirmed` under
`languages` for each recording. The take's `confirmed` tag is empty when speaking files disagree or a language
is unclear. Silent files do not decide the language.

Supply JSON as a list of words with `w`, `t0` and `t1`, or an object such as
`{"language":"es","words":[{"w":"Hola","t0":0.2,"t1":0.7}]}`. An unlabelled transcript gives no language
in automatic mode. Outside English, imported SRT and VTT retain cue times without inventing word onsets.

If no engine is available the stage writes an empty transcript and logs a warning. The silence fallback
for word cuts requires confirmed English.

## Verbatim words and aligned times (word-level cuts)

Whisper drops most fillers and stretches the neighbouring words over them. On the
[NASA interview about temperature anomalies](../how-to/reproduce-examples.md#edit-a-nasa-interview) (52.3 s, 11
fillers, 2 false starts) whisper.cpp large-v3-turbo wrote 0 fillers and drifted up to 1.4 s from the audio. With
`transcribe.verbatim` it wrote all 11, and the CTC alignment put every word back on its onset. Both are what
`cut.fillers = "remove"` needs, so both switch on with it (`auto`). Filler cuts need **both**: aligned word times and the
verbatim prompt, and `auto` sends the prompt only when the words will be aligned. So with `transcribe.align = "none"`
(or no aligner installed) the recogniser drops the fillers and there is nothing to cut: on the sample take
(`examples/sample-take`, one "Um."), faster-whisper `tiny`, `base` and `small` all wrote no filler without the prompt
and all three wrote it with the prompt. The run then says so with a notice, even when no trim was found. The model
size matters less than the prompt; the default `small` (or larger) is the safe choice for real takes, and `tiny` is
for quick tests.

The primer and the vocabulary reach **every** 30 s window, not only the first. faster-whisper (1.2.1) with
`condition_on_previous_text` off resets the prompt after each window, so an initial prompt alone primes only the
first 30 s; Rushes sends both as `hotwords`, which go into every window's prompt. whisper.cpp gets them as `--prompt`
with `--carry-initial-prompt`. Without the verbatim primer every window gets a short clean one instead
(`STYLE_PROMPTS`): Whisper writes a window in the style of the text before it, and with none it may leave out capitals
and full stops in one window and write them in the next, which turned the first half of a take into one endless
sentence. A language without a primer gets none. On a 5-minute public-domain NASA interview (faster-whisper `small`, CPU), the fillers
written after 0:30 went from 0 of 44 with the initial prompt to 42 of 44; on a generated names-heavy clip the word
error rate fell from 0.54 to 0.29 with the names as vocabulary. faster-whisper also skips likely hallucinations in
silences over 2 s (`hallucination_silence_threshold`, not in batched decoding). Alignment needs onnxruntime (the `align`
extra, also in `rushes[all]`) and the model, which is in the core set:

```
pip install "rushes[align]"
rushes models fetch --core      # includes wav2vec2-base-960h-onnx (378 MB, Apache-2.0)
```

Numbers are spelled out for the aligner ("2023" -> "twenty twenty three", "10%" -> "ten percent", "3rd" -> "third"; a
four-digit number from 1100 to 2099 reads as a year), because the model reads letters. A take that opens on a number
used to leave that word unaligned, with the recogniser's late time standing, so the video began inside it.

A last sentence that reaches the end of the recording is split at its last pause of 0.5 s or more (at least three words
before it), so the cut can drop only the part the recording cuts off (`cut`, "How the video begins and ends").


`rushes doctor` reports whether filler cuts can run (`filler_alignment` in `--json`). Without the model and
onnxruntime the transcript keeps the recogniser's times, and `cut` lists the trims and keeps them (`why: unaligned`).
That is never silent: transcribe (or cut, when the transcript comes from the cache) logs one `WARNING` and emits a
`notice` event whose fix names only what is missing (the model, onnxruntime, or `transcribe.align`), and
`work/transcribe.json` records it (`align`: `problem`, `fix`, `rerun`, `level`, and `missing` model ids when the
model is what is missing; the notice's `models` lists only those). With
`models.auto_fetch_core = true` a missing model is fetched on first need instead. While the install cannot align,
the transcribe key holds one token for it, so the next run after the fix re-transcribes and aligns by itself. A take
in another language gets one explanation of which edits are available. With `models.auto_fetch_core` the model is fetched even when onnxruntime is
missing too; the notice then names only onnxruntime. If that fetch fails, its warning and notice are the only pair
for the degraded alignment outcome; missing onnxruntime does not add another notice.
Only English has an alignment model so far. Forcing `transcribe.align = ctc` in another language stops
the stage. Use `transcribe.align = "auto"` to keep the recogniser's times, or supply your own word times
in `transcript.json` with `transcribe.align = "none"`.

The forced path is always *some* path, so each chunk (up to 25 s of words) is scored: the mean log-probability of its
letters at their spikes (at least -2.0) and the share of spikes the model gives 0.5 or more (at least 75 %). On the
demo take right words scored -0.24 to -0.78 with 91-94 % sure spikes; shuffled, foreign or time-reversed words -5.5
to -8.6 (26-46 %); words 8 s off their audio -3.8 to -4.1 (60-67 %). A chunk below either bar keeps the recogniser's
times. Fillers are left out of every score (the model never learnt them, so a right but very disfluent chunk would
fail). Inside a passing chunk each word is judged too: the mean over the non-filler words within two of it must be
at least -1.7, and a non-filler word's own letters at least -6.0 (a lone wrong word among four right ones can lift its
window; its own letters cannot). On the demo take right words' windows went down to -1.51 and own scores to -5.3
("a"); words swapped at random (20 %, 30 trials) had windows of -1.85 or less and own scores below -6.0 97 % of the
time. A second speaker (another public-domain NASA GSFC interview, 300 s, 700 words) held the same bars with
less room: 683 of 700 words aligned, the 17 that did not (2.4 %) sat in repeats ("the, the"), around a lone
filler or in a chunk the recogniser had misplaced, with windows down to -2.12; swapped words were caught 98 % of the
time (windows below -1.7 92 %, own scores below -6.0 95 %). A right word that fails costs little (it keeps its
recogniser times and a trim next to it is not cut); a wrong word placed costs a bad cut, so the bars stay where they
are. A word that fails keeps the recogniser's times. Every word in `work/words.json` says `aligned: true` or `false`
and keeps the recogniser's `asr_t0`/`asr_t1`.

The words stay in the recogniser's order, never re-sorted, and never overlap: a run of words that did not align sits
between the aligned words around it on the recogniser's own timing (`placed` in `words.json`: `asr` when its
recogniser times fit; `shifted` when a word starts right after the one before it because that one ends later, keeping
its recogniser duration, and a run that then overruns the next aligned word is scaled into the room; with under 20 ms
a word, the aligned words around the run join it until there is room). Only when a word would still get under 10 ms
is the run spread in equal parts (`spread`), and qa gate `align_coverage` fails when more than
`qa.max_align_spread` seconds were (a warning when under `qa.min_align_coverage` of the words aligned).
`work/transcribe.json` `alignment` holds the numbers (`coverage`, `unaligned_s`, `spread_s`).

A chunk's tail (its words that start within 2.5 s of its end) is aligned again with the next chunk's words after it:
placed at a chunk's end with nothing after it, words can run late (on the demo take "right?" ran 0.6 s into "So
Montreal"; on a NASA interview "we are seeing the impacts" went onto the restart after it, "we're seeing those
impacts", the next chunk could not start before that and failed, and the last 16 s of the take were spread evenly).
If the next chunk fails, the tail keeps its places from the chunk before; if it passes but a tail word fails its own
score there, that word is placed with the words that did not align. A chunk that fails is split at a pause in its
middle third and each half tried again (down to 4 words), so a stretch the transcript does not match loses only its
own words; after a chunk that still fails, the next never searches before its recogniser end (less 1.4 s, the most
the recogniser drifted on the demo take).

The model's word separator (`|`) counts as "no letter", like its blank. On a frame where the model is sure of a word
boundary the blank can be far below every letter (-15 on the NASA take), and a path that could only rest on a blank
put letters there: a filler's, then the next word's first ("uh" got 40 ms right after "changes", "that" 680 ms), so
the cut found no room for the filler. That take now aligns 146 of 151 words (was 107; 97 % against 71 %).

An aligned filler keeps its letters' times in `t0`/`t1` and gets `gap_t0`/`gap_t1`, the
whole gap between the aligned words around it: its letters' spikes are not its sound, the gap is where it must be.
Only `cut`'s word-level trims read the gap (to find a removed filler's sound, and to keep a kept filler's gap out of a
removal next to it); pause tightening, captions and loudness see the letters' times, so a kept filler never hides the
pause around it. `work/trims.json` `aligned_share` (and the cut log line) says what share of words aligned.

When removing English fillers, Rushes also reads the most likely letters within each mark and up to 100 ms
on either side, stopping at the neighbouring words. A vowel such as “a” can sound like “uh”. If it runs
straight into the next word and the model hears no break, Rushes keeps it. When the letters suggest
a word, the transcript keeps its original text and times and adds `word_under_filler`. This also
protects the speech when you use the saved transcript for another edit.

`transcribe.verbatim = auto` primes the recogniser only when the words will be aligned: without alignment (no model,
no onnxruntime, a language without a model) the fillers could never be cut and would only show in the captions.
`transcribe.json` `timing` is `aligned` when alignment ran, `sidecar` for a JSON sidecar, `asr` for recogniser or
`.srt`/`.vtt` times.

Cost, measured on a 16-core box: about 5 s of CPU wall time per minute of take when the box is idle, 12 s on a busy
one (5-12 min per hour of take). Peak memory about 1 GB (the model) plus about 30 MB per minute of take (the whole take
is read and its emissions kept), so about 2.8 GB for an hour; streaming the audio is not done yet.

## GPU and hardware

| Engine | Backends (fastest first) |
|---|---|
| whisper.cpp | cuda, vulkan, metal, rocm, cpu |
| faster-whisper | cuda, cpu |

whisper.cpp uses whatever backend the `whisper-cli` binary was built with; Rushes does not choose it. For faster-whisper, `hardware.accel = auto` or `cuda` uses a CUDA device when CTranslate2 can see one (float16), otherwise CPU int8. A GPU start-up failure falls back to CPU. Run `rushes doctor` to see what was detected. whisper.cpp gets at most 4 CPU threads: its threads spin-wait, so on a busy machine more threads stall the decode instead of speeding it up.

## How to drive it

```
rushes run <take> --taste talking-head --only transcribe
rushes run <take> --taste talking-head --set transcribe.engine=faster-whisper --set transcribe.model=large-v3-turbo --only transcribe
rushes run <take> --taste talking-head --set transcribe.sentence_gap=1.2 --only transcribe
```

To use your own transcript, put `transcript.json` (or `.srt`, `.vtt`) in the take folder. To fix a misheard name everywhere, add it to `lint.proper` in the taste.

## How to update the tool

Registry ids: `whisper-cpp`, `whisperx` (roadmap), `parakeet-tdt-0-6b-v3-via-onnx-asr` (roadmap), `crisperwhisper` (plugin). faster-whisper is pinned through the `asr` extra in `pyproject.toml`.

```
rushes deps check whisper-cpp
rushes deps bump whisper-cpp
```
