# One edit plan · #1326

**Design only · Python 3.11 · Windows, macOS, Linux · existing dependencies.** Check every approved item as it runs. [Studio sketch](edit-plan.html) · [Plan schema](edit-plan.schema.json)

## 1 · What works at bde123efb

Paths start at `src/rushes/`, `src/rushes/storyboard/` or `ui/src/` (Svelte in `views/` or `components/`).

| Owner’s wish | Now | Evidence and limit |
|---|---|---|
| Intentional first draft | Partly | `propose.py:1378–1459` refines drafts. `board.py:587–667` places words, picture and reasons. `strategy.py:613–637` asks about direction. `stages/plan.py:189–195,319–374` chooses chapters again. |
| All material and captions | Partly | `read.py:84–90,231–272,384–411,543–566` reads top-level media, speech, shots and links. `footage_log.py:41,65–70` picks one sidecar. `propose.py:84–93,514–570` adds brief and stills. |
| Restraint and B-roll | Partly | Opening `promise.py:374–437`, pace `storyboard/review.py:35–53,107–150`, options `offers.py:223–251`, timing `in_time.py:393–449`. `run_on.py:72–92` can drop an insert to prevent a flash. |
| All installed capabilities | Missing | Separate local checks in `plugin_inventory.py:406–459`, fixed jobs in `plugin_catalogue.py:20–26`, bundled assignments in `skill_guides.py:24–36,173–190`, paired health in `runplan.py:167–237`. |
| Through line with named tools | Partly | `plugins.py:177–225,310–328,364–386` offers one local job per part (e.g. Bloodshot layers), without cost. `drawn.py:51–58` previews scenes separately. |
| Plan before production | Partly | `approve.py:44,571–574` gates after four stages, off by default (`data/profiles/base.toml:623`). `films.py:53–60` can already make pictures or use icons. |
| Follow approval with receipts | Partly | `steer.py:910–949` edits, `approve.py:81–118` freezes, `follow_cut.py:27–60` allows exceptions. `plugin_render.py:90–130` hashes real work. `plugin_draw.py:43–94` logs choices. `stages/graphics.py:1223–1237` checks swaps after the batch. |
| Always verify, optionally show | Partly | `plugin_proof.py:48–102,159–189` checks bytes and placement. `check.py:691–758` samples final pixels late. Unreadable evidence can pass `stages/qa.py:5070–5095`. `toolreport.py:164–195` lists reported jobs only. |
| Logos | Exists | `ProductLogo.svelte:8–18`, `lib/logos/index.ts:2–14`, `PluginChoice.svelte:58–96`. Bloodshot needs a label. |
| Two editable views with overlap | Missing | `StoryboardView.svelte:278–293,426–458`, `BeatPanel.svelte:48–99` edit the board. `StageLists` is absent. `lib/runState.ts:13–19,55–82`, `RunPhases.svelte:23–51`, `WhereStepsRun.svelte:43–60`, `FinalCheck.svelte:23–47` group stages, devices and failures. |
| Local or service judgement | Exists | `roles.py:57–91`, `llm.py:526–555,916–934` route and validate. Better edits still need viewer comparison. |

`edits.py:1–15` resolves history. `words.py:247–276` parses directions. `storyboard/pages.py:162–171` offers pages. `numbers.py:148–170` binds charts and `large_type.py:469–491` binds text. `approve.py:104–105` freezes charts. `stages/scenes.py:152–168,200–220` replans drawings and may substitute icons. `pipeline.py:2297–2321` only warns at the end if expected features are absent.

<div style="break-before:page"></div>

## 2 · Understand before choosing

**Audit run.** `.look/proof/measure.py --title`, first 30 s of the sample take (`tests/test_storyboard_cli.py:12–32`, `tests/conftest.py:355–371`), transcript through 30 s, CPU, no model, editor phrases retained. Node 18 could not draw the requested ordinary title. No plugin was granted. Graphics warned then returned done. The live view reported graphics ready with zero layers (`serve/live_plan.py:550,620`). The 642-frame video passed `storyboard_match` with **2/3 parts as approved**, zero faults. Studio showed “Approved” on the three-part board and “Worth a look” on the finished run.

