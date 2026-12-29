# Choosing local models

Design proposal, 29 December 2026. The first release helps someone choose, install and try local models
in the studio, on this computer or another computer in their [device mesh](../../how-to/two-computers.md).

## Suggested for you

[Settings → Local models](../../../ui/src/views/Settings.svelte#L135) opens with one suggested set. Each job gets a model, a computer where it should run smoothly and one sentence explaining why.
The same set appears in skippable [first setup](../../../ui/src/views/Setup.svelte) and wherever a model is missing, with that job highlighted.
Most models here need no sign-in. Offline, the studio shows installed models and marks old readings from paired computers as out of date.

For example, someone editing English interviews on a laptop with a paired desktop might see these rows. The times are illustrative.

| Job | Suggested model | Runs on | Size | Expected speed | Why | Choice |
| --- | --- | --- | ---: | --- | --- | --- |
| Turn speech into text | Medium English | Paired desktop | 1.53 GB | Estimated · 4 s per minute | The desktop has room for Medium and finishes sooner even with the transfer. | Change |
| Time each word | wav2vec2 | This laptop | Installed · 378 MB | Measured on laptop · 6 s per minute | It handles English word timing on the laptop’s processor. | Change |
| Find faces | YuNet | This laptop | 0.23 MB | Unknown · no comparable test | It fits in memory and keeps the pictures here. | Change |

Each computer has a download total and disk check for the whole set, counting shared files once. **Install the suggested models** starts all checked rows.
Every row has **Change** for the model or computer, **Skip** and a way back to the suggestion. Changes update the reason, time and total.
Show the current choice and any profile override beside the suggestion. Keep manual choices unless the person explicitly replaces them.
Show disabled jobs under **Off** and fixed helpers with their tool. Choosing weights never enables a job, paid service, plugin or frame sharing.

**Compare** shows two or three working alternatives where available, with labelled bars on fixed scales per job and workload.
Longer bars mean faster results, higher quality or more disk used. Show seconds per minute or task, the score and language, installed size, extra bytes and working memory.
Missing evidence gets a label and no bar. **Always use the recommended one** is the default and restores it in one press.
**Use this model** saves a manual choice after it passes its test. **Install only** leaves the current choice alone.
**Remove** previews affected jobs and space freed, protects shared and busy files and deletes only Rushes copies and conversions.
A removed manual choice stays marked missing until requested again.

**Without opening Settings.** Keep first-use speech fetching for the reviewed default and `models.auto_fetch_core` for eligible files.
Other downloads need a choice. When offline or skipped, offer a transcript for required speech, rules for titles or a reason for skipping optional work.
Use an already permitted local text service only for jobs it supports. [Hardware](../../../ui/src/views/Hardware.svelte) still owns pairing and device switches.

### Installing on a paired computer from here

The same button asks each selected computer to fetch, verify and test its own files. The studio shows progress and any question beside its name.
For reviewed, ungated parts with permissive licences, [paired preparation](../../remote-workers.md#checking-a-paired-computer) sends only missing registry IDs over the pinned connection.
The receiving computer checks its own list, waits for running jobs to finish and reserves disk space.
Its [owner](../../how-to/two-computers.md#check-for-missing-parts) chooses **Allow** or **Not now**, unless **Paired devices may add missing Rushes parts** is on.
Keep the five-minute expiry, **Stop** and ten-minute wait after refusal or stop. A refused row leaves the other installs running.
An unpaired worker can offer installed models only. A paired request never supplies a download address, command, private file or account token.

For a Hub result outside that list, offer **Review on the desktop**. A separate paired request names only the Hub ID, pinned revision and variant.
The destination looks it up itself, repeats all checks and requires its owner's approval for that exact download and licence, even with standing permission.
Gated files need access there too. If the destination lacks this feature, offer another computer or a reviewed model.

## Find more on Hugging Face

**Change → Find more on Hugging Face** opens a list inside the studio, already filtered to the job.
The official [Hub API](https://huggingface.co/docs/hub/api) lets the studio [browse by task and search by name or author](https://huggingface.co/docs/huggingface_hub/package_reference/hf_api#huggingface_hub.HfApi.list_models) through `list_models`.
Fetch one page at a time. Keep computer details, projects and recordings out of the query.
Show the [author, revision, files and access requirements](https://huggingface.co/docs/huggingface_hub/package_reference/hf_api#huggingface_hub.HfApi.model_info),
the [model card and licence](https://huggingface.co/docs/hub/model-cards), download size and memory needed on each eligible computer.
Name the original author and the exporter when they differ. Missing or conflicting licence information blocks installation.

Task tags help find candidates. For a result to appear, a Rushes engine must support that job, architecture, inputs, outputs, precision and complete set of files.
Allow only GGUF, ONNX or safetensors weights here, with the required data files. Never load pickle or run repository code.
For example, the depth engine takes one particular ONNX export. A GGUF file needs a supported loader on the target, even if a text service answers there.
Check the configuration and file headers against the engine’s requirements. For gated files, start from reviewed details and confirm them after access.
Compare peak memory for the intended work with available RAM and graphics memory on each computer, including any picture projector.

| Mark beside the computer | Meaning |
| --- | --- |
| **Tested by Rushes** | This revision, file set and engine passed the published job tests and fit here. |
| **Should fit, not tested** | The engine supports this variant and it fits the budget. It can be tried by hand and stays out of automatic advice. |
| **Will not run here, because …** | For example, “Needs 8 GB of graphics memory and this laptop has 4 GB.” Disable installation here and show a paired computer where it fits. |

**Install and try** is available only on compatible targets. If none fits, omit the result from browsing and explain why on an exact search or saved choice.
Unverified memory needs stay unknown and block installation. A successful local trial does not earn the Rushes test mark.

## Sign in with Hugging Face only when needed

Browsing and open downloads stay anonymous. The studio disables [automatic use of local credentials](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables#hfhubdisableimplicittoken).
Only a chosen gated download can prompt for sign-in. **Sign in with Hugging Face** opens the system browser at huggingface.co.
The person signs in there, authorizes Rushes and returns to the waiting row. Rushes never sees the password.

The studio [checks access](https://huggingface.co/docs/huggingface_hub/package_reference/hf_api#huggingface_hub.HfApi.auth_check). If needed, **Review terms on Hugging Face** links to that [model's page](https://huggingface.co/docs/hub/models-gated#access-gated-models-as-a-user).
In this read-only flow only that page can collect the person's agreement and any information the author asks for.
Approval may be immediate or need the author. The studio checks on return, at intervals while waiting and whenever the person chooses **Check again**.
Once granted, the same download continues automatically. A refusal, lost access or cancellation keeps the old choice and offers an open alternative.

**One registration for Rushes.** The owner [registers](https://huggingface.co/settings/applications/new) **Rushes Studio** (homepage `https://rushes.cloud/`) as a [public OAuth app without a secret](https://huggingface.co/docs/hub/oauth#public-oauth-apps-no-secret).
Its only [redirect address](https://huggingface.co/docs/hub/oauth#redirect-uris) is `http://127.0.0.1/oauth/huggingface/callback`. Only the port varies at runtime.
Its only [scope](https://huggingface.co/docs/hub/oauth#currently-supported-scopes) is `gated-repos`, read access to public gated repositories already granted to this person.
Omit `read-repos`, `request-gated-repos`, profile, email, writing and inference. Open source builds can ship the public client ID. No client secret ships.

- **Same computer.** On Windows, macOS and Linux, the app or local browser studio uses the [authorization code flow with PKCE](https://huggingface.co/docs/hub/spaces-oauth#adding-the-button-to-your-space).
  The studio listens only on loopback at a free port, creates a fresh verifier and sends random state and the S256 challenge to `/oauth/authorize`.
  It matches state to this attempt, exchanges the code once at `/oauth/token` with the verifier and identical redirect, then closes the listener even on cancellation or timeout.
- **Browser on another computer.** Loopback would return to the browser's computer. The authenticated paired studio asks “Allow sign-in on the desktop for this download?”
  Only after a yes does that named computer start [device authorization](https://huggingface.co/docs/hub/oauth#device-code-oauth) at `/oauth/device`. No redirect is needed.
  The studio shows the short code for the person to confirm on the Hugging Face page it opens. The computer keeps the private device code and [polls](https://www.rfc-editor.org/rfc/rfc8628#section-3.5) `/oauth/token` at the requested interval.
  Polling slows down when asked and stops on denial, expiry or cancellation. Tokens stay on the named computer. This flow also works if the local callback fails.

**Token life.** The [public app guide](https://huggingface.co/docs/hub/oauth) gives no fixed lifetime for these flows. Use the [returned expiry](https://huggingface.co/docs/huggingface.js/hub/interfaces/OAuthResult) (`expires_in` in [seconds](https://www.rfc-editor.org/rfc/rfc6749#section-5.1)).
At expiry the studio uses the [refresh grant](https://huggingface.co/.well-known/openid-configuration) at `/oauth/token` only if issued a refresh token, saving any replacement. If renewal is unavailable or rejected, it pauses and offers sign-in again.

**Other choices.** These also work in builds without a registered client ID. Open downloads are unaffected.
**Paste a token** accepts a [fine-grained token](https://huggingface.co/docs/hub/security-tokens#best-practices) with read access to just this model. Personal tokens [expire after a year of disuse](https://huggingface.co/docs/hub/security-tokens#expiration-of-unused-tokens).
**Use the Hugging Face sign-in on this computer** asks before reading or using it. Both choices stay local to the downloading computer.
Only that computer stores tokens, in Windows Credential Manager, macOS Keychain or Linux Secret Service. If unavailable, offer memory only until this download ends.
The paired computer deletes its copy after this download unless the person separately agrees to save it there.
Keep tokens out of browser storage, URLs, logs, projects, taste, support files and mesh messages. Never forward a sign-in. Pairing alone gives no account permission.
**Sign out** stops pending use, requests [revocation of Rushes OAuth tokens](https://huggingface.co/docs/hub/oauth#revoking-tokens) and clears Rushes copies and consent even offline. Leave other tools' sign-ins intact.

## From download to first use

The studio shows the target, licence and free space after installation. Each row has progress, **Pause**, **Resume**, **Cancel** and **Retry**.
Pin the [full Hub commit](https://huggingface.co/docs/huggingface_hub/guides/download#from-specific-version) before fetching and list only required files. Keep that list through retries.
Check every file's size and SHA-256 against the registry or [pinned file details](https://huggingface.co/docs/huggingface_hub/package_reference/hf_api#huggingface_hub.HfApi.list_repo_tree).
For ordinary Git files without a published SHA-256, verify the [Git blob ID](https://huggingface.co/docs/huggingface_hub/package_reference/file_download) and record SHA-256 locally. Block unverifiable files.
Recheck disk on resume. Keep partial bytes only for the same revision and file identity. Verify the complete file before loading it.

After installation the chosen computer automatically runs a short offline test with time and memory limits.
The real engine must produce usable output on a bundled sample, such as words with ordered times or a mask of the right size from one frame.
Only a pass can activate the choice. Failure, timeout or cancellation keeps the old choice and offers retry or a smaller model. The longer speed test is optional.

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

## How to choose a model and a computer together

Setup, Hardware, Settings, the command line, `doctor`, readiness, the time estimate and the edit share one decision per job.
Return the suggestion, actual choice, reason, computer, engine, exact files, missing steps and evidence. Saved choices work offline without loading weights.

1. Respect the job switch, permissions, explicit choices, required features and languages before comparing speed.
2. Pair each reviewed model with each allowed computer that can run the job, hold its peak memory and finish the install.
3. Prefer a matching measurement on that computer, then a comparable estimate, including time to queue, load and transfer inputs and results.
4. Among pairs meeting the job’s quality and time limits, choose the best quality, then shortest time, fewest missing bytes and stable model and device IDs.
5. If all are slow, label the fastest passing option as slow. With no timing evidence offer a proven default marked **Unknown** and a test or a safe fallback.

**Languages.** An explicit `transcribe.language` wins. Otherwise use the usual spoken languages saved on this computer, falling back to the shipped English setting.
For mixed or unknown speech require multilingual support. Never infer the recording language from the interface.
Use the detected language for alignment and the requested language for voice. Flag an incompatible manual choice before starting.
For example, “Multilingual Small covers both English and Spanish.”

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

Keep a versioned table per job, model revision, engine, device class, settings and workload. Label comparable results **Estimated**.
Start with these published results. Keep the method with each entry, including whether it counted loading and transfers.

| Source and job | Reference computer and work | Estimate in seconds per minute of footage | Peak main memory |
| --- | --- | ---: | --- |
| [faster-whisper Small](https://github.com/SYSTRAN/faster-whisper#benchmark), int8 | i7-12700K, 8 threads, 102 s for 13 min | 7.8 | 1,477 MB |
| [English word timing](../../stages/transcribe.md#verbatim-words-and-aligned-times-word-level-cuts) | 16 cores, idle to busy | 5–12 | 1 GB plus 30 MB per minute |
| [MediaPipe Multiclass](../../explanation/matting-benchmark.md) | 24 logical CPUs, 1080p30, 10 s including start | 355 | 0.5 GB |
| [BiRefNet General Lite](../../explanation/matting-benchmark.md) | Same CPU test | 13,320 | 6.5 GB |
| [BiRefNet Portrait](../../explanation/matting-benchmark.md) | RTX 5080, same clip, directly or over the network | 834 or 864 | Worker peak unknown |

Match the same model, precision and workload on comparable processors or cards. Show a range where possible and **Unknown** without a match. Keep speed targets separate from observations.

**Measure speed** runs on the chosen computer with a short, fixed section of the [bundled CC0 take](../../../examples/sample-take/MANIFEST.md).
Keep [Setup's quick checks](../../../src/rushes/devices.py#L632). Its tiny calculation and edit with a supplied transcript cannot time a chosen model.
Use `serve.spec.example_source()` and [the benchmark runner's](../../../src/rushes/bench.py) separate process. Start on request and allow cancellation.
Try 10 seconds of speech or a fixed short run of frames. Stop after a minute or at the memory limit. Keep cold startup separate from the speed result.
Use the real engine and decode path. Bypass the supplied transcript and cached answers for speech. Feed the supplied words to the timing test.
Force picture processing even though the sample shows no person. Set and display frame count, resolution and sampling rate. A skipped job gets no score.
Warm up once, then take the median of three completed passes, waiting for the card to finish.
Show **Measured on** with the computer name, `60 × elapsed seconds / seconds of clip`, peak RAM and peak graphics memory where available.
For writing, stills, search queries and voice, time the same fixed prompt, picture, query or line and label seconds per task.
Keep results local. Match file hashes, hardware, driver, engine version, threads, batch, precision, context and test version before reusing them.
Use matching measurements for the next recommendation and edit estimate, adding load time once. A timeout keeps the estimate and reports the limit. Testing never fetches weights or sends a user's recording.

**Quality** comes from a separate, published comparison on the same reviewed examples for each job and language.
Count word errors and lost fillers, timing errors at cuts, moving mask edges and halos, depth flicker, missed faces, wrong sound labels and search hits in the first five.
For writing and pictures check factual answers, required output structure and blind ratings. For voice score pronunciation and listening samples.
Publish thresholds, test set, sample count and speed budget with each comparison. Show **Untested** for missing results. Treat differences within measurement noise as ties.

## Which choice wins

Store a versioned `local-models.toml` beside [this computer's settings](../../../src/rushes/settings.py), respecting `RUSHES_SETTINGS`.
Use a private, locked, atomic write. This keeps a model change from marking Setup complete.
For each job save automatic or the exact engine, model, variant and revision, plus any chosen computer by stable ID. For personal files keep a private path and hash. For servers keep a reference and model ID.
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
Only send supported jobs and their required inputs. Keep storyboard listening, whisper.cpp, English word timing, local servers and picture search local.
Send the exact model ID and digest. The worker verifies both, checks room again and reports what ran. Its owner's preferred model cannot override that request.
Skip workers that cannot confirm the required version. Require matching weights across workers sharing one job.
On disconnect or busy, honor stop, bounded wait or fallback as configured. Show any change in estimated finish time before a long CPU fallback.

**Updates.** Announce a new recommendation once with the reason, size and a comparison link. Automatic choices may change at the next new edit once ready and permitted.
Keep manual versions installed and selected until changed by hand. If withdrawn for safety, block use, explain why and offer a replacement.
A server can change the weights behind a name. Save its reported revision when available, label unverifiable versions and require a new test on reported change. Avoid reusing live results across runs when the version is unknown.

## Safe files and services

- Extend [the registry](../../../components/registry.yaml#L3089) with each job, engine, format, supported languages, immutable revision, source, licence, size and SHA-256 of **every** required file, including configuration, tokenizer, voice and projector.
- Keep [`models.fetch`](../../../src/rushes/models.py) and [speech progress](../../../src/rushes/speech_model.py) behind one verified installation path. Use approved HTTPS sources, a lock, resumable temporary files and atomic publication after all checks pass.
- Respect `RUSHES_MODELS` and discover existing speech files in the [Hub cache](https://huggingface.co/docs/huggingface_hub/guides/download). Treat shared and user-owned files as read-only.
- Keep reviewed packages such as [CTranslate2 speech files](../../../src/rushes/speech_model.py) separate from Hub search. Their exact pins never authorize arbitrary `.bin` downloads.
- Cover first-use speech, worker preparation, FLUX setup, Diffusers and picture search. Libraries cannot fetch extra files. A repository name in a profile never authorizes a download. Verify cached files before reuse.
- Check the bytes used at load, including worker copies. A size stamp alone is insufficient. Bind converted files to the verified source, conversion recipe and output hash. Quarantine bad managed files and offer repair.
- For unreviewed models explain that a matching hash cannot prove authorship or permission. Require explicit acceptance on the destination tied to the licence and hashes, repeated on change. A profile or paired device cannot grant consent.
- Treat all files as data. Use fixed, reviewed loaders offline in a restricted process with resource limits. Check formats, dimensions, operators and paths. Reject pickle, executable templates, custom operators, unapproved extensions and references outside the verified files. Keep `trust_remote_code` off, even after a warning.
- A model can never supply a command, package or loader. Keep licence acceptance and plugin isolation. A separate user-run server controls its own files, so show that trust boundary and never claim to have verified them.
- Keep installation approvals and token entry on the destination. Remote requests require an authenticated, encrypted paired session. Respect disabled discovery and agent guards. Keep local server probes on loopback without credentials or off-machine redirects.

## Build order

**First release.** One suggested set across the device mesh, installation from the studio, Hub search and optional sign-in ship together. Use existing engines.

| Pull request | What to deliver | Tests before merging |
| --- | --- | --- |
| 1. Describe choices | Map jobs to runnable engines and save per-computer preferences and origins. | Profile precedence, existing settings, no leaks into shared styles. |
| 2. Compare computers | Rank model and computer pairs using local and paired readings, quality, time and reservations. | CPU only, shared memory, busy card, mixed speech, offline peer, transfer costs, unknown speed and ties. |
| 3. Show suggestions | Share editable rows across Models, Setup and missing-model prompts. | Identical picks, per-device totals, skip, reset, overrides, keyboard and screen reader. |
| 4. Verify installs | Unify file lists, storage, progress, resume and removal. Block implicit downloads. | Offline cache, partial files, changed revision, corrupt helper, full disk, shared or busy files. |
| 5. Try before use | Add the real sample check and separate optional timing. | Invalid output, transcript bypass, timeout, cancel, unchanged old choice, stale timings and units. |
| 6. Install the set | Connect the button to local installs and approved paired preparation. | Allow once, standing permission, denial, expiry, stop, reconnect and partial success. |
| 7. Use the choice | Carry one decision through readiness, stages, workers and caches. | English variants, thumbnail overrides, digest mismatch, busy fallback, two workers and replay. |
| 8. Browse the Hub | Search by job, check formats and fit, show author, licence and marks. | Anonymous pages, bad tags, wrong architecture, unsafe files, missing licence, fits only on a peer. |
| 9. Install a Hub result | Pin all files and add separate review on the destination. | Moving branch, missing hash, pickle, remote code, approval tied to the files, failed trial. |
| 10. Keep sign-in private | Add system stores, pasted token, local consent and sign-out. | Three systems, locked store, no implicit token, redaction, offline sign-out and no client ID. |
| 11. Sign in locally | Add public OAuth with PKCE, renewal, terms and automatic resume. | State mismatch, wrong callback, minimum scope, pending approval, revocation, failed refresh and resume once. |
| 12. Sign in from another browser | Add device flow for the named computer. Update model docs and showcase. | Consent refused, slow polling, expiry, cancellation, no token crossing the mesh and an end-to-end paired install. |

Use small fixtures, fake devices and a mock Hub, plus a real-device smoke test. Include a changelog fragment for each source change and request full CI for pipeline and stage changes.

## Later releases · personal files and servers

**Use my own** accepts a compatible file or folder, or a local OpenAI-compatible server such as Ollama, LM Studio, llama.cpp or vLLM.
Show supported formats for the job, for example GGML for whisper.cpp, a CTranslate2 folder or a supported ONNX graph. Open GGUF through a configured server.
The server row accepts a loopback address and offers a list from `/v1/models` or an exact ID, with separate choices for text and pictures.
**Test** checks loading and output on a sample, including a structured title reply or, with permission, a known picture question.
Report time, the model that answered and what failed. A list of names alone cannot prove picture support. Save only on explicit selection.
For automatic advice, match known server IDs to tested versions and capabilities. Leave unrecognized models available for manual testing.

Separate pull requests add personal files and local servers. Test changed files, disabled discovery, four server fixtures, picture permission and replay.
Publish tested text and picture choices once they pass long storyboard and instruction-following tests.

## Candidates to test for later releases

Test writing and pictures on local servers first. Sizes are for specific downloads. Published memory figures apply only to the stated setup.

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

Take one pull request per new engine, starting with multilingual alignment, then stock voice and optional Parakeet.
Each needs an issue, licence and file review, offline and missing-model tests, measured memory and speed, and a published quality comparison before automatic use.
