# retakes

**Layer:** words

## What it does

Automatic selection, including script matching and model suggestions, runs only for confirmed English.
For other languages, mixed recordings or uncertain speech, the stage writes an empty flag list.

Flags sentences that should not reach the edit: dropped takes (the speaker said it again, so the last take wins), pure-filler sentences, talk aimed at the editor ("let me say that again"), and optionally short fragments. Flags are deterministic. An optional language model can add more flags, but it can only add: it never removes a flag the code set.

## Status

**Full.** The deterministic detector and the optional LLM pass are both in. On the roadmap: CrisperWhisper as an opt-in plugin, so that spoken fillers ("um", "uh") appear in the transcript verbatim. Its weights are non-commercial, so it is never a default.

## Why this tool

Plain code, no external model needed. A sentence counts as a dropped take when one of the next two sentences opens with at least `min_shared_words` identical words and the restart is at least as long (or the shared run covers half of the first sentence). Filler sentences are those made only of filler words. Editor talk is matched by regexes.

This is deliberate: the model is only a helper, and every LLM answer is checked against a JSON schema and against the known sentence ids before it is used. If the model fails, the deterministic flags stay.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| A local LLM (llama.cpp server with an Apache-licensed model) | MIT runtime; weights per model | Used as the optional helper through any OpenAI-compatible endpoint. |
| CrisperWhisper | Weights CC-BY-NC-4.0 | Plugin only. Roadmap. |
| Other open retake removers | various | Used as reference only. |

## Profile keys it reads

`[retakes]` and `[llm]`, plus `transcribe.language` and `scan.secrets`, `scan.pii` and `scan.words` (what is hidden from a hosted LLM).

| Key | Default | Meaning |
|---|---|---|
| `retakes.enabled` | `true` | Detect and cut retakes, false starts, filler and editor talk. When false, nothing is flagged. |
| `retakes.min_shared_words` | `3` | A sentence restarted by one of the next two with at least this many identical opening words is a dropped take. |
| `retakes.filler_words` | um, uh, erm, ah, hmm, so, yeah, okay, ok, like, you, know, right, well, and | Words that make a sentence pure filler when it has nothing else. |
| `retakes.editor_phrases` | regexes such as `\bscratch that\b`, `\btake two\b` | Talk aimed at the editor; matching sentences are cut. |
| `retakes.cut_fragments` | `false` | Also cut 1 to 3 word fragments that do not end a sentence. |
| `retakes.script` | `""` | A text file in the take folder with the script or its key lines: one take of each line is kept. |
| `retakes.script_pick` | `"last"` | Which one: `last` (the last complete take) or `best` (the best score). |
| `retakes.llm` | `false` | Ask the configured LLM to flag false starts, tangents, asides and filler too. |
| `llm.provider` | `"auto"` | `auto` (a local server if one answers), `none`, `openai-compatible`, `openai`, `anthropic`, `cli:claude-code` or `cli:codex`. |
| `llm.base_url`, `llm.model`, `llm.api_key_env`, `llm.timeout`, `llm.max_tokens` | see [profile reference](../profile-reference.md) | Provider settings. Keys are read from the named environment variable, never from the profile. |

## Inputs and outputs

- The stage reads `work/sentences.json` and `work/transcribe.json`. With a script it also reads the script, `work/words.json`, `work/ingest.json`, `work/voice.wav` and `edits.json`.
- `work/flags.json`: `{schema, flags: {"<sentence id>": ["retake", "filler", "editor", "fragment", "false_start", "tangent", "aside_to_editor", "other_take"]}}`, only for flagged sentences. `model` lists the labels the LLM added. With a script, `script` holds every take of each line, the one kept, the runner-up and why.

The `cut` stage (its `words` engine) drops every flagged sentence unless `edits.json` lists it under `keep`.

## The best take of each scripted line

Put the script in the take folder, one line of it per text line (blank lines and lines that start with `#` are skipped), and set `retakes.script = "script.txt"`. With each line recorded in its own files, also set `ingest.clips = "line*"` (see [ingest](ingest.md)).

Each sentence goes to the script line it shares most words with, and neighbouring sentences that carry the line on are one attempt. An attempt is complete with at least 80 % of the line's words, its end included. `script_pick = "last"` keeps the last complete one. `"best"` keeps the one with the best score: completeness, less fillers, restarts, other words, pauses over 0.6 s and an uneven level (equal: the last). With no complete attempt the fullest is kept and the reason says so. The others get the flag `other_take`, so the cut drops them. Speech that matches no line stays.

The stage logs a table with the line, the attempts found, the take, why, and the runner-up. To choose another take, copy its `t` from there (or from `flags.json` `script`) into `edits.json`:

```json
{"schema": "rushes.edits/2", "takes": [{"line": 2, "t": 14.7}]}
```

`t` is any moment inside the take, so the choice holds when the transcript is made again. If no take of that line is there any more, the rule decides and the reason says so.

The words engine plays the chosen takes in script order. Off-script speech keeps its place between takes.
When the recogniser joins two complete lines into one sentence, each line gets its own word range
(`w0` through `w1` in `flags.json`). Choosing a later take of one line keeps the other line intact.
A sentence-level `keep` restores the whole sentence.

## GPU and hardware

CPU only. The optional LLM runs wherever you host it.

## How to drive it

```
rushes run <take> --profile talking-head --only retakes
rushes run <take> --profile talking-head --set retakes.enabled=false
rushes run <take> --profile talking-head --set retakes.min_shared_words=4 --only retakes
rushes run <take> --profile talking-head --set llm.provider=openai-compatible --set retakes.llm=true --only retakes
```

To rescue a sentence that was flagged wrongly, put its id in `edits.json` under `keep`. To remove one the detector missed, put it under `cut`.

## How to update the tool

Registry ids: `retake-false-start-detector` (built into Rushes, nothing to update separately), `local-llm-via-llama-cpp-server`, `crisperwhisper` (plugin, roadmap).

```
rushes deps check local-llm-via-llama-cpp-server
```
