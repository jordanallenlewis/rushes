# Progress events (`rushes.event/1`)

`rushes run` reports what it is doing as a stream of JSON objects, one per line: which stage started, how far it is,
which preview it just wrote, each quality gate, and how each stage ended. The review loop, a desktop app and agent
adapters read this stream instead of parsing logs. The JSON Schema is
[`src/rushes/data/schema/event.schema.json`](../../src/rushes/data/schema/event.schema.json); `rushes contract --json`
serves the same schema under `data.events.json_schema`.

## Where the events go

| Target | How | stdout |
|---|---|---|
| `work/events.ndjson` | every run, always | unchanged |
| `--events -` | stdout | events as JSON lines, then the envelope as the **last line** (one line), with or without `--json` |
| `--events fd:N` | an inherited file descriptor (a pipe an app opened; not 1 or 2, use `-` for stdout) | the envelope alone, as without `--events` |
| `--events PATH` | a file, appended to (never truncated; runs differ by `run`) | the envelope alone |

`--events` is opt-in and separate from `--json`. Callers that read stdout as one envelope keep working, because
`run` is a stable command. With `--events -` every stdout line is one JSON object, even without `--json`: events carry
`"schema": "rushes.event/1"`, and the envelope is the line with `rushes_json`. Logs and the human `OK` / `FAILED`
lines go to stderr.

`work/events.ndjson` holds the **current or latest run**. It starts empty when a run starts, under the run lock; the
previous run's stream first moves to `work/events/<run id>.ndjson` (the newest 20 are kept), so an earlier pass, such
as the one before a qa auto-fix re-run, can still be reviewed. A
reader that attaches late, such as a UI opened in the middle of a run or an agent resuming a session, reads the file
from the top and then follows it. Each line is flushed as it is written. The run is over when a `run_end` line
appears.

A run that is killed (SIGKILL, power loss) leaves no `run_end`. A reader that sees no new line for a while should check
whether the run is still alive: the run holds an exclusive lock on `<run folder>/.lock` (`flock`), and the lock frees
itself when the process exits, so a lock that can be taken means the run is gone.

A run that cannot start because another run holds the folder (`locked`) writes nothing to `work/events.ndjson` (that
file belongs to the run holding the lock). On `--events` targets it emits `run_start` and then `run_end` with
`ok: false`, `kind: "locked"`, `message` and `fix`.

## A run

```
run_start
  start  ingest      ... done (cache hit | miss | skip)
  start  transcribe  ... done
  ...
  start  render      progress* preview  done | error | held
  start  qa          gate* preview      done | error
run_end  (ok, failed)
```

In a `dag` run (the default, ADR 0020) stages overlap: their events interleave, each stage's events still lie between
its `start` and its terminal event, and a stage starts only after every stage `run_start.deps` lists for it has ended.
A stage that cannot start yet may say so with `waiting` (`waits_on`: the missing inputs such as `work/words.json`, or
`slot:<lane>` / `memory` / `placement`). A failure cancels only the stages that depend on it: they never start. In a `serial` run
(`rushes run --serial`) every `start` has exactly one terminal event, `done`, `error` or `held`, before the next stage starts. `progress`, `preview`,
`gate`, `frame`, `device`, `considering` and `decided` appear only between a stage's `start` and its terminal event; a `notice` may also
come before the `start`: the run warns ahead of a step that will be slow on this computer. `seq` counts from 0 with no gaps, and every
event of a run carries the same `run` id. A stage that fails ends with `error`; a serial run stops there. `run_end` has
`ok: false` and `failed` names the stage. An interruption (Ctrl-C) or an unexpected exception still gives the open
stage its `error` event (`interrupted` or `internal`) and the run its `run_end`. `rushes.events.check_sequence(events)`
checks all of this. It returns an empty list for a well-formed run.

### A run that waits for a person

