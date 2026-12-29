# Generate B-roll, music and voice with your own WanGP

[WanGP](https://github.com/deepbeepmeep/WanGP) runs open generation models (video: LTX-2, Wan 2.2, MiniMax H3; images:
Qwen Image, FLUX; music: ACE-Step; speech: Qwen3 TTS and others) on one consumer GPU and serves them over MCP. If you run
WanGP yourself, on this computer or another one on your network, Rushes can ask it for:

- a short **B-roll clip** for an insert that has no footage (`broll.inserts.<name>.generate`),
- an instrumental **music bed** under the voice (`audio.music_generate`),
- **stills** for thumbnail plates (the `image` capability of [generate](../generate.md)),
- a **voice line** in a described synthetic voice (Python API `rushes.generate.voice`; no voice cloning).

Everything is optional. Without a reachable WanGP the run is the run you would get without asking: the insert is left
out with a warning, there is no generated bed, and thumbnails use the next provider.

## 1. Install and start WanGP yourself

Rushes never installs, bundles or redistributes WanGP. Follow its README (one-click scripts, Pinokio, WanGP Manager or a
manual venv with the CUDA build of PyTorch that matches your driver). Then start its headless MCP server:

```bash
python wgp.py --mcp --mcp-transport streamable-http --mcp-host 127.0.0.1 --mcp-port 8000 --mcp-async
```

`--mcp-async` lets Rushes submit a job and poll it, so a long video generation never sits on one HTTP request. To serve
another computer on your LAN, bind `--mcp-host` to that interface and allow only that computer in your firewall (or use
WanGP's own OAuth, see its `docs/AUTHENTICATION.md`). Do not expose it to the internet.

The first generation of each model downloads its weights (tens of GB for the video models) into WanGP's folders.

<a id="2-point-a-profile-at-it"></a>

## 2. Point a taste at it

```toml
[generate]
enabled = true
provider = "auto"                     # or "local:wangp" to use only WanGP

[generate.providers."local:wangp"]
url = "http://127.0.0.1:8000"         # WanGP's MCP server (the /mcp suffix is optional); or base_url_env = "WANGP_URL"
timeout_s = 1800.0                    # one asset end to end (probe, job, download), including a cold model load
# api_key_env = "WANGP_TOKEN"         # sent as a bearer token, for a proxy in front of WanGP
# fps = 24.0                          # the video model's own frame rate (see "Frame rate" below)
# voice = "A calm, neutral adult narrator voice, medium pace."

# Optional: another WanGP template per capability (names as WanGP lists them). Unset = the templates tested on a
# 16 GB card: image "Qwen Image 2.1 Turbo 8 Steps", video-clip "LTX-2 2.5 Distilled",
# music "ACE-Step 1.5 Turbo LM 1.7B", voice "Qwen3 1.7B". A template WanGP has not used yet downloads its model first.
# [generate.providers."local:wangp".templates]
# video-clip = "LTX-2 2.5 Distilled"

[broll.inserts.forest]
generate = "Slow aerial drift over a misty pine forest at sunrise, soft golden light, calm nature B-roll"
generate_s = 5.0                      # clip length; a longer span holds, slows or loops it (broll overrun)
phrases = ["the forest"]

[audio]
music_generate = "Calm ambient electronic instrumental, warm synth pads, soft bass, steady 90 BPM, no vocals"
music_generate_s = 60.0               # loops under a longer video
```

`rushes doctor` lists `local:wangp` with its capabilities once a URL is set. From Python,
`rushes.generate.wangp.probe({"url": ...})` returns which of image, video-clip, music and voice that WanGP offers.


**Frame rate.** Most video models draw 24 pictures per second. In a video at 30 every fourth of them would be shown twice,
and a slow move stutters. So Rushes asks for enough pictures to last `generate_s` seconds and plays them at a rate that
fits: 24 in a video at 30 plays 1.25 times as fast. No picture is repeated unevenly, left out or made up. `ingest.json` notes the rates
beside the clip (`broll.<name>.generated.rate`).

## What Rushes sends and keeps

| Capability | WanGP task | Sent |
|---|---|---|
| video-clip | `gen_video` | the prompt, a fixed negative prompt (no text, logos, real people's likeness), a 720p-class resolution in your output's aspect ratio, a frame count, the seed |
| image | `gen_image` | the prompt, the same negative prompt, a resolution of about 1.4 megapixels (Rushes resizes to the exact size) |
| music | `gen_song` | `[Instrumental]` as lyrics, your style as the caption, the length |
| voice | `gen_speech_from_description` | the words and a voice description; never a voice sample |

No frames of your footage are sent. Prompts that ask for a known person's likeness are refused before anything is sent.

Each result is checked (decodable, the right kind of stream), cached under `work/generate/local-wangp/` by prompt,
settings and seed (a re-run does not generate again), and labelled as generated: a `.json` sidecar, a
`work/decisions.json` entry, `generated` on the insert in `ingest.json` and on each span in `broll.json`, and
`generated_music` in `audio.json`. The file also carries a note inside that says so. `rushes publish` marks a video with a
generated clip, picture or voice as containing generated media. With generated music it stops and asks you, because video
sites do not agree on it ([generated media](../stages/package.md#generated-media)).

**Generated media never replaces the speaker.** A generated insert always uses `layout = "screen+cam"`, so your own
camera stays on screen in its card while the clip plays, and its kind defaults to `footage`. Rushes does not generate a
presenter, a face or a voice clone.

## Licence

WanGP is under the WanGP Community License 2.0: free to use, including by companies, but it may not be embedded in a
paid product or offered as paid hosted access. That is why Rushes only talks to a WanGP you installed and run, and never
ships it. Each model WanGP runs has its own licence and terms for its outputs; check them before you publish generated
media. Using them is your responsibility.

## Troubleshooting

- `local:wangp failed: ... not reachable`: WanGP is not running, or the URL or firewall is wrong. Rushes stops asking
  that URL for five minutes, then tries again.
- `did not finish within ...s; cancelled`: raise `timeout_s`; the first run of a video model also downloads it.
- `ended error: ... out of memory`: pick a lighter template, or a smaller memory profile in WanGP's configuration.
