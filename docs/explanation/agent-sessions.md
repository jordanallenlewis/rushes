# Agent sessions: your own agent program driving Rushes

> **Status: beta.** `rushes mcp` covers everything a person does in the studio, except what only a person may do. Names and
> arguments of its tools can still change. `rushes agent` is a smaller experiment. Nothing here is needed for a normal
> `rushes run`.

Rushes is CLI- and JSON-first: an agent that can run shell commands can already drive it (see
[../agents.md](../agents.md)). Two things are for agents that work better with tools than with a shell:

- **`rushes mcp`**: the Rushes tools served over the Model Context Protocol on stdio.
- **`rushes agent`**: launch your own installed, logged-in agent CLI with those tools, through an `agent` port.

## The tools are the CLI

The server handles `rushes_guide`, `rushes_progress` and `rushes_job` directly. It also serves the same content at `rushes://guide/edit`,
`rushes://guide/storyboard`, `rushes://guide/feedback`, `rushes://guide/export` and `rushes://guide/recipes`. Each connection tracks successful reads separately.
Results of the tools that edit repeat the skills, and those of every tool for a take the person's rules and the project's
decisions, in a second text, because the agent program may have shortened what it read before (`rushes.agent.standing`).
Each task returns one full skill per call. Follow `next` with the `skill` argument or append the skill name
to the resource URI. A storyboard change, a run, feedback or an export requires every part of its task in this connection.

Each tool below is one `rushes ... --json` command line, run as a child process; the tool returns that command's
JSON envelope, unless the privacy check below withholds it. There is no tool logic of its own beyond the checks below.

