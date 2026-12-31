<a id="house-style-a-profile-that-edits-like-you"></a>

# How Rushes learns your taste

You can recognise some creators in two seconds. Think of the pacing, the captions, the words they zoom in on
and the way the music dips under the voice. You can refine your taste in Rushes until the next take comes
out of `rushes run` with the same choices you would make yourself.

This page explains how that works and why it is built the way it is. The umbrella issue is
[#388](https://github.com/jordanallenlewis/rushes/issues/388). Each part below names its own issue.

## What can be pinned down, and what cannot

A Rushes edit is mostly deterministic. The cut, the caption cues, the moves, the audio chain and the render follow
from the taste and the take. A few steps can use a model (the plan, B-roll matching, titles, notes), and a model can
answer differently on two runs.

So a taste has three kinds of parts:

| Kind | Example | How the taste holds it |
|---|---|---|
| A setting | captions in two lines of at most 32 characters, music 18 dB under the voice | a profile key, exact |
| A measurable target | about 9 cuts a minute, a punch-in every 20 seconds, B-roll on a fifth of the runtime | `style.targets`, scored after each run; cuts a minute also steers the pauses |
| A judgement | "punch in when I make a joke" | taste notes, mapped to settings where possible, the rest left to a model within the settings' bounds |

The design pins down everything in the first column. It measures the second, so you can see how close a run came. It
leaves the third to a model only inside limits you set, and it records what the model chose.

## Layers: as shallow or as deep as you want

A taste is a taste like any other (`extends = "talking-head"`), so every layer is optional:

1. **Nothing.** A built-in taste.
2. **A few sentences of taste notes.** "Tight cuts, no long pauses, big bold captions, no music." Rushes maps each
   phrase to settings and shows the mapping: *you said "no long pauses", so `cut.max_pause` goes from 0.9 to 0.4*.
   ([#391](https://github.com/jordanallenlewis/rushes/issues/391))
3. **Targets.** `style.targets` holds the numbers your taste has, with a tolerance each.
   ([#389](https://github.com/jordanallenlewis/rushes/issues/389))
4. **Settings.** Any key of the taste settings, set by hand, by accepting a proposal, or in the studio.
5. **Locks.** Keys you own, which no proposal may change, and keys the AI may choose per take.
   ([#395](https://github.com/jordanallenlewis/rushes/issues/395))

Settings already cover most of what a taste needs: pacing (`cut.*`), zooms and punch-ins (`moves.*`), captions
(`captions.*`), graphics and lower thirds (`graphics.*`), SFX and music (`sound.*`), ducking (`audio.duck_*`,
`audio.music_duck_db`), B-roll density (`broll.*`), intro and outro (`intro.place`, `render.intro`, `render.outro`),
colour look (`picture.lut`) and thumbnails (`thumbnails.*`). The sound can lead or trail the picture at a cut (`cut.split_edits`), and the
voice a picture change to B-roll, a card or another layout (`cut.voice_lead_frames`). One is covered in part: the `transitions.*` keys set the
house default per join kind, such as into and out of B-roll, not for every join
([#394](https://github.com/jordanallenlewis/rushes/issues/394)).

## The style-match score

Nothing can improve a taste it cannot measure. `rushes style-match` reads the run's review pack (every decision with
its output time) and measures metrics such as cuts per minute, mean piece length, zooms per minute, B-roll share, SFX
per minute, music share and words per caption cue. Each target scores 1 within its tolerance and falls to 0 at three
tolerances out. The run's score is the weighted mean, 0 to 100. Each target that is off says which way to go and which
keys move it.

The score is deterministic: the same run and targets always give the same number. That is why it reads the review pack
and not the video. It is cheap, it needs no model, and it measures the decisions Rushes made, which are the ones a
taste can change. `rushes style-match --look` is a second comparison with a score of its own: it reads the finished
video and holds it against the look [the taste was made from](../how-to/copy-a-look.md).

Targets never change an edit. No stage reads them, so setting one re-runs nothing. They are the yardstick the other
parts aim at.

<a id="how-the-profile-learns"></a>

## How the taste learns

Every proposal for a taste you have takes the same form: a diff of profile keys (current value, proposed value,
evidence), checked against the schema, which you accept or reject row by row. Nothing is written without your
accept. This follows the rule that runs through Rushes: a model may propose; code validates and decides.

**From your words** ([#391](https://github.com/jordanallenlewis/rushes/issues/391)). A phrasebook maps common phrases
deterministically, and the LLM port (any provider, local first) handles the rest. `rushes taste notes` does this for
the taste, `rushes feedback apply --propose` for one take.

**From your corrections** ([#392](https://github.com/jordanallenlewis/rushes/issues/392)). When you make the same fix
take after take (reject every punch-in, drag the captions up, shorten every lower third), the feedback logs show it. A
deterministic rule per kind of correction proposes the taste change once the pattern holds across enough takes.

**From one video you just finished** ([#906](https://github.com/jordanallenlewis/rushes/issues/906)). When you sign a
finished video off, Rushes asks once what you want to keep of the choices you made in it. The same rules read that one
video; your answer takes the place of the pattern. Only your own choices are listed, and nothing about the video's
subject.

**From your own finished videos** ([#393](https://github.com/jordanallenlewis/rushes/issues/393)). Rushes measures a
video you made in your taste (its length, shot rhythm and punch-ins) and proposes targets
(`rushes taste suggest VIDEO --style`). It does not measure captions or music. Only videos you own or have the rights to. Rushes reads local files you point at, never downloads, and keeps
numbers only, never frames or audio.

**From the look of one finished video** ([how](../how-to/copy-a-look.md)). This one works differently: it makes a new taste and
changes none you have. `rushes taste suggest VIDEO --look --as NAME` writes what Rushes read surely. What it could not
read well is a question and stays out until you answer.

## Reproducible runs

Locks and seeds make a taste hold from one run to the next
([#395](https://github.com/jordanallenlewis/rushes/issues/395)). A locked key is yours: proposals that would change it
are listed as blocked. `llm.seed` goes to every provider that takes one. The review pack marks the decisions a model
made, so the score and your feedback can tell them apart from the settings you pinned.

## Versions and sharing

A taste you refine for weeks needs history ([#396](https://github.com/jordanallenlewis/rushes/issues/396)). Every
write by a Rushes command keeps the previous file. You can list, compare and restore versions, and export a
taste file with its lock file to share. An export leaves out paths, servers and the names of keys, and says so.

## In the studio

The studio shows this most-important-first ([#397](https://github.com/jordanallenlewis/rushes/issues/397)):

1. the last run's score and its targets;
2. your taste notes and their mapping;
3. pending suggestions from corrections and reference videos;
4. the settings that shape the look, each with a lock;
5. everything else, behind "All settings".

## What this is not

- Not a copy of someone else's video. Rushes can [take over the look of a finished video](../how-to/copy-a-look.md) as
  settings, but no picture, music, logo, font or text of it. What a taste learns over time comes from your own videos
  and your own corrections.
- Not a promise of identical output. Model-backed steps can vary, so the score tells you how close a run came and the
  locks keep the variation inside your limits.
- Not tied to one AI vendor. Every model step goes through a capability-based provider with a local option, and every
  part works with `[llm] provider = "none"`, just with fewer proposals.
