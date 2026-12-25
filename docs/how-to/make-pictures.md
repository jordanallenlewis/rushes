# Make pictures for a storyboard

A part of your storyboard has no good picture? Say what you want to see, and Rushes makes a few versions: a clip, a photo
or a drawing. You choose one, and it is in the edit. Nothing changes before you choose, and one undo takes it back.

## In the studio

1. Open the storyboard and choose a part. Press **Make a picture**.
2. Choose **Clip**, **Photo** or **Drawing**. Rushes offers a first request from what is said there, or from the shot that
   is missing. Change it as you like.
3. The look comes from your style: its notes (`style.notes`), and for drawings `scenes.style`. **Same look as** takes over
   the look of a picture you made before. A service that takes pictures gets that picture too; any other gets the look in
   words, and the page says so.
4. Next to the button stands who makes it, on which computer, about how long it takes and what it costs.
5. Press **Make 3 clips**. Go on working: the progress stays at the top of the storyboard, and **Stop** ends it.
6. Watch the versions side by side. A click makes one larger. **Use it** puts one on the part. **Make others** and **Change
   the request** ask again. Earlier versions stay until you delete them.

A picture in the video starts at a word, can be shown longer or shorter, and can be removed, like any other. A clip cannot
be longer than its file.

## Which service

Rushes uses the services of your style's `[generate]` settings. One on this computer comes first, then one on a
[paired computer](two-computers.md), which counts as local. A service anywhere else is offered only with
`generate.enabled = true` and its name in `generate.preference`.

The shortest way to clips and pictures on your own graphics card is in [wangp.md](wangp.md):

```toml
[generate.providers."local:wangp"]
url = "http://127.0.0.1:8000"          # or the address of your paired computer
timeout_s = 1800.0
```

Other image services are in [generate.md](../generate.md#provider-reference). They make photos and drawings, no clips. For
a paid one, write down what a picture costs you, so that the page can say it before you start:

```toml
[generate]
enabled = true
preference = ["api:openai-compatible"]

[generate.providers."api:openai-compatible"]
model = "gpt-image-model"
base_url_env = "MY_IMAGE_API_URL"
api_key_env = "MY_IMAGE_API_KEY"
price = 0.04                           # for one picture
currency = "USD"
```

The time is measured on your computers: the first time Rushes only knows the longest it will wait (`timeout_s`).

## What is checked

Rushes looks at each version before it offers it. A doubt stands under the picture in one sentence; you decide.

| Doubt | Found by |
| --- | --- |
| The picture jumps, or nothing moves | Rules, always |
| Writing in it | A reader of letters, when one is installed (`rushes doctor`), and an AI model that sees pictures |
| Logos, wrong hands or faces, things that cannot happen such as water that runs uphill, not what you asked for | An AI model that sees pictures |

A model on this computer may always look, because these are no pictures of your footage. An AI service elsewhere looks only
with `llm.frames = true`. When no model looked, the page says so.

Rushes makes no pictures of real people. Your footage is never sent. The request is, and for a service on another computer it
goes through the same check for private information as everything else that leaves this one.

## Marked as generated

A made picture in the finished video is named with its service, request and seed in `work/decisions.json`, in
`out/meta.json` and under **Title, description, tags** in Outputs. The upload details then say that the video holds
generated pictures. `publish.synthetic_media` set by hand comes first. Tell the people who watch, where it could be taken
for real.

## In a terminal, and with an agent

```sh
rushes storyboard picture harbour --part 3 --plan          # the request, the services, time and cost
rushes storyboard picture harbour --part 3 --kind clip --request "Fog over the harbour wall" --versions 3
rushes storyboard pictures harbour                         # what was made, what is on its way
rushes storyboard edit harbour --do '[{"do": "picture", "part": 3, "file": "made-001-fog-over-the-harbour-wall.mp4", "word": "wall"}]'
rushes storyboard pictures harbour --stop
rushes storyboard pictures harbour --delete made-002-fog-over-the-harbour-wall.mp4
```

`--like FILE` takes over the look of a made picture, `--seconds` sets the length of a clip, and `--service` names who makes
it. A service that is not on your own computers has to be named. An agent uses `rushes_storyboard_picture` for the same.

One limit for agents: an agent session does not take a style of your own that sets `[generate]`, because such a setting can
send your request to another computer ([what an agent may pass](../explanation/agent-sessions.md#what-an-agent-may-pass)). So
an agent over MCP can make pictures only with a service that runs inside Rushes. It can always show the ones you made.

The files are in `_rushes/.made` beside your recordings.
