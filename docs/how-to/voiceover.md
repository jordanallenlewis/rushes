# Narrate a screen recording from a script

`rushes voiceover` turns a written script into a synthetic narration placed at the script's cue times over a screen
recording, and writes a take folder that `rushes run` then edits like any other take: captions, cards, B-roll, QA.

## 1. Set up a voice

Any `voice` provider works ([generate](../generate.md)): a command-line text-to-speech program on the laptop
([A text-to-speech program](../generate.md#a-text-to-speech-program)) or a WanGP server ([wangp](wangp.md)). For
example, in a taste `narrated.toml`:

```toml
extends = "screen-tutorial"

[generate]
enabled = true
preference = ["cli:espeak"]

[generate.providers."cli:espeak"]
capability = "voice"
command = ["espeak-ng", "-v", "en-us", "-w", "{output}", "--", "{text}"]
```

No voice sample is ever used: the voice is the program's own, or the one `--voice` describes.

## 2. Write the script

One section per cue time (`m:ss`, `h:mm:ss` or seconds, optionally in brackets), then the words. A line without a cue
continues the section above it; `#` starts a comment. Cues must be in order and inside the recording.

```text
# product tour
0:00 Welcome back. This is the dashboard.
0:06 Open the settings page.
     Then pick the yearly plan.
[0:15] That's all it takes.
```

Each sentence is spoken as one line, so a long section is several short requests.

## 3. Build the narrated take

```bash
rushes voiceover recording.mp4 --script script.txt --out narrated-take --taste narrated.toml
rushes run narrated-take --taste narrated.toml
```

A section's first line starts at its cue; the lines after it follow `--gap` seconds apart (default 0.3). When a
section's narration runs past the next cue, the picture holds: the last frame before that cue stays on screen, in
whole frames, until the narration has ended and `--gap` has passed, so every section starts with its own picture.
Narration that runs past the end of the recording holds the last frame.

The folder holds:

| File | What |
|---|---|
| `screen.mkv` | the recording with the holds (H.264), the narration as its one audio stream (24-bit PCM, 48 kHz) |
| `narration.wav` | the same narration on its own |
| `transcript.srt` | one cue per line, on its speech: transcribe aligns the known words to the audio (`transcribe.align`), so captions break on the spoken words without speech recognition |
| `_rushes/languages.json` | the spoken language, when the script is clearly English. For any other language, choose it in the studio or set `transcribe.language`. |
| `voiceover.json` | `rushes.voiceover/1`: the sections, every line's text, times, provider and model, the holds, what was generated in the recording under the voice (`under`), and the size and SHA-256 of the two files above (`files`). Keep it beside them: the upload details know the generated voice by it |

Install `rushes[align]` and run `rushes models fetch --core` for word times measured in the audio. Without them each word's time is only
estimated from its line, so captions and pictures can miss their word by a few tenths of a second; the run says so once.

Each line is cached by text, voice and provider settings, so changing one section only speaks that section again. A
line no provider can speak stops the command with every provider's notice; no narration is written with a line
missing. The recording's own sound is not used.

The voice is generated, so `rushes publish` marks the video as containing generated media
([how](../stages/package.md#generated-media)).