With `review.signoff`, the run waits after the scan for cut approval and before rendering for look and package approval.
With `review.storyboard = "ask"`, heavy steps wait for storyboard approval. In a run of an agent program where
you asked for the sign-offs, the vertical cuts (`shorts`) are held like the render, and `rushes mcp --sign-off none` holds both
without that setting. Nothing failed, so there is no
`error`. The stage ends with `held` and the run with

```json
{"type": "run_end", "ok": false, "failed": null, "waits_for": "signoff", "group": "look",
 "message": "...", "fix": "review, then `rushes signoff look ...`"}
```

`waits_for` is `signoff` (`group` names the sign-off that comes next) or `storyboard`. When another stage of the same run
did fail, `failed` names it and `waits_for` is absent. The envelope of `rushes run --json` keeps `ok: false`, the kind
`gate_failed` and exit code 1, and has `waits_for` and `group` in `data`.

When an approved item is missing, `held` and `run_end` include `storyboard_missing: true` in ask mode.
In auto and off modes the `error` event carries the same flag. The envelope's `data` includes it in every mode.
Show the message and offer to retry or edit the storyboard. The approval still stands.

Where a step finds no way to make an approved item, for example a card without room beside the face, `held` has no
`storyboard_missing` and `message` asks once: "Continue without it?". Approving the storyboard again is the yes. It holds
for later runs while the reason is the same.

## Reporting progress

The execution graph includes stages that write empty results or pass their input through unchanged.
For progress, start with `run_start.stages` and exclude the keys of `run_start.unneeded`. This optional map
gives a short reason for each exclusion. Merge any `done.nothing_to_do` map as results arrive. For example,
a face search may find no presenter. Renumber the remaining steps and give excluded stages zero duration
when estimating time along a dependency path. The original indices and dependency edges still describe execution.

`rushes status --json` includes the accumulated `unneeded` map. Both status and `run_start` include
`cut_mode` so a viewer can distinguish highlights from word and silence cuts. Older streams may lack these
fields. A `done` event with `cache` set to `skip` also identifies work to exclude. The event log retains
decision records even when they offer no editing choice.

## Fields

Every event has `schema`, `type`, `seq`, `t` (Unix seconds), `run` and `stage` (`null` on `run_start`, `model` and `run_end`).

