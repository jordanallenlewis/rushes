# When to change the picture and when to stay

Design proposal for #1326. Before approval, compare the proposed view with holding the shot. What would someone miss if we stayed?

### What Rushes already does

Paths below start in [src/rushes](../../../src/rushes). The [architecture](../../architecture.md) and [order of work](../../explanation/pipeline-order.md) put words before picture and captions above it.

| Where | What actually happens |
|---|---|
| `storyboard/strategy.py`, `promise.py` | Offers a point, title, opening, order, length, camera and sound. Protects hand edits. Tests whether an opening stands alone and a title keeps qualifications. Some options move or replay speech. |
| `storyboard/propose.py`, `in_time.py` | A rules draft precedes model suggestions. Checks references, unsupported claims and requests for cards. Places inserts by phrase, refits dated maps after trims and respects hand placement. Length fitting can omit speech. |
| `storyboard/review.py` | The improvement pass flags torn sentences, repetition, unfinished ends, spoken parts under 1.6 s, unchanged views over 25 s during speech and over 20 s covered by inserts when a speaker was found. It compares repairs both ways. These checks do not run on every rules draft. |
| `stages/cut.py`, `stages/qa.py` | Base warns above 12 joins/min for videos longer than 60 s, excluding word trims. QA warns on four near-equal pieces (within 10%). The optional static check skips ordinary cuts and time on screen recordings. |
| `storyboard/check.py`, `plugin_draw.py` | QA compares approval, step reports and finished sound and pictures. Explained changes and uncertain matches can pass. Approved drawings already bind a tool and receipt to frames. A recording substitute can be authorised. |
| [Tastes](../../../src/rushes/data/profiles) | Pause settings in seconds are 0.9 for talking head and tutorial, 1.1 for vlog, 1 for podcast (wide view), 1.5 for gameplay (moves off). [Taste targets](../../explanation/house-style.md) only score. Travel, product and music have no dedicated built-ins. |

[Skill selection](../../../src/rushes/skill_guides.py) puts [house guidance](../../../skills/rushes/HOUSE.md) last. Real opening and ending, purposeful changes and no duplicate text outweigh bundled recipes. Eye direction and breathing room are advice. The [3–5 s opening rhythm](../../../skills/packaging/retention-editing/SHORT.md) prompts review only.

### What this plan protects

**All** covers the eight kinds on page 2. Numbers without a cited source are editorial proposals for #1326. Code checks times, counts and sources. A person or optional model through `rushes.llm` (local, Claude or ChatGPT) may judge meaning. When uncertain, keep the recording and flag the choice.

