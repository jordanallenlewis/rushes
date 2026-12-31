# Rushes documentation

Rushes edits recordings on your own computer: raw recording in, finished video out. You can see why every cut was made,
and change any of them. It runs without a graphics card and is faster with one.

Rushes is free and open source. [Choose how to use it](explanation/surfaces.md).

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
| [Install](how-to/install.md) | Linux, macOS and Windows, step by step, with `rushes doctor` checks |
| [The studio](how-to/gui.md) | Open Rushes in your browser |
| [Recording languages](how-to/languages.md) | Check what Rushes heard, change the language and find the subtitles |
| [Taste Library](profiles.md) | Make a taste, reuse it or share it as a file |
| [Your Rushes account](how-to/account.md) | Find website saves and published tastes in the Taste Library |
| [Starter tastes](styles/README.md) | Sixteen tastes you can try on your own recording. |
| [Every command](reference/cli.md) | Commands, options, error kinds and exit codes |
| [Every setting](profile-reference.md) | What a taste can hold |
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
| [One edit plan](design/plans/edit-plan.md) | The design of the planning stage, its [editing rules](design/plans/edit-craft.md), [advice and approval](design/plans/for-c.md), [who is believed](design/plans/edit-plan-trust.md) and [measurements](design/plans/evidence/README.md) |

These pages are checked against the code: `scripts/docs_check.py` compares the commands, options, names of
settings, files and defaults in tables and in plain forms such as "the default is 5". Every pull request checks links
to files, headings and line numbers in this repository. The link check in CI does not contact outside sites. To check those links too,
run `python scripts/docs_check.py --urls`.