| Tool | Command line |
|---|---|
| `rushes_contract` | `rushes contract --json` |
| `rushes_doctor` | `rushes doctor --json` |
| `rushes_stages` | `rushes stages --json` |
| `rushes_run` | `rushes run <take> [--from S] [--to S] [--only S ...] [--force] [--tier full\|draft] [--height N] [--profile P] [--hardware H] [--set K=V] [--out DIR] --json` (`hands_on` adds `--set=review.storyboard=ask --set=review.signoff=true`) |
| `rushes_run_stage` | `rushes run <take> --only <stage> ... --json` |
| `rushes_status` | `rushes status <take> ... --json` |
| `rushes_profile_show` | `rushes profile show <name> ... --json` (without the `description` of a profile that is not built in: it is free text, possibly a stranger's) |
| `rushes_profile_validate` | `rushes profile validate <name> ... --json` |
| `rushes_qa_result` | `rushes qa <take> ... --json` (reads `out/qa.json`; `current` is false when qa did not run after the latest render) |
| `rushes_review` | `rushes review <take> [--frames N] ... --json` |
| `rushes_review_pack` | `rushes review-pack <take> [--dest DIR] ... --json` (every decision with a stable id) |
| `rushes_feedback_apply` | `rushes feedback apply <take> ... --json` |
| `rushes_export` | `rushes run <take> --only render ... --json` |
| `rushes_projects`, `rushes_project` | `rushes project overview\|show\|new\|example\|add\|rename\|delete\|trash\|restore\|hide\|unhide ... --json` |
| `rushes_storyboard`, `_make`, `_edit`, `_page`, `_approve` | `rushes storyboard view <take> --json`, `rushes storyboard make <take> [--ask] [--sketch] --json` (`--ask` unless `hands_on` is false), `rushes storyboard edit <take> --do JSON --json`, `rushes storyboard page <take> ... --json`, `rushes storyboard approve <take> --seen VERSION --json` or `rushes storyboard withdraw <take> --json` |
| `rushes_footage` | `rushes footage words\|find\|preview\|use\|list <take> ... --json` (asks public libraries on the internet; only the search words are sent) |
| `rushes_signoff` | `rushes signoff status\|cut\|look\|package <take> ... --json` |
| `rushes_edits`, `rushes_versions` | `rushes edits ... --json`, `rushes version list\|compare\|revert ... --json` |
| `rushes_say`, `rushes_feedback` | `rushes thread say\|show ... --json`, `rushes feedback save\|show ... --json` |
| `rushes_look`, `rushes_style_match` | `rushes look <take> ... --json`, `rushes style-match <take> ... --json` |
| `rushes_style_from_video` | `rushes profile suggest <video> --look [--as ...] --json` |
| `rushes_styles`, `rushes_style_new`, `rushes_style_change` | `rushes profile list\|explain\|history\|search\|look\|new\|notes --write\|restore ... --json` |
| `rushes_style_get` | `rushes profile get <person/name> [name] --yes --json`, refused without `rushes mcp --shared-styles` |
| `rushes_devices` | `rushes worker list --json` (without the addresses) |

`rushes mcp --list --json` prints the table with each tool's input schema, without starting a server.
See [connect a client](../how-to/mcp.md). A test compares the tools with the actions of the studio: a new action needs a
tool, or a written reason why an agent has none (`COVERS` in `rushes/agent/studio_tools.py`). So does a new field in the
request of an action (`FIELDS`), and a new kind of change on the storyboard page (`BOARD`).

Two things are added to the envelope of the command. `next` says what to do now, as calls
([what an answer holds](../how-to/mcp.md#what-an-answer-holds)); it is worked out from the call, its answer and what `rushes project
show` says (`rushes.agent.next_step`), and allows nothing. It never uses or repeats an argument that was refused, and
offers no file or folder whose name reads as private or holds one of the `scan.words` of the style. And what Rushes itself says in it (the error, the warnings) names
tools where the command line names commands (`rushes.agent.tool_words`), because an agent program with only this server has
no terminal. A test reads every fix in the code for that.

A run can go on in the background. It is the same command in the same kind of child process, followed through its
[event stream](../reference/events.md). Progress holds names of steps, states and numbers, never a message of a step.

## Whose sign-off it is

A sign-off says that somebody looked. An agent that makes a whole video has to be able to give one, and it must not
give yours. So each one records who gave it (`by`: `person` or `agent`), the studio shows it, and you decide with
`rushes mcp --sign-off` what an agent may sign:

- `own` (default): the storyboard and the sign-offs of projects an agent session started. A project is yours when you
  worked on it before, as soon as its style asks for the storyboard or the sign-offs, or from the moment you start a run in it with Hands-on (or `rushes storyboard make --ask`).
- `all`: those of your projects too.
- `none`: nothing, and the final video of the agent waits for you.

If you ask to see the storyboard first, Rushes remembers that choice for this take and profile. An agent session
cannot turn it off, even with `--sign-off all`. To let the profile approve the storyboard, start a **Hands-off** run
in the studio. To stop asking for a storyboard, run `rushes run <take> --profile <profile> --set review.storyboard=off`
yourself. Rushes still follows any storyboard you already approved.

Nothing goes round a sign-off: `rushes run --no-signoff` is not a tool, and what you asked for once (a run with Hands-on, or
`--set review.signoff=true`) holds for each later run of an agent on that project, until you take it back
([how](../how-to/sign-off.md#turn-it-on)). One rule (`rushes/agent_rights.py`) answers three questions: who may sign, which
signatures count and are shown, and which finished video an agent may put in place. So an agent that is no longer allowed to
sign is refused at once, and what it signed before no longer counts, except what it signed with your leave (`all`; in a session with `none` that does not count either). A finished video counts as signed only for the steps it
was made from: where you asked for the sign-offs, an agent goes back to no version, restores no project with a finished video and brings back no kept
video that you did not sign, makes none with other settings, and names no folder inside a project as its run folder. What an agent asks for itself
(`hands_on`) holds its own runs, never yours.

## What the agent's model sees

Your agent program sends what the tools return to its model, which is usually hosted. So Rushes checks every tool result
after the command ended and before the agent gets it (`rushes.agent.gate`), with the same local detectors as for a
[hosted model](../models.md): secrets, personal data and your `scan.words`.

| State of the take | What passes |
|---|---|
| the tool has no take (`contract`, `stages`, `doctor`, `devices`, styles) | always |
| the list of projects | when no name in it reads as private |
| there is a transcript, of the run or of its storyboard | any result, when each whole transcript and the result's own text are clean and the project is not restricted (redaction boxes, a scan drop) |
| no transcript yet | `run`, `run_stage`, `status`, `project`, `signoff` and error messages, when their text and a transcript file you put in the take are clean and the project is not restricted; nothing else |
| the check fails, or transcribe stopped half way | nothing |

That another run holds the project (`locked`) is said in every state. While a run still hears the words, or after it was
stopped there, the refusal says so and how to go on.

A withheld result is a `gate_failed` error with `data.withheld: true` and the reason: sentence ids and rule names, never
the text found. If a step failed, `data.failed_step` names it. The command itself has run, its files are in the run folder, and the session goes on. The logs of tool
commands are dropped, because they can quote the transcript and an agent program keeps its server's log; run the same
command in a terminal to see them. `scan.words` entries are blanked in every result, also in the message about an entry
that is written wrong. The words you hid in one style count for every style an agent uses with the same recordings, as long as a project with your style is there or in the trash, and a project whose folder name holds one is left
out of the list of projects.

Frames leave only with `rushes mcp --pictures`. Rushes then reads the text in each frame it is about to return and checks
that too. If it cannot read it (`rushes[ocr]` is not installed), or finds private text in one of them, the result names
the files and the reason, and holds no picture. Without a transcript, or when the project is restricted, the whole result is
withheld, as in the table above.

**What this does not cover.** Rushes checks what its tools return, not what the agent program reads by itself:

- **Codex keeps a read-only shell** that can open any file you can, the transcript in the run folder included. For Codex
  the check is no guarantee: do not use it on a take whose text must stay on this machine.
- Claude Code started by `rushes agent` has no built-in tools, but your own user-level hooks still run. If you add
  `rushes mcp` to an interactive session, that session has its usual file and shell tools.
- An agent that runs `rushes ... --json` in a shell gets no check at all.
- `scan.words` belong to a style. An agent that works on recordings you never used with that style does not know them. Neither does one after the project with that style is gone from the trash.
- The detectors find patterns, not meaning: a clean transcript goes to the model as it is. So do your prompt, file and
  folder names, and your profile settings (except `scan.words`).

## What an agent may pass

An agent's arguments can come from text it read (a transcript, an earlier tool result), so the tools treat them as
untrusted and are narrower than the CLI. Every refusal is a `usage` envelope, and nothing starts before the checks pass.

- **`set` is an allowlist** (`SAFE_SET_KEYS` in `rushes/setkeys.py`, the one list shared with `edits.json` and
  `rushes serve`): creative and quality keys only, such as cut
  timing, captions, retakes, chapters, picture layout, audio levels and the voice chain, matte, skin and bokeh, camera
  overlay, graphics options, render size, shorts, thumbnail count, the title and tags, the device of a heavy step
  (`hardware.where.*`), and the audio track and the video delay of a recording. Values must be
  finite (no `nan` or `inf`). Never `llm.*`
  (an endpoint plus `api_key_env` would send a credential anywhere), the rest of `hardware.*` and `ingest.*`, `publish.*`, `plugins.*`,
  `cache.*`, the safety gates (`scan.*`, `qa.*`, `lint.*`, `stages.skip`), or any key whose value is a
  path, URL, glob, template name, raw ffmpeg argument or environment variable name. A test checks every allowed key
  against the schema. Anything else belongs in a profile the user writes.
- **Paths are confined** to the session folder (`rushes mcp --root`, which the adapters set to the take or session
  folder). `take`, `out`, `dest`, the recordings to add and the video to read a look from are resolved, symlinks
  included, and refused when they land outside it (`..`, absolute paths elsewhere, a symlink out). An `out` inside a run
  folder (`<take>/_rushes/<style>`, or any folder with a `state.json`) is refused too, and so is a `take` inside `_rushes` or
  a run folder: versions, drafts and the trash lie there.
- **Profiles are names, never files.** A profile or hardware preset is a bare name (letters, digits, spaces, `.`, `-`, `_`); there
  is no `profile_path` argument. Each tool child runs through `rushes.agent.child`, which sets
  `RUSHES_PROFILE_SEARCH=builtin,user`, so names resolve only in the built-in profiles and your own
  `~/.config/rushes/profiles`, never in `./profiles`, a take folder or `RUSHES_PROFILE_PATH`. It also sets
  `RUSHES_AGENT_GUARD=1`: any profile layer that is not built in (your config profiles, their `extends` chain, a
  hardware preset) may not set `llm.*`, `cards.*`, `generate.*`, `hardware.remote` (except `"off"`, which keeps work on
  this machine), `hardware.remote_families` or any `*_env` key during an agent session; such a profile fails with `profile_invalid`. The
  same keys in `settings.toml` (your choices from `rushes setup`) are left out of the session instead; `llm.provider =
  "none"` is kept, because it only sends less. A relative
  `extends` in such a profile resolves against that profile's own folder, never the working folder, and must stay
  inside the built-in or user profile folders. Other keys in your own profiles (brand, ingest globs, intro, music,
  `publish.*`, which only the `rushes publish` command reads and no agent tool runs) stay usable, because they only
  read local files into the video.
- **`plugins.allow` in your own profile runs programs.** An engine id you list there makes Rushes start the matching
  `rushes-engine-<name>` executable from your `PATH`, during an agent session too. Those are programs you installed
  and opted in to; the agent cannot add to the list (`plugins.*` is not in the `set` allowlist), but a tool call that
  reaches the stage starts them. Plugins run in their own session; a cancelled or timed-out call SIGKILLs each live
  plugin's process group, and on Linux a plugin also dies with the tool child that started it (`PR_SET_PDEATHSIG`).
- **Media stays in the take.** During an agent session the ingest stage refuses a media file in the take folder whose
  resolved path is outside it (a symlink out), with `usage` and a fix.
- **Processes are bounded.** Each tool child runs in its own process group with a timeout
  (`RUSHES_AGENT_TOOL_TIMEOUT` seconds, default 7200). The next call waits until a cancelled one is over. On timeout, on a cancelled call or when the server exits or
  gets SIGTERM, the child gets SIGTERM and ends its own programs; its group gets SIGKILL once the leader has exited or after a 4 s grace, whichever comes
  first, so ffmpeg and grandchildren that ignore SIGTERM go too. After a normal exit the group gets SIGKILL as well,
  so nothing the command left running in the background outlives the call. The server's 4 s window fits inside the agent
  adapter's 10 s grace. If `rushes mcp` itself is SIGKILLed, on Linux each tool child has armed `PR_SET_PDEATHSIG`
  and takes its whole group down; on macOS such a child runs until its command ends. Windows has no process groups or
  SIGTERM: each tool child is in a Job Object there, which ends everything in it at once, also when `rushes mcp` is
  killed.

Why a child process per call: **parity**. An agent session and a headless run take the same code path, so they write
the same files; a test drives the sample take through the MCP tools with the fake adapter and compares every file in
the run folder with a headless `rushes run --json` of the same take (byte for byte, after replacing the absolute run
folder in JSON/text files, the clock fields in `state.json` (run times and each file's size and mtime record), and
the write time libsndfile puts in a float WAV's `PEAK` chunk; two headless runs differ in exactly those places too).
It also keeps the MCP stdio channel clean: nothing a stage or ffmpeg prints can reach it.

## The agent port

`rushes.agent` defines the port: `AgentSession` (prompt, working folder, turn limit, model, overall timeout), `AgentEvent` (`init`,
`text`, `tool_use`, `tool_result`, `result`, `error`, `other`) and `AgentResult`. Adapters are imported only when
selected, with `rushes agent --adapter NAME` or the `RUSHES_AGENT` variable:

| Adapter | What it runs |
|---|---|
| `claude-code` (default) | your `claude` CLI (Claude Code), headless |
| `codex` | your `codex` CLI (Codex CLI), `codex exec` one-shot |
| `fake` | no model: plays a JSON script of tool calls through a real MCP client against `rushes mcp` (tests, dry runs) |

The fake's script is a JSON list of `[tool, arguments]`, or `{"calls": [...], "pass_env": ["NAME", ...]}`. The server
it starts gets only the MCP SDK's safe default environment plus `RUSHES_*` and `XDG_*`; `pass_env` forwards further
variables by name. The script is your own file, so a `pass_env` in it forwards whatever you list, credentials
included: do not list one.

Other agents (a local model, another CLI) fit the same port. The two CLI adapters share one session runner
(`rushes.agent.headless`); each adds only its command line and its output parser. No vendor code is in core: the MCP SDK is the optional
extra `rushes[agent]` (`mcp`, MIT; its dependency tree is MIT, BSD-3-Clause, Apache-2.0, PSF-2.0 and MIT-0), and a
plain `rushes run` never imports it or any adapter.

### Claude Code

```sh
pip install "rushes[agent]"
rushes agent --prompt "Run the talking-head profile on ./take and tell me whether QA passed" --max-turns 8
```

The adapter runs (flags from `claude --help`, Claude Code 2.1.340; `--max-turns` is accepted there but not listed in
the help):

```sh
claude -p --output-format stream-json --verbose \
  --mcp-config '{"mcpServers": {"rushes": {"type": "stdio", "command": "<python>",
                 "args": ["-m", "rushes", "mcp", "--root", "<session folder>"]}}}' \
  --strict-mcp-config --setting-sources user --tools "" --allowedTools mcp__rushes \
  --max-turns 8 --no-session-persistence
