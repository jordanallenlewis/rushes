# Command line, studio, desktop or hosted: which one to use

Rushes is one engine with several ways in. The Python engine and its JSON contract (`rushes contract`) do all the
work; each surface is a thin client over them. A feature built once in the engine reaches every surface, and a run
started in one can be opened in another.

| Surface | Status | Best for |
|---|---|---|
| **Command line** (`rushes run`, `--json`) | Available | Scripts, batch runs, CI, GPU machines with no screen |
| **Studio** (`rushes serve`, in your browser) | Available | Watching a run, reviewing decisions, changing the look, signing off |
| **Your AI agent** (the `rushes` skill, or `rushes mcp`) | Skill available; MCP server is a spike | Asking an agent to run and adjust an edit for you |
| **Desktop app** | Not built; [design note](../design/desktop-app.md) | Editing on your own computer every day, without a terminal |
| **Hosted** (rushes.cloud) | Not available yet | People without a GPU, or who do not want to install anything |

## The browser studio is not a website

`rushes serve` runs on your machine. It reads your take folders, uses your GPU and reaches your local models, exactly
as the command line does. The browser is only the window. So a desktop app would not unlock any editing capability that
the studio lacks: anything that looks at your machine, such as finding a local model, belongs in the engine, where
every local surface gets it. Only a hosted service cannot see your machine.

## Command line

- **For:** repeatable (a run is a command plus a profile), easy to automate, nothing extra to run.
- **Against:** no player. Pair it with `rushes review` for contact sheets, or open the same folder in the studio.

## Studio in the browser

- **For:** the visual review loop with no second install. It also works from a laptop or phone while a GPU machine on
  your network does the work ([how to](../how-to/gui.md)).
- **Against:** you start it from a terminal, playback is limited to formats your browser can decode, and a page cannot
  do what an installed app can: start at login, sit in the tray, or watch a folder after you close it.

## Desktop app (planned)

The plan is a small native shell around the same studio, so there is one interface to maintain.

- **For:** starts with a click; installs the engine and checks the setup on first run; progress in the tray and a
  notification when a render ends; opens the finished file in its folder; keeps keys in the system keychain; keeps the
  computer awake during a long render.
- **Against:** it is tied to the computer it runs on. For the project it means installers, code signing and release
  tests on three operating systems, which is why it comes after the engine and the studio.

## Hosted (planned)

- **For:** no install and no GPU, from any device.
- **Against:** your footage has to be uploaded, rented GPUs cost money, and it cannot use the models or tools on your
  computer. None of the local surfaces depend on it.

## Which one should I use?

- Making a video and want to see it: the studio.
- Processing a folder every night: the command line.
- Already working inside an AI agent: give it the [`rushes` skill](../../skills/README.md).
- The GPU is in another room: run the studio there and open it from your laptop.

Want to help build the next one? The desktop app starts with the questions in its
[design note](../design/desktop-app.md#spike-exit-criteria).