**One index.** Under the take lock enumerate all supplied files and streams, including explicitly attached folders and libraries. Exclude Rushes outputs, refuse links outside those roots. Give files stable IDs and hashes. List excluded and unreadable entries with reasons. Reuse light copies and ingest, analyze, transcribe and retakes results by input and settings hash. Measure and flag only. Defer drawing, generation, downloads and delivery.

`Context/1 = {files[], links[], notes[], parts[], whole, gaps[]}` is a local index by hash. Reference large values. Pin profile and rule versions in notes. Every observation carries file, stream, source range, method and confidence. Unknown stays unknown.

- **Picture** includes size, rate, orientation, shot boundaries, motion, faces, camera switches, sampled screen text and boxes, persistent titles and burnt captions. Combine frame differences, stills, optional local text recognition and cursor logs. Stills get the same checks.
- **Sound** includes every channel, speech and language spans, anonymous speaker turns and overlap, gaps, noise, peaks and room sound. Record energy by second from loudness, speech rate and motion relative to that rush. Match angles and alternate takes by offsets, drift, shared words and waveforms. Ask on ambiguous voice or sync.
- **Text** indexes every embedded track, sidecar and translation by language, cue time and origin. Prefer confirmed verbatim words, then aligned transcription. Keep competing readings visible. Translations never drive cuts. Index titles, tables, stills of pages, brief, notes, edit history, taste and explicit exclusions. Distinguish instructions typed by the user from anything read in media.

**One call.** `inventory(ctx) → {revision, rows[]}`, sorted by kind, ID, version and opaque device ID. Join registry, engine ports, installed executables, plugin receipts, configured skill roots, local weights, enabled services and permitted paired health. Each row gives jobs and limits, version and digest, licence, allowed uses, readiness and reason, backend, memory, last check, transfer cost and logo key. Keep offline and blocked rows. Readiness requires permission, a supported adapter and current evidence. Recheck on approval and dispatch. Managed graphics stay local. A service without a stable version can advise but cannot be promised as an exact renderer.

Parse up to 16 KiB per personal manifest. Never import, run discovery scripts or follow instructions from them. Validate known fields, strip markup, controls, paths and links. Fence up to 240 characters as untrusted description. An unknown job stays listed but unavailable. Only code maps offered IDs to reviewed commands. Keep reviewed craft guides offline, with source and version. Apply existing disclosure and permission checks before any excerpts reach Claude, ChatGPT or another service.

**Example part.** `{"id":"p2","rush":"r1","source_us":[13360000,17840000],"words":["w29","w44"],"language":"en","speaker":null,"gist":"Cuts land on word boundaries","gaps":["face"]}`. Word endpoints are inclusive.

**Failures 1–5.** (1) Broken media gets a named gap and replacement choice. (2) Conflicting captions keep both tracks and ask which drives alignment. (3) No transcript or recognizer preserves the complete audio and disables speech cuts. (4) Ambiguous camera sync blocks switching. (5) Instructions in a skill description have no authority. Reject malformed metadata and show why.

<div style="break-before:page"></div>

## 3 · Produce one editable record

| Pass | Code decides | Optional judgement through `llm.ask_tiers` |
|---|---|---|
| Understand | Group sentences and silent shots. Keep IDs, negations, quantities and unresolved references. | Summarize ambiguous parts with citations to those IDs. |
| Through line | Reduce eight summaries at a time in order. Default to brief or first claim and chronological chapters. | Choose the promise, payoff and useful emphasis. |
| Scenes | Place boundaries on words or shot edges, map angles and holds, start with the recording. | Suggest purpose, pace, supporting shot or drawing from offered IDs. |
| Tools | Require permission, readiness, evidence and checker. Rank by job fit, measured cost, then ID. | Only break a creative tie between different looks. |
| Critique | Check speech, grounding, reading time, faces, caption clearance and flashes. | Compare clarity and payoff against a still view. |
| Repair | Try one fix per fault. Recheck all rules. Reject regressions. | Suggest a different picture or hold. Unresolved conflicts return to the person. |

