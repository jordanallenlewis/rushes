<a id="set-up-rushes-and-make-your-first-profile"></a>

# Set up Rushes and make your first taste

## Choose your hardware and AI

```bash
rushes setup
```

The terminal offers four steps. Choose hardware and an optional writing service, test them, then add footage.
Enter takes the answer in brackets and `s` skips a step.

In the studio, **Run setup again** opens the guided setup from Settings or Help. Under **Your taste**, choose
**Change** to preview captions, colour and framing on an interview still. Choose a taste already on this
computer or load saved tastes from your account. **Use this taste** keeps new choices in a private copy.
New projects start with these choices. Existing projects keep theirs.

Setup includes Inter, Anton, Instrument Serif and Abril Fatface. Custom font files, logos, intros and outros
stay in your existing taste. Select it by name to keep using those files. Setup cannot import new brand files.

Open **Platform and quality checks** to choose the rules for delivery, enter a title pattern and add tags
separated by commas. Changing the platform leaves the picture size alone until you choose to resize.
These checks never publish your video. The optional picture quality alert uses VMAF where FFmpeg supports it.

Under **Privacy checks**, keep the default stop for review or cut flagged sentences. With RapidOCR installed,
you can also read and blur sensitive text on screen. **Updates & privacy** explains how to
[check a phrase or prepare a manual blur](hide-secrets.md) for a single video. Keep private terms out of shared tastes.

Hardware and writing preferences go in `settings.toml`. The studio keeps setup progress and defaults for new
projects in a separate `settings.setup.json` beside it. A private taste has its own TOML file. Run `rushes setup`
again or open Settings to change the computer’s preferences.

To use another computer, [switch on sharing there](two-computers.md). In Hardware, choose **Add device** and
**Find devices**, or enter `find` at the terminal prompt. Choose a result or type an address and enter the code
shown there. In **Set up Rushes**, open **Computers** and choose **Change**. You can also
[set its address in the environment](../remote-workers.md).

**Test these choices** runs the bundled sample through the first cut on the CPU, using its timed transcript and
built-in rules. The estimate for ten minutes of similar footage covers ingest through cutting. Speech recognition,
effects and finishing can add time. Rushes times a separate short 1080p encode to estimate export time.
The sample stays on this computer. The check also asks paired devices whether they are available.

## Install first-choice tools

On the studio’s Hardware screen, review the download sizes and licences and choose **Install first-choice tools**.
In **Set up Rushes**, review **Speech & writing** and **Extras**. The studio also selects
[compatible plugins](plugins.md) for new projects. Untick any you want to skip.
In the terminal, `rushes setup` offers first-choice tools during the check step. Press Enter to skip installation.
Use `rushes plugins list` to check plugins separately.

Run `rushes tools status best` for the offline list. Run `rushes tools install best` to see it and confirm once,
or add `--yes` for an unattended install. Rushes skips ready tools, tries the remaining downloads even if one
fails, and names any failures. Run the same command to retry. Sizes marked with ~ are estimates.

The list includes [DeepFilterNet](../stages/audio.md#installing-deepfilternet), the graphics engines, earshot,
ffmpeg-normalize and the BiRefNet weights for this computer. The FLUX.2 Klein scene model needs a CUDA or ROCm
GPU with at least 10 GB of memory. The desktop app uses its bundled uv to install Python packages in its private environment.
For earshot and a first install of Cinetic, install Git and restart Rushes to see them in the list. [WanGP](wangp.md) needs a running server and is listed separately with its guide.

<a id="make-a-profile"></a>

## Make a taste

A taste records the choices that should stay the same from video to video: font and accent colour, captions, camera
overlay, voice track, room ambience, pacing, and optional intro or outro clips. The guided builder writes only the
settings that differ from a built-in taste, so later Rushes defaults still flow through.

In the studio, choose **Taste Library** and **New taste**. Answer the questions and choose **Save taste as…**.
To start from an existing taste, select one under **Built in** and choose **Duplicate taste**.

## Answer the questions

You can use the terminal too.

```bash
rushes taste new --ask
```

Each prompt shows its default. The finished taste is saved under `~/.config/rushes/profiles/` with mode `0600`, then
can be used by name:

```bash
rushes run ~/Videos/takes/my-take --taste my-channel
```

The camera corner can be `auto`, `left`, or `right`. `auto` is normally best for a screen tutorial: Rushes puts the
camera in the calmer bottom corner of the whole take, and moves it only when that corner stays busy for 20 seconds or
more. A fixed side always keeps the chosen corner.

For a repeatable or non-interactive setup, put the answers in a JSON object:

```json
{
  "name": "My Channel",
  "base_profile": "talking-head",
  "brand_font_family": "Inter",
  "brand_font_file": "",
  "accent_colour": "#ff8800",
  "caption_position": "bottom",
  "caption_style": "clean",
  "caption_highlight": "spoken",
  "camoverlay_style": "rounded",
  "camoverlay_corner": "auto",
  "audio_track": "auto",
  "ambience": true,
  "pacing": "natural",
  "intro": "",
  "outro": ""
}
```

Then run:

```bash
rushes taste new --answers answers.json
```

Pass `--dir <folder>` to choose another destination. The original command remains available for a small taste you
want to edit by hand: `rushes taste new my-channel --extends talking-head`.

## Start from a reference video

Rushes can inspect a local video with ffprobe:

```bash
rushes taste suggest reference.mp4
```

The JSON proposes the titled voice track, output frame rate and resolution. If it finds an existing
`analysis.json` beside the video or under a sibling `_rushes/<profile>/work/` folder, it also proposes the camera side
from the median detected face position. Every proposal includes a confidence and a reason.

In this form the command never creates or changes a taste ([with `--look --as`](copy-a-look.md) it makes one). Copy the proposals you want into `answers.json`, review them, and run
`taste new --answers` to confirm them. It makes no network request and uses no new model.

<a id="share-a-profile"></a>

## Share a taste

Run `rushes taste export my-channel` and send the two files it writes: `my-channel.rushes-profile.toml` and
`my-channel@1.lock.json`. The recipient puts them in one folder and runs
`rushes taste import my-channel.rushes-profile.toml`.

The taste holds only settings that shape the look. Export lists what stays on your computer, such as your logo, your
texts, AI services and programs. If import names a setting that does not belong in a shared taste, ask the sender for a
fresh export. The rules are in [shared tastes](../reference/shared-styles.md).

## Browser API

The local `rushes serve` API exposes the same flow for the studio:

- `GET /api/profile/questions` returns the question schema.
- `POST /api/profile/draft` with `{"answers": {...}}` returns a TOML preview and validation errors without writing.
- `POST /api/profile/save` saves a valid draft. It refuses an existing name unless the body also has
  `"overwrite": true`.

These routes use the same session token, Host and Origin checks as every other serve route. Taste answers never hold
or read credentials.

## Adjust captions

The builder starts with one line and colours each word during speech. For two rows set `lines = 2` under
`[captions]`. Set `highlight = "none"` for plain text or `highlight = "keywords"` with `accent_words` or
`accent_numbers` for selected terms. Cards and lower thirds require [explicit graphics settings](graphics.md).
