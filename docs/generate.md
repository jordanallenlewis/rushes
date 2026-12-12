# Media generation

Rushes has a vendor-neutral generation layer. Stages ask for a capability; profiles choose which installed provider may
answer. The core slice implements `image`. The declared `image-edit`, `image-transparent`, `video-clip`, `music`, and
`voice` capabilities are currently unsupported.

## Generate an image plate

Generation is opt-in. Add a provider to a profile, keeping credentials and service addresses in environment variables:

```toml
[generate]
enabled = true
provider = "auto"
preference = ["local:diffusers", "api:openai-compatible"]
model = "an-image-model"
base_url_env = "MY_IMAGE_API_URL"
api_key_env = "MY_IMAGE_API_KEY"
```

Only provider ids explicitly pinned by `provider` or listed in `preference` may use a cloud API or a signed-in CLI.
`send_frames` is false unless a profile explicitly enables it. The key itself is read only from the named environment
variable; it is never stored in the profile, cache metadata, decision record, or command output.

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

Generation rejects requests for a person's face or a named real person before any provider runs. Every provider prompt
also receives a fixed no-real-person, no-face, no-text, no-logo clause.

## Cache and provenance

The cache key includes provider, model, prompt, negative prompt, size, seed, reference hashes, and generation settings.
With a pipeline context, assets live below `work/generate`; callers can pass `cache_dir` outside a run. A cache hit does
not invoke the provider.

Every PNG contains a `rushes.generate` text chunk and has a neighboring `.png.json` sidecar. Both identify the provider,
model, prompt, seed or generation id, cache key, and `generated: true`. With a pipeline context, the same provenance is
listed in `work/decisions.json`.

## Provider reference

- `none`: always available, deterministic NumPy/Pillow plate.
- `local:diffusers`: optional `generate-local` extra; imports Diffusers and Torch only when used and selects the best
  detected local device.
- `api:openai-compatible`: posts to `/v1/images/generations`; its base URL and optional key come from environment
  variable names in the profile.
- CLI providers: loaded from package manifests in `rushes/data/generate`; the core manifest invokes an installed,
  signed-in headless image-capable CLI and verifies the resulting image.

Run `rushes doctor` to list installed providers, availability, implemented capabilities, and unsupported capabilities.
