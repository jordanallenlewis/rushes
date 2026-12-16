# Media generation

Rushes has a vendor-neutral generation layer. Stages ask for a capability; profiles choose which installed provider may
answer. It implements `image` and `sfx` (sound effects). The declared `image-edit`, `image-transparent`, `video-clip`,
`music`, and `voice` capabilities are currently unsupported.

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

From Python:

```python
from rushes.generate import image, plate_prompt

prompt = plate_prompt("a workshop at night", "quiet anticipation", ["navy", "amber"])
result = image(prompt, (1280, 720), ctx=ctx, seed=7)
```

`plate_prompt()` makes a no-people, no-text, no-logo cinematic background request. The caller remains responsible for
the plate anchor: place its bright content away from the face or subject cutout that will be composited later.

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
topic is limited to 300 characters after control characters and literal delimiter strings are removed. CLI providers run
in a fresh empty temporary directory with `workspace-write` and a minimal environment containing only sign-in/runtime
variables (`PATH`, `HOME`, `USER`, locale variables, `TMPDIR`, `XDG_*`, `CODEX_HOME`) plus names explicitly allowed by
the provider manifest. The default CLI command does not select a model; it adds `-m` only when that provider's table sets
`model`.

## Cache and provenance

The cache key includes provider, that provider's model and request settings, prompt, negative prompt, size, seed, and
reference hashes.
With a pipeline context, assets live below `work/generate`; callers can pass `cache_dir` outside a run. A cache hit does
not invoke the provider.

Every PNG contains a `rushes.generate` text chunk and has a neighboring `.png.json` sidecar. Both identify the provider,
model, prompt, seed or generation id, cache key, native size, whether resizing occurred, and `generated: true`. Asset
paths are relative to the run or cache directory. With a pipeline context, the same provenance is listed in
`work/decisions.json`. A metadata-write failure becomes a result notice rather than being silently ignored.

Every provider result, including the deterministic fallback, is centre cover-cropped to the requested aspect ratio and
Lanczos-resized to the exact requested dimensions before caching.

## Provider reference

- `none`: always available, deterministic NumPy/Pillow plate.
- `local:diffusers`: optional `generate-local` extra; imports Diffusers and Torch only when used and selects the best
  detected local device.
- `api:openai-compatible`: posts to `/v1/images/generations`; its base URL and optional key come from environment
  variable names in its provider table. `fields` is an allow-list for request fields, defaulting to `model`, `prompt`,
  `n`, and `size`, so GPT Image requests do not receive DALL-E-only `response_format` or unsupported `seed` and
  `negative_prompt` fields. Unsupported negative-prompt guidance is folded into the prompt as `Avoid: ...`; the seed is
  still recorded in provenance. `sizes` defaults to `1024x1024`, `1536x1024`, and `1024x1536`; Rushes chooses the closest
  aspect ratio, preferring the smallest candidate that covers the requested dimensions. Both `b64_json` and URL replies
  are accepted. Downloads require HTTPS except for loopback HTTP, keep the redirect scheme unchanged, use the provider
  timeout, and are capped at 25 MB. DALL-E-style services can opt into fields such as `response_format` and configure
  their own sizes (for example `1792x1024`).
- CLI providers: loaded from package manifests in `rushes/data/generate`; the core manifest invokes an installed,
  signed-in headless image-capable CLI and verifies the resulting image.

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
