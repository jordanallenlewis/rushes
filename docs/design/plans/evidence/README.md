# What is measured · #1326

Run from the repository root with the project's environment, FFmpeg with libx264 and librsvg, and DejaVu Sans.

```sh
uv sync --group dev --all-extras
for test in contract example checks
do
    PYTHONPATH=src uv run python -B "docs/design/plans/evidence/$test.py" || exit 1
done
```

`example.py` needs `uniseg`, which `pyproject.toml` lists. If your environment lacks it, run `pip install --target <folder> uniseg` and use `PYTHONPATH=src:<folder>`.

Tools, files and receipts are simulated. No plugin, model or full edit ran. `checks.py` writes about half a gigabyte into the folder in `TMPDIR` and removes it. The time the checks take in a real edit and the saving from running steps together are not measured. Packages D and E measure them.

| Question | Script | Result |
|---|---|---|
| Can a choice vanish before approval? | [contract.py](contract.py) | 13 items give 43 required rows, 41 receipts on either branch. In both orders of the two opening tools, 104 damaged lists and 445 changed fields are refused. So are a lost second appearance, a missing, swapped or late part, a replacement with 90 instead of 300 frames, a receipt for an unplanned item and every missing receipt. No key of the history accepts just any value. |
| Can part of a wish vanish? | [contract.py](contract.py) | Rushes answers and suggests only in sentences it can read and that refuse nothing. Nine sentences with a refusal or in French stay open as a whole, with each "without" offered. In plain sentences only the words that name an item are answered. An answer of the person closes only its own words, "nothing more" never closes a recognised request, what is left out may not be in the plan, and a kind is left out with its limit. A line ending in a colon counts with the lines after it. Rushes cannot give guidance, "left out" or "nothing more". Six kinds of quotation marks count alike, and no click makes a wrong quotation true. A changed sentence is open again. No wish runs through. |
| Do limits hold? | [contract.py](contract.py) | Length, pace and "without" are compared with the plan and with every replacement. A suggested move or song breaks "no zooms" or "no music" until it is removed. Ten minutes of one picture need "Keep it calm here". Two cameras taking turns do not. An automatic run starts, its film receipt names the exception, and a limit of the wish still holds it. |
| Where may lettering come from? | [contract.py](contract.py) | A name card and an end card from the taste are approved without a wish. Another name, a changed taste, a text without a source and a piece of a longer number are refused. |
| What runs again? | [contract.py](contract.py) | A new title starts only title and film. The replacement starts itself, film and Short. A new estimate, device or licence text starts nothing. |
| Does the example pass today's checks? | [example.py](example.py) | 58 words, 16 one-line cues of at most 32 characters, 8 captions in the Short. The film keeps 900 frames. Words from 0 to 29.8 s would give 923. Beside the speaker's face the Short shrinks the globe to 186 × 104 and has no room for the 3D view. Filling the picture, both fit above the captions. The face is read by eye from the still. The thumbnail's smallest text is 8.14 px at 168 and 15.50 px at 320. All 13 items wait for what their stages wait for. The new check stage fits between `skin`, `bokeh`, `captions`, `audio`, `sfx` and both videos. |
| What does the run add today? | [example.py](example.py) | Talking head and screen tutorial add music, sounds and camera moves, the essay music and moves, news moves. Only B-roll and graphics are held to the storyboard. |
| Do the checks catch the reviewers' cases? | [checks.py](checks.py) | A missing, shortened, clipped or covered word and an empty clip fail, though the panel alone passes as visible. A globe without its mantle, without artwork, never opening or in the wrong order fails. Compared only with an empty panel, the first and third would pass. A push-in to 1.06 grows the picture by 6.0 %, a pull-out from 1.08 by −7.4 %. A punch-in held at 1.06, a close-up held at 1.25 and a pan are found by comparison. Each of the five is refused when missing, as are a move of 2 % and a framing of 1.005. Dissolves of 6, 9 and 24 frames and a slide between speaker and B-roll are found at their middle, a hard cut fails, two nearly equal pictures do not qualify. Today's gate refuses a fade between two B-roll clips that touch. A cut filler keeps its join of two frames in today's planner and passes today's gate. A missing caption fails. A 35 % watermark covers "2024" and is refused. A lost frame leaves a gap in the time stamps. Two soft recordings with 44 and 198 points, too few for today's comparison, are told apart. |
| How long does the caption check take? | [checks.py](checks.py) | 320 captions of a ten-minute film at 640 × 360, middle of each, with and without, in one pass: 4 to 12 s in several runs on a busy computer. Composing that film once at the same time: 31 to 71 s. Full size with all layers is for package D. |
| Which sounds count as heard? | [checks.py](checks.py) | The four review cues lie 43 to 87 dB under their bed and are refused. Cues 20 and 28 dB under pass, and the file matches its mix at 128, 192 and 384 kbit/s. |
| Is every word heard? | [checks.py](checks.py) | `voiced`: 10 ms blocks at most 26 dB under the 95th percentile of the recording and at least 6 dB over its 10th. A gated take, today's voice chain and a noisy take pass. Each of the 73 words of 0.1 s or more is missed when muted. Default music lies 21.1 dB under the voice, at worst 9.6 dB, limits 12 and 0. Music 10, 15 or 20 dB over the voice fails, as does one word under a loud effect. No word time is used. |
| Do the guides fit a small model? | [checks.py](checks.py) | Together 7,577 of 7,040 bytes. In four calls 2,079, 1,673, 1,451 and 2,782 bytes stay free beside the reply schema. Ten minutes of speech need 28 requests with 300 bytes of offered items, 43 with 700. |

