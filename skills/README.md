# Agent skills

Skills are Markdown procedures an AI agent (Claude Code, Codex, Cursor, Gemini CLI, ...) loads when a task matches.

| Folder | What | Licence | Upstream pin |
|---|---|---|---|
| [rushes/](rushes/SKILL.md) | Drive Rushes end to end: profiles, runs, edits.json, QA, private publishing | Apache-2.0 (this repo) | - |
| [talking-head/](talking-head/SKILL.md) | Edit one talking-head take end to end: doctor, run, QA, fix with data, approval, private upload | Apache-2.0 (this repo) | - |
| [review-and-apply-notes/](review-and-apply-notes/SKILL.md) | Turn a person's notes on a finished video into edits.json or profile changes, re-run, compare, report | Apache-2.0 (this repo) | - |
| [auto-editor/](auto-editor/) | auto-editor's own skills (silence/motion cutting, export, effects) | Unlicense | `9974393` (see UPSTREAM.md) |
| [hyperframes/](hyperframes/) | HyperFrames motion-graphics skills (HTML/CSS/GSAP to video), core set | Apache-2.0, modified | `ac281ee` |
| [video-use/](video-use/) | Editing rules and a filmstrip + waveform timeline view for reviewing cuts | MIT | `43cfc56` |
| [packaging/](packaging/) | Titles, thumbnails, hooks, descriptions, retention editing doctrine | MIT | `fdbf39b` |
| [agent-video-editor/](agent-video-editor/) | Pacing, hook, graphics, audio, two recipes and a review checklist, with the source of each number | MIT | `8e32c0a` |

[REFERENCES.md](REFERENCES.md) lists useful skills that are deliberately **not** vendored (licence reasons).

## Install

The skills ship with Rushes, so this works from a pip install too:

```bash
rushes skills list                                   # first-party skills, then the vendored ones
rushes skills install                                # every first-party skill, into ~/.claude/skills
rushes skills install rushes title-craft --agent codex
rushes skills install packaging --dest ./my-skills --dry-run
```

Default folders: `claude` `~/.claude/skills`, `codex` `~/.codex/skills`, `cursor` `~/.cursor/skills`, `gemini`
`~/.gemini/skills`; `--dest` installs anywhere else. A vendored skill is installed only when you name it (or its set,
such as `packaging`), and its `LICENSE` and `UPSTREAM.md` are copied in with it. An existing folder is never
replaced without `--force`: on a clash nothing is copied and the command exits 2. `video-use` and `agent-video-editor`
hold no `SKILL.md`, so they are not installable: Rushes gives them to its AI jobs and serves them over MCP.

Every AI job gets its skills and after them the [house rules](rushes/HOUSE.md), which override them. Which job gets which
skill is in `src/rushes/skill_guides.py`.

With no names, the installer also prints a command to add the third-party editing skills. Run `rushes doctor`
to check the default agent folders for missing or different copies. Check any local changes before replacing them.
The [MCP server](../docs/how-to/mcp.md) serves guides directly, so connecting a client requires no installation of skill files.

## Updating vendored skills

Each vendored folder has `UPSTREAM.md` (repository, commit, date, what was changed) and the upstream `LICENSE`.
Pins are tracked in `components/registry.yaml` (stage `skills`), so `rushes deps check --tier core` reports when
upstream moved. To update: copy the new upstream files, re-apply the changes listed in UPSTREAM.md, bump the commit
in UPSTREAM.md and `rushes deps bump <id> --to <commit>`, run `scripts/scrub_check.sh`.
