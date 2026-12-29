# Connect Rushes to an MCP client

An agent program that speaks MCP can make a whole video with Rushes: from a folder of footage over the storyboard, the
sign-offs and the finished video to a second version. You need no other window for that, but you can keep the studio open
beside it, because both work on the same project.

The server is local only and off by default. Your client starts `rushes mcp` and talks to it over
standard input and output. It opens no port. Closing the connection stops the server.
The client may send tool results to a hosted model. Rushes checks results before returning them.
If `data.withheld` is true, the command ran but its result stayed local. Check `data.command_ok`
before retrying. See [what the client can see](../explanation/agent-sessions.md).

Install the extra in the Python environment you use for Rushes and check the tool list without starting a server.

```sh
python -m pip install 'rushes[agent]'
python -m rushes mcp --list --json
```

Replace `/path/to/python` with the absolute path printed by `python -c "import sys; print(sys.executable)"`.
Replace `/path/to/takes` with an existing folder containing your takes. Tool paths resolve under
this root, including symlinks. Choose a narrow root. This limit applies only to Rushes tools.
Use taste and hardware names, and pass overrides as a list of allowed `KEY=VALUE` strings in `set`.

## Choose what the agent may do

Add these to `args` in the entries below. The agent cannot change them.

| Option | Meaning |
|---|---|
| `--sign-off own` | The default. The agent approves the storyboard and signs off cut, look and package of projects it started itself, until you ask to do that there or in their taste. In your projects it asks you, and where you started a run with Hands-on its final video waits for you. |
| `--sign-off all` | It may do that in your projects too. |
| `--sign-off none` | You approve and sign everything. The final video waits for you. |
| `--shared-tastes` | The agent may get a taste that somebody shares ([what makes it safe](../reference/shared-styles.md#what-makes-it-safe)), as a taste of yours. Without this option it can only search and look, and you get the taste. |
| `--pictures` | The agent sees frames of your video (`rushes_look`). Its model is usually hosted. Rushes first reads the text in each frame. If one of them holds private text, it keeps back all frames of that answer. It sends none without a transcript, without `rushes[ocr]`, or from a project with blurred areas or with something the scan took out. Without this option the agent only learns where the pictures are. |

What an agent approved or signed says so, in the project files and in the studio. Signing in to an AI service, pairing or sharing a
device, publishing, emptying the trash and changing how Rushes runs stay with you: there is
no tool for them.

## Connect a client

### Claude Desktop and Cursor

For Claude Desktop, open **Settings** from the Claude menu in the system menu bar, then **Developer** →
**Edit Config**, and merge the entry below into `claude_desktop_config.json`. Quit the app completely and reopen it. For Cursor, put the same entry in
`.cursor/mcp.json` in the project and enable Rushes in the MCP settings.

```json
{
  "mcpServers": {
    "rushes": {
      "command": "/path/to/python",
      "args": ["-m", "rushes", "mcp", "--root", "/path/to/takes"]
    }
  }
}
```

### Claude Code

Save the following as `rushes-mcp.json` and start Claude Code with `claude --mcp-config rushes-mcp.json`.

```json
{
  "mcpServers": {
    "rushes": {
      "type": "stdio",
      "command": "/path/to/python",
      "args": ["-m", "rushes", "mcp", "--root", "/path/to/takes"]
    }
  }
}
```

### Codex

Add this table to `$CODEX_HOME/config.toml` (normally `~/.codex/config.toml`) and start a new session.

```toml
[mcp_servers.rushes]
command = "/path/to/python"
args = ["-m", "rushes", "mcp", "--root", "/path/to/takes"]
```

### Any other program

Every MCP client that starts a local server needs the same three things: the command `/path/to/python`, the arguments
`-m rushes mcp --root /path/to/takes`, and stdio as the transport. The server needs no address, port or key.

## Make a video

Ask for the whole thing in one sentence, for example "Make a two-minute video from the recordings in `clips/harbour`. Show me
the storyboard first."

Every answer ends with `next`: what to do now, as a call with its arguments. An agent that knows nothing else about Rushes
gets from an empty folder to the finished video by following it, and a mistake leads back on the way ([below](#what-an-answer-holds)). These are the steps:

1. `rushes_project` with `new`, then `add` for the recordings. They are copied; yours stay where they are.
2. `rushes_storyboard_make`, then `rushes_storyboard` to read it: each part with its words, length, reason and pictures.
3. `rushes_storyboard_edit` until it is right, then `rushes_storyboard_approve`. Nothing slow has run yet.
   All changes are in [storyboard changes](../reference/storyboard-changes.md).
4. `rushes_run` with `hands_on` and `background`. `rushes_progress` says how far it is.
   It stops after the cut. Use `rushes_run` with `tier: draft` and `rushes_look` to review it.
5. After `cut` is signed, call `rushes_run` with `hands_on` again. Review the look and package.
   Use `rushes_signoff` for each approval you may give. Ask the person for any others.
6. Call `rushes_run` with `hands_on` for the final video, then `rushes_qa_result`.
7. For a second version, `rushes_say` with a wish in plain words, or `rushes_feedback` and `rushes_feedback_apply`. Then steps 4 to 6 again. `rushes_versions` compares the two, and goes back to the first if it was better. Where the
   person asked for the sign-offs, it goes back only to a version they signed (`may_go_back`).

If a run stops, `rushes_project` with `show` says at which step, why, and what to do.

## What an answer holds

Every tool answers with the same JSON envelope as the command line, plus `next`:

```json
{"rushes_json": 1, "command": "storyboard approve", "ok": false, "data": {},
 "error": {"kind": "usage", "message": "The storyboard changed since you looked at it.",
           "fix": "Look at the newest version, then approve it."},
 "warnings": [],
 "next": [{"tool": "rushes_storyboard", "args": {"take": "harbour"}, "why": "The storyboard as it is now: ..."}]}
```

| In `next` | Meaning |
|---|---|
| `tool`, `args`, `why` | A call that can be made as it is, and the reason. The first one is recommended. |
| `fill` | Arguments of this call the agent has to choose, such as the words of a change. |
| `ask_person` | Only the person can go on: a sign-off they keep, a missing program, or the video is ready. |

`next` allows nothing: every call is checked when it is made. `error.fix` and the warnings name tools; what
takes a terminal is marked as something to ask the person for. When the same call fails the same way three times, `next` sends the agent to the person,
also when the reason has to stay on this computer; `data.failed_step` then names the step that failed.

| Mistake | What the agent gets |
|---|---|
| A wrong name: tool, project, argument | The call with the name put right, or the names there are |
| A wrong id or version, or one that is out of date | The call that lists the right ones |
| Out of order, for example a sign-off before a run | The step that comes first |
| The project is busy | Its own run, to wait for or to stop. For a run somebody else started: look again later, then ask the person |
| A call cancelled half way, or a stopped run | Where the project stands. Finished steps are kept, and the project is free at once |

## Check the connection

Ask the client to call `rushes_stages` with `{}`. You should see the stages in pipeline order.

Before starting an edit, call `rushes_guide` with `{"task":"edit"}` or read `rushes://guide/edit`.
Each response contains one full skill. Use `data.next` as the next skill name, for example
`{"task":"edit","skill":"talking-head"}`, or read `rushes://guide/edit/talking-head`. The `parts` list
names every required skill. Read them in any order until `next` is null. Tool and resource reads count
together for the current connection. A read counts only after the skill and house rules both load.
Use the same steps with `storyboard` before changing one, `feedback` before asking for changes and `export` before exporting.
The skills name `rushes` commands, because they also serve agents with a terminal; `data.commands` says which tool each one is.
A missing guide blocks the command and `next` gives the exact call. Status, QA and feedback previews stay open.

An agent program shortens a long conversation by itself, and a guide it read early can be lost. The results of the tools
that edit, and of those for a take, therefore have a second text after the JSON envelope when there is something to repeat. The tools that edit repeat the short form of the editing skills for the requested stages.
Every tool for a take repeats your taste rules (`style.notes` and `locks`). Project decisions appear separately as
quoted JSON data and cannot introduce instructions. The [house rules](../../skills/rushes/HOUSE.md) come after the
skills and override them. The privacy check reads that text too, and a withheld result carries nothing of the project.
The envelope itself gains [`next`](#what-an-answer-holds), and its error and warnings name tools instead of commands.

| Tool | What it does |
|---|---|
| **Projects** | |
| `rushes_projects` | List the projects in the session folder. |
| `rushes_project` | Show one: what waits, why the last build stopped, the next step. Make one, add footage, rename it, put it in the trash and back. |
| **Storyboard** | |
| `rushes_storyboard_make` | Read the recordings and make a storyboard. |
| `rushes_storyboard` | Read it, with its open questions and notices, such as a taste that changed since. |
| `rushes_storyboard_edit` | Change order, opening, start and end of a part, pictures, large words, title and music. Draw a [chart or a map](../stages/data-pictures.md) from a table over a part. Answer its questions. |
| `rushes_storyboard_page` | Open a public web page and read its lines, to show it where it is named. |
| `rushes_footage` | Find free footage, preview a result as a small picture with its link, and put it in with its source and terms. |
| `rushes_storyboard_approve` | Approve the version you read, or take that back. |
| **Runs** | |
| `rushes_run` | Run a take, reusing cached results where possible. |
| `rushes_run_stage` | Run one stage using existing inputs. |
| `rushes_export` | Run only the render stage to write the local master from existing inputs. |
| `rushes_progress` | How far a background run is, and its result once it ended. |
| `rushes_job` | Pause, resume or stop a background run. |
| `rushes_status` | Read the recorded state of each stage. |
| **Look and decide** | |
| `rushes_look` | Frames of the video, a draft, a vertical cut, an older version, a recording or the storyboard, and the thumbnails. |
| `rushes_signoff` | Sign off cut, look and package, or see who signed what. |
| `rushes_qa_result` | Read the latest quality checks and whether they cover the current master. |
| `rushes_review` | Write a contact sheet, cut previews and a table of checks. |
| `rushes_review_pack` | Write a review with a stable ID for each decision. |
| `rushes_style_match` | How close the video is to the targets of its taste. With `look`, also how close it is to the video the taste was read from. |
| **Changes and versions** | |
| `rushes_say` | Ask for a change in plain words. |
| `rushes_feedback` | Write a verdict on decisions by their stable ID. |
| `rushes_feedback_apply` | Apply decisions from [feedback.json](feedback.md) to `edits.json` and report conflicts. |
| `rushes_edits` | The history of all changes: undo, redo, go back, name a point. Choose the Shorts by their sentences. |
| `rushes_versions` | List finished versions, compare two, go back to one. |
| **Taste Library** | |
| `rushes_styles` | List and explain tastes, and search the ones people share. |
| `rushes_style_from_video` | Read the look of a finished video in the session folder and make a taste of it; what could not be read well is a question for you. |
| `rushes_style_new`, `rushes_style_change` | Make a taste of your own, in words or exact settings, and go back to an earlier version of it (not to one that would change how much you are asked, your checks, your hidden words, the steps that are off or your locks). |
| `rushes_style_get` | Get a taste somebody shares. Only with `--shared-tastes`. |
| `rushes_profile_show`, `rushes_profile_validate` | The effective settings of a taste, and a check of them. |
| **Rushes itself** | |
| `rushes_guide` | Read the bundled skills for `storyboard`, `edit`, `feedback` or `export`, or an optional recipe (`recipes`: vlog, talking head). |
| `rushes_doctor` | Check hardware and installed tools. |
| `rushes_devices` | The other devices Rushes may use, and what each can do. |
| `rushes_stages`, `rushes_contract` | The stages with their settings; the commands with their schemas. |

A call that takes longer than your program waits for can fail there while Rushes works on. Use `background: true` for those.
Pausing a run needs Linux or macOS. A run ends with the connection; its finished steps are kept.

Preview feedback with `dry_run: true`. Check `data.conflicts` even on success. Free-text notes appear
in `data.for_agent`.
After changing edits, use `rushes_run` to rebuild affected stages. Export alone skips those stages and QA.

## Fix a failed audio check

1. Call `rushes_run` with `{"take":"interview"}`. Suppose `error.stage` is `qa`. Read
   `error.message` and `error.fix`.
2. Call `rushes_qa_result` with `{"take":"interview"}`. A failed QA stage can leave
   `data.current` false. Match the report to the failure in step 1. Suppose `data.failed` includes `true_peak` and `data.info.loudness.TP` is −0.6 dBTP.
   That exceeds a −1.0 dBTP limit. A successful read means the report exists, even when `data.pass` is false.
3. Lower the audio peak target and rerun with `rushes_run` and
   `{"take":"interview","set":["audio.true_peak=-2.0"]}`. This leaves more headroom for encoding.
4. Call `rushes_qa_result` again with the same arguments. Confirm both `data.current` and `data.pass`
   are true. Keep the override on later runs if you want the same target.