The sketch uses an [interview still](../../../../examples/example-interview/MANIFEST.md), fictional speech, reference drawings and [temperature data](../../../../examples/numbers/MANIFEST.md). Its costs in seconds are illustrative.

## Where to connect

Paths start in `src/rushes`. Use what is there.

| Work | Today | Change |
|---|---|---|
| A Guard | `pins_of` in `storyboard/bind.py`, `_plugin_rows` in `toolreport.py`, `storyboard_match` in `stages/qa.py` | A lost pin fails |
| B Read material | `look_at_file` and `share_of` in `storyboard/read.py`, `footage_log.py`, `rush_hashes` in `cache.py` | Hash in Prepare, one lock per recordings folder |
| B Tools and advice | `plugin_inventory.py`, `plugin_catalogue.py`, `skill_guides.py`, `Story.ask` in `storyboard/propose.py`, `roles.py`, `llm.py` | One list, four guide sets |
| C Plan | `decisions` in `storyboard/strategy.py`, `storyboard/board.py`, `storyboard/approve.py`, `edit_log.py`, `stages/plan.py`, `follow_cut.py` and `run_on.py` in `storyboard` | One history and one approval. The run may no longer drop an insert |
| C Shorts | `place_overlays` and `layout_gates` in `shorts_layout.py`, `_face_band` and the `base` pictures in `stages/shorts.py`, `title_of` and `verified` in `shorts_choice.py` | Lay out before approval with the real face. A drawing that fills the picture becomes a base picture. Keep the approved title |
| D Check 1 | `ManagedGraphics.run` and `check_output` in `plugin_render.py`, `plugin_proof.py`, `plugin_draw.results` at the end of `stages/graphics.py` | Per item, before the next one is handed on |
| D What tools return | `GraphicsRes` in `engines/graphics.py`, `_fit` and `render_brief` in `engines/graphics_cinetic.py`, `split` and `renderAt` in `data/templates/_runtime/rushes-motion.js` | Words with box and container. A frame without letters or without one part. `_fit` shortens with "…" today and tells nobody |
| D Check 2 | `compose_window` in `render/compose.py`. Read all check frames of a file in one pass: `_select` in `thumbs/pick.py` lists frame numbers in the nested form FFmpeg accepts, a plain sum of over 100 fails. Hand it over in a file (`filter_script_flag` in `util.py`). Watermark: `render/watermark.py`. Boxes: `overlay_gates` in `stages/qa.py` | A new stage in `pipeline.stage_graph` after `captions`, `audio`, `sfx`, `skin` and `bokeh`. `render` and `shorts` wait for it. Add the watermark and full-frame drawings |
| D Shorts | `short_audio` in `stages/shorts.py` reads `mix.wav`, which has no effects | Read `mix_sfx.wav` when an effect is approved there |
| D Check 3 | `unlike` and `SAME_SOUND` in `storyboard/check.py`, `_authored_still_spans` in `stages/qa.py` | Time stamps, sounds, checked holds |
| E Nothing added | `pins_of` in `storyboard/bind.py` writes `only` for `broll` and `graphics`. `stages/moves.py`, `plan_beds` in `audio/soundrun.py`, `stages/sfx.py` | `only` for moves, transitions, music, sounds, watermark and bumpers too. What a taste suggests goes into the draft |
| E Run | `stage_graph` in `pipeline.py`, `_worker` in `sched.py`, `RunPlan.on_state` and `chain_after` in `runplan.py`, `generate.max_per_run` in `generate/__init__.py` | Report outside the lock, no recursion, reserve before the call. Reopen a finished stage. Kept outputs: `finished_key` in `pipeline.py` |
| F Studio | `PluginChoice.svelte`, `StoryboardView.svelte`, `BeatPanel.svelte`, `WhereStepsRun.svelte`, `RunPhases.svelte`, `FinalCheck.svelte` in `ui/src`, `plugin_still` in `serve/storyboard.py` | No plugin run before approval |
| F Leaving | `build_body` and `upload` in `publish/youtube.py`, `publishAt` in `stages/package.py`, `nle.py` | One verdict |
