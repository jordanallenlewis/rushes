# Command line, studio, desktop or hosted: which one to use

Rushes is one engine with several ways in. The Python engine and its JSON contract (`rushes contract`) do all the
work; each surface is a thin client over them. A feature built once in the engine reaches every surface, and a run
started in one can be opened in another.

| Surface | Status | Best for |
|---|---|---|
| **Command line** (`rushes run`, `--json`) | Available | Scripts, batch runs, CI, GPU machines with no screen |
| **Studio** (`rushes serve`, in your browser) | Available | Watching a run, reviewing decisions, changing the look, signing off |
| **Your AI agent** (the `rushes` skill, or `rushes mcp`) | Beta | Asking an agent to make a whole video for you, or to work on it with you: [connect one](../how-to/mcp.md) |
| **[Desktop app](../desktop.md)** | New with Rushes 0.4 | Editing on your own computer every day, without a terminal |
| **Rushes Cloud** ([rushes.cloud](https://rushes.cloud)) | Hosted, opening soon | People without a GPU, or who want to try it first |

**Rushes OSS** is the free, open source version, on your own computer. The command line, the studio and the agent skill
are part of it and available now. The desktop app is part of it too; its installers come with Rushes 0.4, without a paid
certificate, so Windows and macOS ask once at first start
([what you see](../desktop.md#the-first-time-you-open-it)). **Rushes Cloud** is a hosted service run on rented
GPUs; it has its own mark, the `r` cut out of a cloud, so it is not mistaken for Rushes OSS
([brand rules](../assets/brand/README.md)).

The desktop app for the Mac follows shortly. The [command line install](../how-to/install.md#macos) works on a Mac now.

## The browser studio is not a website

`rushes serve` runs on your machine. It reads your take folders, uses your GPU and reaches your local models, exactly
as the command line does. The browser is only the window. So the desktop app has no editing capability that
the studio lacks: anything that looks at your machine, such as finding a local model, belongs in the engine, where
every local surface gets it. Only a hosted service cannot see your machine.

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

## Rushes Cloud, hosted (opening soon)

- **For:** no install and no GPU, from any device, and a way to try Rushes before installing Rushes OSS.
- **Against:** your footage has to be uploaded, rented GPUs cost money, and it cannot use the models or tools on your
  computer. Rushes OSS works without it.

## Which one should I use?

- Making a video and want to see it: the studio.
- Processing a folder every night: the command line.
- Already working inside an AI agent: give it the [`rushes` skill](../../skills/README.md).
- The GPU is in another room: run the studio there and open it from your laptop.

Want to help? What the desktop app still lacks is in its [design](../design/desktop-app.md#what-is-open).
