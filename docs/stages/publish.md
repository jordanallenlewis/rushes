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

Not available through the API, so they stay manual: end screens, cards, and Test and Compare thumbnails.

**Only what belongs together goes up.** The title, the description, the chapters and the thumbnails must be made from the edit of the finished video. When a run made the video again and not them (`--to qa`, `--only`), publish and its dry run refuse with `kind: gate_failed`, say what is old and name the one command that brings it up to date, most often `rushes run <take> --profile <profile> --only package thumbnails`. Give that command the same `--set` values as the run before. They are compared by the cut, the words, the recording, the blurred places, the picture and the added clips each step read (`inputs` in `state.json`), not by their times. The text also has to be of the topic and the storyboard that are there, and the thumbnails of the title. A thumbnail or a setting of these steps that you asked for in the edits and that no run has made yet counts as well. So nothing is refused because the video alone was made again, because the cards look different, or because a change waits that no run has made yet. A step that was made again counts as changed even when it came out the same: after an update of Rushes, or for the thumbnails after another caption size (added clips are laid around the captions), the command can be needed once although nothing looks different. A version that was put back (`rushes version revert`) is judged by the records kept with it; for one kept by an older Rushes only the length of the video and of the edit can be compared. A thumbnail or text that is not finished is refused as well. The studio says the same on the Run and Outputs pages, with a button, and `rushes run` and `rushes status` have it in `publish_outdated`.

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
- Exit codes: 0 on success, 1 (`gate_failed`) when `out/qa.json` says the master failed its gates, 2 when there is no finished run or no shorts, 4 (`publish_refused`) when the upload is refused, when it is not known whether the video has generated media, or when the privacy read-back differs.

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

The profile you pass must match the one used for `rushes run`, because it decides which output folder is read.

## How to update the tool

Registry ids: `google-api-python-client`, `postiz` (plugin).

```
rushes deps check google-api-python-client
rushes deps bump google-api-python-client
```