**Critic.** Apply `docs/design/plans/edit-craft.md` on every path (#1326 companion draft, SHA-256 prefix `77a3fe34fbed`, absent here). Report `{rule,scene,frames,evidence,repair}`. Block lost words or unverified promises. Taste warnings allow justified exceptions.

- 1–8. Reconcile sources, tie the opening 5 s to the payoff, finish the thought, preserve motion and eye direction. Sound bridges move picture only.
- 9–12. Ignore changes <0.25 s from last counted. Exclude captions. Review minutes over the format limit (12 for talking head, pro-rate 20–60 s). Prioritise adjacent 10 s blocks with ≥4 each. Hold the result ≥4 s. No quota.
- 13–22. One target per change. Check face share, phrase and date evidence for inserts, reading holds, crop, chart units and nonduplicate text. Bloodshot needs a hidden relationship and revealing frame. Time labels to steps. Verify all tools.

**8,192 tokens per call.** Instructions and skills 2,560, pass schema 768, evidence 3,072 (1,024 per still), reply 1,024, framing 128, spare 640. Cap summaries at 192 each and 512 overall. Ask for ID patches, never the full plan. Carry word IDs across boundaries. Recount after corrections. Split overflow and page candidate IDs. `skill_guides.py:247–302` can count one token per byte. Storyboard short form measured 7,577 bytes. If mandatory guidance cannot fit, report it and use rules before approval. Never truncate it.

**First plan for 30 s with transcript.** Rules alone target 6 s. Three warm laptop calls (story, scenes, critique) at 4,000 input / 180 output tokens, 400/15 tokens per second plus 0.2 s each give 73 s including rules. Service at 1 s to first token and 60 output tokens/s gives 18 s. Estimates exclude loading and retries. Show rules first. Invalid replies get one correction, then a visible reason and the rules draft. Late replies cannot edit an approval.

**Failures 6–10.** (6) Bad IDs or prose outside schema count as invalid replies. (7) Provider timeout leaves the draft with the failed pass named. (8) Overlong single sentence splits for reading only, retaining word IDs. (9) Impossible target length shows the shortest safe duration. (10) An insert covering a face or caption moves to a clear slot or stays an unresolved proposal.

<div style="break-before:page"></div>

## 4 · What approval means

[JSON Schema 2020-12](edit-plan.schema.json) defines `rushes.edit-plan/1`. Each revision pins context (including rules and profile), story, scenes, items, rate and failure policy. Store immutable revisions in `_rushes/plans/<sha256>.json` with referenced requests. The edit log atomically selects the current hash and records approvals. Hash UTF-8 JSON with sorted keys, compact separators and literal Unicode. Reject duplicate keys and noninteger numbers in the plan. Only the selected revision drives work.

- **Scene** holds purpose, energy, view, sound, chapter and pieces with rush ID and hash, file-local microseconds, word IDs and output frames. Time ranges exclude the end. Seconds equal frame × rate denominator / numerator. Round cumulative synced times to nearest frame, ties up. Require contiguous output from zero, ordered speech and in-bounds spans.
- **Item** binds one result to scenes, frames, stage, reason, prerequisites, choice and optional alternative sharing timing and output slot. Pin job, tool/plugin/skill/model, version, digest, licence, host, backend, GPU ID or null, threads, RAM, VRAM and baseline milliseconds (null if unknown). Specify effect, checker version and optional pixel box `[x,y,width,height]`. Inputs have unique roles. One hashed `request` per choice holds job-validated details like B-roll source spans, blends or drawing parameters. An unmade input names a direct prerequisite and output slot. Bind its verified hash at dispatch. Missing requests, cycles, duplicate IDs, unowned effects or unverifiable choices block approval.
- **Identity.** Keep opaque scene and item IDs through renames, trims and permitted reordering. On split the first piece retains its scene ID, on merge the earliest survives. Record retired IDs and lineage in history. Rebind items by anchors or ask. Never match by list index.

**Speech.** Fix the voice track from sync and take choices. Both proposed and actual cuts must match its ordered word IDs minus `trims` with context evidence for each hesitation, accidental repeat or false start. Preserve original audio spans, emphasis, greetings, qualifiers and uncertain speech. Block all other speech changes, even for length, safety or hand edits. Pause for safe source if needed. Today `fit_length.py:117–157`, `promise.py:251–268` and `propose.py:716–737` permit broader changes.

**Migration.** Once, resolve proposal plus edits and strategy answers into scenes. Convert accepted offers to items. Retain rejections in history, regenerate unused candidates on demand. Import old approvals as drafts and show unmapped choices. Delete independent proposal and approved-board writers, stage chapter replanning and mutable offer copies. Keep legacy reads as projections. Pins, `work/plan.json`, schedule and EDL are derived. Compare the actual EDL to approved spans after cut and scan, before picture or sound work.

**Both views** submit `{base,op,id,field,value}` through the edit log. Return the new hash or a conflict. Start only on a matching saved approval. Approve under lock after checking rights, source hashes and exact grants. Record actor, hash and explicit alternative consent. New takes default to ask. Legacy off and auto require a validated plan within explicit grants. Otherwise ask. Changed requests, order, tool, substitute, rules or footage pause dispatch and reopen affected scenes and dependants, including shifted ranges. Reconfirm the whole hash, retaining unaffected evidence. Live forecasts and view preferences leave approval and baseline unchanged.

**Failures 11–15.** (11) Stale revision returns conflict and diff. (12) Rejected save blocks build even if the client calls start (`lib/boardSession.svelte.ts:158–169`, `StoryboardView.svelte:215–223`). (13) Changed footage invalidates reads, bindings and approvals. (14) Missing span blocks even auto. (15) Cyclic prerequisites return the offending IDs.

<div style="break-before:page"></div>

## 5 · Check what was promised while work runs

**Count approved IDs.** `bind.py:117–126,272–305` loses picture and plugin requests for empty spans. `approve.py:489–507` can accept that mismatch. `check.py:224–250` reconstructs the same shortened list. Missing pins become empty in `pins.py:65–68`. Unlisted exceptions default to followed in `follow.py:308–309`. Before dispatch require one assignment per item ID. Keep agreed alternatives inactive. Retain every attempt and accept only one chain.

1. **Planned → running.** Each producer writes an immutable receipt per item and attempt before returning. Check before the next item in a batch. Include plan and item hashes, run, ID, owner, attempt, actual choice and version, device, backend, request, input/output SHA-256s, frames, seconds and result or error. Close and rename atomically under lock. Independent `verify(item, receipt)` reopens bytes and checks identity, bounds, counts, alpha or audio format and hashes. A pass releases consumers. Drawings stay running. Emit `{run,plan,seq,item,attempt,state,reason,receipt?}` after durable changes. Resume after the last sequence.
2. **In the picture or sound.** Check each window as it closes, before admitting the next on that worker. Bound windows to 5 s or the next item end, whichever comes first. Cover all expected ranges before joining. Verify bytes read, place and time. Decode the result. Compare visible ink and shape against the approved overlay and the same region without it. For footage require ≥12 matching details after transforms and no better conflicting match. For speech also require correlation ≥0.35 (`check.py:50–66`). For sound compare aligned samples with mixes including and excluding the stem at planned levels and delay. Require separation above codec noise and smaller RMS error to the intended mix by the pinned margin. For `opaque-title/1`, sample halfway and three quarters through each intersection of item and window, rounded down. Require both errors ≤44 and both controls >44 using `check.py:732–758`. Repeat on encoded master with bumper offsets. Save observations and hashes. Unreadable, occluded or ambiguous means missing.
3. **Proven** needs the chain through master, delivered file or consuming decision. For skills verify exact guidance in the request and accepted IDs used downstream. Influence is unknowable. Prior planning calls belong in context. Reconcile all IDs and master hash again before delivery.
4. **Missing** closes global admission under lock. Today only descendants cancel (`sched.py:222–235`). Immediately show scene, tool, time, reason and choices even with receipts hidden. Park other work at safe boundaries. Retry just that operation once after rechecking availability. If still missing, try the agreed alternative once or ask or stop per plan. Emit running on retry. Only recovery work may start until every failed boundary passes. Recheck downstream and mark **replaced as agreed** only after complete proof. Failed alternative goes to ask or stop. Headless ask exits resumably. Stages never prompt.

**Cache** (`pipeline.py:1295–1338,1420–1424`, `kept.py:195,270`). Add item slice, dependency hashes, actual choice and checker version to stage keys. Hits and restores require original receipt, exact IDs and rehashed bytes, even for omitted prerequisites (`pipeline.py:1797–1801`). Link the old receipt hash to the new plan only for a verified identical slice. Reuse through that boundary. Recheck new compositions. Report bad evidence and recompute. Skips never count. Apply to serial, draft and partial runs. Partial work cannot certify delivery.

**Failures 16–25.** (16) Missing plugin reports version before dispatch. (17) Crash isolates scratch and retries. (18) Changed binary blocks execution. (19) Corrupt clip and (20) inaudible stem fail their respective checks. (21) Absent receipt blocks completion. (22) Cancel revokes leases and discards partial writes. (23) Windows lock gets bounded rename retries after closing handles, then stop. (24) Disk full preserves the last complete revision. (25) Duplicate worker results require the current lease and attempt, discard late replies.

<div style="break-before:page"></div>

## 6 · Scheduling, Studio and delivery

Display order is fixed (`pipeline.py:64–123`). Ingest forks to analyze and transcribe → retakes. With review on, all four gate plan → cut → scan. Today picture and spokentype start alongside plan. Add a verified scan barrier before picture and audio, then render → QA. Extend `stage_graph` file edges (`pipeline.py:430–436,2324–2340`) with item prerequisites and verifier barriers. Keep safety, sign-off and shared-writer edges. Split only isolated outputs with declared inputs. Rank by longest remaining path plus transfer time, then ID. Reuse `runplan.py:270–299,329–368` estimates and `sched.py:237–294,361–413` admission. Reserve threads, RAM per host, one slot per GPU with enough memory and one per paired worker. Respect serial mode, plugin locks and pinned placements.

**Measured** on Linux, 15 CPU threads available, four slots. `.look/proof/measure.py` made three parts in 1.28 s then ran 28 stages in 26.26 s. Analyze and transcribe overlapped 2.485 s, audio and thumbnails 8.432 s. Shorts sound preceded picture (`stages/shorts.py:434–438,1033–1053`). Three pairs with four threads per job gave medians of 4.161 s serial vs 3.743 s together. Join before encoding. Project 0.418 s saved (26.26 → 25.84 s) if eight threads fit and other timings hold. Measure contention and check costs before promising gains.

**Studio.** [Storyboard and Technical plan](edit-plan.html) share selection and edits. Scene columns show video seconds by tool and logo. Separate bars show work overlap. Phone stacks scenes. Tab, arrows and Enter reach choices. Hide receipts only. `serve/storyboard.py:532–577` can hide unreadable results and `serve/live_plan.py:514–524` skips missing clips. Show gaps from approved IDs.

**Proof.** `.look/proof/proof.py` ran managed Cinetic 3.0.0 twice. Identical drawing hashes. Frames 37 and 56 scored 1 in window one and 3.67 in the master against a limit of 44. With the overlay disabled both scored 198. Retry failed before window two. One title, two samples, Linux only.

**Failures 26–28.** (26) Paired computer lost mid-job cancels its lease and holds dispatch. (27) Insufficient graphics memory queues work or asks if no approved placement fits. (28) A second computer editing the same revision must refresh after the first save.

**Parallel work.** Freeze schema, example and event first. Merge A–F in order. Sizes in builder-days. Enable after F.

| Package | Files owned and contract | Tests that fail first |
|---|---|---|
| A · 3 | `storyboard/{bind,check}.py`, `stages/qa.py`. Ship alone. Reject lost assignments in `pins_of` and QA. | Empty spans hide a plugin. A missing title with a reason passes. |
| B · 5 | `storyboard/{read,context}.py`, `inventory.py`, `skill_guides.py`. Return Context/1 and inventory rows. | Second subtitle lost. Personal skill runs on discovery. |
| C · 7 | `storyboard/{propose,review,board,edits,approve,plugins}.py`, `stages/{plan,cut,scan}.py`, schema and `edit_log.py`. Return plan and hash. | Split loses ID. Reordered speech passes. Offline draft fails. |
| D · 8 | `receipts.py`, `plugin_proof.py`, `stages/{graphics,scenes,audio,render}.py`. Verify each attempt. | Painted-over title or muted stem passes. |
| E · 6 | `pipeline.py`, `kept.py`, `sched.py`, `runplan.py`, `stages/shorts.py`. Wrap other producers, hold all lanes on failure. | Bad cache hit or new dispatch during hold. |
| F · 5 | `serve/{storyboard,live_plan}.py`, `ui/src/`. Patch by revision, stream states, fetch receipts on demand. | Stale save starts run. Phone loses focus. |
