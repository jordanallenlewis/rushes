# publish

**Layer:** none. `publish` is a separate command, not a pipeline stage, and it never runs as part of `rushes run`.

## What it does

Uploads the passed master (or one of the shorts) to YouTube, then sets the thumbnail, uploads the SRT caption track, and adds the video to a playlist if the profile names one. Privacy is private by default. It is always sent explicitly and always read back from YouTube after the upload.

## Status

**Full for YouTube.** Other platforms (TikTok, Instagram Reels, LinkedIn, Vimeo, X) are on the roadmap behind a `Publisher` interface whose default output is a draft or private upload. Each user will register their own developer app per platform.

## Why this tool

- **google-api-python-client** (Apache-2.0) with google-auth-oauthlib is the official client. Uploads are resumable and chunked.
- YouTube's default for an upload with no `privacyStatus` is now public. Rushes therefore never omits it: the body always carries `private`, `unlisted` or `public`. After the insert it re-reads the video's status and raises an error if it differs from what was requested.
- `public` needs `--confirm-public` on the command line, even if the profile says `public`.
- Scheduled publishing (`publish.publish_at`) only works with `private`.
- Titles and descriptions containing `<` or `>` are refused, as is an empty title.
- It never says "no generated media" when it is not sure (what it [cannot see](package.md#generated-media) is listed there): it stops and tells you how to answer (`--set publish.synthetic_media=true` or `false`). `--dry-run` shows the same sentence.
- It refuses to run unless `out/qa.json` passed and `out/meta.json` exists; a failed gate is refused with `kind: gate_failed`.
- A Short (`--short N`) is sent only when it is current: `rushes run`, given the `--set` and `--hardware` of the newest run again, would leave it alone. The newest run counts also when it stopped or ended before the Shorts (`--to qa`, `--only`).
  - Refused: a Short whose step is not finished; one made before a change to the edit, the storyboard, the captions or a setting it is made from; and one from before an update of Rushes that changes one of these steps.
  - Moving or replacing one clip leaves the other Shorts available. Changing the list in `out/shorts.json` affects all of them.
  - Still right: when only the main video is made again. Also when a later run skipped the Shorts (`stages.skip`), or ended before them with `shorts.enabled` or `shorts.count` switched off: publish leaves such a setting out, and never prints it in a command. A whole run with one of those two takes the Shorts away.
  - After an undone edit, also when the run between was stopped: right when the next run would find the earlier results of the steps it was made from, with the same settings and the same files from outside, such as the music.
  - A step that was made again and decided otherwise counts as a change, even with the same settings: what was said, which words are left out, the plan and the finished cut (with what the scan takes out). A language model can answer otherwise the second time. Of the other steps, the run and publish compare the settings and what a step is made from, not each file: a sound mix or a caption file that you force to be made again makes the Short no older.
  - Asking for a value can count even when it is the one the profile has: a Short has its own caption style until you set one (`--set captions.style=clean`).
  - Not known: when a step before it has to be made again, as after a draft of an edit you then undo, Rushes cannot tell that the same comes out. It refuses until you run, and that run may leave the Short alone.
  - A project that was copied without the times of its files is refused once, and the message says so: the next run makes its steps again too. Copy with the times (`cp -a`) to avoid it.
- The refusal is `kind: gate_failed`, the same in a dry run, and names the command that makes the Shorts again, or what has to come first, such as a recording or a music file to put back. When Rushes cannot tell (a broken `edit-log.ndjson`, for example), publish refuses too, while `rushes run` and `rushes status` only say so.
- Three things differ from what a run looks at: a clip that is not the file the step wrote is refused, a step that ran on another device than planned is accepted, and so are Shorts whose step the newest run skipped (a run that makes Shorts again makes the same ones). After `rushes version revert` a Short is refused until the command in the refusal has run.

Not available through the API, so they stay manual: end screens, cards, and Test and Compare thumbnails.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| youtubeuploader (Go) | Apache-2.0 | Runner-up uploader. |
| Postiz | AGPL-3.0 | Plugin only: reached over HTTP, self-hosted, never imported. |

## Profile keys it reads

`[publish]` (read by `package` and by the command).

| Key | Default | Meaning |
|---|---|---|
| `publish.target` | `"youtube"` | `youtube`, or `none` to only print the request (same as `--dry-run`). |
| `publish.privacy` | `"private"` | `private`, `unlisted` or `public`. `--privacy` on the command line overrides it. |
| `publish.made_for_kids` | `false` | `selfDeclaredMadeForKids`. |
| `publish.synthetic_media` | `"auto"` | `containsSyntheticMedia` (realistic altered or generated content). `auto` answers from what is in the video ([generated media](package.md#generated-media)); when Rushes cannot tell, nothing is uploaded and it asks you for `true` or `false`, which are sent as they are. |
| `publish.paid_placement` | `false` | Declares paid product placement. |
| `publish.publish_at` | `""` | ISO 8601 time for a scheduled publish. |
| `publish.playlist` | `""` | Playlist id to add the upload to. |

## Inputs and outputs

- Input: `out/meta.json`, `out/qa.json`, `out/master.mp4`, and optionally `out/thumbnail_1.jpg` and `out/captions.srt`. With `--short N`, `out/shorts.json` and the Nth clip.
- Output: a line with the video id, the privacy read back and the privacy requested (or JSON with `--json`). `--dry-run` prints the request body and uploads nothing.
- Exit codes: 0 on success, 1 (`gate_failed`) when `out/qa.json` says the master failed its gates or the Shorts are outdated, 2 when there is no finished run or no Short of that number, 4 (`publish_refused`) when the upload is refused, when it is not known whether the video has generated media, or when the privacy read-back differs.

## Setup

Rushes does not ship OAuth credentials. Use your own Google Cloud project.

1. Install the extra: `pip install "rushes[publish]"`.
2. In your Google Cloud project, enable the YouTube Data API v3 and create an OAuth client of type "Desktop app". Download the client JSON.
3. Set `RUSHES_YOUTUBE_CLIENT_SECRETS` to that file's path.
4. Run a publish once. It prints a URL, you approve access in a browser, and the token is cached at `RUSHES_YOUTUBE_TOKEN` (default `~/.config/rushes/youtube-token.json`, mode 0600).

Credentials are never stored in profiles. Use `--dry-run` first. If the OAuth app is unverified, uploads from the API may be locked private by YouTube until the project passes its audit, which is a Google policy rather than a Rushes setting.

Quota: the thumbnail call costs 50 units, the caption upload 400 and a playlist insert 50, on top of the video insert. Check your project's daily quota before batch uploads.

## GPU and hardware

None. The upload is network-bound.

## How to drive it

```
rushes publish <take> --profile talking-head --dry-run
rushes publish <take> --profile talking-head
rushes publish <take> --profile talking-head --privacy unlisted
rushes publish <take> --profile talking-head --privacy public --confirm-public
rushes publish <take> --profile talking-head --short 1
```

The profile you pass must match the one used for `rushes run`, because it decides which output folder is read. With `--short`, publish knows the `--set` and `--hardware` of the newest run. Your own come after them: a setting that changes something in the Shorts makes them outdated. A path in a `--set`, such as `audio.music=bed.wav`, is noted in full, so publish works from every folder. A project last run by an older Rushes has no note of its flags: the answer then names the settings that differ, and you give them again.

## How to update the tool

Registry ids: `google-api-python-client`, `postiz` (plugin).

```
rushes deps check google-api-python-client
rushes deps bump google-api-python-client
```
