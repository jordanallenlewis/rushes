<p align="center">
  <a href="https://rushes.cloud"><img src="docs/assets/readme/banner.webp" width="100%"
    alt="Film clips circle a black hole. Meet Rushes, free and open source, an AI video editor."></a>
</p>

<h1 align="center">Rushes</h1>

<p align="center">Harness the power of open source AI tools to automate your video editing work.<br>
Free, forever. It runs on your own computer, with no account.</p>

<p align="center">
  <b><a href="https://github.com/jordanallenlewis/rushes/releases/latest">Download the desktop app</a></b> ·
  <a href="https://rushes.cloud/#film">Hear the cuts</a> ·
  <a href="docs/desktop.md#install">Install guide</a><br>
  <sub>Free · Beta · Apache 2.0 · Windows 10 or 11, Linux and Macs with Apple silicon (macOS 15 or later)</sub>
</p>

<p align="center">
  <a href="https://pypi.org/project/rushes/"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/pypi/rushes.svg?variant=outline&amp;size=xs&amp;mode=dark"><img alt="PyPI version" src="https://shieldcn.dev/pypi/rushes.svg?variant=outline&amp;size=xs&amp;mode=light"></picture></a>
  <a href="docs/how-to/install.md"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/python-3.11%2B.svg?variant=outline&amp;size=xs&amp;mode=dark&amp;logo=python"><img alt="Python 3.11 or newer" src="https://shieldcn.dev/badge/python-3.11%2B.svg?variant=outline&amp;size=xs&amp;mode=light&amp;logo=python"></picture></a>
  <a href="LICENSE"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/license-Apache--2.0.svg?variant=outline&amp;size=xs&amp;mode=dark"><img alt="License: Apache-2.0" src="https://shieldcn.dev/badge/license-Apache--2.0.svg?variant=outline&amp;size=xs&amp;mode=light"></picture></a>
  <a href="https://github.com/jordanallenlewis/rushes/labels/good%20first%20issue"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/good%20first%20issues-open.svg?variant=outline&amp;size=xs&amp;mode=dark&amp;logo=github"><img alt="Good first issues" src="https://shieldcn.dev/badge/good%20first%20issues-open.svg?variant=outline&amp;size=xs&amp;mode=light&amp;logo=github"></picture></a>
  <a href="ROADMAP.md"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/status-beta-8b8b95.svg?variant=outline&amp;size=xs&amp;mode=dark"><img alt="Status: beta" src="https://shieldcn.dev/badge/status-beta-8b8b95.svg?variant=outline&amp;size=xs&amp;mode=light"></picture></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="https://rushes.cloud/discord">Discord</a> ·
  <a href="https://github.com/jordanallenlewis/rushes/discussions">Discussions</a> ·
  <a href="https://rushes.cloud">Website</a>
</p>

<p align="center">
  <img src="docs/assets/readme/made.webp" width="100%"
    alt="First the plain interview with the words “What you filmed”. Then “What you get back”, the edit Rushes made of it: the speaker in front of the night side of the Earth, captions that light up word by word and a temperature chart.">
</p>

Give Rushes an interview, a talk to camera, a screen recording, a vlog or a podcast. It detects the language
of each recording, adds captions, zooms, B-roll, graphics and sound, checks the result, and hands you a finished
video with Shorts and thumbnails. For English speech it can also cut silences, retakes and filler words.

