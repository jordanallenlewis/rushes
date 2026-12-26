# Usage reports

> **This is not switched on yet.** Nobody collects these reports: Rushes has no address to send them to, so nothing is
> sent, nothing is written down for sending, and no notice appears. This page describes what the program is prepared to
> do, so that everybody can check it before it is ever used.

Rushes can send one small anonymous report after each finished or failed `rushes run`. The reports are there to answer
a few questions: which steps are slow on which kind of computer, how good the time estimates are, which parts of
Rushes are used, and which steps fail.

## You decide

- Reports are on by default, but **nothing is sent before you have seen the notice**: in the first setup of the
  studio, in `rushes setup`, or at the end of a run in a terminal. The run that shows the notice is not reported. If
  you update from an older version you see the notice too.
- Switch them off at any time in the studio under Settings, in `rushes setup`, or with `rushes telemetry off`. That
  holds at once, deletes the reports that were waiting and forgets the random id.
- `DO_NOT_TRACK=1`, an automated job (`CI` and the variables of common build services) and `rushes run --no-report` keep
  them off, whatever was chosen.

The commands:

- `rushes telemetry status` says whether reports are on, whether anything is sent now, and why not.
- `rushes telemetry show` prints exactly the bytes that would be sent; with a take folder, the report of its last run.
- `rushes telemetry on` and `rushes telemetry off` switch reports on or off.
- `rushes telemetry reset` makes a new random id and deletes the reports that still carry the old one.

## What a report holds

Every field below, and nothing else. A field takes only the values listed here, so none can carry free text. A name
that is not in the list becomes `other`, or `own` for a plugin of yours. The same list for programs is
[`telemetry.schema.json`](../../src/rushes/data/schema/telemetry.schema.json); a report that does not match it exactly
is not sent.

