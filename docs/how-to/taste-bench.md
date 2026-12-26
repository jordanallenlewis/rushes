# Is the new version better? Compare two versions blind

For people who work on Rushes. You changed how storyboards or thumbnails are made. Are they better now, or only
different? This command lets both versions work on the same recordings and has the results compared blind.

```bash
uv run python scripts/taste_bench.py storyboards main my-branch
uv run python scripts/taste_bench.py thumbnails main ../my-other-folder
```

First the version of today, then the one that should be better. Each may be a commit, a branch or a folder with the
source. A branch from elsewhere has to be fetched first (`git fetch origin NAME:NAME`).

You get three things in the folder it names at the end:

- `report.md`: wins, losses and ties, how sure that is, and the reason for each recording in one sentence.
- `page.html`: both sides beside each other, so that you can vote yourself. One file, it opens anywhere, also on a phone.
- `result.json`: everything, for a program.

## What happens

1. **Both versions are frozen.** The code is copied aside, so you can go on working. Both get the same recordings, words,
   profile, model and settings, and the same packages unless one of them asks for others. Nothing learned from your own projects is used, and no usage report is sent.
2. **Both make their result.** Ten recordings of five kinds: interview, screen recording, vlog, talk and product. See
   [where they come from](../../examples/taste/MANIFEST.md) or run `taste_bench.py recordings`. The first start fetches about
   240 MB and draws the others, about a minute each. For thumbnails only the steps they depend on are run, by each
   version's own account.
3. **Fresh judges compare.** Three for every pair, each with another way of looking. A judge gets two things called P and Q
   and is never told that there are versions. Every question is new and remembers nothing. Each judge is asked twice, with
   the places swapped; an opinion that changes with the order counts as a tie. More than half of the judges decide a recording.
4. **The judges are checked.** Between the real pairs are pairs whose answer is known: a result of either version beside a
   deliberately spoiled copy. The spoiled one has to lose at least 8 times out of 10 and may never win. If the judges miss
   that, there is **no verdict**. They also get the same thing twice; that has to be a tie, or there is no verdict either.
5. **It is counted.** A recording counts once. The report gives the exact 90 % range of the share of decided recordings the
   new version wins. It is "clearly better" only when that whole range is above one half: 5 wins and no loss, 7 and 1, 9 and 2.

A version that fails on a recording loses it, and the report says why. When a result only cannot be found or read, took too
long, or was made without the model that the other side had, the recording is not counted.

## The judge

It is the model your Rushes is connected to: a local server, a hosted one or a signed-in program. Name another one for the
judging only with `--judge`, an `llm` setting without its `llm.`:

```bash
uv run python scripts/taste_bench.py thumbnails main my-branch --judge provider=openai-compatible \
    --judge base_url=http://127.0.0.1:8080/v1 --judge model=NAME
```

Whether a model sees pictures is tried out first: it has to read two random numbers from two pictures. If no connected model
can, the command says so. Storyboards are then judged by their words alone. Thumbnails are not judged at all: you still get
the page and can vote yourself. The command ends with 3 when there is no verdict, with 0 when there is one
with 1 when the judge
stopped answering half way, and with 130 when you stopped it.

The model that *makes* the storyboards is the same for both versions. Set it with `--set`, like any profile key:
`--set llm.provider=none` compares the built-in rules alone; the judge stays the connected model.

Ten recordings need up to 132 short questions. A model on your computer gets them one at a time, a service four at a time
(`--at-once`). `--judges 1` asks a third. Stopped half way, or a limit reached? The same command goes on where it was.

Recordings, frozen versions and results are kept in the `taste-bench` folder of the Rushes cache (`--work` names another
place, outside the repository). You can delete it at any time.

## Vote yourself

Open `page.html` and choose left, right or same (or press the arrow keys and S). Which side is which version is not in
the page. At the end it shows a short line with your votes:

```bash
uv run python scripts/taste_bench.py count FOLDER a1b2c3-lrslrrlrllsr
```

Several people can vote: give all their lines at once. Two of the known pairs are on the page as well. After your last vote
you can look at what the judges said.

## Your own recordings

`--recordings FILE` takes a list like [`examples/taste/recordings.toml`](../../examples/taste/recordings.toml), with `folder`
instead of `url`. Your own recordings are shown only to a judge on this computer, never to a service.

## What it does not tell

- Ten recordings show a clear difference, not a small one. "Not clear" does not mean "equally good".
- A model never plans the same storyboard twice. Two commits with the same storyboard code have given 3 losses and no win on
  four recordings. (Name one version twice to see what chance does on yours.) The range allows for that, a
  glance at the wins does not: believe the sentence, not the count.
- A storyboard is judged as a plan and thumbnails as pictures, not the finished video.
- A model has its own taste. When much depends on it, let a few people vote as well.
