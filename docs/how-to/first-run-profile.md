# Set up Rushes and make your first profile

## Choose your hardware and AI

```bash
rushes setup
```

Four short steps, the same ones as **Set up Rushes** in the menu of the studio's project list: the hardware Rushes may use, the AI service (or
none), a short test that says what ran where, and how to add your footage. Enter takes the answer in brackets and `s`
skips a step. None of it is needed before your first video: Rushes then uses what it finds and edits without further questions.

The choices go to `~/.config/rushes/settings.toml` as profile keys. Run `rushes setup` again, or open Settings in the
studio, to change them.

To use another computer, [switch on sharing there](two-computers.md). In Hardware, choose **Add device** and
**Find devices**, or enter `find` at the terminal prompt. Choose a result or type an address and enter the code
shown there. In **Set up Rushes**, **Use another computer too** in the hardware step opens the same choice. You can also
[set its address in the environment](../remote-workers.md).

**Test these choices** runs the bundled sample through the first cut on the CPU, using its timed transcript and
built-in rules. The estimate for ten minutes of similar footage covers ingest through cutting. Speech recognition,
effects and finishing can add time. Rushes times a separate short 1080p encode to estimate export time.
The sample stays on this computer. The check also asks paired devices whether they are available.

## Choose a service for one profile

In **Profiles**, open the profile and choose **Services for this profile** in the inspector. For a built-in
profile, give the copy a name and save it first. You can also open **Services** on a saved profile.

If Rushes finds other profiles that use this file’s service settings, it leaves the file alone.
Choose **Save a copy** on the **Services** tab and give it a new name. The copy follows changes
to the original style. Services stay off until you choose one for the copy.

Profiles in other project folders keep the service settings they inherited, even when the studio
cannot see those folders. If your profile has the same name as a built-in format, the studio opens
your file.

Choose a service or turn services off. Rushes saves your choice right away. Choosing one service replaces
the job choices for that profile and turns off sharing pictures. The storyboard and answers to your questions
use the service you chose. Every project using that profile gets the same choice, so use a separate profile
for private recordings.

**Use inherited settings** removes the choice from the file. The profile then follows its base and the
defaults in **Settings**. Those defaults apply to all profiles without their own choice.

## Install first-choice tools

On the studio’s Hardware screen, review the download sizes and licences and choose **Install first-choice tools**.
In **Set up Rushes** they are under **Tools on this computer** in the hardware step. The desktop app uses the same screen.
In the terminal, `rushes setup` offers the same downloads during the check step. Press Enter to skip installation.

Run `rushes tools status best` for the offline list. Run `rushes tools install best` to see it and confirm once,
or add `--yes` for an unattended install. Rushes skips ready tools, tries the remaining downloads even if one
fails, and names any failures. Run the same command to retry. Sizes marked with ~ are estimates.

The list includes [DeepFilterNet](../stages/audio.md#installing-deepfilternet), the graphics engines, earshot,
ffmpeg-normalize and the BiRefNet weights for this computer. The FLUX.2 Klein scene model needs a CUDA or ROCm
GPU with at least 10 GB of memory. The desktop app uses its bundled uv to install Python packages in its private environment.
For earshot and a first install of Cinetic, install Git and restart Rushes to see them in the list. [WanGP](wangp.md) needs a running server and is listed separately with its guide.

## Make a profile

A profile records the choices that should stay the same from video to video: font and accent colour, captions, camera
overlay, voice track, room ambience, pacing, and optional intro or outro clips. The guided builder writes only the
settings that differ from a built-in profile, so later Rushes defaults still flow through.

## Answer the questions

Run:

```bash
rushes profile new --ask
```

Each prompt shows its default. The finished profile is saved under `~/.config/rushes/profiles/` with mode `0644`, then
can be used by name:

```bash
rushes run ~/Videos/takes/my-take --profile my-channel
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
rushes profile new --answers answers.json
```

Pass `--dir <folder>` to choose another destination. The original command remains available for a small profile you
want to edit by hand: `rushes profile new my-channel --extends talking-head`.

## Start from a reference video

Rushes can inspect a local video with ffprobe:

```bash
rushes profile suggest reference.mp4
```

The JSON proposes the titled voice track, output frame rate and resolution. If it finds an existing
`analysis.json` beside the video or under a sibling `_rushes/<profile>/work/` folder, it also proposes the camera side
from the median detected face position. Every proposal includes a confidence and a reason.

In this form the command never creates or changes a profile ([with `--look --as`](copy-a-look.md) it makes one). Copy the proposals you want into `answers.json`, review them, and run
`profile new --answers` to confirm them. It makes no network request and uses no new model.

## Share a profile

Run `rushes profile export my-channel` and send the two files it writes: `my-channel.rushes-profile.toml` and
`my-channel@1.lock.json`. The recipient puts them in one folder and runs
`rushes profile import my-channel.rushes-profile.toml`.

The style holds only settings that shape the look. Export lists what stays on your computer, such as your logo, your
texts, AI services and programs. If import names a setting that does not belong in a shared style, ask the sender for a
fresh export. The rules are in [shared styles](../reference/shared-styles.md).

## Browser API

The local `rushes serve` API exposes the same flow for the studio:

- `GET /api/profile/questions` returns the question schema.
- `POST /api/profile/draft` with `{"answers": {...}}` returns a TOML preview and validation errors without writing.
- `POST /api/profile/save` saves a valid draft. It refuses an existing name unless the body also has
  `"overwrite": true`.
- The same route accepts `{"name": "Public show", "extends": "show"}` to create a profile beside
  the original with services off. This never replaces an existing profile.

These routes use the same session token, Host and Origin checks as every other serve route. Profile answers never hold
or read credentials.

## Adjust captions

The builder starts with one line and colours each word during speech. For two rows set `lines = 2` under
`[captions]`. Set `highlight = "none"` for plain text or `highlight = "keywords"` with `accent_words` or
`accent_numbers` for selected terms. Cards and lower thirds require [explicit graphics settings](graphics.md).
