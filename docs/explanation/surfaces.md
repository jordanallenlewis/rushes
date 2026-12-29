# Choosing between the command line, studio, desktop app and AI agent

Rushes is one engine with several ways in. The Python engine and its JSON contract (`rushes contract`) do all the
work; each surface is a thin client over them. A feature built once in the engine reaches every surface, and a run
started in one can be opened in another.

| Surface | Status | Best for |
|---|---|---|
| **Command line** (`rushes run`, `--json`) | Available | Scripts, batch runs, CI, GPU machines with no screen |
| **Studio** (`rushes serve`, in your browser) | Available | Watching a run, reviewing decisions, changing the look, signing off |
| **Your AI agent** (the `rushes` skill, or `rushes mcp`) | Beta | Asking an agent to make a whole video for you, or to work on it with you: [connect one](../how-to/mcp.md) |
| **[Desktop app](../desktop.md)** | New with Rushes 0.4 | Editing on your own computer every day, without a terminal |

Rushes is free and open source. You can use the command line, studio and agent skill on your own computer.
The desktop installers come with Rushes 0.4. They have no paid certificate, so Windows and macOS
[ask whether you trust them](../desktop.md#the-first-time-you-open-it) the first time you open them.

The desktop app for the Mac follows shortly. The [command line install](../how-to/install.md#macos) works on a Mac now.

## The browser studio is not a website

`rushes serve` runs on your machine. It reads your take folders, uses your GPU and reaches your local models, exactly
as the command line does. The browser is only the window. So the desktop app has no editing capability that
the studio lacks: anything that looks at your machine, such as finding a local model, belongs in the engine, where
every surface gets it.

## Command line

- **For:** repeatable (a run is a command plus a profile), easy to automate, nothing extra to run.
- **Against:** no player. Pair it with `rushes review` for contact sheets, or open the same folder in the studio.

## Studio in the browser

- **For:** the visual review loop with no second install. It also works from a laptop or phone while a GPU machine on
  your network does the work ([how to](../how-to/gui.md)).
- **Against:** you start it from a terminal, playback is limited to formats your browser can decode, and a page cannot
  do what an installed app can: start the engine itself, open a folder you drop on it where it is, or tell you that a
  run ended while you do something else.

## Desktop app (from 0.4)

A small native window around the same studio. It loads the page from the engine it carries, so the two are always the
same version ([how](../desktop.md#always-in-sync)).

- **For:** starts with a click; installs the engine and looks for FFmpeg on the first start; opens footage by drop or
  from the menu; a notification when a run ends; updates itself, engine included.
- **Against:** it is tied to the computer it runs on, the first start downloads an engine that takes about 2 GB on disk, and closing it stops a run
  (it asks first). For work on another machine's GPU, use the studio there.

## Which one should I use?

- Making a video and want to see it: the studio.
- Processing a folder every night: the command line.
- Already working inside an AI agent: give it the [`rushes` skill](../../skills/README.md).
- The GPU is in another room: run the studio there and open it from your laptop.

Want to help? What the desktop app still lacks is in its [design](../design/desktop-app.md#what-is-open).
