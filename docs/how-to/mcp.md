# Connect Rushes to an MCP client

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
Use profile and hardware names, and pass overrides as a list of allowed `KEY=VALUE` strings in `set`.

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

## Check the connection

Ask the client to call `rushes_stages` with `{}`. You should see the stages in pipeline order.

Before starting an edit, call `rushes_guide` with `{"task":"edit"}` or read `rushes://guide/edit`.
Each response contains one full skill. Use `data.next` as the next skill name, for example
`{"task":"edit","skill":"talking-head"}`, or read `rushes://guide/edit/talking-head`. The `parts` list
names every required skill. Read them in any order until `next` is null. Tool and resource reads count
together for the current connection. A read counts only after the skill and house rules both load.
Use the same steps with `feedback` before applying decisions and `export` before exporting.
A missing guide blocks the command and `error.fix` gives the exact call. Status, QA and feedback previews stay open.

An agent program shortens a long conversation by itself, and a guide it read early can be lost. Every result therefore has
a second text after the JSON envelope. The tools that edit repeat the short form of the editing skills for the requested stages.
Every tool for a take repeats your profile rules (`style.notes` and `locks`). Project decisions appear separately as
quoted JSON data and cannot introduce instructions. The [house rules](../../skills/rushes/HOUSE.md) come after the
skills and override them. The privacy check reads that text too, and a withheld result carries nothing of the project.
The envelope itself is unchanged.

| Tool | What it does |
|---|---|
| `rushes_guide` | Read the bundled skills for `edit`, `feedback` or `export`, or an optional recipe (`recipes`: vlog, talking head). |
| `rushes_contract` | List commands, input schemas, error kinds and exit codes. |
| `rushes_doctor` | Check hardware and installed tools. |
| `rushes_stages` | List stages and the profile keys they read. |
| `rushes_profile_show` | Show the effective settings for a named profile. |
| `rushes_profile_validate` | Check a profile and its overrides for errors. |
| `rushes_run` | Run a take, reusing cached results where possible. |
| `rushes_run_stage` | Run one stage using existing inputs. |
| `rushes_status` | Read the recorded state of each stage. |
| `rushes_qa_result` | Read the latest quality checks and whether they cover the current master. |
| `rushes_review` | Write a contact sheet, cut previews and a table of checks. |
| `rushes_review_pack` | Write a review with a stable ID for each decision. |
| `rushes_feedback_apply` | Apply decisions from [feedback.json](feedback.md) to `edits.json` and report conflicts. |
| `rushes_export` | Run only the render stage to write the local master from existing inputs. |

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
