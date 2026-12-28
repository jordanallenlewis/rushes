# Publish to YouTube

`rushes publish` uploads the finished video, or one of its Shorts, to your own YouTube channel. Nothing is uploaded
until you run this command: `rushes run` never does it. An upload is private unless you ask for something else. YouTube
is the only platform with an uploader; for others, upload the files in `out/` by hand.

## Set it up once

1. Add the `publish` extra: `pipx install --force "rushes[asr,align,face,serve,publish]"`. Name every extra you use: the
   new list replaces the old one ([extras](install.md#extras)).
2. Make a project in the Google Cloud console and enable the YouTube Data API v3 in it. Rushes has no shared one.
3. In that project, create an OAuth client of type "Desktop app" and download its JSON file.
4. Tell Rushes where the file is:

```bash
export RUSHES_YOUTUBE_CLIENT_SECRETS=~/keys/youtube-client.json
```

The first real upload prints an address. Open it in a browser on the same computer and approve the access. The sign-in
is kept in `~/.config/rushes/youtube-token.json`, readable only by you. Keep both files out of your project folder.

## Look before you upload

```bash
rushes publish my-take --profile talking-head --dry-run
```

This prints the title, the description, the tags and the privacy that would be sent. It also says whether
the video is marked as containing generated media, or that this is not known. It uploads nothing and needs no
sign-in. Use the same profile as for the run: it decides which run folder is read.

To change the text, see [titles and thumbnails](titles-and-thumbnails.md).

## Upload it as private

**After a change to the edit, first let a run go to its end without an error:**

```bash
rushes run my-take --profile talking-head
```

A shorter run, such as `--to qa` or `--only` with the steps of the video, makes a new video but leaves the title, the
description with its chapters, the thumbnails and the Shorts as they were. `rushes publish` compares them with the
video. When one of them does not belong to it, nothing is sent, and Rushes names the command that puts it right.
Rushes warns about pending video edits. It checks the current output settings, including how Shorts show subtitles.
Repeat any one-run settings you want to keep. If the records are missing, run the command Rushes shows.

```bash
rushes publish my-take --profile talking-head
```

Rushes sends the video, then asks YouTube which privacy it has. If the answer is not what you asked for, the command
stops and names the video. Otherwise it sends `thumbnail_1.jpg`, then `captions.srt`, then adds the video to
`publish.playlist` if you set one. At the end it prints the video id and both privacy values.

Check the captions and the playlist in YouTube Studio. YouTube asks for a wider permission for these two than the one
Rushes signs in with, so it can refuse them. The video is then already there: add them by hand, and do not run the
command again, because that uploads a second copy.

End screens and cards cannot be sent this way. When the edit has an end screen, the command lists what to place in
YouTube Studio.

## Make it unlisted or public

Choose one command. Each uploads a new copy.

```bash
rushes publish my-take --profile talking-head --privacy unlisted
```

```bash
rushes publish my-take --profile talking-head --privacy public --confirm-public
```

Public always needs `--confirm-public`, also when your profile says `privacy = "public"`. Without it:

```text
publish refused: refusing a public upload without explicit confirmation (pass --confirm-public)
```

This is for a new upload. To open up a video that is already there, change it in YouTube Studio. Google may hold uploads
from a project it has not checked as private.

## Set a time and the declarations

```toml
[publish]
publish_at = "2027-01-08T16:00:00Z"   # the video stays private until then
synthetic_media = true                # only to decide yourself; the default is "auto"
made_for_kids = false
paid_placement = false
```

`publish_at`, `made_for_kids` and `paid_placement` are written by the `package` step. After a change, run it again and
look at the dry run. `synthetic_media` needs no new run. Leave it out: Rushes then
[finds out by itself](../stages/package.md#generated-media) whether the video has generated pictures, clips or a voice.

```bash
rushes run my-take --profile my-show --only package
rushes publish my-take --profile my-show --dry-run
```

A time works only with a private upload.

## Upload a Short

```bash
rushes publish my-take --profile talking-head --short 1 --dry-run
```

Check the title and description above before you upload the Short.

```bash
rushes publish my-take --profile talking-head --short 1
```

The description uses up to 4,900 characters of the edited words in the Short. The title takes up to 90 characters
from the first sentence and keeps dots in words such as `.NET` and numbers such as `.5`. If the first sentence gives
no usable title, Rushes takes the first words of the clip. The tags and playlist come from the long video.
No thumbnail or caption file is sent. The number must be one of the clips in `out/shorts.json`.

Rushes stops before uploading if the cut has changed or it cannot match the Short and its words to the current cut.
After a change, [let a run go to its end](#upload-it-as-private) and watch the new Short first.

## What is refused

| Reason | What to do |
|---|---|
| the video or its texts were never made, or it was not checked | `rushes run` to the end |
| the video failed its checks, or was rendered again without them | repair it and run again |
| public without `--confirm-public` | add it, or stay private |
| a publish time with unlisted or public | use private |
| Rushes cannot tell whether the video has generated media | look, then add `--set publish.synthetic_media=true` or `false` |
| `<` or `>` in the title or description, or no title | change the text |
| no client file, or the extra is missing | the setup above |

Nothing is uploaded in any of these cases. Always [make them again](#upload-it-as-private) after every change. A step in
`stages.skip` is never made again, so take it out of that list first.

## Where next

- [The publish stage](../stages/publish.md): every key, the exit codes, the quota.
- [Titles and thumbnails](titles-and-thumbnails.md) and [Shorts](shorts.md).
- [Sign off before the final render](sign-off.md).