```

with the prompt on stdin, in its own process group, stopped (SIGTERM, then SIGKILL) after `rushes agent --timeout`
seconds (default 3600). `claude` runs in a fresh, empty temporary folder (removed afterwards), not in the take, so no
`CLAUDE.md` or `.claude/` folder in a take you were sent loads as project context; the take reaches the tools only
through `--root`. A smoke run with a canary `CLAUDE.md` and a canary skill in the take confirmed neither loaded.

- `--strict-mcp-config` ignores your other MCP servers.
- `--setting-sources user` loads only your user-level settings: project and local settings (a `.claude/` folder or
  settings file inside a take folder someone sent you) never load.
- `--tools ""` removes the built-in tools: no shell, no file reads or edits, no web fetch.
- `--allowedTools mcp__rushes` lets the Rushes tools run without a permission prompt.

This narrows what the model can do to the Rushes tools, but **it is not a sandbox**: your own user-level settings
still apply, including your user-level hooks (they run with your rights, as in any `claude` session you start) and
your user-level memory file. Each stream-json line becomes an `AgentEvent`.

To use the tools from an interactive Claude Code session instead, add the server yourself:
`claude mcp add rushes -- python -m rushes mcp --root <session folder>`.

### Codex CLI

```sh
pip install "rushes[agent]"
rushes agent --adapter codex --prompt "Run the talking-head profile on ./take and tell me whether QA passed"
```

The adapter runs (flags from `codex exec --help`, Codex CLI 0.177.3):

```sh
codex exec --json --color never --ephemeral --ignore-user-config --ignore-rules \
  --skip-git-repo-check --sandbox read-only \
  --disable shell_tool --disable unified_exec -c 'web_search="disabled"' \
  -c 'approval_policy="never"' -c 'project_doc_max_bytes=0' \
  -c 'mcp_servers.rushes.command="<python>"' \
  -c 'mcp_servers.rushes.args=["-m", "rushes", "mcp", "--root", "<session folder>"]' \
  -c 'mcp_servers.rushes.default_tools_approval_mode="approve"' \
  -
