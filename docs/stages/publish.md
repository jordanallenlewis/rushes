# publish

**Layer:** none. `publish` is a separate command, not a pipeline stage, and it never runs as part of `rushes run`.

## What it does

Uploads the passed master (or one of the shorts) to YouTube, then sets the thumbnail (shrunk to 1280x720 when the file is over 2 MB), uploads the SRT caption track, and adds the video to a playlist if the profile names one. Privacy is private by default. It is always sent explicitly and always read back from YouTube after the upload.

## Status

**Full for YouTube.** There is no uploader for other platforms (TikTok, Instagram Reels, LinkedIn, Vimeo, X): upload `out/master.mp4` or a Short there yourself.

## Why this tool

- **google-api-python-client** (Apache-2.0) with google-auth-oauthlib is the official client. Uploads are resumable and chunked.
- YouTube's default for an upload with no `privacyStatus` is now public. Rushes therefore never omits it: the body always carries `private`, `unlisted` or `public`. After the insert it re-reads the video's status and raises an error if it differs from what was requested.
- `public` needs `--confirm-public` on the command line, even if the profile says `public`.
- Scheduled publishing (`publish.publish_at`) only works with `private`.
- Titles and descriptions containing `<` or `>` are refused, as is an empty title. Banned words are checked by the `package` stage, not here: when that stage failed, repair the text and run it again before you publish.
- It never says "no generated media" when it is not sure (what it [cannot see](package.md#generated-media) is listed there): it stops and tells you how to answer (`--set publish.synthetic_media=true` or `false`). `--dry-run` shows the same sentence.
- It refuses to run unless `out/qa.json` passed and `out/meta.json` exists. A failed gate, a render or qa stage that is not `done`, and a qa older than the latest render are refused with `kind: gate_failed`.
- It does not check that the texts are as new as the video. A run with `--to qa`, or `--only` with the steps of the video, leaves the title, the description, the chapters, the thumbnails and the Shorts of the run before. The old title, description and thumbnail can still go out with the new video. For a Short, Rushes checks the cut and the words it will send. After a change to the edit, let `rushes run` go to its end first.

Not available through the API, so they stay manual: end screens, cards, and Test and Compare thumbnails.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| youtubeuploader (Go) | Apache-2.0 | Runner-up uploader. |
| Postiz | AGPL-3.0 | Plugin only: reached over HTTP, self-hosted, never imported. |

## Profile keys it reads

`[publish]`. The command reads `publish.target`, `publish.privacy` and `publish.synthetic_media` itself. The `package` stage writes the other keys into `out/meta.json`, so run `package` again after you change one.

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

- Input: `out/meta.json`, `out/qa.json`, `out/master.mp4`, `out/master.json` and `out/thumbnails.json` (what was generated in the files), and optionally `out/thumbnail_1.jpg` and `out/captions.srt`. With `--short N`, `out/shorts.json` and the Nth clip: the description uses up to 4,900 characters of the edited words and the title up to 90 characters from the first sentence. No thumbnail or caption file is sent.
- Rushes checks the cut saved with the Short against `work/edl.json` and checks its title and description against the words left from `work/words.json`. If the cut changed, the words differ or the files needed to check them are missing, make the Short again before uploading.
- Output: a line with the video id, the privacy read back and the privacy requested (or JSON with `--json`). `--dry-run` prints the request body and uploads nothing.
- Exit codes: 0 on success, 1 (`gate_failed`) when the master failed its gates or was not checked after its latest render, 2 when there is no finished run, the Shorts list is missing or unreadable, the number is out of range or the words cannot be verified, 4 (`publish_refused`) when the upload is refused, when it is not known whether the video has generated media, or when the privacy read-back differs.

## Setup

Rushes does not ship OAuth credentials. Use your own Google Cloud project.

1. Install the extra: `pip install "rushes[publish]"`.
2. In your Google Cloud project, enable the YouTube Data API v3 and create an OAuth client of type "Desktop app". Download the client JSON.
3. Set `RUSHES_YOUTUBE_CLIENT_SECRETS` to that file's path.
4. Run a publish once. It prints a URL, you approve access in a browser, and the token is cached at `RUSHES_YOUTUBE_TOKEN` (default `~/.config/rushes/youtube-token.json`, mode 0600).

The sign-in asks for two permissions, `youtube.upload` and `youtube.readonly`. YouTube's own reference asks for a wider one (`youtube.force-ssl`) to add captions or a playlist entry, so YouTube can refuse those two calls. They come last: the video is then already uploaded, with its privacy checked and its thumbnail set. Add the captions and the playlist in YouTube Studio in that case.

Credentials are never stored in profiles. Use `--dry-run` first. If the OAuth app is unverified, uploads from the API may be locked private by YouTube until the project passes its audit, which is a Google policy rather than a Rushes setting.

Quota: the thumbnail call costs 50 units, the caption upload 400 and a playlist insert 50, on top of the video insert. Check your project's daily quota before batch uploads.

## GPU and hardware

None. The upload is network-bound.

## How to drive it

Preview the request first.

```bash
rushes publish <take> --profile talking-head --dry-run
```

Choose one of these uploads. Each makes a new copy.

```bash
rushes publish <take> --profile talking-head
```

```bash
rushes publish <take> --profile talking-head --privacy unlisted
```

```bash
rushes publish <take> --profile talking-head --privacy public --confirm-public
```

```bash
rushes publish <take> --profile talking-head --short 1
```

The profile you pass must match the one used for `rushes run`, because it decides which output folder is read.

## How to update the tool

Registry ids: `google-api-python-client`, `postiz` (plugin).

```
rushes deps check google-api-python-client
rushes deps bump google-api-python-client
```
