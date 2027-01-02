# The local API (`rushes serve`)

`rushes serve` runs the local API and the web UI for a folder of takes. Most endpoints are one CLI command, or a
read-only view of files a run wrote. The rest serve the studio itself: settings, uploads, paired devices, and playing an
edit before it is made. The full spec is OpenAPI 3.1 in
[serve-api.yaml](serve-api.yaml). `rushes contract --json` lists the endpoints under `data.serve`, with the CLI
command each one mirrors and the capability flags.

```sh
pip install 'rushes[serve]'                 # starlette, uvicorn, websockets, segno: all BSD-3-Clause
rushes serve --root ~/videos --open         # 127.0.0.1, a free port; opens the browser
```

## Plugin controls

`GET /api/plugins` lists the local catalogue without launching anything. Owner responses include
`setup_eligible`, `setup_suggested` and `setup_reason` for each plugin. Setup uses `setup_disk` and
`setup_available_bytes` to check the whole selection alongside model downloads. Saving **Extras** records
the selected IDs in `features`. New studio projects copy only ready, eligible IDs into `plugin_suggestions`.
The storyboard still requires a choice for each part.

The owner can send
`{"id":"graphics/cinetic","action":"install"}` to `POST /api/plugins`. Install and update return a supervised
Setup job. Poll, pause, resume or cancel it through the existing run endpoints. Remove affects only an idle managed
copy. Keep and disconnect refer to the person's own files. Reset clears a standing refusal.
The `allow` action also takes a profile name. It records permission in the owner's editable copy of a taste.
The storyboard offers the local preview at `GET /api/takes/{take}/storyboard/plugin/{beat}` after the
person [chooses a plugin for that part](storyboard-changes.md#choose-a-plugin-for-a-part).
`GET /api/plugins/samples/{name}` checks the packaged WebM or WebP against its release digest.

## Starting it

| Flag | Default | What |
|---|---|---|
| `--root DIR` | `.` | the folder whose subfolders are takes (a take is a folder with a video file or a `_rushes/` run folder) |
| `--host ADDR` | `127.0.0.1` | the bind address: loopback, or a private LAN address (see [LAN](#on-a-lan)) |
| `--port N` | `0` | `0` picks a free port |
| `--new-token` | off | replace this root's saved server token (existing browser sessions must reopen the printed URL) |
| `--open` | off | open the default browser, on an address that works once and does not hold the token |
| `--ui DIR` | packaged UI | the built web UI (`index.html` and its assets). Without one, `/` is a placeholder page |
| `--profile-path DIR` | - | extra profile folders. `<root>/profiles/` is always searched, but its profiles may set services, keys and programs only when you name that folder here ([why](../profiles.md#where-profiles-live)) |
| `--runner COMMAND` | - | what an edit starts instead of `rushes`, with the same arguments (`run <take> --profile ... --json --events fd:N`), for example to queue it on another computer. It writes the events to that descriptor and the answer to standard output, as `rushes run` does. An argument list, never a shell; only this command line sets it, no request can |
| `--no-account` | off | nobody signs in to shared tastes, rates or publishes in this studio (see [Behind a proxy](#behind-a-proxy)) |
| `--supervised API` | off | for a program that runs the server, such as the [desktop app](#under-the-desktop-app) |
| `--json` | off | errors as a v1 envelope |

When it is ready, it prints one JSON line on stdout and nothing else:

```json
{"url": "http://127.0.0.1:41817/?t=...", "token": "...", "port": 41817, "host": "127.0.0.1", "root": "...", "pid": 1234, "lan": false, "api": 1, "api_min": 1, "version": "0.3.1"}
```

The desktop app or a script reads this line. Logs and the human URL line go to stderr. Stopping the server (Ctrl-C)
cancels the runs it started.

### Behind a proxy

The account of [shared tastes](shared-styles.md#your-account) belongs to the person at the computer Rushes runs on. A
proxy on that computer connects from it for everybody, so a request with one of the headers `Forwarded`,
`X-Forwarded-*`, `X-Real-IP`, `Via`, `X-Client-IP`, `True-Client-IP` or `CF-Connecting-IP` counts as another device: the
studio works, and says that signing in works only on the computer itself. What else is only for the person there, such as
allowing downloads, opening folders and updating, is refused in the same way.

- **nginx and HAProxy send none of these by themselves**, so whoever comes through one looks like the person at the
  computer: set `X-Forwarded-For`, or start with `--no-account`. The same is so for a proxy that removes these headers.
- **An SSH tunnel looks local too** (`ssh -L`): whoever has the tunnel and the studio's link can use the account. Use
  `--no-account` when that is not only you.

`--no-account` switches off only the account. For the rest, only the header says that somebody is not at the computer.

### Under the desktop app

`rushes serve --supervised N` is for a program that starts the server and owns it. `N` is the version of this API the
program speaks.

- The server takes versions `api_min` to `api` and refuses any other before it opens a port: one line of JSON on stdout,
  an error envelope whose `data.update` is `"engine"` (this Rushes is the old side) or `"app"` (the caller is), and exit
  code 2. The program checks `api` in the ready line the same way.
- The token is made for this launch only. It is not written to disk or to stderr, and the root's saved token stays as it
  is, so a browser that is open on the same root keeps working.
- The server stops when its standard input closes. The program closes it to quit, and the system closes it when the
  program crashes, so no server is left behind on any platform.

## Answers

Every JSON answer is the v1 envelope of `rushes ... --json` (`rushes_json`, `command`, `ok`, `data`, `error`,
`warnings`). An endpoint that mirrors a command runs that command's own code in-process (`rushes.cli.call`) and
returns the envelope the command would print. A test compares the two for `status`, `review-pack`, `signoff status`
and `contract`. The HTTP status follows the error kind:

| Status | When |
|---|---|
| 200 / 202 | ok (202: a run was started) |
| 400 | `usage`, `bad_input`, `profile_invalid` |
| 401 / 421 / 403 | no or wrong token / foreign Host / foreign Origin |
| 404 | not there yet (the `fix` names the command that makes it), or outside the root |
| 409 | `locked` (a run holds the folder), `gate_failed` |
| 501 | Windows cannot suspend an editing run. Model downloads can still pause. |
| 503 | `missing_tool` (ffmpeg, or no `xdg-open` for the open-folder endpoint) |
| 415 | a POST without `Content-Type: application/json` (cancel, pause and resume may come without a body) |
| 411 / 413 / 416 / 429 / 507 | an upload without `Content-Length` / over the upload limit / with a chunk out of place / while 2 others run / that would leave under 1 GiB free |
| 413 | a JSON body over its limit: 64 KiB for most endpoints |
| 429 / 502 | one test, check or sign-in at a time / an answer of the shared tastes site that makes no sense |
| 500 | any other error |

## Endpoints in short

The most used ones. [serve-api.yaml](serve-api.yaml) has all of them, also the storyboard, profiles, paired devices,
sharing, updates, and renaming, deleting and hiding projects.

| Endpoint | Mirrors |
|---|---|
| `GET /api/contract` | `rushes contract` (with `serve.capabilities`, among them `feedback`, `draft`, `pause`, `open_folder`, `outputs`, `frame_history`, `cam_corner`, `signoff`: run bodies take `"signoff": true`, `new_take`, `upload`, `example`, `source_media`, `ai_services`, `setup`, `thread`, `versions`, `edits`, `upload_resume`, `doctor`, `keep`, `telemetry`; a server that fetches footage itself also says `imports`, which `rushes serve` never does) |
| `GET /api/ai?profile=` | List services for a taste or omit `profile` for the default. `own` includes inherited choices. `here` means the file itself sets a choice. `can_choose` means the studio can change it. |
| `POST /api/ai/signin {service, device?}` | start `cli:claude-code` or `cli:codex` sign-in on the computer running Rushes when the row reports `signin`. Device mode requires both `device` and `terminal` so the program can display instructions directly. Waits up to ten minutes for exit. Check `GET /api/ai` again for status. |
| `POST /api/ai/test {service, profile?}` | one short text request to `local` (up to three minutes), an API provider, `cli:claude-code` or `cli:codex`; nothing is sent when it is not set up; one at a time (429) |
| `POST /api/ai/choose {service, model?, profile?}` | Save `none`, `local`, an API or a signed-in program in a profile. Omit `profile` to set the default. Use `inherit` to remove a profile choice. `off_too` lists profiles that now inherit No AI. |
| `POST /api/profile/save {answers, overwrite?, set?, copy_of?}` | Pass the source taste as `copy_of` when copying. No AI on either side keeps AI off. |
| `GET /api/setup`, `POST /api/setup {}` | Legacy status and dismissal. |
| `GET /api/setup?version=1`, `POST /api/setup` | With `first_setup`, read the installation journal and submit named answers with the last revision. A stale revision returns 409. Only the local owner can see defaults and save. |
| `POST /api/setup/storage {}` | Check the host’s projects, model, cache, settings and temporary folders. No paths are accepted. |
| `POST /api/setup/movie`, `GET /api/setup/movie/{key}` | Make a private edit from the bundled clip. Read its checks, play it with range requests, then POST `{release: key}` to release it. A transcript fallback cannot prove speech. |
| `GET /api/setup/tools`, `POST /api/setup/tools` | list missing tools with sizes and licences. Post `{}` for all first-choice tools or `{"runtimes":["faster-whisper","onnxruntime","mediapipe"]}` with only the runtimes selected in Setup. Poll `GET /api/runs/{run_id}` for its result |
| `GET /api/telemetry`, `POST /api/telemetry {enabled?, seen?, reset?}` | `rushes telemetry status`, `on`, `off`, `reset`: the [usage reports](telemetry.md), which are not collected yet |
| `GET /api/telemetry/report` | `rushes telemetry show`: the exact text of a report |
| `POST /api/setup/check {}` | a short test that says what ran where, with measured times only; one at a time (429) |
| `GET /api/hardware` | this computer's GPUs and CPU, the worker set up by address, who has the GPU reserved and other programs using a lot of its memory |
| `GET /api/hardware/live` | one sample per request, with memory in MiB, load in percent and temperature in °C. Unavailable readings are null. The last ten completed stages per device come from run schedules. |
| `POST /api/profile/preview` | send a saved `profile` name or draft `answers` and optional reviewed `set`. Returns an ID for a sample still illustrating framing, blur and captions. |
| `GET /api/profile/preview/{id}` | preview status and picture coordinates for the beforeafter route with `view=before` or `view=after`. The server holds up to 12 previews in memory. |
| `POST /api/hardware {gpu?, worker?, reserve?}` | choose the devices and `"reserve": "run"` or `"studio"` (`hardware.*` in `settings.toml`) |
| `POST /api/hardware/release {}` | give up every GPU reservation on this computer (`rushes setup --release`); stops no run |
| `GET /api/takes` | the takes under the root, their run folders and states. For each run, `master` says whether the video exists. `checks` gives the counts `passed`, `warned` and `failed`, or `null` if the result is unknown. Older servers omit it. A `done` status alone says nothing about checks. |
| `GET /api/profiles` | `rushes taste list` (name and description; the tastes a run of this server can use) |
| `GET /api/hub`, `POST /api/hub {enabled}` | `rushes taste hub`: whether [shared tastes](shared-styles.md#on-the-internet) are on here and who is signed in (never the sign-in itself). `GET` asks nobody. From another device or through a proxy `here` is `false`, and nothing about the account is in the answer; `account` is `false` with `--no-account`. `ending`: signed out, and the site has not heard of it yet |
| `GET /api/hub/account` | Refreshes desktop identity and permissions. Legacy grants return `{handle, may_write, why_not, since}`; `why_not` is null or `{code, message}`: `read_only` (paused for everyone), `muted` (this person, the reason is on their account page) or `no_handle`. 409 `signed_out` when it does not; the sign-in is then gone here too |
| Every route below that signs in or out, publishes, withdraws, changes the texts of a taste, keeps one, rates, comments or reports, `GET /api/hub/account` and `POST /api/hub` | only from the computer `rushes serve` runs on: 403 `not_here` for any other device, also one with the token, and for whatever a [proxy](#behind-a-proxy) passed on |
| Every `POST` below for shared tastes | only from the studio's own page (`Origin`), and no `GET` from a page elsewhere (`Sec-Fetch-Site`): 403 `confirm`. While the site is not open: 503 `closed`, without a request |
| `GET /api/hub/styles`, `GET /api/hub/styles/{handle}/{name}`, `.../poster.jpg`, `.../clip.mp4`, `GET /api/hub/updates` | `rushes taste search`, `look`, the preview picture made again here, the preview clip passed on, `update`. The page never talks to the hub itself. The list also takes `screen` (`wide`, `upright`, `square`), sorted out here: `page` in the answer is the last page that was read. `shelves=1` adds the first page by kind of video. `?version=` on a picture or clip names the version the page shows; without a sample of that version there is none. One taste also has `used` (your own finished videos and tries, known here only) and `takes` (what the hub takes now) |
| `POST /api/hub/styles/{handle}/{name}/compare {with, version?}` | what the taste does differently from one of your tastes, in words, and `settings`: all that the installed taste does differently from the built-in one it builds on, read from its file and its lock together. `gone` names what this Rushes no longer has. It fetches the taste, checks it and keeps nothing of it |
| `POST /api/hub/styles/{handle}/{name}/look {take, seen}`, `GET /api/hub/looks/{id}`, `POST /api/hub/looks/{id}/stop {}`, `GET /api/hub/looks/{id}/video.mp4` | a quick look: the first 30 seconds of a project drafted in the taste, made in the cache folder. The project is only read and `GET /api/runs` does not list it. One at a time: a new one ends the one before. `state` is `running`, `done`, `failed` or `stopped`; `GET /api/hub` has the one there is as `look`. 404 `no_look` when it is over |
| `GET /api/hub/saved`, `POST /api/hub/saved {style, saved}` | the tastes somebody keeps for later, in `hub-kept.json` beside the settings. Nobody is told what you keep. The hub is asked only when you keep a taste that this server has not shown since it started. Only from the computer `rushes serve` runs on |
| `POST /api/hub/styles/{handle}/{name}/describe {good_for?, not_for?, videos?}` | change what people read about a taste of yours, without a new version; `videos` only where the hub keeps them |
| `GET`, `POST /api/hub/styles/{handle}/{name}/comments`, `POST /api/hub/comments/{id}/remove`, `POST .../rating/remove`, `GET /api/hub/people/{handle}` | read and write comments, take back a comment or rating of yours, the tastes of one person |
| `POST /api/profiles/{profile}/back {}` | undo an update of a shared taste, keeping your own changes. Asks no hub |
| `POST /api/hub/styles/{handle}/{name}/get`, `/fork`, `/withdraw`, `POST /api/profiles/{profile}/update`, `/remove` | the commands of the same names: first the answer says what would happen, `"yes": true` does it. `get`, `fork` and `update` then need `seen`, the version that was shown (`get` and `fork` take `version` for one chosen on purpose); so do `/look` and `/try`. When the hub offers another version by now, nothing is done: 409 `changed`, with `data.latest` |
| `POST /api/hub/styles/{handle}/{name}/try`, `/rating`, `/report` | `rushes taste try` (202 with `run_id`), `rate`, `report` |
| `POST /api/hub/signin {method?, session_only?, unlock?}` | Open the system browser by default. Use `code` for another device. On `store_locked`, offer Unlock or This session only. Poll `GET /api/hub` for `signin.state` (`waiting`, `confirm`, `done`, `failed`). Use `signed_in` and `label` even if `handle` is empty. `?signin=1` limits the answer to attempt and state for the shell. |
| `POST /api/hub/signin/answer {yes, attempt, handle?}`, `POST /api/hub/signout {}` | Cancel with `false`. Only a code grant asks for local confirmation of the account shown. Sign-out forgets the local sign-in even offline. |
| `GET /api/hub/library?list=saved` or `?list=published` | On this computer only. A dated read-only list for this sign-in. Add `&cached=1` for no network. Website saves require separate approval. |
| `POST /api/hub/library` | On this computer only. Send `{"clear":true}` to remove the downloaded website list, or `{"picture":true}` or `false` to choose the public maker picture and name. |
| `POST /api/profiles/{profile}/publish` | `rushes taste publish`: the first answer is exactly what becomes public and its hash. It is sent only with that hash (`seen`), the taste's name typed by the person (`confirm`) and from the studio's own page |
| `POST /api/takes {name, exist_ok?}` | make a new take folder under the root (201; 409 when it exists, unless `exist_ok`) |
| `POST /api/takes {file}` | a new project called after a recording; the next free name, never an existing one |
| `GET, POST /api/takes/{take}/start {name?, style?, shape?, length?, about?}` | what the start page shows of a project before its first storyboard; `storyboard/make` and `run` hand it on to `edits.json` and the edit log |
| `POST /api/takes/{take}/discard {}` | remove a project that never got a recording (400 as soon as it holds anything else, or while a recording is on its way; `mine: [mark]` names uploads that the asker itself gives up) |
| `GET /api/speech?profile=&take=`, `POST /api/speech {profile?}` with optional `pause` or `stop` | Fetch the speech model, check progress, pause (`pause: true`), resume (`pause: false`) or cancel (`stop: true`). `storyboard/make` waits for it. |
| `GET /api/workers/{worker}/readiness`, `POST /api/workers/{worker}/readiness` | Check missing parts and progress, or request `ids` from loopback. Only `local` also takes `pause` (true or false), `stop` or `remove`. Paired devices keep their own approval controls. |
| `GET /api/takes/{take}/files` | the take's video and audio files, with the content mark of each unchanged upload, and a count of the rest |
| `PUT /api/takes/{take}/upload/{name}` | upload one video or audio file (raw body with `Content-Length`); never overwrites |
| `PUT /api/takes/{take}/upload/{name}` with `Content-Range: bytes S-E/T`, `GET` of the same URL | a large upload in chunks that resumes: each chunk is appended to a kept hidden `.<name>.resume` (202 until the last chunk publishes the file, 201); a chunk out of place is 416; `GET` answers `{offset, done}`, where to go on from after a dropped connection, a reload or a restart. `?mark=` (8 to 64 of 0-9, a-f) tells one file from another of the same name: each has a partial of its own, `.<name>~<mark>.resume`, so two are never joined, and `GET` with it also answers `there`: the name under which this very file was sent before. Partials expire after seven days without writes. Studio checks at startup, hourly and when uploads start or resume |
| `GET /api/doctor` | First-run checks return `{ok, report, error, warnings}`. The report gives FFmpeg and ffprobe availability, or `null` if the check failed. The error includes a message and next step. Returns 429 while another check runs |
| `POST /api/takes/example {interview: "start"}` | Open the interview from the verified cache or download it. If that fails, open the bundled recording with `fallback: true`. While the request waits, `{interview: "progress"}` reports `{done, total}` in bytes and `{interview: "cancel"}` stops it without opening a project. |
| `POST /api/takes/example {}` | Copy the bundled CC0 recording to `<root>/sample-take` without a download (501 when the install has none). |
| `GET /api/takes/{take}/status?profile=` | `rushes status`; without `profile`, the take's running run, newest run folder, then `talking-head` |
| `POST /api/takes/{take}/run` | `rushes run ... --events fd:N` in a subprocess (202 with `run_id`; 409 when locked) |
| `POST /api/takes/{take}/rerun {profile, stage}` | `rushes run --force --only <stage>` |
| `GET /api/runs`, `GET /api/runs/{id}` | `running`, `paused`, `checking` (waiting for a late pause or resume reply), `waiting` (sign-off or storyboard approval), `done`, `failed`, `cancelled` |
| `POST /api/runs/{id}/cancel`, `/pause`, `/resume` | On POSIX, cancel sends SIGTERM to the run, then SIGKILL to the group on exit or after 5 s. Pause and resume send SIGSTOP and SIGCONT to the group. A second pause sends no signal. Windows supports only cancel, which ends the whole job. A control request that the system supports, for an ended run, returns 409 with `data.code` set to `run_ended`. |
| `WS /api/events/{take}?profile=` | `work/events.ndjson`: replayed from the top, then followed |
| `GET /api/takes/{take}/review-pack` | `rushes review-pack` |
| `GET, POST /api/takes/{take}/keep {answers, rev, name?}` or `{close: true}` | `rushes keep`: what the person could keep from the finished video; `answers` gives each key `always`, `video` or `again` |
| `POST /api/profiles/{profile}/restore {n}` | `rushes taste restore <profile>@<n>` |
| `GET /api/takes/{take}/signoff`, `POST .../signoff/{cut,look,package}` | `rushes signoff status`, `rushes signoff <group>` |
| `GET, POST /api/takes/{take}/feedback`, `POST .../feedback/apply {feedback?, rev?, force?, dry_run?, during?}` | `rushes feedback show` and `rushes feedback save` return a `rev`. Send it with the saved document in `feedback` to Apply. A mismatch returns 409 with `data.code` set to `changed`. Omit both to apply the saved file. With `during: true`, a running edit can accept the choices (202) and pick them up even after another save. `rerun_from` names the first affected stage. |
| `POST /api/takes/{take}/feedback/parse {text, at?, id?, propose?, signoff?, no_signoff?}` | `rushes feedback parse` (a typed direction as proposed changes in plain words; writes no feedback or edits, only the review pack it reads, as `GET review-pack` does; a body over 64 KB is 413, a `text` over 2000 characters or an `at` that is not a finite number of seconds is a usage error) |
| `GET /api/takes/{take}/live?rev=` | none: the planned edit as the studio plays it before it is rendered, and the changes a run has not picked up yet ([decision 0028](../design/adr/0028-the-planned-edit-plays-from-the-plan.md)) |
| `GET, POST /api/takes/{take}/thread {text, at?, id?, mode?, confirm_style?, undo?, propose?, signoff?, no_signoff?, run?}` | `rushes thread show`, `rushes thread say` (Studio modes ask, change or undo a saved reply in [Agent](../how-to/agent-panel.md), with `#name` for an installed style and `confirm_style` for an approved project-wide change, otherwise the message is applied as feedback and recorded with the answer in `<take>/thread.json`; when it changed the edit, the run starts with the body's own `signoff` / `no_signoff`, never one serve picks; `run: false` starts none) |
| `GET, POST /api/takes/{take}/edits {action, op?, name?, agreed?, dry?}`, `GET .../edits/compare?a=&b=` | `rushes edits`: every change with who made it, one step (`undo`, `redo`, `back`, `name`, `forget`), and two versions side by side. A step is taken while a run is working as well and starts none; when a later change depends on the one to undo, the answer lists it in `ask` and nothing is changed until the step comes again with those ids in `agreed` |
| `GET, POST /api/takes/{take}/shorts {shorts: [{from, to}]}` | `rushes edits shorts`: the sentences in the order of the finished video and the chosen Shorts; a `POST` chooses exactly these (an empty list: Rushes picks again), as one change of the history. It is taken while a run is working as well and starts none |
| `GET /api/takes/{take}/versions`, `GET .../versions/compare?a=&b=`, `POST .../versions/{n}/revert` | `rushes version list`, `rushes version compare`, `rushes version revert` (versions list `size_bytes`, `pinned`, `signed` and `may_go_back`; a revert restores the saved edits and outputs as a new turn without starting a run; the kept media are served under `/media/.../preview/versions/<n>/out/`) |
| `GET /api/takes/{take}/outputs?profile=` | the files directly under `out/`: path, size, mtime, kind |
| `GET /api/takes/{take}/frames?stage=` | the stage's kept live frames (`work/live/<stage>/<k>.jpg`, the `kept` of its `frame` events) |
| `GET /api/takes/{take}/compare?profile=` | which stages Before / after can show (`stages`: `stage`, `ok`, and for one without pictures `why`, `fix` and, when a re-run brings them back, `run`: the `POST run` body that makes them again and keeps them with `render.keep_mezzanine=true`) |
| `GET /api/takes/{take}/qa` | `out/qa.json` |
| `GET /api/takes/{take}/data/{words,edl,peaks}` | `work/words_out.json`, `work/edl.json`, audio peaks of the master, else the draft, else the take's own audio (`from`: master, draft or source; 404 "no audio track") |
| `POST /api/takes/{take}/open {profile, what}` | open the out, run or take folder in the file manager on the serve host |
| `GET /media/{take}/source/{name}` | a video or audio file directly in the take folder, with HTTP Range (the take before any run) |
| `GET\|HEAD /media/{take}/source/{name}/poster.jpg?at=` | one JPEG frame of a source video, `at` in whole seconds (cached in `<take>/_rushes/_posters/`); HEAD answers the headers only |
| `GET /media/{take}/{profile}/master`, `/draft` | `out/master.mp4`, `work/draft/draft.mp4`, with HTTP Range |
| `GET /media/{take}/{profile}/preview/{path}` | a file a `preview` event names (images, sounds and videos under `out/`, `work/` or `versions/`) |
| `GET /media/{take}/{profile}/live/{stage}.jpg` | the stage's latest live frame (`frame` events) |
| `GET /media/{take}/{profile}/live/{stage}/{k}.jpg` | a kept live frame, for scrubbing a running stage |
| `GET /media/{take}/{profile}/file/{name}` | a file directly under `out/`; text as `text/plain`, JSON as `application/json`, `?download=1` to save it |
| `GET /media/{take}/{profile}/keep/{before,after}` | PNG: one scene before or after the choices `rushes keep` lists (404 when no picture shows a difference) |
| `GET /media/{take}/{profile}/beforeafter/{stage}?at=&view=&h=` | PNG: the source frame against the stage's picture at output time `at` |

After a render or revert, Rushes keeps up to ten distinct output copies per project under `<run>/versions/<n>`.
Set `RUSHES_VERSION_LIMIT` in the environment of Rushes to change the count. Use `0` to keep all copies.
Create an empty `.pinned` file inside a version folder to keep it and remove that file to unpin it.
Rushes removes the oldest eligible copies first. The current and pinned copies stay even if they exceed the limit.
A revert reuses its target's copy, so both entries share the pin and the bytes on disk.

A run started over the API is `rushes run` itself, in its own process group. Its output goes to the run folder as
always, and its envelope is in `GET /api/runs/{id}` when it ends. A cancelled run still writes its `error`
(`interrupted`) and `run_end` events, because `rushes run` treats SIGTERM like Ctrl-C.

The events WebSocket sends every line verbatim, whatever its type, so new event types reach the UI without a server
change. When a new run truncates the file, the socket sends the new run from its top; its `run_start` (seq 0, a new
`run` id) tells the client to reset.

## Threat model

The server can start renders, sign off edits and read every file in your takes. These rules keep that inside your
machine, or inside your LAN when you ask for it.

- **Bind.** `127.0.0.1` by default. `--host` accepts only a loopback address or a private LAN address (10.0.0.0/8,
  172.16.0.0/12, 192.168.0.0/16, fc00::/7; not link-local fe80::/10, whose zone id a browser URL cannot carry). `0.0.0.0` and `::` are refused rather than checked
  interface by interface: a wildcard bind also listens on any public interface the machine has or gets later (a VPN,
  a new network). Names are refused too: they resolve to whatever the resolver says.
- **Token.** Each served root has a random token made with `secrets.token_urlsafe(32)`, stored under the Rushes user
  data directory (`RUSHES_DATA`, then `$XDG_DATA_HOME/rushes`, then the platform default). The root path is hashed for
  the filename; the file is written atomically with mode 0600 and contains no other credential. The token survives
  restarts so an open browser keeps working. Creation and rotation are serialised across servers for the same root;
  `--new-token` rotates it and running servers immediately reject the old token. Every request carries it, the
  static UI included, in one of three ways: `Authorization: Bearer`, a `t=` query, or the `rushes_t_<port>` cookie.
  A valid `t=` sets the cookie (HttpOnly, SameSite=Lax, Path=/), so the UI's relative asset, media and WebSocket
  URLs work after the first load. The cookie is named per port because browsers send a host's cookies to every port
  on it: another service on 127.0.0.1 never receives it, and two servers do not overwrite each other's. It has no
  `Secure` flag on purpose: the server speaks plain http on loopback or a LAN, where a `Secure` cookie would never be
  sent; HttpOnly keeps it from page scripts. It is SameSite=Lax, not Strict: a Strict cookie is not sent when the URL is opened from a link on another site (a chat, a mail), so the user would land on a 401. Lax sends it only on top-level GET navigations, and every state change is a POST, which must be `application/json` (a preflight that the Origin check refuses). A page load (a GET with
  `Sec-Fetch-Mode: navigate`, or an `Accept` with `text/html` from an older client) carrying a valid `t=` answers 303
  to the same URL without `t`, with the cookie set, so the token leaves the address bar, the history and bookmarks at
  once. Other requests (a fetch, `<video>`, `<img>`) still accept `t=` as a fallback. Tokens are compared in
  constant time.
- **DNS rebinding.** The Host header must be the bound address with its port (or `localhost:<port>` on loopback).
  A page on another site that rebinds its name to 127.0.0.1 sends its own Host and is refused with 421.
- **Cross-site requests.** A request with an Origin header must come from the server's own origin, else 403.
  WebSocket handshakes are checked the same way. There is no CORS for any other origin (no `--allow-origin`): the
  desktop shell loads the UI from the server's own URL, so it is same-origin and needs none, and a preflight from
  anywhere else is refused (403) before the token check. Every POST must be `Content-Type: application/json`, except cancel, pause and resume without a body (else
  415, the media type compared exactly, parameters such as charset allowed), which a cross-site form cannot send
  without a preflight. The SameSite=Lax cookie is not sent on cross-site subrequests or POSTs either.
- **Paths.** A take is one path segment naming a folder directly under the root. Profiles, stages and media names
  are single safe segments, and profiles are names, never paths. Every file path is resolved with symlinks followed
  and must stay inside the root (or the run folder, for media). A symlink that leaves it answers 404, the same as a
  missing file, so nothing about the outside leaks. The source video that before / after reads must also lie under
  the root. A property test (Hypothesis) checks the confinement function against arbitrary segments.
- **Writes.** The server writes only where you ask it to: new take folders (one `mkdir` directly under the root,
  never through a link), uploads and the sample take into such a folder. A video you give for its look (at most 8 GiB)
  goes to a private temporary folder and is deleted before the answer. The quick look at a shared taste is made in the
  cache folder of Rushes. An upload is a `PUT` (cross-site, that
  needs a preflight, which the Origin check refuses; the SameSite=Lax cookie is not sent with it). Its name is a
  single safe segment with a video or audio extension; the body goes to a hidden temp file created with `O_EXCL`
  and `O_NOFOLLOW` beneath a descriptor of the take folder opened without following links, and gets its name with
  a hard link, so an existing file is never replaced. Where hard links fail (some network and FAT file systems) the
  temp file is renamed with `renameat2(RENAME_NOREPLACE)` on Linux, which is atomic and refuses a taken name; on
  any other POSIX system the upload is refused with an error that says the file system cannot publish safely,
  rather than rename over a file made in between. Limits: `Content-Length` required, 64 GiB per file, two uploads at
  once, and 1 GiB left free on the take's disk after the uploads that are running have taken their full
  `Content-Length` (two uploads that each fit do not together eat the reserve: the second is a 507). The JSON bodies
  of `POST /api/takes` and `POST /api/takes/example` are read with a 64 KiB limit (413 past it). Windows has no
  `openat`: there the same steps go by path after link checks (and `os.rename` refuses an existing name), and a
  file created between a check and the rename could be replaced (best effort).
- **Settings over the API.** `set` on run and rerun takes only the keys in `rushes.setkeys.SAFE_SET_KEYS`, the one
  reviewed list that agents and `edits.json` use too: creative and quality choices, never network, credential, path,
  plugin or gate keys. Anything else is a 400 naming the key. Without this a client could, for example, set
  `llm.base_url` to its own server and `llm.api_key_env` to any environment variable of the serve host and receive
  it. The command line is yours and stays unrestricted: put other keys in the profile or use `rushes run --set`.
  `review.signoff` is a gate key, so it is not on the list either: a run body turns sign-off on with `"signoff": true`
  (only `true`; it sets `review.signoff=true`), and `"no_signoff": true` renders without it.
- **Processes.** Runs are `rushes run` with an argument list built from validated fields: stage names from the
  stage list, `--set=KEY=VALUE` and `--note=<text>` as single arguments (a value starting with `-` stays a value).
  No shell is ever used. On POSIX each run has a supervisor, a small process that sends signals and collects the run last,
  so the group ID stays reserved until what the run left behind has been ended. A signal the system refuses is an
  error, except when only ended processes are left (macOS refuses it then). On shutdown the server sends Cancel
  to each supervisor without waiting for Pause or Resume replies. It stops accepting runs and gives queued changes
  a limited time to finish. Saved decisions remain in
  `feedback.json`. Queued chat messages can be lost. Ended runs past the last 50 are dropped and their logs closed
  (the stderr tail is kept). The open-folder endpoint runs `xdg-open`, `open`
  or `explorer` with the path as one argument, and only for a client on the same machine (loopback).
- **Load.** Work that runs ffmpeg on a GET (before / after frames, the first waveform) runs at most two at a time.
  ffprobe and ffmpeg on a take's own files (listing, waveform, poster) also share two slots, run under a timeout
  (30 s probe, 60 s poster, 10 min waveform) after which the process is killed, and have their output capped; the
  waveform is read from ffmpeg in chunks into a fixed-size aggregator, so memory does not depend on the length of
  the file. Identical requests at the same time share one run. Those files are opened beneath the take folder without
  following a link and ffmpeg / ffprobe are handed that open descriptor (`/proc/self/fd/N` or `/dev/fd/N`), so a name
  swapped for a link afterwards changes nothing; Windows has no such path and gets the file name (a swap in between
  could be followed, best effort).
  Waveform peaks are decoded once at 20000 buckets into `work/peaks.json` and folded to each request's `n`; the
  cache is written through a fresh `mkstemp` file and `os.replace`, so a planted link is never written through. Before
  a master exists they come from the take's own audio and are cached in `work/peaks/source-<key>.json`; source
  posters in `<take>/_rushes/_posters/`. Both caches are written beneath the take folder from descriptors opened
  without following links, through an `O_EXCL` temp file. They are bounded: a new source-peaks file replaces the
  older ones of the same file and stream, a poster's `at` is cut down to whole seconds, and a take keeps at most 24
  posters (the oldest are deleted). In memory, probe results are kept in a least-recently-used map of fixed size. A
  take and profile accept up to 8 event WebSockets and the server 32 in all (the next one closes with 1013, try
  again later). A take that has never run with the profile has no run folder: its socket closes with 4404 (connect
  again once a run has started). An events line longer than 1 MiB is dropped rather than buffered.
- **Network.** ffmpeg reads local files, and [usage reports](telemetry.md) are not collected. The server asks another
  computer only for what you use: AI services, downloads of tools and models, shared tastes, paired devices, and the check
  for a newer version (off until you switch it on).

### On a LAN

```sh
rushes serve --root ~/videos --host 192.168.1.20
```

This is for a trusted home or studio network: watching a render from a laptop, say. The server prints a loud
warning and a QR code of the URL on stderr (with `segno`, part of the extra). The token is still required, and
Host / Origin accept the LAN address only (not localhost, since the server does not listen there). Never forward the
port or expose it to the internet: anyone who has the URL holds the token. A LAN client cannot open folders on the
serve host: the endpoint answers 403 before it looks at the take, so it discloses no path, and
`capabilities.open_folder` is `false` for it.

## Licences

The `serve` extra and everything it pulls in are permissive. `scripts/licence_check.py serve` checks the installed
dependency closure in CI: starlette, uvicorn, websockets, click, idna and segno are BSD; anyio and h11 are MIT;
typing-extensions is PSF-2.0. The test client (`httpx`, BSD-3-Clause) is a dev dependency only.
