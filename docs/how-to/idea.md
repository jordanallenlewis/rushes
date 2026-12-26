# Make a video from an idea, without a recording

Say in one sentence what the video should be. Rushes writes or takes your script, speaks each line, draws what the lines name,
and shows you the storyboard. When you approve it, you get the video, a vertical cut and a still.

```bash
rushes idea new rain --idea "Show how the rain on a roof keeps a garden alive"
rushes storyboard view rain -p idea          # look at it, or open it in the studio
rushes storyboard approve rain -p idea
rushes idea film rain
```

In the studio: **New project**, then **No footage?** in the second step.

The results are in `rain/_rushes/idea/out/` (`master.mp4`, `still.png`) and `rain/_rushes/idea-tall/out/master.mp4`.

## 1. Set up a voice

The first of these that is installed speaks:

| Program | Where |
|---|---|
| `say` | comes with macOS |
| [espeak-ng](https://github.com/espeak-ng/espeak-ng) (GPL-3.0, runs as a separate program) | a package on Linux |
| a [WanGP](wangp.md) server | wherever you run one |
| any other text-to-speech program | [name it in a style](../generate.md#a-text-to-speech-program) that `extends = "idea"` |

Without a voice the video is silent and its words are on the screen. Rushes says so. You can also
[record the lines yourself](#change-anything).

## 2. Who writes the script

- **You.** `--script script.txt`: one line of the video per line, `# ` before the first one for the title.
- **Your agent.** Connect it ([MCP](mcp.md)) and ask: "Make a 30 second video about how rain keeps a garden alive." It writes the
  script with `rushes_idea`, and you approve the storyboard.
- **An AI service**, when one is [set up](../agents.md#using-a-model-inside-the-pipeline). One on this computer comes first.
- **Nobody.** Then the video says only your own sentence, in clear parts. `--no-model` asks for that.

**Facts.** What you write yourself counts as yours; Rushes only points out a number or a name that is not in your idea. When
somebody
else writes, such a number or name needs a source beside its line, or the script is not spoken. An AI service cannot give a
source, so it cannot bring in a number. An agent can, and you see the source in the storyboard. Rushes finds English number
words and
names inside a sentence, not a name at its very start, and it does not check whether a sentence is true: read every line that
somebody else wrote.

**Other languages.** Rushes knows English, German, French, Spanish, Italian, Portuguese and Dutch by their small words and
asks the voice
program for that language. For another one put `"language": "pl"` into a JSON script.

## 3. Where it stops

| `--level` | It stops |
|---|---|
| `hands-on` | after the script, and after the storyboard |
| `guided` (default) | after the storyboard |
| `hands-off` | not at all: from the sentence to the video |

`--until script`, `storyboard` or `film` stops there whatever the level says. `--seconds 45` asks for another length.

## Change anything

Every piece can be changed alone. Only what depends on it is made again.

| What | How |
|---|---|
| The words of a line | `rushes idea change rain --do '[{"do": "say", "line": 2, "text": "It runs into a barrel."}]'`, or **Say this instead** in the storyboard |
| A new line, one line less | `{"do": "add", "after": 2, "text": "..."}`, `{"do": "remove", "line": 3}` |
| What is seen over a line | `{"do": "picture", "line": 2, "picture": {...}}`, see below; or in the storyboard, as in any project |
| A line in your own voice | `{"do": "record", "line": 1, "file": "me.wav"}`; a video shows you as well. `{"do": "speak", "line": 1}` goes back |
| The voice program | `--set generate.provider=cli:espeak-ng`, or a style of your own |
| Order, start, end, title, music | the storyboard |
| Colours, fonts, large words, sound | a style that `extends = "idea"`, and one named `<name>-tall` for the vertical cut |

After `change` run `rushes idea make rain`, approve the storyboard again and `rushes idea film rain`. The parts you did not touch
stay approved.

### What is seen over a line

```json
{"kind": "auto"}
{"kind": "words"}
{"kind": "drawn", "show": [{"icon": "house", "at": "roof"}, {"icon": "plant", "at": "garden"}]}
{"kind": "file", "file": "barrel.jpg"}
{"kind": "make", "say": "a rain barrel under a gutter"}
{"kind": "find", "say": "drops on a window"}
```

- `auto`: what the words name is drawn. Where they name nothing, the words stand large.
- `drawn`: the first pictogram stands from the start of the line, each other one comes on its word. A number beside it ("100
  flowers") is counted out. `rushes idea drawings --find flower`
  lists what there is. A whole [scene](../stages/scenes.md#change-one-by-hand) goes in `scene`.
- `file`: a picture or a clip in the project folder.
- `make`: an [image service](../generate.md) makes it. Without one the storyboard asks for the shot.
- `find`: the storyboard asks for the shot, and you film or find it.

## Limits

- The drawings read English. In other languages the words stand large, unless a line names its pictograms.
- When a word is said inside its line is estimated unless `rushes[align]` is installed, so a drawing can miss its word by a few
  tenths of a second.
- A script holds up to 40 lines and 180 seconds.
- The video is a little longer than the storyboard says: a breath between the lines and a rest at the end come with the cut.
- The vertical cut waits when its storyboard is not part for part the one you approved.
