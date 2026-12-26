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
5. Press **Make 3 clips**. Go on working: the progress stays at the top of the storyboard, and **Stop** ends it, at the
   service too. A version that is already finished stays. If the service gives no answer, the page says that it may still
   work on the last one. An image API, or a program such as Codex, cannot take a request back: the page says that it may
   still finish the last version, and charge for it.
6. Watch the versions side by side. A click makes one larger. **Use it** puts one on the part. **Make others** and **Change
   the request** ask again. Earlier versions stay until you delete them.

A picture in the video starts at a word, can be shown longer or shorter, and can be removed, like any other. A clip cannot
be longer than its file.

## Which service

Rushes uses the services of your style's `[generate]` settings. A free one on this computer comes first, then a free one on
a [paired computer](two-computers.md), which counts as local. Anything else is only used when you choose it. A service
anywhere else is offered only with `generate.enabled = true`, and a paid one also needs its name in `generate.preference`.

Before a request goes to another computer, also a paired one, Rushes checks it and the words of your recording for private
information. If it finds some, or could not check yet, the page says so, and nothing is sent.

The shortest way to clips and pictures on your own graphics card is in [wangp.md](wangp.md):

```toml
[generate.providers."local:wangp"]
url = "http://127.0.0.1:8000"          # or the address of your paired computer
timeout_s = 1800.0
```

Other image services are in [generate.md](../generate.md#provider-reference). They make photos and drawings, no clips.
Rushes cannot know what such a service costs, not even when its address is on this computer: a program there may pass the
request on. So write down what a picture costs you, and the page says it before you start:

```toml
[generate]
enabled = true
preference = ["api:openai-compatible"]

[generate.providers."api:openai-compatible"]
model = "gpt-image-model"
base_url_env = "MY_IMAGE_API_URL"
api_key_env = "MY_IMAGE_API_KEY"
price = 0.04                           # for one picture; 0 for one that is really free
currency = "USD"
```

Without a price the page says that it may cost money. The same goes for a WanGP on the internet.

The time is measured on your computers, with the check of each version, and follows the length of the clip. The first time
Rushes only knows the longest it will wait (`timeout_s`).

Diffusers needs a model that you name: `model` under `[generate.providers."local:diffusers"]`. Without one it is not offered.

## What is checked

Rushes looks at each version before it offers it. A doubt stands under the picture in one sentence; you decide.

| Doubt | Found by |
| --- | --- |
| The picture jumps, or nothing moves | Rules, always |
| Writing in it | A reader of letters, when one is installed (`rushes doctor`), and an AI model that sees pictures |
| Logos, wrong hands or faces, things that cannot happen such as water that runs uphill, not what you asked for | An AI model that sees pictures |

A model on this computer may always look, because these are no pictures of your footage. A model anywhere else, also on
another computer in your network, looks only with `llm.frames = true`, and only when the words of your recording passed the
check for private information. When no model looked, the page and the terminal say so. A check that fails costs you nothing:
the version stays, and stands there as not checked.

Every request asks the service for no real person, no writing and no logos. That is a request, not a guarantee, and Rushes
does not look for names in what you write: do not ask for a real person. Your footage is never sent. The request is, and
for a service on another computer, or a program such as Codex that is signed in to one, it goes through the same check for
private information as everything else that leaves this one.

What comes back is not trusted either. Only a picture, or a clip that holds its own picture and sound, is opened, and Rushes
writes it again before it keeps it. One kind of clip stays exactly as it came: one with signed content credentials, a proof
of who made it that any change would break. It stays only when Rushes finds
nothing else in the file and its pictures per second fit your video. Otherwise it is written again too, and the proof is
lost. Rushes keeps the proof, but does not check who signed.

## Marked as generated

When the finished video shows a made picture, the upload details are marked as containing generated media, like for
[everything else that was generated](../stages/package.md#generated-media). The page **Title, description, tags** in Outputs
says so in one sentence. Below it stands what is known of each made picture: your request, the service and the seed. The same
is in `out/meta.json` and `work/decisions.json`. A service that takes no seed has none there. This is filled in when the run
ends. `publish.synthetic_media` set by hand comes first: then the sentence says that you set it, and the list stays. Tell the
people who watch, where it could be taken for real.

The mark follows the picture within its project. A copy you put among the recordings of this project, under any name, is
still known as generated, also after you deleted the version, and also when you use it as a recording of its own. Rushes
knows it by what is in the file. A copy that was changed is known by the note Rushes leaves in a made picture. Where that note is gone
(a picture saved as JPEG, a clip another program saved again, a piece of a signed clip), it counts as your own, also in this
project. [What it cannot see](../stages/package.md#generated-media) lists the rest. If your video
shows one of those, set `publish.synthetic_media = true` yourself.

## In a terminal, and with an agent

```sh
rushes storyboard picture harbour --part 3 --plan          # the request, the services, time and cost
rushes storyboard picture harbour --part 3 --kind clip --request "Fog over the harbour wall" --versions 3
rushes storyboard pictures harbour                         # what was made, what is on its way
rushes storyboard edit harbour --do '[{"do": "picture", "part": 3, "file": "made-001-fog-over-the-harbour-wall.mp4", "word": "wall"}]'
rushes storyboard pictures harbour --stop
rushes storyboard pictures harbour --delete made-002-fog-over-the-harbour-wall.mp4
rushes storyboard pictures harbour --restore made-002-fog-over-the-harbour-wall.mp4
```

`--like FILE` takes over the look of a made picture, `--seconds` sets the length of a clip, and `--service` names who makes
it. A service that may cost money, or is not on your own computers, has to be named, by you in a terminal: a script or another
program cannot start it. `--restore` works while the file was kept: always for one an agent deleted, and for one of yours that
was in the video before.

An agent uses `rushes_storyboard_picture` for the same, with the services you allow for agents:

1. Set up the service in a style of your own, as above. It has to be free and on this computer or a paired one.
2. In the studio, open **Settings**, then **AI services**, and switch it on under **Pictures made by your agent**. Or in a
   terminal: `rushes mcp --services` lists them, `rushes mcp --allow "local:wangp http://127.0.0.1:8000"` allows one, and
   `--forbid` takes it back.
3. Tell the agent to use that style.

This is for exactly that service, address and key, or model for one that runs inside Rushes. If the style names another address later, you are asked again. Everything
else in the style's `[generate]` stays closed to the agent. A paid service, or one outside your own computers, always needs
your click in the studio. No agent can change these choices with a Rushes tool.
See [what an agent may pass](../explanation/agent-sessions.md#what-an-agent-may-pass).

The files are in `_rushes/.made` beside your recordings.
