# Media generation

Rushes has a vendor-neutral generation layer. Stages ask for a capability; profiles choose which installed provider may
answer. Implemented: `image` (with a deterministic fallback) and `sfx` (sound effects), and
`video-clip`, `music` and `voice` through providers that have them (`local:wangp`, see
[how-to/wangp.md](how-to/wangp.md); for `voice` also any command-line text-to-speech program, see
[A text-to-speech program](#a-text-to-speech-program)). These three have no deterministic fallback: when no provider can make the asset,
the caller leaves it out and the run goes on unchanged. `image-edit` and `image-transparent` are declared but not
implemented yet.

## Generate an image plate

Generation is opt-in. Add a provider to a profile, keeping credentials and service addresses in environment variables:

```toml
[generate]
enabled = true
provider = "auto"
preference = ["local:diffusers", "api:openai-compatible"]

[generate.providers."local:diffusers"]
model = "local/image-model"

[generate.providers."api:openai-compatible"]
model = "gpt-image-model"
base_url_env = "MY_IMAGE_API_URL"
api_key_env = "MY_IMAGE_API_KEY"
sizes = ["1024x1024", "1536x1024", "1024x1536"]
fields = ["model", "prompt", "n", "size"]
timeout_s = 120.0
```

Only provider ids explicitly pinned by `provider` or listed in `preference` may use a cloud API or a signed-in CLI.
`send_frames` is false unless a profile explicitly enables it. The key itself is read only from the named environment
variable; it is never stored in the profile, cache metadata, decision record, or command output. Settings under each
`[generate.providers."<id>"]` table apply only to that provider. A provider without a table uses its adapter defaults;
the top-level `generate.timeout_s` remains the fallback timeout for all providers.

Clips, beds and voice lines: `video_clip(prompt, (w, h), seconds, ctx=...)`, `music(style, seconds, ctx=...)` and
`voice(text, voice_description=..., ctx=...)` return the same `GenResult`, with `path = None` and notices when no
provider could make the asset. Their sidecar is `<asset>.json` (`generated: true`, capability, provider, model, prompt,
seed, duration, size and SHA-256), and they are listed in `work/decisions.json` like images.

From Python:

```python
from rushes.generate import image, plate_prompt

prompt = plate_prompt("a workshop at night", "quiet anticipation", ["navy", "amber"])
result = image(prompt, (1280, 720), ctx=ctx, seed=7)
```

`plate_prompt()` makes a no-people, no-text, no-logo cinematic background request. The caller remains responsible for
the plate anchor: place its bright content away from the face or subject cutout that will be composited later.

## B-roll stills for spoken ideas

A sentence about an idea that has no footage (a concept, a process, a feeling) can show a generated still. Name the
words that place it and the picture to make, and ask for a still:

```toml
[generate]
enabled = true

[broll.inserts.compound-growth]
phrases = ["compound growth"]
generate = "a small sapling becoming a tall tree in stages, soft daylight, simple illustration"
generate_as = "still"   # default "clip": a video-clip provider
generate_s = 4.0        # how long the still is held
```

When no file matches the insert, ingest asks for an image from the first provider that draws the prompt (the
deterministic plate and `local:lumen` do not count: neither illustrates the idea), holds it `generate_s` seconds as an
H.264 clip in `work/generate/broll`, and places it like footage, always `screen+cam` so the speaker stays on screen.
`ingest.json` and `broll.json` record it as `generated` (provider, model, prompt, `capability = "image"`, the clip as
`asset` and the image as `image`), the image keeps its usual sidecar, and `work/decisions.json` lists it. With no such
provider, or with `generate.enabled = false`, the insert is left out with a warning and the run is otherwise the same.

## Selection and fallback

`provider = "auto"` tries the profile preference list, then available local providers by quality rank, then the
deterministic `none` provider. A pin such as `local:diffusers`, a manifest-defined `cli:<name>`, or
`api:openai-compatible` tries that provider and then the deterministic fallback. Provider failures become notices and
never fail a run. The fallback is a
seedable gradient/noise plate using profile accent colours, so image capability always returns a usable local asset.

Every provider prompt receives a fixed no-real-person, no-face, no-text, no-logo clause. Callers pass speaker names and
name-card text as `known_names`; Rushes replaces case-insensitive whole-name matches in the topic with `a person` before
building the provider prompt. An explicit likeness request such as `portrait of <known name>` is blocked and falls back
with a notice. Ordinary phrases such as `clock face`, `image of New York City`, and `face of the building` remain valid.
There is no built-in list of people.

CLI topics are treated as untrusted transcript data. Fixed instructions precede a `<topic>...</topic>` data block; the
topic is limited to 900 characters after control characters and literal delimiter strings are removed. CLI providers run
in a fresh empty temporary directory with `workspace-write` and a minimal environment containing only sign-in/runtime
variables (`PATH`, `HOME`, `USER`, locale variables, `TMPDIR`, `XDG_*`, `CODEX_HOME`) plus names explicitly allowed by
the provider manifest. The default CLI command does not select a model; it adds `-m` only when that provider's table sets
`model`.

## Cache and provenance

The cache key includes provider, that provider's model and request settings, prompt, negative prompt, size, seed, and
reference hashes.
With a pipeline context, assets live below `work/generate`; callers can pass `cache_dir` outside a run. A cache hit does
not invoke the provider.

[Drawn scenes](stages/scenes.md#made-pictures-or-icons) with `scenes.style = "paper"` or `"ink"` make a picture of each
thing that Rushes does not draw itself (it draws maps, charts, and most vehicles that travel over a map or are compared by a
number) and keep it beside the recording in
`_rushes/.scene-pictures`.

Every PNG contains a `rushes.generate` text chunk and has a neighboring `.png.json` sidecar. Both identify the provider,
model, prompt, seed or generation id, cache key, native size, whether resizing occurred, and `generated: true`. Asset
paths are relative to the run or cache directory. With a pipeline context, the same provenance is listed in
`work/decisions.json`. A metadata-write failure becomes a result notice rather than being silently ignored.

Rushes marks generated clips, music and voices with a comment (`rushes.generate: clip`, `music` or `voice`).
When it copies a clip into MP4, it keeps the original comment and track languages. It drops the title, owner,
chapters and timecode. If an extra track prevents the copy, Rushes tries again with the first video and audio tracks.

Rushes keeps an MP4 unchanged if it has signed content credentials or an XMP label, or if the copy fails.
Keep its `.json` file with it. Without a Rushes record or mark, a labelled MP4 counts as
[unknown](stages/package.md#generated-media).

Every generated image, including the deterministic fallback, is centre cover-cropped to the requested aspect ratio and
Lanczos-resized to the exact requested dimensions before caching.

## Shader backdrops (LUMEN)

[LUMEN](https://github.com/Leonxlnx/lumenshaders) by Leonxlnx is a generative WebGL2 shader studio whose animations are
perfect loops. Rushes can use it for animated end-card backdrops and for abstract thumbnail plates. It is optional and
nothing of it is in this repository: Rushes downloads the upstream tree at a pinned commit and drives LUMEN's own page.
LUMEN is MIT licensed (copyright Leonxlnx); its licence file stays in the downloaded tree. Thanks to its author.

```bash
pip install 'rushes[cards]' && playwright install chromium   # the headless browser
rushes tools install lumen                                    # upstream at the pinned commit, digest-checked
rushes tools status lumen
```

`rushes tools install lumen` puts the tree in `<user cache>/lumen/lumenshaders@<pin>`. `RUSHES_LUMEN_DIR` moves it, or
`path` in the provider table points at a checkout of your own (its version then goes into the cache key). Installing is
a network use; rendering never is. The page runs in a headless Chromium child process with a deadline, without your
API keys and closed off from the network like a [card](how-to/graphics.md#what-a-card-can-reach), every
request for something outside the LUMEN folder refused (the page asks for web fonts and analytics; the shader needs
neither). `Math.random` is
seeded, so LUMEN's own per-style randomizer picks the same form, texture and motion for the same seed. Without a GPU
Chromium renders through SwiftShader on the CPU, about 0.2 s per 960x540 frame on a laptop-class CPU.

```toml
[graphics]
backdrop = "lumen"           # the end card: a LUMEN loop behind a translucent surface; "plain" (default) = no backdrop

[generate.providers."local:lumen"]
style = "bloom"              # chrome, silk, bloom, aura, rays, halftone, glyphs, reeded or mosaic
seed = 7                     # default: a number from brand_values.name, so one channel keeps one look
render_height = 540          # loop frames are drawn this tall and scaled to the frame
timeout_s = 600
```

- **End cards.** With `graphics.backdrop = "lumen"`, every full-frame card (`end-card/clean`) is composited over one
  whole LUMEN loop period, rendered at the output frame rate and repeated as often as the card lasts (the loop is
  seamless). The card's surface drops to 62% of its opacity so the shader shows while the text still reads. The colours
  come from `brand_values.accent_color` and `outline_color`: both at full strength, their blend, a shade of the second,
  and a deep shade of the blend as the background. The loop is cached in `work/generate/lumen/<key>.mkv` (lossless FFV1) with a `.mkv.json` sidecar. The key
  covers the style, seed, colours, size, rate and LUMEN version. The cue in `work/graphics.json` records `backdrop`
  (provider, version, style, seed, loop length, frames). Boxed cards (the chapter card, lower third) are never given a
  backdrop. Without LUMEN, or if it cannot draw, the card keeps its plain surface and the run gets a `notice` naming
  `rushes tools install lumen`.
- **Plates.** When generation is enabled, `local:lumen` is an `image` provider ranked above the gradient fallback and
  below any provider that follows the prompt. LUMEN draws no subjects, so it ignores the prompt: the request seed and the
  brand colours choose the picture. Pin it with `provider = "local:lumen"` to get shader plates for thumbnails.

## Provider reference

- `none`: always available, deterministic NumPy/Pillow plate.
- `local:lumen`: the LUMEN shader studio (above); available once `rushes tools install lumen` has run and Playwright is
  installed.
- `local:diffusers`: optional `generate-local` extra; imports Diffusers and Torch only when used and selects the best
  detected local device. A `model` named by its address on Hugging Face is downloaded the first time.
- `local:flux2-klein`: the thumbnail scene model, [FLUX.2 \[klein\] 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)
  (Apache-2.0 weights) through Diffusers' `Flux2KleinPipeline`, 4 steps, guidance 1. It needs the `generate-local`
  extra, a CUDA or ROCm GPU with at least 10 GB, 8 GB of system memory with 3 GB free (the two halves of the model go from
  the files to the card one after the other) and the weights on disk. A run never downloads them: fetch them once with
  `hf download black-forest-labs/FLUX.2-klein-4B` (the `hf` command comes with Diffusers), or let
  `rushes tools install best` offer them (about 20 GB) on such a GPU. Until all of these are there it is unavailable and
  says which is missing, in
  `rushes doctor` and in the notices of every image request that tried it. `model` in its provider table may name
  another repository or a local folder with the same pipeline. The thumbnails stage tries it, like every local image
  provider, even while `generate.enabled` is false ([thumbnails](stages/thumbnails.md#staged-scenes)).
- `api:openai-compatible`: posts to `/v1/images/generations`; its base URL and optional key come from environment
  variable names in its provider table. `fields` is an allow-list for request fields, defaulting to `model`, `prompt`,
  `n`, and `size`, so GPT Image requests do not receive DALL-E-only `response_format` or unsupported `seed` and
  `negative_prompt` fields. Unsupported negative-prompt guidance is folded into the prompt as `Avoid: ...`; the seed is
  still recorded in provenance. `sizes` defaults to `1024x1024`, `1536x1024`, and `1024x1536`; Rushes chooses the closest
  aspect ratio, preferring the smallest candidate that covers the requested dimensions. Both `b64_json` and URL replies
  are accepted. Downloads require HTTPS except for loopback HTTP, keep the redirect scheme unchanged, use the provider
  timeout, and are capped at 25 MB. DALL-E-style services can opt into fields such as `response_format` and configure
  their own sizes (for example `1792x1024`).
- `local:wangp`: a [WanGP](https://github.com/deepbeepmeep/WanGP) MCP server the user runs (never bundled: its licence
  forbids embedding in paid products). Image, video-clip, music and voice through WanGP's task templates; `url` (or
  `base_url_env`), optional `templates`, `fps`, `voice`, `api_key_env`, `timeout_s`. Clips are used by
  `broll.inserts.<name>.generate`, beds by `audio.music_generate`. See [how-to/wangp.md](how-to/wangp.md).
- CLI providers: loaded from package manifests in `rushes/data/generate`; the core manifest invokes an installed,
  signed-in headless image-capable CLI and verifies the resulting image.
- `cli:<name>` voice programs: a provider table with `capability = "voice"` and a `command` (below).

## A text-to-speech program

Any program that writes a sound file for a line of text can answer `voice` requests, so voice lines work on a laptop
without a GPU server. Name it in a provider table of your own choosing and list it in `preference`:

```toml
[generate]
enabled = true
preference = ["cli:espeak"]

[generate.providers."cli:espeak"]
capability = "voice"
command = ["espeak-ng", "-v", "en-us", "-w", "{output}", "--", "{text}"]
timeout_s = 60.0
```

`command` is an argument list, never a shell string. `{text}` (the line), `{output}` (the file the program must write),
`{voice}` (the voice description passed to `voice()`, else the table's `voice`) and `{workdir}` are replaced inside one
argument each; the text is never read as a template, so quotes, braces and spaces stay one argument. A text that starts
with `-` is still one argument, but the program may read it as an option: put `--` before `{text}` when the program
accepts it, as above. The program runs in a fresh temporary folder with a minimal environment (`PATH`, `HOME`, `USER`,
locale, `TMPDIR`, `XDG_*`, on Windows the system, temporary and user folders, plus the names in the table's `env`) and is stopped after `timeout_s` (default
`generate.timeout_s`). Rushes converts what it writes to a 48 kHz WAV, caches it per text, voice and settings, and
writes the usual `.wav.json` sidecar (provider, text as `prompt`, licence). A missing program, a non-zero exit, a
timeout or no output file is a notice and no voice line, never a failed run. `rushes doctor` lists the provider with
`voice` and whether its program is on `PATH`.

On Windows, name a program (`.exe`), not a batch file (`.cmd`, `.bat`): Windows would run what follows an `&` in the text
as a command, so Rushes does not start one. To use a Python script, put `python` and the script's path at the start of
`command`.

To narrate a whole screen recording from a script with these lines, see [how-to/voiceover.md](how-to/voiceover.md).

Rushes sends the program only the text and the voice description: no voice sample, no network call of its own. What
the program does is up to it, so choose one that runs offline. A program under the GPL (espeak-ng is GPL-3.0) is
fine here because Rushes runs it as a separate program and never imports or bundles it (CONTRIBUTING.md, Licences).
The GPL covers the program, not the sound it writes; the terms of the voice data or model the program uses may add
conditions, and those apply to the output, so check them before publishing.

- `local:earshot`: optional sound-effect provider ([Sound effects](#sound-effects)).

Run `rushes doctor` to list installed providers, availability, implemented capabilities, and unsupported capabilities.

The OpenAI-compatible adapter has been tested against a local fake server that mimics the documented request rules, not against a paid API.

## Sound effects

The `sfx` stage can generate each sound it places instead of using the starter pack's fixed sounds. A generated sound
is made from a plain-words prompt (`a soft whoosh`, `a soft click`), to an exact length and with a seed. It is as long
as the pack sound, or shorter when it must fit the pause around its event, so it never has to play over a word.

### Install the earshot provider

[earshot](https://github.com/Leonxlnx/earshot) by Leonxlnx renders sound effects from a request in plain words, in
code, on the CPU, with no audio model and no download when a sound is made. Rushes uses it as an optional provider and
contains none of its code. It is installed from its own repository at a pinned release (v1.0.0):

```bash
uv sync --group earshot                    # in a checkout of Rushes
pip install "earshot @ git+https://github.com/Leonxlnx/earshot@v1.0.0"   # next to an installed rushes
```

Install it from GitHub as shown: the PyPI project called `earshot` is an unrelated library, which Rushes detects and
ignores. For the same reason it is a dependency group, not a `rushes[earshot]` extra: PyPI does not accept a package
whose extras point at a git repository. `rushes doctor` lists `local:earshot` as available once it is installed. Its
base install brings NumPy, SciPy, soundfile, soxr and Numba; the first sound takes a few seconds longer while Numba
compiles.

### Profile keys

```toml
[sound]
sfx = "subtle"
sfx_source = "auto"        # auto: an installed local sound provider, else the pack; pack; or "local:earshot"
sfx_character = "calm"     # neutral, calm, crisp or retro

[generate.providers."local:earshot"]
axes = { bright = -0.2 }   # optional: earshot's axes (bright, hard, ring, size, space, width, energy, motion), -1..1
```

`sfx_character` maps to earshot's shared axes: `calm` is softer and darker, `crisp` brighter and harder, `retro`
narrow, dry and a little hard. Values in the provider table's `axes` override single axes of the character.

Without a sound provider installed, `auto` is the same as `pack`: runs are unchanged. A provider failure becomes a log
line and that event keeps its pack sound.

### Exact length, cache and provenance

Rushes asks the provider for the length it needs and then makes the take exactly that long: a longer take keeps the
window around its loudest moment with short fades at the cut edges, a shorter one ends in silence. The sound is mono at
the mix's sample rate. The cache key is the provider, its installed version, the prompt, seed, length, sample rate and
character settings, so a new earshot version makes new sounds. Sounds are cached in `work/generate/sfx/` with a
`.wav.json` sidecar. The sidecar, `work/decisions.json` and the event in `work/sfx.json` record the provider, version,
prompt, seed, length and cache key (`generated`), and `assets` in `work/sfx.json` records the licence.

From Python:

```python
from rushes.generate import sound

result = sound("a soft whoosh", 0.35, ctx=ctx, seed=7, character="calm")
result.path  # None when no sound provider is installed
```

### Credit and licence

earshot is MIT-licensed, copyright its author. Everything it renders belongs to whoever rendered it, free for any use,
commercial too, with no credit required; its learned sounds come from public-domain (CC0) recordings credited in its
repository. See [earshot's licence section](https://github.com/Leonxlnx/earshot#licence). Rushes records the provider
and its version with every generated sound.
