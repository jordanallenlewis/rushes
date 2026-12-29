# Choosing local models

Design proposal, 29 December 2026. Give each job a good default on the computer doing the work.
Someone who wants a different model should be able to try it, keep it and see exactly which edits use it.

## What runs today

Follow the [engines](../../../src/rushes/engines/), [model downloads](../../models.md) and [base profile](../../../src/rushes/data/profiles/base.toml).
The [registry](../../../components/registry.yaml#L3089) lists 14 sets of files, seven in the core download.
Only show a choice if Rushes has a way to run it. For example, the registry mentions WhisperX and Parakeet, but neither runs today.

| Job | How Rushes chooses today | Other working paths and limits |
| --- | --- | --- |
| Turn speech into text | [Transcribe](../../../src/rushes/stages/transcribe.py) on `auto` tries a supplied transcript, configured whisper.cpp, then faster-whisper. Without words the edit can use silence. A spoken storyboard needs words. | `transcribe.engine` selects the path. whisper.cpp takes a local GGML file from `RUSHES_WHISPER_MODEL` or `transcribe.whisper_cpp_model`, in that order. The only built-in `asr.engine` is faster-whisper with CTranslate2, usually CPU int8 or CUDA fp16. |
| Time each word | `transcribe.align=auto` can refine English words for cuts with [wav2vec2 Base 960h](https://huggingface.co/facebook/wav2vec2-base-960h), 378 MB Apache-2.0 ONNX on CPU. Exact JSON times win. | Otherwise use recognizer times, whisper.cpp timing or evenly spaced subtitle words. Without reliable times Rushes skips unsafe cuts. `none` disables alignment and `ctc` requires it. |
| Separate a person | [BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet) is the default when enabled. `matte.engine=matte/birefnet` and `matte.params.model=auto` use total card memory. CPU, unknown or under 10 GiB gets General Lite (224 MB), 10 to under 24 GiB Portrait (973 MB), 24+ GiB HR Matting (1.10 GB), all MIT. | A named variant wins, otherwise a smaller installed one can run. `matte/mediapipe` on CPU offers `matte.params.mediapipe_model` Multiclass (16 MB) or Selfie (0.25 MB), Apache-2.0. [MatAnyone 2](../../../plugins/rushes-matanyone2/README.md) is a separate opt-in non-commercial plugin. |
| Estimate distance | `depth.engine=depth/flat` uses uniform blur. `depth/vda-small` runs [Video Depth Anything Small](https://huggingface.co/depth-anything/Video-Depth-Anything-Small), Apache-2.0, 117 MB community ONNX, about 3 GB RAM at 504×280 with a 32-frame window. | Only that export runs. The PyTorch reference and Depth Anything V2 Small registry entries have no selectable engine. |
| Find faces | `face.engine=auto` tries CPU YuNet 2023mar (MIT), then MediaPipe BlazeFace short range (Apache-2.0), about 0.23 MB each and a 0.5 GB RAM budget each, then no face track. | Choose `face/yunet` or `face/mediapipe`. Lip checks also use YuNet. |
| Find eyes, mouth and pose | Skin, pose, thumbnails and lip checks use MediaPipe Face Landmarker (Apache-2.0, 478 points, 3.8 MB). | Two registry names share the bytes. Sync can take `--landmarker`. Multiclass also supplies skin, hand and foreground masks. |
| Recognize sounds | `rushes style audio --classes auto` can use `audiotag.engine` with [CED-Base](https://huggingface.co/mispeech/ced-base) ONNX, Apache-2.0, 87 MB, 527 labels, 1 GB budget. | Off or missing keeps signal measurements alone. Sound effects from Earshot need no weights. |
| Write titles and a storyboard | [Text services](../../../src/rushes/llm.py#L737) supply optional suggestions for chapters, titles, storyboards, retakes, shorts, thumbnail ideas, edit direction, notes and review. No bundled text weights. | A local server supplies the model. Rules still work, code checks proposals and replay keeps accepted answers. |
| Understand pictures | The same local service and model must accept pictures for still descriptions, thumbnail judging, storyboards and draft review. | `llm.frames` starts off. Thumbnails and generation also have their own `send_frames` switches. Text-only programs cannot see frames. |
| Search pictures | [`rushes log --shot`](../../../src/rushes/footage_log.py) loads [SigLIP 2 Base Patch16 224](https://huggingface.co/google/siglip2-base-patch16-224) from a manually installed folder, Transformers on CPU, Apache-2.0, [1.50 GB](https://huggingface.co/google/siglip2-base-patch16-224/blob/main/model.safetensors) of weights plus helpers. | Fixed model, peak memory unmeasured. `--find` searches spoken words independently. |
| Read a line aloud | A configured `cli:` speech program or a user-run WanGP server with the Qwen3 1.7B template supplies voice. | The provider sets voice and template. No voice means no generated line. Kokoro made the sample take but has no built-in provider. |
| Make a picture | `local:flux2-klein` runs [FLUX.2 Klein 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B), Apache-2.0, roughly 16 GB of Diffusers files, upstream about 13 GB graphics memory. Rushes' sequential loader [checks](../../../src/rushes/generate/scene.py) for 10 GB on CUDA or ROCm, 8 GB RAM and 3 GB free RAM. | `local:diffusers` accepts a named model, WanGP uses Qwen Image 2.1 Turbo 8 Steps, and configured programs or image servers can draw. Plates and shaders can work without weights. |
| Make a clip | [WanGP](../../../src/rushes/generate/wangp.py#L50) selects LTX-2 2.5 Distilled. | Optional external service. Change its video template or skip the clip. |
| Make music | WanGP selects ACE-Step 1.5 Turbo LM 1.7B. | Change its music template or skip generation. |
| Detect speech | Batched faster-whisper uses its bundled Silero speech detector. | Other steps can check audio levels. |
| Clean up sound | `audio.denoise` can use external DeepFilterNet3. | FFmpeg `afftdn` or off works without weights. |
| Read screen text | RapidOCR supplies text for scans, camera signs and checks. | Tesseract reads screen layouts and thumbnail headlines. Each tool supplies its own models. |
| Check video quality | FFmpeg can use its VMAF model to measure picture changes. | Informational only, omitted when unavailable. |

**Speech variants.** [`transcribe.model`](../../../src/rushes/engines/asr_model.py) defaults to `small`.
The shipped English settings give [`small.en` (MIT)](https://huggingface.co/Systran/faster-whisper-small.en). `transcribe.english_only` adds `.en` to tiny, base, small and medium for English. Automatic language detection keeps multilingual weights.
[Download estimates](../../../src/rushes/speech_model.py) for tiny through medium are 78 MB, 148 MB, 486 MB and 1.53 GB. Large-v3 takes 3.09 GB and large-v3-turbo 1.62 GB.
Explicit hardware presets choose small for CPU/Intel, medium for Apple/AMD and Turbo for NVIDIA. [Known names](../../../src/rushes/engines/asr.py#L101) have fixed revisions. Compatible folders and other names including Distil variants lack that guarantee.
[whisper.cpp](https://github.com/ggml-org/whisper.cpp#memory-usage) reports about 388 MB, 852 MB and 2.1 GB working memory for Base, Small and Medium. Keep these separate from faster-whisper measurements.
The [storyboard](../../../src/rushes/storyboard/read.py#L230) reads a transcript first or listens locally and may align English again for playback. An edit can use paired faster-whisper.

**Services.** [AI services](../../../ui/src/components/AiChoice.svelte) chooses the service for this computer or one profile. Local saves `llm.provider=auto`. Profiles can set `llm.routing`, `llm.services` and `llm.pins` by job.
Local detection probes `llm.base_url` then `llm.local_urls` on loopback for a model list.
Auto uses `llm.local_model`, else `llm.model`, else the server's first ID. Explicit `openai-compatible` uses the configured URL and model.
Generation starts disabled. [Provider selection](../../../src/rushes/generate/__init__.py) uses `generate.provider`, or `generate.preference` then available providers by rank.
`generate.providers.<id>.model` or `generate.providers."local:wangp".templates` names the model where supported. Staged thumbnails have their own `thumbnails.provider_plate` path even when general generation is off. `generate.provider=none` closes that path.

**Fix the disagreements.** [Readiness](../../../src/rushes/readiness.py#L254) looks for `small.en` even when speech will use another model.
[Thumbnail cut-outs](../../../src/rushes/stages/thumbnails.py#L124) request Portrait locally and HR when offered by a worker, despite the Lite download advice.
Keep distinct automatic choices for a whole movie and a single picture under one person row. Honor a compatible explicit choice in both.

## Additions worth testing now

Start with local servers for writing and pictures. Add a new engine only where it fills a gap.
Sizes below describe specific downloads. Memory figures are published observations or requirements for the stated setup.
They guide testing, with no promise for a different export, language, prompt length or computer.

| Job and reason | Model, weights licence and files | Memory evidence |
| --- | --- | --- |
| Titles on a smaller CPU machine | [Gemma 4 E2B IT](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-unquantized), Apache-2.0, [Artemis Q3_K_L GGUF](https://huggingface.co/turintech/gemma-4-E2B-it-Artemis-GGUF) 2.31 GB. Optional matching picture projector adds 986 MB. | The export page reports 3.6 GiB peak RAM for text with 8,192 tokens, one slot and prompt cache off. Test with the server's actual cache settings. |
| Storyboards and picture descriptions, sharing the same weights | [Qwen3.5 4B](https://huggingface.co/Qwen/Qwen3.5-4B) and [9B](https://huggingface.co/Qwen/Qwen3.5-9B), Apache-2.0. Unsloth Q4_K_M GGUF plus matching F16 picture projector, [2.74 GB + 672 MB](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/tree/main) or [5.68 GB + 918 MB](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/tree/main). | [Comparable text runs](https://kit.littlejamjar.com/bench/) on an RTX 4080 Laptop at 4,096 tokens used 3.2/5.6 GB graphics memory and 3.2/6.1 GB RAM respectively. Measure pictures and long scripts separately before recommending either. |
| Word timing beyond English | [Qwen3 ForcedAligner 0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B), 11 languages, Apache-2.0, [Noir-Lime int8 ONNX and safetensors](https://huggingface.co/Noir-Lime/qwen3-forced-aligner-0.6b-onnx-int8) about 1.1 GB. | Exporter reports 1.92 GiB peak RAM on two Arm cores for English. Check boundary errors and clipped speech in each language before allowing automatic cuts. |
| Fast CPU transcription with word times in 25 European languages | [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), CC-BY-4.0, [int8 ONNX files](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/tree/main) about 660 MB. Automatic language detection only. | Upstream asks for at least 2 GB RAM to load. [An int8 CPU test](https://github.com/gauravvij/parakeet-optimization/blob/main/reports/parakeet_tdt_v3_cpu_optimization.md) peaked near 1.5 GB. Check that fillers survive. Keep this opt-in and include the required credit. |
| A built-in stock voice on CPU | [Kokoro-82M v1.0](https://huggingface.co/hexgrad/Kokoro-82M), Apache-2.0, [8-bit ONNX](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/tree/main/onnx) 92.4 MB plus tokenizer and [one 522 kB voice](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/tree/main/voices). | [Comparable int8 CPU test](https://www.bigiron.cc/guides/kokoro-tts-inside-llama-server-vs-kokoro-onnx-on-a-cpu) peaked at 701 MiB RAM. Start with English. Check pronunciation, voice rights and the licence of the tool that turns words into sounds. |

For faces, sound labels, person cut-outs, depth, picture search and image making, first make the existing options easy to install and compare.
Picture support costs extra. A [Gemma test](https://huggingface.co/turintech/gemma-4-E2B-it-Artemis-GGUF/blob/main/RESULTS.md) with the projector showed 3.19 GiB on an RTX 5090 after 20 chart questions. Peak use is still unknown.
Keep full precision for the English aligner given the [timing drift](../../../components/registry.yaml#L3135) in the smaller export.
The [Parakeet component](../../../components/registry.yaml#L271) says core, but [core engines](../../../src/rushes/engines/ports.py#L45) exclude CC-BY-4.0. Correct that mismatch and use a separate plugin.
Keep non-commercial depth weights and gated plugins out of automatic advice. Review each conversion and every helper under the [licence rules](../adr/0003-licence-tiers-and-out-of-process-plugins.md).

## How to give advice

Use one decision in Setup, Hardware, Settings, the command line, `doctor`, readiness, the time estimate and the edit.
For each job return the recommended model, actual selection, reason, computer, engine, exact files, missing steps and evidence.
Show why an option is unavailable. Looking at saved choices must work offline without loading a model.

1. Respect the job switch, permissions, explicit choices, required features and languages before comparing speed.
2. Only recommend reviewed models with a working engine, enough memory and enough disk to finish installation.
3. Among those passing the job's quality checks, pick the best tested result within its time budget, or the fastest passing result when all exceed it.
4. Break ties by time, then bytes still needed, then stable model ID, using matching local measurements ahead of estimates.
5. If evidence is missing, keep a compatible proven default or offer a test and the safe fallback for that job.

Give one reason, such as “Fits your RTX 5080 and made the fewest mistakes in our English test.” Only say this when both checks pass.

**Languages.** An explicit `transcribe.language` wins. Otherwise use the usual spoken languages saved on this computer, falling back to the shipped English setting.
For mixed or unknown speech require multilingual support. Never infer the recording language from the interface.
Use the detected language for alignment and the requested language for voice. Flag an incompatible manual choice before starting.
For example, “Use multilingual Small because you edit both English and Spanish.”

**What fits.** Extend [hardware detection](../../../src/rushes/hardware.py) and `compute.thread_count` with a dated reading per computer.
Record CPU model, available cores and thread limits. Check each card's actual inference support, driver, total memory and free memory.
`gpu_vram_gb` reports capacity on CUDA/ROCm. `gpu_memory_mib` currently reads free space on CUDA. Add reliable equivalents where possible.
Test model support separately from video encoding. Keep unknown values visible, never add two cards together and count shared graphics and main memory once.

Compare peak working memory at the chosen resolution, precision, batch and context length with the machine limit.
For RAM use the smaller of available memory and the unused Rushes allowance (`hardware.max_memory_gb`, normally 60% of memory within system limits).
For graphics keep the existing 1,024 MiB margin. Deduct pending reservations without counting resident allocations twice.
Use `copies.disk_room` on each destination, leaving the smaller of 10 GB or 5% free. Count remaining download bytes, temporary files, converted copies and space needed for the edit.
Base advice on steady capacity. Recheck free space before download and free memory before load, showing “Fits this card, busy now” for temporary pressure.

**Sharing a card.** Extend [the memory gate](../../../src/rushes/engines/room.py) and worker reservations across jobs, including server warm-up.
Allow overlap only when both peaks and the margin fit. Otherwise queue, finish one, release Rushes' idle session and check again.
For example, two jobs needing 8 GiB and 6 GiB can overlap with 15 GiB free including the margin. With 12 GiB free, run them in turn.
Use the existing device lease across runs. Never unload another program's model, even if it is idle.
If free memory is unknown, run one job at a time with a tested conservative setting or use the CPU. On allocation failure retry once with a smaller batch.
After the wait limit, offer the same model on an allowed computer or CPU, or explain what to close. Keep manual choices intact.

## What “fast” and “accurate” mean

Keep a versioned table per job, model revision, engine, device class, settings and workload. Show **Estimate** until tested here.
Start with these published results. Keep the method with each entry, including whether it counted loading and transfers.

| Source and job | Reference computer and work | Estimate in seconds per minute of footage | Peak main memory |
| --- | --- | ---: | --- |
| [faster-whisper Small](https://github.com/SYSTRAN/faster-whisper#benchmark), int8 | i7-12700K, 8 threads, 102 s for 13 min | 7.8 | 1,477 MB |
| [English word timing](../../stages/transcribe.md#L260) | 16 cores, idle to busy | 5–12 | 1 GB plus 30 MB per minute |
| [MediaPipe Multiclass](../../explanation/matting-benchmark.md) | 24 logical CPUs, 1080p30, 10 s including start | 355 | 0.5 GB |
| [BiRefNet General Lite](../../explanation/matting-benchmark.md) | Same CPU test | 13,320 | 6.5 GB |
| [BiRefNet Portrait](../../explanation/matting-benchmark.md) | RTX 5080, same clip, directly or over the network | 834 or 864 | Worker peak unknown |

Match the same model, precision and workload on comparable processors or cards. Show a range where possible and **No estimate yet** without a match. Keep speed targets separate from observations.
For example, “MediaPipe took about six minutes per minute of video on a similar processor.” Avoid global accuracy claims based on one clip.

**Test here** runs the selected installed model on a short, fixed spoken section of the [bundled CC0 take](../../../examples/sample-take/MANIFEST.md).
Keep [Setup's quick checks](../../../src/rushes/devices.py#L632). Its tiny calculation and edit with a supplied transcript cannot time a chosen model.
Use `serve.spec.example_source()` and [the benchmark runner's](../../../src/rushes/bench.py) separate process. Start on request and allow cancellation.
Try 10 seconds of speech or a fixed short run of frames. Stop after a minute or at the memory limit. Keep cold startup separate from the speed result.
Use the real engine and decode path. Bypass the supplied transcript and cached answers for speech. Feed the supplied words to the timing test.
Force picture processing even though the sample shows no person. Set and display frame count, resolution and sampling rate. A skipped job gets no score.
Warm up once, then take the median of three completed passes, waiting for the card to finish.
Show **Measured here** with `60 × elapsed seconds / seconds of clip`, peak RAM and peak graphics memory where available.
For writing, stills, search queries and voice, time the same fixed prompt, picture, query or line and label seconds per task.
Keep results local. Match file hashes, hardware, driver, engine version, threads, batch, precision, context and test version before reusing them.
Use matching measurements for the next recommendation and edit estimate, adding load time once. A timeout keeps the estimate and reports the limit. Testing never fetches weights or sends a user's recording.

**Quality** comes from a separate, published comparison on the same reviewed examples for each job and language.
Count word errors and lost fillers, timing errors at cuts, moving mask edges and halos, depth flicker, missed faces, wrong sound labels and search hits in the first five.
For writing and pictures check factual answers, required output structure and blind ratings. For voice score pronunciation and listening samples.
Publish thresholds, test set, sample count and speed budget with each comparison. Show **Untested** for missing results. Treat differences within measurement noise as ties.

## Settings → Models

Replace the [summary](../../../ui/src/views/Settings.svelte#L135) with **Local models**, one row per job in everyday words.
Each row shows **Using**, the computer, **Recommended**, one reason and the source of any override. Show **Off** for disabled jobs.
Expand to compare the recommendation with two or three alternatives. For speech these might be Base, Small, Medium and Turbo.
Show fewer where fewer work. Give fixed helpers a read-only row linked to their tool, and offer **All compatible models** for longer lists.

For example, a person editing an English interview on a laptop with a full disk might see this row.

> **Turn speech into text** · Using Small English · **Recommended** · On this computer
>
> “It understands English and is already installed. Medium needs another 1.53 GB.”
>
> **Compare** · **Test here** · **Remove**

| What the row compares | How to read it |
| --- | --- |
| Speed | Faster fills more of the bar. Give seconds per minute or per task, the workload and the measurement label. |
| Quality | Better fills more. Name the underlying score, language and comparison set. |
| Size on disk | More space fills more. Give installed bytes, extra bytes to fetch and memory needed while running separately. |

Use fixed scales within each job and workload so hiding a choice cannot move a bar. Show numbers, text labels and keyboard controls.
**Always use the recommended one** is selected by default. **Use this model** saves a choice for that job. One press on the default restores it.
**Download** shows the target computer, licence, free space after installation, bytes, progress, pause, resume, cancel, retry and verification.
Downloading alone keeps a manual choice. **Remove** previews bytes actually freed and affected jobs. Refuse while in use and protect shared files.
Only delete Rushes-managed copies, including unused conversions. Keep a removed manual choice marked missing and suppress automatic reinstallation until requested.

**Without opening Settings.** [Setup](../../../ui/src/views/Setup.svelte) keeps its skippable hardware, service and optional download steps.
Show the top pick and its size there and on the first speech request. [Hardware](../../../ui/src/views/Hardware.svelte) owns device switches, pairing and reservations.
For automatic use, rank ready models and permitted first-use downloads. Also show the best compatible upgrade if it needs permission.
Keep first-use speech fetching for the reviewed default and the existing `models.auto_fetch_core` opt-in for eligible files. Ask before any larger new download.
For example, start with Small English on a CPU that fits it. Offer Base English if Small exceeds its memory allowance and Base passes the quality checks.
Use a local text server already allowed by AI services only for jobs it supports. With none available, keep the rules-based titles and storyboard.
Offer a missing download at the point of need. Respect offline operation, skip optional work with a reason and give a transcript option for required speech.
Never turn on generation, a paid service, plugins or frame sharing by choosing a model.

**Use my own** accepts a compatible file or folder, or a local OpenAI-compatible server such as Ollama, LM Studio, llama.cpp or vLLM.
Show supported formats for the job, for example GGML for whisper.cpp, a CTranslate2 folder or a supported ONNX graph. Open GGUF through a configured server.
For a server, enter the loopback base URL, list `/v1/models` or type an exact ID, and choose separately for text and pictures.
**Test** checks loading and output on a sample, including a structured title reply or, with permission, a known picture question.
Report time, the model that answered and what failed. A list of names alone cannot prove picture support. Save only on explicit selection.
For automatic advice, match known server IDs to tested versions and capabilities. Leave unrecognized models available for manual testing.

## Which choice wins

Store a versioned `local-models.toml` beside [this computer's settings](../../../src/rushes/settings.py), respecting `RUSHES_SETTINGS`.
Use a private, locked, atomic write. This keeps a model change from marking Setup complete.
For each job save automatic or the exact engine, model, variant and revision. For personal files keep a private path and hash. For servers keep a reference and model ID.
Keep test results separately. Recognize existing local service settings and configured paths as deliberate choices on upgrade.
Keep preferences and private references out of [shared styles](../../../src/rushes/share.py#L730), projects and exported settings. A run can record the resulting model ID and hash.

- Apply existing job switches, exact transcripts, service permissions, routing and privacy checks first. **No AI** (`llm.provider=none`) still blocks requests to services and external generation programs. Failure never grants permission to send anything to a hosted service.
- Use [profile origins](../../../src/rushes/profiles.py#L662) to distinguish an explicit setting from an inherited base default. In descending order use `--set`, explicit `--hardware`, a named profile or its parent, this computer's choice, then advice.
- An explicit engine limits compatible models. An explicit model such as `medium` wins for that edit, including its normal English suffix rule, even when the computer prefers Turbo.
- Empty or automatic settings leave room for the computer's choice. The shipped base `small` is a fallback. Preserve the whisper.cpp environment override and show its source.
- A missing or incompatible explicit choice gets a specific fix. Never replace it silently or rewrite a profile. Show “This profile uses Medium” with the saved preference alongside.

**One edit, one decision.** Extend [the hardware decision](../adr/0011-hardware-auto-per-stage-cpu-baseline.md) to allow advice only for unpinned choices.
Resolve before checking caches. Pass the same decision through `tools.best_plan`, `toolreport.machine`, `hardware.stage_plan`, `pipeline.preflight_plan`, engine selection and the run record.
Include speech files in `_plan_model` and the exact revision in `hear_key`. Reuse the decision for storyboard, logging, transcript reuse, quality checks, thumbnail cut-outs and provider calls.
Include model hash, engine version and settings that change the output in the affected stage, range, speech and picture cache keys. Declare any profile reads in `@stage(reads=...)`.
Exclude paths, free memory, timing results and device names. Keep recorded replies on replay.
If automatic fallback needs different weights, announce it and restart the affected work with a new key. Never mix results across a change of weights.

**Paired computers.** Each computer has its own defaults when starting an edit. The initiating computer considers only enabled, directly [paired computers](../../../src/rushes/mesh.py) or an explicitly configured worker.
Extend [worker health](../../../src/rushes/worker.py) and [readiness](../../../src/rushes/readiness.py) with verified model digests, compatible engines, versions and dated resource readings.
Keep `hardware.where`, `remote_families`, `missing` and `remote_busy` in force. Compare queue, load, transfer and processing times via `runplan.paired` and [the existing scheduler](../../../src/rushes/engines/lanes.py).
For example, “Portrait fits your paired RTX 5080 and will finish sooner, including the transfer.”
Only send supported jobs and their required inputs. Keep storyboard listening, whisper.cpp, English word timing, local servers and picture search local.
Send the exact model ID and digest. The worker verifies both, checks room again and reports what ran. Its owner's preferred model cannot override that request.
Use the worker's existing preparation approval for missing files. Never copy a private file, server settings or credentials to a worker.
Skip workers that cannot confirm the required version. Require matching weights across workers sharing one job.
On disconnect or busy, honor stop, bounded wait or fallback as configured. Show any change in estimated finish time before a long CPU fallback.

**Updates.** Announce a new recommendation once with the reason, size and a comparison link. Automatic choices may change at the next new edit once ready and permitted.
Keep manual versions installed and selected until changed by hand. If withdrawn for safety, block use, explain why and offer a replacement.
A server can change the weights behind a name. Save its reported revision when available, label unverifiable versions and require a new test on reported change. Avoid reusing live results across runs when the version is unknown.

## Safe files and services

- Extend [the registry](../../../components/registry.yaml#L3089) with each job, engine, format, supported languages, immutable revision, source, licence, size and SHA-256 of **every** required file, including configuration, tokenizer, voice and projector.
- Keep [`models.fetch`](../../../src/rushes/models.py) and [speech progress](../../../src/rushes/speech_model.py) behind one verified installation path. Use approved HTTPS sources, a lock, resumable temporary files and atomic publication after all checks pass.
- Respect `RUSHES_MODELS` and discover existing speech files in the Hugging Face cache. Treat shared and user-owned files as read-only.
- Cover first-use speech, worker preparation, FLUX setup, Diffusers and picture search. Disable implicit library downloads, arbitrary repository names and new code fetched with weights. Reuse existing caches only after full verification.
- Check the bytes used at load, including worker copies. A size stamp alone is insufficient. Bind converted files to the verified source, conversion recipe and output hash. Quarantine bad managed files and offer repair.
- For an unlisted file say “Rushes cannot verify who made this file or whether you may use it.” Require explicit local acceptance tied to its hash, repeated on change. A profile or paired device cannot grant consent.
- Treat all files as data. Use fixed, reviewed loaders offline in a restricted process with resource limits. Check formats, dimensions, operators and paths. Reject pickle, executable templates, custom operators, unapproved extensions and references outside the verified files. Keep `trust_remote_code` off, even after a warning.
- A model can never supply a command, package or loader. Keep licence acceptance and plugin isolation. A separate user-run server controls its own files, so show that trust boundary and never claim to have verified them.
- Restrict controls to authorized local requests. Respect disabled discovery and agent guards. Keep probes on loopback, refuse off-machine redirects, omit credentials and retain all existing disclosure checks.

## Build order

**Next release** covers working local models, the choice page, verified downloads, advice and a short test. Use the engines already supported.

| Pull request | What to deliver | Tests before merging |
| --- | --- | --- |
| 1. Agree on choices | Document the narrow hardware exception, map jobs to runnable engines and record per-computer preferences and origins. | Base versus explicit values, existing settings, profile inheritance, no settings leak into a shared style. |
| 2. Verify downloads | Complete file lists for existing paths, unify progress and removal, close implicit downloads. | Offline cache migration, corrupt helpers, changed custom files, unsafe formats, resume, full disk, shared and busy files. |
| 3. Give advice | Add resource readings, comparison data, selection and card reservations. | CPU only, shared memory, unknown card, low disk, mixed speech, competing loads, stable ties and failed allocation. |
| 4. Use the choice locally | Connect readiness, preflight, stages and cache keys. | Same pick in Setup and an edit, English variants, transcript reuse, thumbnails and changed weights. |
| 5. Match paired computers | Check worker offers, approved preparation and actual replies. | Version mismatch, missing files, disconnect, busy policy and two workers sharing a job. |
| 6. Test files and servers | Add private file selection, server discovery and separate writing and picture tests. | Four server fixtures, changed files, disabled discovery, rejected pictures, privacy gates and replay. |
| 7. Measure here | Add bounded sample tests and store local results. | Fake clock and engines, transcript bypass, units, cancel, timeout, stale measurements and an optional real-machine smoke test. |
| 8. Put it on the page | Add rows, comparison, downloads, expert tests, reset, first-run advice and update notices. Update model docs and the showcase. | Keyboard and screen reader, skipped Setup, restart after a manual pick, one-press reset and update without replacement. |

**Following releases.** Publish tested text and picture choices for existing local servers once they pass long storyboard and instruction-following tests.
Then take one pull request per new engine, starting with multilingual alignment, then stock voice and optional Parakeet.
Each needs an issue, licence and file review, offline and missing-model tests, measured memory and speed, and a published quality comparison before automatic use.
Include a changelog fragment for each source change and request full CI for pipeline and stage changes. Keep ordinary tests small with fixtures and fake devices.
