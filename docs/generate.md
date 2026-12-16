# Media generation

Rushes has a vendor-neutral generation layer. Stages ask for a capability; profiles choose which installed provider may
answer. Implemented: `image` (every provider, with a deterministic fallback), and `video-clip`, `music` and `voice`
through providers that have them (today `local:wangp`, see [how-to/wangp.md](how-to/wangp.md)). These three have no
deterministic fallback: when no provider can make the asset, the caller leaves it out and the run goes on unchanged.
`image-edit` and `image-transparent` are declared but not implemented yet.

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
seed, duration), and they are listed in `work/decisions.json` like images.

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
- `local:wangp`: a [WanGP](https://github.com/deepbeepmeep/WanGP) MCP server the user runs (never bundled: its licence
  forbids embedding in paid products). Image, video-clip, music and voice through WanGP's task templates; `url` (or
  `base_url_env`), optional `templates`, `fps`, `voice`, `api_key_env`, `timeout_s`. Clips are used by
  `broll.inserts.<name>.generate`, beds by `audio.music_generate`. See [how-to/wangp.md](how-to/wangp.md).
- CLI providers: loaded from package manifests in `rushes/data/generate`; the core manifest invokes an installed,
  signed-in headless image-capable CLI and verifies the resulting image.

Run `rushes doctor` to list installed providers, availability, implemented capabilities, and unsupported capabilities.

The OpenAI-compatible adapter has been tested against a local fake server that mimics the documented request rules, not against a paid API.