```

with the prompt on stdin (`-`), under the same rules as Claude Code: a fresh, empty temporary folder, its own process
group, stopped after `rushes agent --timeout` seconds, the environment passed on untouched.

- `--ignore-user-config` skips your `$CODEX_HOME/config.toml`, so none of your own MCP servers, profiles or approval
  settings apply. Codex still uses its own login.
- `--ignore-rules` skips user and project execpolicy rules; `project_doc_max_bytes=0` loads no project instruction
  file (and the empty folder has none).
- `codex exec` has no flag for an MCP server or an approval policy, so they are `-c` overrides (the help marks `-c`
  deprecated; it is the only way in 0.177.3). `exec` refuses every approval request it gets, so the Rushes tools are
  set to run without asking (`default_tools_approval_mode="approve"`) and `approval_policy="never"`.

What it **cannot** restrict, unlike Claude Code's `--tools ""`:

- **The built-in shell.** Codex has no flag that removes its built-in tools. The adapter turns off the features named
  above (names from the program's feature list), but does not count on it: assume the model still has a shell. It runs
  in the read-only sandbox, which blocks writes and network access, **not reads**: a shell command can read any file
  you can.
- **Turns.** Codex has no turn limit. `--max-turns` is not passed to it; only `--timeout` bounds a Codex session.
- **Your `$CODEX_HOME`.** Only `config.toml` is skipped. Other files there (for example your global instructions
  file) may still load.

A shell command the model runs shows up as a `tool_use` named `shell`, so a session that used it says so. Each
`codex exec --json` line becomes an `AgentEvent`; the parser is tested against a hand-written sample built from the
event names in the program, not against a recorded session.

## Credentials and subscriptions

- Rushes never reads, stores, proxies or logs a credential or token. The agent CLI keeps its own login; the adapter
  starts it with the environment it inherited, untouched, and passes nothing extra.
- Rushes never shares a subscription: `rushes mcp` speaks only stdio to the one agent process that started it; it
  opens no port and there is no hosted or shared session.
- A test enforces the first rule. A fake home folder holds planted credential files and the environment carries
  credential variables. Three sessions then run under a Python audit hook in every Rushes process (the agent command,
  the MCP server and each tool's `rushes` child):
  - a fake-adapter session through every read tool;
  - the Claude Code and Codex adapters, each with a stand-in program (`claude`, `codex`) that starts `rushes mcp`
    itself, from the server config it was given and with its full environment, and makes a tool call;
  - the `llm.*` exfiltration attack through `set`, which is refused before any child starts.

  No credential file is opened and no credential variable is read. A static check keeps credential names out of
  `rushes.agent`.

## What the vendors' terms say

Checked for Claude Code and Codex in December 2026 and recorded in
[ADR 0023](../design/adr/0023-agent-programs-and-vendor-terms.md). Anthropic allows
products to run the unmodified Claude Code, with each person signed in to their own account through Anthropic's own
sign-in. OpenAI describes scripts that use your saved Codex sign-in, but not other applications. Both recommend an API key
for automation. So a key or a local model is the documented route, and a signed-in program is your own choice. `rushes agent` stays a beta command, and no release or
README presents it as a supported way to use a consumer plan.

## Limits

- `rushes agent` runs one-shot sessions only (`claude -p`, `codex exec`). For a conversation, add the server to your
  agent program.
- A background run ends with the connection, and cannot be paused on Windows.
- A wish in plain words works for the finished cut (`rushes_say`). On the storyboard an agent sends exact changes.