- **[Set up Rushes](docs/how-to/gui.md#set-up-rushes)** in one press or compare three tastes on the same interview.
  Play the finished edit offline, then drop in your own recording. You can skip setup and return from Help.
- **You steer, or it runs by itself.** Every cut has a reason you can read. Change any decision and only what changed is
  made again.
- **Your footage stays with you.** Rushes works on your own computer, with or without a graphics card. Download the
  models once, then edit offline.
- **Bring the AI you like, or none.** Use local models, an API, or a program you already sign in to, such as Claude Code
  or Codex. The edit also works without one.
- **Checked before it is called done:** sound level, sync, leftover pauses, captions, and passwords or keys that show on
  screen.

<a id="quick-start-60-seconds"></a>

## Quick start

The [desktop app](docs/desktop.md#install) needs no terminal and no Python. For the command line you need Python 3.11 or newer, [FFmpeg](https://ffmpeg.org/download.html) and [pipx](https://pipx.pypa.io/).

```bash
pipx install "rushes[asr,align,face,serve]"
rushes models fetch --core      # about 400 MB, once; the first run also fetches the speech model
rushes serve --open             # the studio, in your browser
```

Rather use the command line? `rushes run ./my-footage --taste talking-head` does the whole edit.

No footage at hand? **Open the example** in the studio downloads a 33-second [NASA interview](examples/example-interview/MANIFEST.md)
about Venus and Jupiter. If the download fails, Rushes opens the built-in recording from the
[first video tutorial](docs/tutorials/first-video.md).

## Install

[Linux, Windows and macOS, step by step](docs/how-to/install.md), with the container, optional parts,
`rushes doctor` checks and [troubleshooting](docs/how-to/install.md#troubleshooting).

The [**desktop app**](docs/desktop.md) for Windows, Linux and Macs with Apple silicon opens the studio before optional
downloads. In **Hardware**, you can install NVIDIA support while you edit on the processor. Rushes switches over
between edits.

[Compare the command line, studio, desktop app and agent skill](docs/explanation/surfaces.md).

If Rushes saved you an edit, a star helps others find it.

## What it does

**It makes a plan first.** Say what you want. You see every scene before anything is rendered. Move one, change one, then say go.

<p align="center"><img src="docs/assets/readme/plan.webp" width="100%"
  alt="“Tell it what you want.” Five loose clips hang on a tangled line above the Earth. The line pulls straight and becomes a plan: opening, question, proof, stakes and ending. “Change whatever you like.” The proof moves to the front."></p>

**It cuts the filler.** For English speech, “um”, “uh”, false starts and long pauses go. Every cut has a reason you can read and undo.

<p align="center"><img src="docs/assets/readme/um.webp" width="100%"
  alt="The sentence “Today um we uh fly to like the Moon” loses its filler words until “Today we fly to the Moon” is left. Then one word: “Gone”."></p>

**It adds captions, charts and B-roll.** Each word lights up as it is spoken, and pictures arrive on the words they belong to.

<p align="center"><img src="docs/assets/readme/captions.webp" width="100%"
  alt="Three moments of one edit slide past: captions under the speaker, a temperature chart from 1880 to 2023, and a picture from the space station."></p>

**It cuts out the background.** Blur the room or leave it behind. No green screen needed.

<p align="center"><img src="docs/assets/readme/background.webp" width="100%"
  alt="A man talks in his office. The room disappears and he goes on talking in front of a blue moon. “No green screen.”"></p>

**You are in the pilot’s seat.** Let it do as much or as little as you like. Switch parts on and off, choose the tools, and give it your taste.

<p align="center"><img src="docs/assets/readme/seat.webp" width="100%"
  alt="A gloved hand works the controls of a spacecraft: switches for captions, charts and B-roll, then a dial marked Taste. Then the pilot looks out at the Earth and smiles."></p>

**It runs on your computers.** One is enough. Pair a few and they share the heavy work. Nothing has to be uploaded.

<p align="center"><img src="docs/assets/readme/computers.webp" width="100%"
  alt="A laptop, a desktop and an old gaming PC on the night side of the Earth send pieces of a picture up until the video is complete. “Pair up, split the work.”"></p>

**It is built on the work of others.** Rushes brings more than a dozen [open source tools](docs/components/README.md) together and picks the one that fits.

<p align="center"><img src="docs/assets/readme/tools.webp" width="100%"
  alt="Logos of FFmpeg, Hugging Face, Ollama, HyperFrames, Cinetic, PyTorch, Bloodshot, OpenCV, llama.cpp and MediaPipe circle the words “Brilliant tools from the open source community”."></p>

### Everything it does

| Part | What Rushes does |
|---|---|
| **Storyboard** | See the video as a sketch, show the real pages you name, find free footage with its source and terms, and change it before anything is rendered |
| **Cut** | Keep or cut any sentence. Automatic speech cuts work in English |
| **Sound** | A cleaner voice, even loudness, music and effects |
| **Captions** | Check the language at first preview. Get [captions in English and 13 other languages](docs/how-to/languages.md), plus SRT and VTT files |
| **Picture** | Background blur, [Best edge](docs/stages/matte.md#best-edge) for speaker cut-outs, gentle skin evening, camera moves that follow what is said |
| **B-roll and graphics** | Pictures and cards that arrive on the words they belong to |
| **Your numbers** | [Charts and maps from a table](docs/stages/data-pictures.md), drawn on the words that talk about them |
| **Plugins for a scene** | [Cinetic, HyperFrames and Bloodshot](docs/how-to/plugins.md) draw titles, moving words and 3D scenes. The storyboard asks before it uses one, and approved videos keep the versions you chose |
| **Shorts and packaging** | Upright clips, thumbnails, a title, a description and chapters |
| **[Taste Library](docs/profiles.md)** | Choose a taste for talking head, tutorial, vlog, podcast, gameplay and more, or [make your own](docs/how-to/house-style.md). [Sign in](docs/how-to/account.md) to find website saves and published tastes. Type `#` in [Agent](docs/how-to/agent-panel.md#ask-or-request-a-change) to choose a taste for one request |
| **Your editor** | Export from the studio or command line to [DaVinci Resolve, Premiere Pro, Final Cut Pro or Kdenlive](docs/how-to/nle-export.md) |
| **Your devices** | [Pair your computers](docs/how-to/two-computers.md) and they share the heavy work |
| **Local models** | [Compare suggestions](docs/models.md#local-models) or [search Hugging Face](docs/models.md#find-more-on-hugging-face). Install and test models here or on a paired computer, then choose which ones edit your video. |
| **Undo** | Every change is in the history. Take back an older one and keep the later ones |
| **Your AI agent** | [Let an agent drive it](docs/agents.md), or connect one [over MCP](docs/how-to/mcp.md) |

Want the details? [How it works](docs/architecture.md) · [every stage and its tools](docs/stages/README.md) ·
[optional add-ons](docs/how-to/add-ons.md)

## Example

<p align="center">
  <img src="docs/assets/demo/before-after.webp" width="800"
    alt="Two versions of an interview play side by side. On the left, blue labels mark each “uh” in the waveform. On the right, the waveform is shorter. Captions light up word by word over the speaker, Venus and Jupiter."><br>
  <sub>The original sentence on the left lasts 5.93 seconds. Cutting “uh” three times and trimming the pauses leaves 4.51 seconds on the right.<br>
  NASA interview · Venus by NASA/JPL · <a href="docs/assets/demo/MANIFEST.md#sources">Jupiter by Kevin M. Gill (CC BY), NASA/JPL-Caltech/SwRI/MSSS</a></sub>
</p>

The comparison illustrates the cuts. [Try Rushes on another answer from the interview](docs/how-to/reproduce-examples.md#edit-a-nasa-interview).

## FAQ

**Do I need a graphics card?** No. One makes the picture steps much faster ([hardware](docs/hardware.md)).

**Does my footage leave my computer?** Only if you connect something that needs it, such as an online AI service.
[Every case is listed](SECURITY.md#what-can-use-the-network). Rushes itself sends no usage data.

**Do I need an AI model or an API key?** No. If you want AI suggestions, use a local model, an API or a program you are
already signed in to ([models](docs/models.md)). You can [edit the storyboard in words](docs/how-to/agent-panel.md#change-the-storyboard-in-words)
without a model. Try “Open with part 3 and leave out part 2.”

**Why not just ask Claude or ChatGPT to edit my video?** You can, and it will write you commands to run. Rushes is the
rest of the job: it listens to and looks at the recording itself, shows a storyboard and a player, gives a reason for
every cut, lets you undo any one of them without starting again, keeps your taste for the next video, and checks the
result. A chat can also [drive Rushes](docs/how-to/mcp.md).

**Can I edit by hand afterwards?** Yes. In [Review](docs/how-to/gui.md#play-and-change-the-edit-before-it-is-made),
compare camera and caption looks on your recording. Remove a word to see the new length and listen to the join.
You can also finish in [your own editor](docs/how-to/nle-export.md).

**How is it different from other editors?** [An honest comparison](docs/explanation/comparison.md).

<p align="center">
  <a href="https://rushes.cloud/discord"><img src="docs/assets/readme/community.webp" width="100%"
    alt="Show what you made. Help build what comes next. Join us on Discord."></a>
</p>

## Contributing

A taste for the kind of video you make, a graphics template, a fix, a docs page: small and concrete is welcome. Start
with a [good first issue](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3A%22good+first+issue%22)
and the [contributing guide](CONTRIBUTING.md). Ask for help or show
an edit on [Discord](https://rushes.cloud/discord); questions and ideas others should find later go to
[Discussions](https://github.com/jordanallenlewis/rushes/discussions/322).

## Contributors

Thanks to everyone who has made Rushes better.

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="20%"><a href="https://github.com/jordanallenlewis"><img src="https://github.com/jordanallenlewis.png?size=100" width="100px;" alt="jordanallenlewis"/><br /><sub><b>Jordan Allen Lewis</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Ajordanallenlewis" title="Code">code</a> · <a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Ajordanallenlewis" title="Documentation">docs</a> · <a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Ajordanallenlewis" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/chenxiaokeng666-prog"><img src="https://github.com/chenxiaokeng666-prog.png?size=100" width="100px;" alt="chenxiaokeng666-prog"/><br /><sub><b>JELLY</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Achenxiaokeng666-prog" title="Code">code</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Numxhaux"><img src="https://github.com/Numxhaux.png?size=100" width="100px;" alt="Numxhaux"/><br /><sub><b>zkin</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ANumxhaux" title="Documentation">docs</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Iamgs05"><img src="https://github.com/Iamgs05.png?size=100" width="100px;" alt="Iamgs05"/><br /><sub><b>Iamgs05</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3AIamgs05" title="Code">code</a> · <a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3AIamgs05" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/MRVirus007"><img src="https://github.com/MRVirus007.png?size=100" width="100px;" alt="MRVirus007"/><br /><sub><b>Mohammed Rokerya</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3AMRVirus007" title="Documentation">docs</a></td>
    </tr>
    <tr>
      <td align="center" valign="top" width="20%"><a href="https://github.com/mehmetalikaner"><img src="https://github.com/mehmetalikaner.png?size=100" width="100px;" alt="mehmetalikaner"/><br /><sub><b>Mehmet Ali Kaner</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Amehmetalikaner" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/kanalia7355"><img src="https://github.com/kanalia7355.png?size=100" width="100px;" alt="kanalia7355"/><br /><sub><b>金糸雀</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Akanalia7355" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Dani-Google"><img src="https://github.com/Dani-Google.png?size=100" width="100px;" alt="Dani-Google"/><br /><sub><b>Danish Dev</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ADani-Google" title="Code">code</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/NANA-YMS"><img src="https://github.com/NANA-YMS.png?size=100" width="100px;" alt="NANA-YMS"/><br /><sub><b>NANA</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ANANA-YMS" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/2572604069-wq"><img src="https://github.com/2572604069-wq.png?size=100" width="100px;" alt="2572604069-wq"/><br /><sub><b>fy</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3A2572604069-wq" title="Tests">tests</a></td>
    </tr>
    <tr>
      <td align="center" valign="top" width="20%"><a href="https://github.com/vidde7"><img src="https://github.com/vidde7.png?size=100" width="100px;" alt="vidde7"/><br /><sub><b>vidde</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Avidde7" title="Code">code</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/pkray2012"><img src="https://github.com/pkray2012.png?size=100" width="100px;" alt="pkray2012"/><br /><sub><b>pkray2012</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Apkray2012" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Subhadip-Paul2006"><img src="https://github.com/Subhadip-Paul2006.png?size=100" width="100px;" alt="Subhadip-Paul2006"/><br /><sub><b>Subh</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ASubhadip-Paul2006" title="Documentation">docs</a></td>
    </tr>
  </tbody>
</table>
<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->
<!-- ALL-CONTRIBUTORS-LIST:END -->

## Status

Rushes is in beta. Things can still change between versions; the [changelog](CHANGELOG.md) says what did and the
[roadmap](ROADMAP.md) what comes next.

## License and thanks

Rushes is made by [Jordan Allen Lewis](https://jordanallenlewis.com/?utm_source=github&utm_medium=readme&utm_campaign=rushes)
and its contributors.

Rushes stays free and complete under [Apache-2.0](LICENSE). Nothing is moved out of it or put behind a paywall, now or later.

It stands on [other people's excellent work](docs/components/README.md), FFmpeg, whisper.cpp, auto-editor and HyperFrames
among them. The [name and logo](TRADEMARKS.md) have their own rules.

If it saves you time, you can [sponsor it](https://github.com/sponsors/jordanallenlewis).

<p align="center">
  <a href="https://rushes.cloud"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/rushes-ring-strands.webp">
    <img src="docs/assets/brand/rushes-ring.svg" alt="Rushes website" width="96">
  </picture></a>
</p>
