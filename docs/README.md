# Rushes documentation

Rushes edits recordings on your own computer: raw recording in, finished video out. You can see why every cut was made,
and change any of them. It runs without a graphics card and is faster with one.

These pages are about Rushes OSS, the free, open source version for your own computer. Rushes Cloud is the hosted service:
[how they differ](explanation/surfaces.md).

Pick the row that fits you now.

| You want to | Go to |
|---|---|
| **Learn** Rushes by making a video | [Tutorials](tutorials/README.md): start with [your first video](tutorials/first-video.md) |
| **Do** something you have in mind | [How-to guides](how-to/README.md): one page per task |
| **Look up** a command, a setting or a file | [Reference](reference/README.md) |
| **Understand** how and why it works | [Explanation](explanation/README.md) |

## Often needed

| Page | What is in it |
|---|---|
| [Install](how-to/install.md) | Linux, macOS and Windows, step by step |
| [The studio](how-to/gui.md) | Open Rushes in your browser |
| [Starter styles](styles/README.md) | Ten finished styles to begin with |
| [Every command](reference/cli.md) | Commands, options, error kinds and exit codes |
| [Every setting](profile-reference.md) | What a profile can hold |
| [Every stage](stages/README.md) | What each step of an edit does, with its settings and its guide |
| [Hardware](hardware.md) and [models](models.md) | What runs on your computer, and what to download |

## For the kind of video you make

| Page | What you get |
|---|---|
| [Screen recording](use-cases/screen-recording-tutorial.md) | A lesson with captions and your camera in a corner |
| [Podcast clip](use-cases/podcast-clip.md) | A conversation cleaned up, levelled and captioned |
| [Shorts from a long video](use-cases/shorts-from-long-video.md) | Upright clips, and how the moments are chosen |
| [Your own graphics card](use-cases/local-gpu.md) | What runs where, and what leaves the computer |

All four are listed in [use cases](use-cases/README.md).

## The project

| Page | What is in it |
|---|---|
| [Get involved](get-involved.md) | Where to start helping |
| [Roadmap to 1.0](ROADMAP.md) | What 1.0 promises and what is missing; the open issues are in [the full roadmap](../ROADMAP.md) |
| [Changelog](../CHANGELOG.md) | Every change, per release |
| [Security](../SECURITY.md) | What can use the network, and how to report a problem |
| [Governance](../GOVERNANCE.md) and [name and logo](../TRADEMARKS.md) | Who decides, and how the name may be used |
| [Glossary](design/GLOSSARY.md) | The project's words |
| [Design records](design/README.md) | What was planned and decided. They tell the history; the pages above tell how it is today |

These pages are checked against the code: `scripts/docs_check.py` compares the commands, options, names of
settings, files and defaults in tables and in plain forms such as "the default is 5". Every pull request checks links
to files, headings and line numbers in this repository. [A separate nightly check](../.github/workflows/docs-links.yml)
visits outside sites and reports links that return HTTP 404 or 410. To check those links too, run `python scripts/docs_check.py --urls`.