| Type | Fields |
|---|---|
| `run_start` | `unneeded`, `cut_mode`, `stages` (this run's stages, in order), `take`, `outdir`, `profile`, `mode` (`serial` or `dag`), `deps` (stage -> the stages it waits for), `stage_plan` (heavy stage -> preflight engine, concrete model, lane, candidates, decision and remote cold-start wait) |
| `waiting` | before a stage starts: `waits_on` (missing inputs, or `slot:<lane>` / `memory` / `placement`), `lane` once placed |
| `start` | `layer` (source, words, safety, picture, gate, derived), `index` of `of`, `lane` (`cpu`, `gpu:<backend>`, `remote:<machine>`) |
| `progress` | each when known: `fraction` (0-1), `piece` of `pieces` (0-based: the piece just finished; absent on progress inside a piece), `frames` (done so far), `fps`, `eta_s`, `message`; `heartbeat: true` marks a runner-generated update for an otherwise silent stage |
| `preview` | `path` (relative to the run folder), `kind` (`image` / `video`), `piece` |
| `gate` | `gate` (the name in `out/qa.json`, or `render.frame_count` / `render.av_duration`), `ok`, `warn_only` |
| `frame` | a live frame: `path` (`work/live/<stage>.jpg`, run-relative), `kind` (`frame`, `matte`: the source with the mask laid over it, `overlay`), and when known `t_out` (output seconds), `piece`, `captioned` (the captions are already in the picture) and `kept` (the number of the copy kept as `work/live/<stage>/<kept>.jpg`) |
| `device` | where the stage's engine runs: `backend` (`cpu`, `gpu:<backend>` such as `gpu:vulkan`, or `remote:<machine>`, the worker's own label, never a host name) and `engine` (`<family>/<name>`); once per engine and backend in a stage, so a fallback shows as a second `device` |
| `notice` | something to know or fix, while the stage runs or before it starts: `kind` (`warning` or `notice`), `message`, `fix` (one command or setting, may be empty), and when known `models` (the ones it names) and `video_t` |
| `considering` | agent mind: `message` (what is being decided), `candidates`, `criteria`, `scores` (one per candidate) |
| `decided` | agent mind: `message`, `reason`, `chosen` (null: nothing placed), `rejected`, `confidence` (0-1), `decision_id` (the R2 id, e.g. `move:0123456789`), optional `candidates` |
| `done` | optional `nothing_to_do`, `secs`, `cache`: `hit` (cached result reused), `miss` (the stage ran), `skip` (the taste leaves the stage off); `note`: why, when known: `stages.skip`, `profile: <stage>.enabled = false` (a stage switched off in its section, such as `profile: matte.enabled = false`; it still writes its empty record, so its `secs` is not zero), `take store` (a hit copied from another taste's run of the take); `lane` |
| `error` | `kind` (an [error kind](cli.md#error-kinds-and-exit-codes)), `message`, `fix`, `secs`, `lane`, and optional `title` and `detail` (the same in plain words), `reportable` (it looks like a fault in Rushes) and [`failed_checks`](cli.md#commands) with the full list of failed checks |
| `held` | the stage waits for a person. Fields include `waits_for` (`signoff` or `storyboard`), optional `group` or `storyboard_missing`, `message`, `fix` and `secs` |
| `model` | the local model the run will ask, `stage` null: `state` (`loading`: its server loads it again after a sleep; then `ready`, or `down` when it did not come), `secs` since it was asked. Nothing is sent for a model that is awake |
| `run_end` | `ok`, `failed` (the stage, or `null`), `secs`; when the run waits for a person: `waits_for`, `group`, `message`, `fix`; when the run could not start: `kind` (`locked`, or the error kind of an engine or model that is missing), `message`, `fix` |

An optional `video_t` gives the output video time in seconds for a notice or decision. Event time `t` measures run time and cannot locate a video frame.

For a scripted line with multiple attempts, `retakes` sends `take of line N` with candidates in recording order. Each has a label, source filename, clip-relative start and duration in seconds, score, short evidence and a recommended flag for the chosen attempt. The chosen and rejected offsets remain in joined recording time.

New optional fields may be added within version 1. A change to an existing field, or a new required field, means
`rushes.event/2`.

## What the stages report

| Stage | Progress | Previews | Gates |
|---|---|---|---|
| matte, skin, bokeh | every piece (skipped pieces too), with frames, and inside a long piece; a live `frame` of the frame just made (matte: `kind: matte`) | - | - |
| render | every window, or part of a long one (the first 80 %, with a live `frame`), and inside it; several are made at once and reported in the order of the edit; then the delivery encode as it runs; the single-pass fast path as its encode runs | `out/master.mp4` | its own failures (`render.frame_count`, `render.av_duration`) |
| moves, broll, cards, layout | one per option weighed (also a `considering` + `decided` pair each, with the decision id) | - | - |
| qa | - | `out/contact.jpg` | every gate, `warn_only` flagged |
| audio | - | - | only a gate that failed |
| analyze, scenes, spokentype, thumbnails | a `fraction` as they work, some with a `message` | - | - |
| other stages | `start` and `done` / `error`, some with a `notice` or a `decided`; any stage may send a `message` while it waits for a model or a device | | |

Without a `fraction`, `piece` of `pieces` gives one. `fps` comes from `frames` and the stage's elapsed time, and `eta_s`
from `fraction` and the elapsed time. Durations, fps, ETA and the throttle use a monotonic clock; only `t` is wall
time. Progress is throttled to one event every 0.2 s per stage. The last piece and `fraction: 1` always get through.
The fraction counts frames (frames done of the stage's frames), so it never runs backwards between pieces of
different lengths.

### Inside a piece

A piece can take minutes (a CPU matte of a long shot), so the long stages also report while a piece runs: `progress`
with `fraction` and `frames` (and the derived `fps` / `eta_s`) but **no** `piece`, at most every 0.75 s for each piece that
is being made (render can make several at once), and a live
`frame` of the frame just made (with `t_out` and `piece`) at most every 1.5 s. Where the count comes from:

- matte: the engine's frame loop (`rushes.engines.matte.run_matte`, every core engine); a remote worker sends its
  counts back as `{"frames": n}` lines and the live frame is then the source frame at that point. An out-of-process
  plugin engine reports per piece only.
- skin: the retouch loop. bokeh: both passes, the analysis pass as the first quarter of a piece, so `frames` there
  counts frame-equivalents.
- render: ffmpeg's own `-progress` output, read while each window, the delivery encode or the fast-path encode runs.

Nothing a stage computes changes: the counts are reporting only, and a stage that is a cache hit sends none.

## Live frames and devices

Long stages keep `work/live/<stage>.jpg` up to date: a JPEG about 480 px wide (quality 70), replaced atomically (a
temporary file, then a rename), at most once every 1.5 s per stage, each announced by a `frame` event. The file name
stays the same, so a viewer adds the event's `seq` as a cache-buster. `rushes serve` serves it at
`/media/<take>/<profile>/live/<stage>.jpg`. Making a frame never fails a run: a frame that cannot be read is logged
and skipped. On Windows there are no live frames. Up to 600 copies per stage and run stay in `work/live/<stage>/<k>.jpg`
for scrubbing. Engines report where they run with `device` when they run (`BoundEngine.note_engine`); stages without an
engine send none.

## Reading the stream

From stdout:

```python
import json, subprocess

p = subprocess.Popen(["rushes", "run", "take/", "--json", "--events", "-"], stdout=subprocess.PIPE, text=True)
for line in p.stdout:
    msg = json.loads(line)
    if "rushes_json" in msg:  # the envelope: the last line
        envelope = msg
    elif msg["type"] == "progress":
        print(msg["stage"], msg.get("fraction"), msg.get("eta_s"))
p.wait()
```

From a pipe, which keeps stdout for the envelope: open a pipe, pass the write end with `--events fd:<n>` (and
`pass_fds` in Python), and read the other end.

From the run folder, as a late reader: read `work/events.ndjson`, then follow it (`tail -f`) until `run_end`.

Read a live stream (stdout or a pipe) continuously. Events are written synchronously, so a reader that stops reading
fills the pipe buffer (64 KiB on Linux) and then blocks the run until it reads again. A reader that closes the pipe
does not block the run: its sink is dropped. The work file never blocks.

## For stage authors

Stages report through `ctx.events`, which knows nothing about where events go:

```python
for k, piece in enumerate(pieces):
    ...
    ctx.events.progress(piece=k, pieces=len(pieces), frames=done_frames)
ctx.events.preview(ctx.o("contact.jpg"))
ctx.events.gate("frame_count", ok)
```

A loop over frames reports inside its piece with `rushes.events.tick`, a no-op outside an open piece, so engines and
helpers call it on every frame without knowing about runs:

```python
with ctx.events.piece(piece=k, pieces=len(pieces), before=done_frames, frames=piece.frames, total=all_frames,
                      t_out0=piece.out0, fps=fps):
    run_the_piece()            # inside: for i, frame in enumerate(...): tick(i + 1, image=frame)
```

`image` (and a matte's `alpha`) may be a function: it is called only when a live frame is due.

The runner emits `start`, `done` and `error` itself. Outside a run (unit tests, `rushes review`) every call does
nothing. A sink that fails, for example a reader that went away, is dropped with a log line and never fails the run.
CI (`RUSHES_VALIDATE_ARTIFACTS=1`) checks every event against the schema as it is emitted.