1. **Check every source so a missing angle cannot decide the edit.** All. Give every rush, note, transcript, caption and subtitle track one entry with its role and timing where relevant. Mark absent speech or tracks explicitly. Report any failed read.
2. **Keep what each person says.** All speech. Require zero differences from the ordered voice track word IDs and spans except logged hesitations, accidental repeats and false starts (#1326). Preserve emphasis, greetings and corrections even when length or opening choices conflict.
3. **Show why the title fits.** All. Link the first 5 s (`promise.py`) to one real question, action or result and the part that supports it. For suspense show what’s at risk. If the voice starts slowly, try a different picture or title.
4. **Let the last action finish.** All. Check for one complete final thought or gesture so the outcome is clear. If the rush breaks off, flag it. No added opening, chapter or closing cards unless requested.

---

## Rhythm follows the work on screen

5. **A new thought can justify a new view.** Talking head, podcast, vlog, tutorial. To keep an argument clear, link each switch to one new claim, question, demonstration or response. A reaction may arrive early. Stay through a hesitation if the thought continues.
6. **Carry one movement through a cut.** Travel, vlog, gameplay, music, product, tutorial. To keep the action clear, match subject, direction and phase with zero skipped or replayed steps. A deliberate time jump can start on a fresh wide view.
7. **Keep the next detail near the last one.** All. For consecutive detail shots flag centres over ¼ frame diagonal apart so eyes have time to find the target. A pointing hand or gaze can lead across. Missing positions mean review.
8. **Use sound to connect two views.** All speech. A J-cut brings the next sound in first. An L-cut lets the last sound continue. Move only the picture cut within the pause. If enabled, try up to 4 frames at 30 fps for a new thought, 6 when leaving or returning to the speaker. Scale with frame rate (`split_edits.py`, `voice_lead.py`, subtle). Use zero if time is tight or a visible mouth may move.

### A count the planner and critic can share

Count visible cuts, entries and returns from B-roll, layout changes, new graphics and deliberate move starts in output time. Count a single switch only once. Merge starts less than 0.25 s from the last counted one ([reference detector](../../../src/rushes/style_reference.py)). Exclude initial view, continuous motion, caption updates and hidden joins. Simultaneous distractions still fail rule 13.

9. **Check for too many changes before adding another.** All. Flag counts above the limit in any 60 s to find competing demands. For 20–60 s use 60 × changes / seconds. Below 20 s inspect each change. An intentional montage can exceed the limit with a reason. No minimum.

| Kind | Talking head | Tutorial | Vlog | Podcast | Gameplay | Travel | Product | Music |
|---|---|---|---|---|---|---|---|---|
| Changes/min | 12 | 10 | 14 | 10 | 8 | 12 | 16 | 24 |

These editorial limits start from the base 12. Instructions, conversation and game action need less competition. Vlogs, product comparisons and musical phrases can sustain quicker changes. The experiment on page 4 changed when to act.

10. **Distinguish a short burst from a sustained run.** All. To avoid breaking up a single action, count changes in 10 s blocks from zero, start included and end excluded. Calm is 0–1, steady 2–3, active 4+. Review two adjacent active blocks first when the minute centred on them exceeds rule 9. Shift that minute inside the video at the edges. Use the whole rate for shorter videos. Ignore incomplete blocks here.
11. **Hold the result so it registers.** All. After a pair in rule 10, choose the first complete result, reaction or explanation with room for 4 s or the reading time, whichever is longer. Prefer less movement on ties. Protect that hold from added effects and aim for a calm block. If action continues, follow it to the next resolution. If there is no room, remove an optional effect before the result.
12. **Space repeated effects so they keep their meaning.** All. Leave at least 6 s between move starts (4 energetic, `picture/moves.py`) and 20 s between similar drawings or animated labels (adapted from `scenes.apart_s`). One continuous move counts once. Repeated steps can share a fixed label.

**Example.** A 30 s gameplay video has 5, 4 and 1 changes. At 20/min it merits review. Leave the final input, goal and scoreboard together. A drop in crowd noise can signal the end. A developing play can also justify one uninterrupted 25 s view.

---

## What would help here?

For every part record the output span, source words or action, what to look at and why. Include the unchanged shot among the options. Compare the jobs offered by all installed tools and skills against that need. Skills supply advice. Only a ready, permitted tool can promise a drawing. A tighter taste limit wins. If a choice conflicts with protected speech or a locked edit, surface the conflict.

13. **Give each change one job so the eye knows where to go.** All. Record one target and the detail missing from the previous view. With none, stay. Two related subjects can share a comparison. If they need separate explanations, show them in turn.
14. **Stay with the person when their reaction matters.** Talking head, podcast, vlog, tutorial. For each speaker divide visible speaking seconds by all their speaking seconds, including clear wide and corner views. Review below 60% for head or podcast and 30% for a personal vlog. Separately check tutorial full-frame presenter time over runtime against `layout.py` and `screen-tutorial.toml` (33% ±3 points). Skip absent camera or speech. Demonstrations and reactions take priority.
15. **Show what the words ask us to inspect.** All. B-roll can reveal an unseen place, step or object. Match one phrase to a verified source span. Check date and subject. Enter near the phrase (base lead 0.2 s unless the taste sets voice timing). Return when the evidence ends. Stay on a confession or a clear demonstration. Silent travel can use the route as its cue.
16. **Give cutaways room so the speaker never flashes between them.** All. Apply `broll.py` and the taste. Base allows 2 starts per minute, 15 s from end to next start, at least 2.5 s on screen plus up to 1.5 s for detail. Avoid face returns under 1 s. A linked demonstration can run as one continuous insert, retaining every internal change in the count.
17. **Give added text time to be read.** All. From the last arrival to the first exit use the largest of 1.5 s, 0.5 + 0.33 × words (agent-video-editor) and 0.3 + (characters including spaces / 17) (`lint.py`, base cards). Apply stricter taste limits. Use local reading guidance for other writing systems. Speech captions follow their own clock (`stages/captions.py`, base one line with the current word highlighted, 32 characters, 0.5–7 s, 28 characters/s). Flag fast speech and keep the words.
18. **Zoom to help someone find a small control.** Tutorial, product. Require one named or clicked target and keep it and the result inside the crop, clear of captions. Stay wide if already legible or neighbours matter. Gameplay keeps the whole display.
19. **Use a chart to show a difference the camera cannot show.** Tutorial, product, talking head. Require at least two sourced values with matching units and periods identified. Hold the complete comparison for the longer of rule 17 and 8 s (declared data insert default). For one value show its source in context.
20. **Use 3D to explain what a flat view hides.** Tutorial, product, travel. Name one hidden relationship and the frame that reveals it. [Bloodshot](../../../src/rushes/storyboard/plugins.py) can illustrate three layers or an orbit. A different mechanism needs a matching view or diagram.
21. **Animate words only when the sequence explains something.** All. For a requested label, match each arrival to one step and add information absent from narration and captions. For a timed phrase check HyperFrames availability. Apply rule 17 after the last arrival. A static fact needs no animation.
22. **Check a promised tool early to catch missing work.** All (#1326). Match each approved use to a receipt for tool, inputs, output and frames at step completion. On failure or mismatch report immediately and stop dependent work, even with details hidden. Offer “Try again” or “Keep the recording” for approval. An unused suggestion needs no receipt.

**One choice in practice.** “The middle ring sits behind this lip.” The recording hides the join. Offer a three-layer view for the order alone, with one frame showing the gap. If the task is to find the actual lip, a close view of the real part is stronger evidence.

---

## What the pictures showed

**Change after measurement.** The minute limit alone flagged clear demonstrations. Requiring a sustained run for priority review spared the silver chain lesson while still finding the same seven restless films.

| Test on the same complete videos | Rated comparison (18) | Restless (8) | Other ads (3) |
|---|---:|---:|---:|
| Above 12/min overall, a trial based on the cut warning | 5 | 7 | 1 |
| Above rule 9 overall | 4 | 7 | 1 |
| Any minute above rule 9 | 6 | 7 | 1 |
| Rule 10, sustained and above limit | 2 | 7 | 0 |

Before counting, we judged 14 ads from one still per second for up to a minute. Eight repeatedly changed target before actions resolved. Six felt steadier, including three in the rated group. Four restless ads also earned ≥4 stars. Each appears once. Ratings cover the whole film.

With rule 10 fixed, a separate review of eight new ads, blind to counts, labelled three restless and five steady. **Rule 10 and the flat 12/min test both flagged all three restless and one steady.** [Sunbeam](https://archive.org/details/sunbeam_commercial_4) settles after two blocks of six changes each.

### Sources and measured changes per minute

[Prelinger Archives](https://archive.org/details/prelinger), marked [public domain](https://creativecommons.org/licenses/publicdomain/). The first 13 averaged ≥4/5 from ≥5 nonzero star ratings each.

| Group | Film and rate |
|---|---|
| Instruction | [Corner](https://archive.org/details/Aroundth1937) 2.53, [Books](https://archive.org/details/MakingBo1947) 5.84, [Tea](https://archive.org/details/ArrangingThe) 3.50 |
| Travel | [Carnival](https://archive.org/details/NewOrlea1941) 13.58, [London](https://archive.org/details/SeeingLo1920) 8.33, [Third Avenue](https://archive.org/details/ThirdAve1950) 12.20 |
| Music | [Marimbas](https://archive.org/details/SoundieF) 2.50, [Jiveroo](https://archive.org/details/soundie_11) 3.84 |
| Product | [Projector](https://archive.org/details/RCA16mmS1958) 6.42, [Ford](https://archive.org/details/Wonderfu1960) 2.97, [Sharp](https://archive.org/details/sharp_calculator_2) 0.98, [Folgers](https://archive.org/details/folgers_6) 15.60, [Loop](https://archive.org/details/loop_a_lot) 10.99 |
| Restless | [Kodak](https://archive.org/details/kodak_instamatic) 74.93, [Swing](https://archive.org/details/swing_wing) 41.98, [Trik](https://archive.org/details/trik_trak) 46.95, [Penneys](https://archive.org/details/penneys_toys) 11.79, [Funny Bones](https://archive.org/details/parker_brothers_funny_bone) 33.98, [Jeep](https://archive.org/details/amc_jeep) 42.56. Borderline [Aurora](https://archive.org/details/aurora_drag_race_set) 40.61 and [Jet](https://archive.org/details/jet_national) 32.91 |
| Other | [Cheerios](https://archive.org/details/Cheerios1960) 4.92, [Sunbeam](https://archive.org/details/sunbeam_commercial_1) 23.48, [Dolls](https://archive.org/details/ideal_dolls_4) 6.00 |

Five more [Commons selections](https://commons.wikimedia.org/wiki/Commons:Featured_media) received 5–8 support votes each and zero opposition. CC BY-SA 4.0 covers [coordinates](https://commons.wikimedia.org/wiki/File:Das_kartesische_Koordinatensystem_%E2%80%93_kolleg24_Mathematik.webm) 0, [chain](https://commons.wikimedia.org/wiki/File:Making_a_silver_chain.webm) 14.94, [literature](https://commons.wikimedia.org/wiki/File:Ikusgela_%E2%80%93_Bernart_Etxepare_eta_XVI._mendeko_literatura.webm) 0.91 and [philosophy](https://commons.wikimedia.org/wiki/File:Ikusgela_%E2%80%93_Simone_de_Beauvoir.webm) 0.94. The [interview](https://commons.wikimedia.org/wiki/File:SB50_Lady_GaGa_Interview.webm) 17.26 is CC BY 3.0.

### Recheck without media

In `.look/craft`, `python measure.py --replay observations.json` reproduces `results.csv`. See `sample.csv` for all 37 addresses, ratings, licences, file hashes, judgements and text boxes. Downloads deleted. FFmpeg 6.1.1 estimated cuts at 160 px wide, score ≥10, 0.25 s apart. At 8 and 12, rule 10 flags 3 and 2 rated films respectively, still 7 of the first 8 restless.

Typical shots (median of film medians) lasted 9.88 s rated and 0.80 s restless. Jeep’s first four 10 s blocks had 0, 0, 13, 14 changes. The detector misses the maths diagram and may count passing girders in Third Avenue. Penneys switches toys on similar backgrounds and escapes. Count planned changes directly.

Tracking one label where available at 10 Hz gave medians of 5.0 s (16 rated) and 2.8 s (8 restless). One per group fell short. Check reading separately. Five of 35 matches needed manual correction. Treat differences under 0.2 s as uncertain. Only ads tested restlessness. These figures cannot establish retention or calibrate every kind.

---

## What supports the advice

### Evidence and its limits

- [Smith and Henderson, table 2](https://bop.unibe.ch/JEMR/article/download/2264/3460/8488#page=7) (CC BY 4.0). Seven viewers looking for cuts missed 32.4% on matched action versus 9.4% between scenes. Other same-scene cuts were statistically similar to matched action. This measures detection. [Cutting](https://link.springer.com/article/10.1186/s41235-016-0029-0) (CC BY 4.0) observed shorter shots near climaxes and longer ones afterwards in films from 1990–2015. Neither sets a target rate.
- [Kim and colleagues](https://pg.ucsd.edu/publications/edX-MOOC-in-video-dropouts-peaks_LAS-2014.pdf) (authors’ copyright). Across 862 edX videos, mean dropout was 55.2% comparing first and last seconds. Autoplay can inflate starts. In 80 reviewed videos, 61% of interaction peaks accompanied visual changes. Replays can signal confusion. [YouTube’s 30 s measure](https://support.google.com/youtube/answer/9314415?hl=en) gives the share still watching then.
- [Kizilcec and colleagues](https://vhil.stanford.edu/sites/g/files/sbiybj29011/files/media/file/kizilcec-jep-instructors-face.pdf#page=8) (APA copyright). Among 12,468 lecture viewers, intermittent versus constant face showed no significant overall grade or attrition advantage. [Szarkowska and Gerber-Morón](https://doi.org/10.1371/journal.pone.0199331) (CC BY) found no significant comprehension difference across 12, 16 and 20 characters/s in one subtitle experiment. Condensation varied too. Cards remain a separate judgement.

### Craft sources and credit

Reference only, no open text grant assumed for YouTube or these lessons. [Murch](https://www.theparisreview.org/blog/2012/02/07/josh-melnick-and-walter-murch-in-conversation/) connects cuts with thought, [Coates](https://www.filmsound.org/murch/coates.htm) lets performance determine the hold, and Lieu teaches [eye trace](https://www.derek-lieu.com/blog/4/6/good-eye-trace-for-smooth-editing) and [contrast through sound](https://www.derek-lieu.com/blog/2018/2/24/good-transitions-make-great-trailers). Adobe covers [supporting footage](https://www.adobe.com/creativecloud/video/discover/b-roll.html) and [split edits](https://helpx.adobe.com/premiere/desktop/edit-projects/trim-clips/perform-j-cuts-and-l-cuts.html).

These open skills offered checks we could inspect. We treated them as untrusted advice and copied no wording or code. MIT covers [kmilo93sd’s reading estimate](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/references/graphics-and-text.md), [Browser Use’s cut review](https://github.com/browser-use/video-use/blob/43cfc566833548093455c9d4a46bd69913b7e552/SKILL.md), [AustinZ21’s fixed-camera comparison](https://github.com/AustinZ21/cinematic-skills/blob/0e5b3fe575740cd022d9ffdec7b7568684c885a5/skills/shot-director/references/review.md) and [Open Cinema Skills’ action and consequence](https://github.com/jethac/open-cinema-skills/blob/8f94b2c2e1d49bcda0c7280ec9e2a69c66ef6f6b/skills/film-director/SKILL.md). [HeyGen HyperFrames](https://github.com/heygen-com/hyperframes/tree/ac281eec6bc3a997f5ae1c70bdfa38979667620e/skills/hyperframes/references) (Apache-2.0) pairs a proposed diagram with the frame where it explains the point. None established a retention benefit.

### Questions for the critic

Answer from the plan. Cite the time and evidence or mark unknown. Show one repair and the option to keep a justified choice. Resolve speech loss and missing proof before continuing.

| Question | Good | Bad |
|---|---|---|
| Do the words match the recording? | Repeated “the” logged | “Only if” lost |
| Does the first view lead to the promised result? | Bent clasp opens, repaired clasp closes | Logo, then a different repair |
| Can we follow the movement? | Same hand finishes the turn on the right | Grip resets on the left |
| What does the insert prove? | The named seal leaks | Unrelated factory |
| Where can we absorb the result? | After 5 and 4 changes, 4 s on the score | Another zoom after 2 s |
| Can we read the full label? | Six words, 30 characters, still for 3 s | Last word arrives at exit |
| Is the speaker or the step visible when needed? | Corner clear of the switch | Face covers the switch |
| Would holding the shot lose anything? | Diagram reveals a hidden ring | Spinning logo adds nothing |
| How will a promised tool be checked? | Match drawing and frame range before use | Check installation only |
