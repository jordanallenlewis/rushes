# Is the new version better? Compare two versions blind

For people who work on Rushes. You changed how storyboards or thumbnails are made. Are they better now, or only
different? This command lets both versions work on the same recordings and has the results compared blind.

```bash
uv run python scripts/taste_bench.py storyboards main my-branch
uv run python scripts/taste_bench.py thumbnails main ../my-other-folder
uv run python scripts/taste_bench.py edits main my-branch
```

`edits` makes the whole video with both and shows the judges what is heard, stretch by stretch, beside stills from the
finished film. It takes long: each version renders every recording. To compare two settings of one version, name the same
version twice and give one side its own: `edits . . --set-new review.rounds=5`. A side with `review.rounds` runs with the
co-pilot; when no model answered it, that side is not measured.

First the version of today, then the one that should be better. Each may be a commit, a branch or a folder with the
source. A branch from elsewhere has to be fetched first (`git fetch origin NAME:NAME`).

You get three things in the folder it names at the end:

- `report.md`: wins, losses and ties, how sure that is, and the reason for each recording in one sentence.
- `page.html`: both sides beside each other, so that you can vote yourself. One file, it opens anywhere, also on a phone.
- `result.json`: everything, for a program.

## What happens

1. **Both versions are frozen.** The code is copied aside, so you can go on working. Both get the same recordings, words,
   taste, model and settings, and the same packages unless one of them asks for others. Nothing learned from your own projects is used, and no usage report is sent.
2. **Both make their result.** Ten recordings of five kinds: interview, screen recording, vlog, talk and product. See
   [where they come from](../../examples/taste/MANIFEST.md) or run `taste_bench.py recordings`. The first start fetches about
   240 MB and draws the others, about a minute each. For thumbnails only the steps they depend on are run, by each
   version's own account.
3. **Fresh judges compare.** Three for every pair, each with another way of looking. A judge gets two things called P and Q
   and is never told that there are versions. Every question is new and remembers nothing. Each judge is asked twice, with
   the places swapped; an opinion that changes with the order counts as a tie. More than half of the judges decide a recording.
   Storyboard pictures come from footage the edit keeps. When a clip covers part of a beat, the preview shows what
   comes before it, the clip and what comes after it, in order.
4. **The judges are checked.** Between the real pairs are pairs whose answer is known: a result of either version beside a
   deliberately spoiled copy. The spoiled one has to lose at least 8 times out of 10 and may never win. The copies are
   spoiled in many ways that pull in opposite directions: one is brighter, one darker, one longer, one shorter. So a judge
   that only goes by something plain (light, colour, contrast, detail, length, the number of cuts, words or pictures, where in
   the picture it is light or full of detail)
   prefers some of them and is not believed. At least six copies are nonsense that measures the same as the original:
   shaken words, pictures upside down. More than half of those have to be found, so a liking for a usual amount of
   something does not help either. If nothing rules a plain thing out, the report names it. The judges also get the same
   thing twice; that has to be answered, and to be a tie. If any of this fails, there is **no verdict**.
5. **It is counted.** A recording counts once. The report gives the exact 90 % range of the share of decided recordings the
   new version wins. It is "clearly better" only when that whole range is above one half: 5 wins and no loss, 7 and 1, 9 and 2.

**What is missing never wins.** These recordings are not measured, and the report says why:

- a version made nothing: it crashed twice, the computer stopped it, it took too long or did not know a setting;
- its result cannot be read;
- the edits differ but the words and pictures in the preview do not show the difference;
- one side was made without the model that the other side had, even in part;
- the service refused a question about it, or no more than half of the judges gave a usable answer.

A version that made nothing on some recordings is not called better when it would not be with those lost.

## The judge

It is the model your Rushes is connected to: a local server, a hosted one or a signed-in program. Name another one for the
judging only with `--judge`, an `llm` setting without its `llm.`:

```bash
uv run python scripts/taste_bench.py thumbnails main my-branch --judge provider=openai-compatible \
    --judge base_url=http://127.0.0.1:8080/v1 --judge model=NAME --judge frames=true
```