| Field | The question it answers | Values |
|---|---|---|
| `schema` | Which version of this list was the report made with? | `rushes.telemetry/1` |
| `id` | Do these reports come from one installation or from many? A random number, not made from anything on the computer; `rushes telemetry reset` makes a new one. | 32 random hexadecimal digits |
| `version` | Did a release make Rushes faster, slower or less reliable? | a release number such as `0.4.0b1`, or `other` |
| `system` | Which systems must Rushes keep working on? | `windows-10`, `windows-11`, `macos-13`, `macos-14`, `macos-15`, `macos-26`, `macos-27`, `linux-debian`, `linux-ubuntu`, `linux-fedora`, `linux-arch`, `linux-suse`, `linux-other`, `other` |
| `processor` | How fast is each step on this kind of processor? | a model such as `amd-ryzen-9-5950x`, or `other` |
| `graphics` | Which graphics chips are worth supporting and tuning for? | up to 4 models such as `nvidia-rtx-4090`, or `other` |
| `memory_gb` | How much memory may a step plan with? The nearest size in this list. | `4`, `8`, `12`, `16`, `24`, `32`, `48`, `64`, `96`, `128`, `192`, `256`, `512` |
| `paired` | How many paired devices do people use together, and of what kind? One entry per device; `silent` did not answer. | up to 8 of: `cpu`, `cuda`, `rocm`, `coreml`, `directml`, `openvino`, `mps`, `silent` |
| `footage.length` | How does the time grow with the length of the recording? | `under-1-min`, `1-5-min`, `5-15-min`, `15-30-min`, `30-60-min`, `1-2-h`, `over-2-h`, `unknown` |
| `footage.resolution` | How does the time grow with the size of the picture? | `up-to-720p`, `1080p`, `1440p`, `4k`, `over-4k`, `unknown` |
| `footage.rate` | How does the time grow with the frames per second? | `up-to-25`, `26-30`, `31-60`, `over-60`, `unknown` |
| `outcome` | How many runs end without a failure? | `finished`, `failed` |
| `planned_s` | How long did Rushes say the whole run would take? Seconds, rounded to two digits. | a whole number from 0 to 604800, or empty when not known |
| `actual_s` | How far off was that estimate? Seconds, rounded to two digits. | a whole number from 0 to 604800, or empty when not known |
| `steps` | Which steps take the time? Only steps that did work in this run. | up to 28 rows of the fields below |
| `steps.step` | Which step is this row about? | `ingest`, `analyze`, `transcribe`, `retakes`, `plan`, `cut`, `scan`, `picture`, `broll`, `cards`, `layout`, `audio`, `moves`, `matte`, `skin`, `bokeh`, `camoverlay`, `graphics`, `chapterstrip`, `scenes`, `spokentype`, `captions`, `sfx`, `render`, `qa`, `package`, `thumbnails`, `shorts`, `other` |
| `steps.device` | Which kind of device did the step run on? `paired` is another device, `together` is this one and a paired one. | `cpu`, `cuda`, `rocm`, `coreml`, `directml`, `openvino`, `mps`, `vaapi`, `qsv`, `videotoolbox`, `amf`, `paired`, `together`, `other` |
| `steps.makers` | Which engine did the work? `own` is a plugin of your own; its name is not sent. | up to 6 of: `face/yunet`, `face/mediapipe`, `matte/birefnet`, `matte/mediapipe`, `graphics/hyperframes`, `graphics/cinetic`, `depth/flat`, `depth/vda-small`, `asr/faster-whisper`, `audiotag/ced-base`, `own` |
| `steps.planned_s` | Which estimates are wrong? Seconds, rounded to two digits. | a whole number from 0 to 604800, or empty when not known |
| `steps.actual_s` | How long did the step really take? Seconds, rounded to two digits. | a whole number from 0 to 604800, or empty when not known |
| `features` | Which parts of Rushes do finished videos use? | up to 19 of: `moves`, `dissolves`, `broll`, `cards`, `graphics`, `chapter_strip`, `layout`, `camoverlay`, `music`, `ambience`, `sfx`, `captions`, `picture`, `intro`, `outro`, `chapters`, `thumbnails`, `shorts`, `titles` |
| `generators` | Which generators made pictures or clips for the video? `own` is one of your own; its name is not sent. | up to 8 of: `local:diffusers`, `api:openai-compatible`, `local:earshot`, `local:lumen`, `local:flux2-klein`, `cli:codex`, `local:wangp`, `own` |
| `failed_step` | Which step fails most often? | `none`, `ingest`, `analyze`, `transcribe`, `retakes`, `plan`, `cut`, `scan`, `picture`, `broll`, `cards`, `layout`, `audio`, `moves`, `matte`, `skin`, `bokeh`, `camoverlay`, `graphics`, `chapterstrip`, `scenes`, `spokentype`, `captions`, `sfx`, `render`, `qa`, `package`, `thumbnails`, `shorts`, `other` |
| `error` | What kind of failure was it? Only the kind of error, never its message. | `none`, `bad_input`, `engine_unavailable`, `gate_failed`, `internal`, `interrupted`, `licence_blocked`, `locked`, `missing_tool`, `needs_answer`, `profile_invalid`, `publish_refused`, `stage_failed`, `usage` |

Drafts and `rushes eval` are not reported. When a run repeated steps after the final check, the two totals are left
empty, because the plan was not about those.

## What is never sent

Footage, pictures, sound, transcripts, prompts, the names of files, projects and profiles, folders, computer names,
network addresses, account names, keys, and free text of any kind.

Any server on the internet sees the network address a request comes from. It is not part of a report, and the server
that is prepared for the reports neither stores nor logs it: it keeps the report and the day it came in. It uses the
address for a moment to stop floods.

That server runs at Cloudflare, a network provider, which sees more than we keep:

- It sees the network address each report comes from, the time, and the name `rushes` that the program gives itself.
- It keeps a sample of the requests to the sites it serves for its statistics, for at least 31 days
  ([its documentation](https://developers.cloudflare.com/observability/logs/datasets/)). Treat that sample as holding
  network addresses. It is kept apart from the reports.

## How a report is sent

The run writes the report into a small folder next to your settings, and a separate process sends it. That process
ends itself after a few seconds. The run waits one second at most for the report to be written down, and never for the
server. A report that fails is dropped, never tried again. At most 20 wait on disk, for 7 days at most. A redirect is
never followed.

## How long reports are kept

Reports are to be deleted after 90 days, and from backups up to 30 days later: the database can always be restored to any
minute of the last [30 days](https://developers.cloudflare.com/d1/reference/time-travel/). As nobody collects reports yet,
there is nothing to delete today.