You get the judge you name or none. If you name none and the first connected model cannot judge, the next one does; the
report then says which one and why. A key is used only for the service your settings have it for: name the variable that
holds another one with `--judge api_key_env=NAME`. When your settings keep every request on this computer
(`llm.routing = local`), that holds for the judge as well, unless you add `--judge routing=`. And when Rushes picks
a service per job (`llm.routing = first` or `best`), only services you approved (`llm.services`) are asked, and none when
you keep judging here (`llm.pins` with `judge=local`). Naming a service with `--judge provider=` approves it
for this run. With `judge=off`, no model is asked to judge, even on this computer.

**Pictures are shown only when you allow it**: with `llm.frames` in your settings, or for the judge alone with `--judge
frames=true`. Signed-in programs get words only, as everywhere in Rushes, until you add that to the command. Then it is
tried out whether the model sees them: it has to read two random numbers from two pictures. If no connected model may or
can see, the command says so. Storyboards are then judged by their words alone. Thumbnails are not judged at all: you
still get the page and can vote yourself.

The command ends with:

| Code | Meaning |
|---|---|
| 0 | at least one recording was decided, or both versions made exactly the same; the report says whether it is clear |
| 1 | the judge stopped answering half way, or the command could not start (the message says why) |
| 2 | the command was written wrongly |
| 3 | no verdict: nobody could judge, you wished for no judge (`--no-judge`), the judge failed its check, or nothing was decided |
| 130 | you stopped it |

The model that *makes* the storyboards is the same for both versions. Set it with `--set`, like any profile key:
`--set llm.provider=none` compares the built-in rules alone. The judge stays the connected model whatever you set here;
only what you forbid (`llm.frames=false`, `llm.routing=local`, `llm.detect=false`, `judge=off`, a service left out of `llm.services`)
holds for it as well.

Ten recordings need about 200 to 230 short questions. A local model gets them one at a time, a service four at a
time (`--at-once`). `--judges 1` asks a third. Stopped half way, or a limit reached? The same command goes on where it was.

Recordings, frozen versions and results are kept in the `taste-bench` folder of the Rushes cache (`--work` names another
place, outside the repository). You can delete it at any time.

## Vote yourself

Open `page.html` and choose left, right or same (or press the arrow keys and S). Which side is which version is not in
the page. At the end it shows a short line with your votes:

```bash
uv run python scripts/taste_bench.py count FOLDER a1b2c3-lrslrrlrllsr
```

Several people can vote: give all their lines at once. A recording is won by more than half of them. Four to nine of the
known pairs are on the page as well. Who prefers a spoiled copy, or misses more than one in five of them, is not
counted. What lies where in a picture is checked for models only. Without anybody left there is no verdict, and the
command ends with 3. After your last vote you can look at what the judges said.

## Your own recordings

`--recordings FILE` takes a list like [`examples/taste/recordings.toml`](../../examples/taste/recordings.toml), with
`folder` instead of `url`. Each has to be another recording: two that hold the same film, whatever its name, are
refused. Shared project notes and metadata are fine. A shared jingle is fine when both folders contain video.

Your own recordings are **judged** only by a local model, never by a service. **Making** the storyboards or
thumbnails is something else: that is done by the model your Rushes is connected to, as always. If that is a service, it
can get the words of your recordings, and the pictures too if you allowed them. The command lists those services before
it starts, even with `--no-judge`. To use the rules alone, set `--set llm.provider=none`. For thumbnails, also set
`--set thumbnails.creative.provider=none` if you chose a separate program for them.
An entry with a `url` counts as your own, too, unless its `licence` starts
with `CC0` or `public domain`.

## What it does not tell

- Ten recordings show a clear difference, not a small one. "Not clear" does not mean "equally good".
- A model often plans another storyboard the next time. So the same code can win and lose against itself. (Name one
  version twice to see what chance does.) The range allows for that, a glance at the wins does not: believe the sentence,
  not the count.
- A storyboard is judged as a plan and thumbnails as pictures, not the finished video.
- The check finds judges that go by something plain. It cannot find every other liking a model may have, for
  example one for a certain balance between the top and the bottom of a picture. When five or more were decided and all
  winners are, say, longer, the report tells you.
- A model has its own taste. When much depends on it, let a few people vote as well.
