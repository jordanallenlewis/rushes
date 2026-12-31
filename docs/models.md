# Model weights

Rushes downloads reviewed files from their publishers. The [registry](../components/registry.yaml),
[speech packages](../src/rushes/speech_files.py) and [picture packages](../src/rushes/data/picture-models.json)
pin the files, sizes and SHA-256 checksums. Rushes checks the complete set before loading it offline.
A profile alone cannot start an arbitrary download from Hugging Face. See [picture generation](generate.md)
for the separate installation of FLUX.

## Local models

Open **Settings → Local models** in the studio or expand **Local models** during setup. Rushes suggests a model and
a computer for each job. It checks your profile, spoken languages, available tools, memory and disk space on this
computer and others you [pair in Hardware](how-to/two-computers.md). The suggested downloads need no account.

1. Check **Spoken languages**. Choose more than one for mixed speech. A language set in the profile takes priority.
2. Choose **Change** to pick a different model or computer. Where there are alternatives, **Compare** shows speed,
   quality, disk space and memory side by side. Speed stays unknown until Rushes has a comparable estimate or test.
3. **Skip** leaves a job out of this installation. Check the download total and remaining space on each computer.
   **Install the suggested models** downloads missing files and tests the selected models. It keeps your saved choices.
   You can pause and resume a download or retry a failed job. A paired computer may ask its owner to
   [approve the download](remote-workers.md#checking-a-paired-computer).

For one job, **Install only** leaves your preference alone. **Use this model** installs any missing files and saves
your choice on this computer only after the model passes an offline test. If the test fails, times out or you cancel,
your previous choice stays in place. Choose **Always use the recommended one** to reset the preference.
Preparing a model leaves disabled jobs off and keeps the same permissions for sharing footage.

**Measure speed** runs the model on a built-in recording on the chosen computer. No recording of yours is sent.
After a warm-up, Rushes takes the middle of three times and shows seconds per minute of footage or per thumbnail.
Startup time is shown separately. The test stops after a minute or at the memory limit.

Under **Installed on this computer**, choose **Remove** to see which jobs use the files and how much space you can
free before confirming. Rushes removes only copies it manages, including their verified conversions. Shared files
stay in place. A saved choice stays visible if its files are missing.

### Which model edits the video

Rushes reads your choices when the edit starts. Changes in Settings apply to the next edit. A model named by the
project, command line or profile takes priority. Otherwise Rushes uses your saved model and computer for that job.
On automatic, Rushes can use a recommended model that passed the sample on that computer. Without one it follows
the usual defaults for the job.

For example, if you choose multilingual Small for speech, it stays multilingual even on an English recording.
For automatic language detection or more than one spoken language, choose a multilingual model. If a saved speech
model is missing or incompatible, open **Change** to install it again or choose another. With automatic speech
recognition, a [supplied transcript](stages/transcribe.md) still comes first. For faster-whisper, check
`model`, `revision` and `digest` in `work/transcribe.json` to see which files the edit used.

### Find more on Hugging Face

1. Open **Change → Find more on Hugging Face** beside a job. Search by model name, `@author` or `author/model`.
   For example, try `yunet` under **Find faces**. Searches are anonymous. Hugging Face gets the search terms and
   job type. Rushes checks your computers locally.
2. Check the original author, who exported the model, the licence and the download size. Expand **Pinned revision**
   to see the exact version, files and checksums. Each computer shows whether the model fits its memory and disk.
   If no computer can run it, search for the full `author/model` to see why.
3. Here, choose **Review download**, check the licence and choose **Install and try**. For a paired computer,
   choose **Review on** that computer, then **Send for review**. Its owner opens **Local models → Review**, checks
   the licence and chooses **Allow this download** there. Even with automatic permission for missing Rushes parts,
   each Hugging Face download needs approval on the computer that will run it.
4. **Show details** opens progress. You can pause, resume or cancel. **Retry** checks the same revision and files.
   Rushes verifies sizes and SHA-256 checksums, then runs a short offline test on the chosen computer.
   After it passes, select that model and computer under **Change** and choose **Use this model** to save it.

Search currently accepts ONNX files and helpers that match the reviewed versions for face detection, separating a
person, thumbnail cut-outs, English word timing, depth and sound recognition. A new source can supply the same
files. **Should fit, not tested** means you can try that source by hand. **Tested by Rushes** identifies the
reviewed source and revision. Rushes refuses unknown weights, unclear or conflicting licences, pickle files and
models that require code from the repository. For speech, use the reviewed Whisper packages under **Change**.

### When a model needs a Hugging Face account

Searching and downloading open models are anonymous. For a model that needs permission, sign in on the computer
that will download it. Under **Paste a token**, follow [Create a token on Hugging Face](https://huggingface.co/settings/tokens/new?tokenType=fineGrained),
give it read access to the selected model and paste it into **Access token**. You can also choose **Use the
Hugging Face sign-in on this computer**. Rushes asks before reading that sign-in.

If the author asks you to accept terms, use **Review terms on Hugging Face**. The author may need to approve
your request. Rushes checks again while you wait and continues the same download once you have access.
Choose **Check again** to check immediately, or cancel and choose an open model.

By default a new sign-in lasts for one download. You can save it in Windows Credential Manager, macOS Keychain
or Linux Secret Service when available. **Sign out** cancels pending use and clears the Rushes sign-in on
this computer, even offline. Other applications keep their own sign-ins. A paired computer never receives
your access token from this studio.

Browser sign-in stays hidden until Rushes Studio has a public OAuth registration. Builds with a public
client ID in `hf_access.CLIENT_ID` can open Hugging Face in the system browser and request only
`gated-repos` access. On the same computer the browser returns to a temporary loopback address.
For another browser, approve sign-in for the named computer and enter the short code on Hugging Face.
Only that computer checks for approval. If the code expires, start again or use a token there.

## Command line

```
rushes models list                  # id, tier, licence, size, status (fetched | missing | unavailable)
rushes models fetch --core          # every missing model of the core set (about 400 MB), with progress
rushes models fetch <id>            # download, verify size and sha256, then atomically move into place
rushes models fetch <id> --accept-licence   # plugin-tier (non-permissive) models only
rushes models fetch <id> --fp16    # BiRefNet only: also build the fp16 copy CUDA runs load (GPU worker images)
rushes models path <id>             # the verified local file; exit "missing_tool" with the fetch command if absent
```

Store: `$RUSHES_MODELS`, else `<user cache>/models/<id>/` (`$XDG_CACHE_HOME/rushes/models` on Linux).

If a download stops, you can repeat the same command. Rushes checks the files already there, including
the whole set with `--core`, and checks how much space the rest needs before downloading. It continues
from the saved beginning when the server allows it. If that beginning is damaged, only that file starts over.

## The core set

A fresh install has no models. The **core set** (`core_set: true` in the registry) is the permissively licensed
models a default run uses: face finding (`yunet`, `mediapipe-face-detector`), face landmarks
(`mediapipe-face-landmarker`, `face-landmarker`), the MediaPipe segmenters (25 MB together) and the word aligner the built-in tastes'
filler and false-start cuts need (`wav2vec2-base-960h-onnx`, 378 MB; it also needs the `align` extra). About 400 MB in
all. `rushes models fetch --core` fetches all of them, and `rushes doctor` prints that command while any is missing
(and whether filler cuts can run).

`rushes run` does not download any of these by default. The reviewed Small speech model (English or multilingual)
can download on first use. Rushes also recognizes a complete verified copy in the shared Hugging Face cache.
Choose other speech models in the studio. Offline you can supply a transcript. When a stage degrades because a model is
missing (analyze finds no face engine; transcribe cannot align the words for filler cuts; the thumbnail cut-out has no
BiRefNet model and no remote worker offers it),
the run logs one `WARNING` per run naming the command, and emits a `notice` event (`kind`, `message`, `fix`,
`models`) the GUI can show with a fix button. To fetch instead, set `models.auto_fetch_core = true` in the taste:
the model is fetched on first need (verified as usual, with progress events), permissive models only. That covers the
core set and the thumbnail cut-out's BiRefNet model (`birefnet-general-lite`, 224 MB, not in the core set).

On CUDA, BiRefNet runs a cached fp16 copy of the model, converted from the fetched file on first use (about a minute
of CPU). With ONNX Runtime 1.25 or newer that copy uses its native deformable convolution, about a third faster and closer
to the fp32 result; older releases keep the exported form. A GPU worker image or a remote worker should build it once with `--fp16`, so no job pays for the conversion.

A wrong hash or size stores nothing (`stage_failed`). A plugin-tier model is refused without `--accept-licence`
(`licence_blocked`). If upstream removes a file, the entry is marked `unavailable: true` and engines report
`unavailable` instead of failing mid-run.

| id | licence | tier | size |
|---|---|---|---|
| mediapipe-selfie-multiclass | Apache-2.0 | core | 16 MB |
| mediapipe-selfie-segmenter | Apache-2.0 | core | 0.2 MB |
| yunet | MIT | core | 0.2 MB |
| mediapipe-face-detector | Apache-2.0 | core | 0.2 MB |
| mediapipe-face-landmarker | Apache-2.0 | core | 3.8 MB |
| face-landmarker | Apache-2.0 | core | 3.8 MB |
| birefnet-portrait | MIT | core | 973 MB |
| birefnet-general-lite | MIT | core | 224 MB |
| birefnet-hr-matting | MIT | core | 1.1 GB |
| video-depth-anything-small-onnx | Apache-2.0 | core | 117 MB |
| video-depth-anything-small | Apache-2.0 | core | 116 MB |
| depth-anything-v2-small | Apache-2.0 | core | 99 MB |
| wav2vec2-base-960h-onnx | Apache-2.0 | core | 378 MB |
| ced-base-onnx | Apache-2.0 | core | 87 MB |

Deliberately not registered: rembg's default `u2net` and `bria-rmbg` (non-commercial), and Video Depth Anything
Base/Large (CC-BY-NC-4.0). Video Depth Anything publishes PyTorch weights only; Depth Anything V2 Small has an ONNX export.

## Text model tier

Plan (chapters, topic), package (titles, description lead, tags) and thumbnail text use language models as an
optional tier, never as a requirement (ADR 0002). Rules always run first and always give a result; a model may then
propose, tier by tier, and code validates every proposal:

1. **Rules.** Chapter titles, the topic and the title are real transcript phrases (see
   [plan](stages/plan.md#rules-titles-are-real-phrases)), else `Part <n>` / `Untitled video`.
2. **Local.** A local OpenAI-compatible server: llama.cpp `llama-server`, Ollama, vLLM or LM Studio. With
   `llm.provider = "auto"` (the default) Rushes looks for one on the loopback interface: `llm.base_url`, then
   `llm.local_urls` (`127.0.0.1` ports 8080, 11434 and 1234). Detection is one `GET <url>/models` per candidate,
   waits at most `llm.detect_timeout` (0.5 s), is cached for 5 minutes (one run sees one answer) and never probes
   another machine. Only a well-formed OpenAI-compatible model list (`{"data": [{"id": ...}]}`, at least one model)
   counts, so another service on one of those ports is ignored. The first detection in a run logs the server's URL
   and model id, so you can see where transcripts go. In agent sessions (`RUSHES_AGENT_GUARD=1`) there is no
   detection: a local model is used only when the taste names it (`llm.provider = "openai-compatible"`). The local tier
   uses `llm.local_model`, else `llm.model`, else the first model the server lists. It never reads `llm.api_key_env` and sends no
   authorization header.
3. **Hosted.** `openai` or `anthropic`, only when `llm.provider` names one (the key comes from the environment
   variable named in `llm.api_key_env`, or the SDK's own login). You can also [choose a signed-in program](agents.md#using-a-signed-in-program-for-text)
   with `cli:claude-code` or `cli:codex`. A detected local server is still asked first.

**Privacy check before anything leaves the machine.** A hosted model, an `openai-compatible` model or image server
off loopback, a WanGP server off loopback and the signed-in CLI tiers are disclosures. (Tool results in an agent
session are too, with a rule of their own: [agent sessions](explanation/agent-sessions.md#what-the-agents-model-sees).)
Before each request, Rushes runs its local text detectors (the scan's secret and personal-data patterns, `scan.words`, gitleaks when installed) over
the whole transcript, across sentence boundaries too, and over a copy of the outgoing text. In that copy, Rushes
leaves out the hash of each decision id that it made itself, from the current review pack or `edits.json`. The kind, such as `trim`, stays.
The request keeps the full ids. Rushes refuses the request before sending it if any of these apply:
- there is no transcript yet, or gitleaks failed;
- a detector finds something;
- the request carries pictures (thumbnail frames) and OCR coverage of the take is not complete (it is only ever sampled);
- the project is restricted (a scan drop, or redaction boxes in `edits.json` or `work/scan.json`);
- no take is bound to the call: the check fails closed. Every stage is bound, and so is `rushes feedback apply --propose`.

The stage then keeps its local or rules result, and the attempt record says why. A model on loopback is not a disclosure
and is not checked. The scan writes coverage records (source digest, member, modality, interval, detector and version,
policy revision, state) to `work/scan.json`, also when it is disabled. Every network call that Rushes makes itself is
listed in `rushes.disclosure.OUTBOUND` (gated, or why it carries no take data); a test fails for one that is not. A
program you name with `cli:` in `[generate]` is not checked yet: it gets the wording of a picture (except for drawn
scenes, which are checked) or the text to speak. Model downloads carry no take data. The speech and picture loaders work offline.

A proposal that fails its checks (schema, ids, phrase and length rules, lint) gets one repair round, then the next
tier is asked; with no valid proposal the rules result stands. A local endpoint is probed before each request, so a
server that is down costs at most `llm.detect_timeout`, not `llm.timeout`.

**A local model that sleeps when idle** (llama.cpp with `--sleep-idle-seconds`) can need minutes to load again. A run
asks it for one token at its very start, so it loads while the recording is read, and the Run page and the log say
"loading" with the seconds. A step that needs the model before it is there waits up to `llm.timeout` (300 s): the steps
before the cut share one such wait, the title, thumbnails and Shorts beside the edit share another. When the wait ends
without the model, the built-in rules do that part, the result names it, and **Repeat these with the model** (or
`rushes run <take> --retry-model`) makes only those parts again.

`plan.json` `text_tier` and `copy.json`
`text_tier` / `title_source` record which tier produced the text and why, and the stages emit
`decided` events with the same.

| Setting | Effect |
|---|---|
| `llm.provider = "none"` | rules only, no probe |
| `llm.detect = false` | no loopback detection (an explicit `openai-compatible` endpoint still works) |
| `RUSHES_LLM_DETECT=0` | no detection for this process (the test suite and CI set it) |
| `RUSHES_AGENT_DETECT=0` | Rushes starts no agent program for detection or text requests (the test suite sets it; agent sessions skip it too) |
| `llm.provider = "openai-compatible"` | the server at `llm.base_url` (any host you name) |
| `plan.llm = false`, `package.llm = false` | that stage keeps its rules text |
| `llm.thinking = true` | let a reasoning model think first (off by default: requests send `chat_template_kwargs.enable_thinking = false`, so Qwen3-style models on llama.cpp or vLLM answer directly instead of spending `llm.max_tokens` on reasoning; a reasoning-only reply is reported as such and falls through) |

A small instruct model is enough for chapter titles and title variants; for example, llama.cpp:

```
llama-server -m <model>.gguf --host 127.0.0.1 --port 8080
rushes run <take> --taste talking-head          # detected; plan.json text_tier says "local"
```

### Replaying model decisions

Every `rushes run` records each validated model reply under `work/reply-cache/`, keyed by the SHA-256 of the request
(system and user text, JSON Schema, retries, `[llm]` request parameters) and a model fingerprint: the gguf file's
SHA-256 when the local llama.cpp server's model file (`GET /props` `model_path`) is on this machine, else the
provider's model id plus its snapshot date. Where the model runs (URL, timeouts) is not part of the key.
`rushes run <take> --replay --force` answers from the cache, so two runs make the same decisions; a miss asks the
model and is recorded, `--replay=strict` fails instead. A cached reply that no longer passes the current checks is a
miss. The run's JSON summary carries `replay` (hits, misses, recorded).

<a id="a-service-for-one-profile"></a>

## A service for one taste

**Settings → AI services** sets the default for all tastes. To choose for one, open **Taste Library**, select a saved
taste and click **AI services for this taste**. For a built-in taste, duplicate it and save the copy first.

Rushes saves the choice in the profile file. The storyboard, assistant and thumbnail text and judging jobs use that
service for text only. Disabled thumbnail jobs stay off. Earlier messages go to a service only if Rushes can match
them to the same taste. A running edit keeps its original settings.

* **No AI** keeps the edit from sending anything to model services, including programs and servers that generate
  media. Local effects still work. **Test** sends a fixed sentence when you ask. With **No AI** in Settings,
  `rushes agent` also refuses to start a service.
* A service chosen here stays with this taste. Tastes based on it can inherit **No AI**.
* Saving again keeps the choice. A copy keeps **No AI** if either taste has it. Otherwise it keeps the
  destination's choice or follows the default for a new name.
* **Follow the settings** removes this taste's choice. The base taste or the default then applies.
  Rushes refuses a change that would turn on a new service for a taste based on this one.

## Choosing services by job

Open **Settings → AI services** and save a job choice. Until you save, your existing single-provider settings
continue to apply. Choosing a single service again clears the saved job choices.

* **This computer only** asks only a server on this computer. If none answers, the editing rules take over.
* **This computer first** tries local first. The content plan, thumbnail concepts, thumbnail judging, the
  storyboard, draft review and both co-pilot jobs can fall back to approved services. Other jobs stay local unless pinned.
* **Best available** follows measured job results. For unmeasured jobs the local server comes first, followed
  by the services you allowed in the order listed.

Choose an API model first if you want it alongside signed-in text programs. Check each external service you allow.
**Choose per job** lets you turn a job off, keep it on this computer (it then never goes to a service) or try one
allowed service first. A failure, sign-out or invalid response moves on to the remaining eligible services, then to
rules. **This computer only** always excludes external services.
Stage switches still apply. Saving job choices enables retake proposals unless you switch that job off.

| Job key | Data shared with an eligible service | Result |
|---|---|---|
| `plan` | Transcript | Chapters and topic |
| `retakes` | Sentence batches | Take labels |
| `package` | Transcript and chapters | Titles, description and tags |
| `shorts` | Candidate transcript excerpts | First pick among valid windows |
| `ideas` | Kept sentences; for drawn scenes the words of a stretch, a first plan of its drawing and, when you allow frames, the made picture of a thing that travels over a map. For [data pictures](stages/data-pictures.md), the request, spoken words, first draft, column names and kinds, and sample values from the columns used | Card and B-roll suggestions in `work/plan.json`; the drawing of a scene; the wording for charts and maps |
| `concept` | Title, transcript, the text of your cards, and what was measured of the frame | Thumbnail concepts and creative direction |
| `judge` | Headlines, scores and, when you allow them, two frames | Pairwise thumbnail choice |
| `copilot` | Transcript excerpts, scene times, up to 100 lines of text read from the screen (with `scan.ocr` on), draft cues, cuts, sound measurements, optional frames and review decisions | Edit brief and suggested changes |
| `critic` | Draft cues, cuts, sound measurements and optional frames | Independent draft findings |
| `storyboard` | Words of the light read, clip names and lengths, what you wrote about the video, your taste notes, optional stills and what a model read in them | Point, opening, cuts and pictures per beat, and the check of its own result |
| `notes` | Your notes, rules and earlier messages from this taste, what you decided so far, settings, what Rushes chose and why, the parts of the edit with their words and, when you ask about the storyboard, its title, point, part names and reasons | Proposed decisions and settings |
| `review` | Caption text, cuts, sound measurements and up to 12 frames | Timed draft suggestions |

Frame jobs need **Allow frames**. The text read from the screen is no picture: it goes without **Allow frames**. With
**Allow frames** on, a local model may look at the stills of a storyboard; what it saw and read in them is
then text too, and can go to a service that gets no pictures. To keep both here, keep the jobs `copilot` and
`storyboard` on this computer. No raw audio is sent. The existing disclosure checks apply to every external request in
this table. Sampled OCR cannot clear pictures, so a local vision model is the practical choice for frame jobs. Signed-in
programs receive text only. A model server still needs a model that understands the requested input.

To try a draft review, enable frames, set **Draft review** to **Automatic**, save and render a draft.
In Review, open **Draft suggestions**. Jump to a time, dismiss a finding, add a note, or propose a caption
correction. Apply uses the existing feedback path. Code picks what the reviewer sees (`rushes.moments`): the opening and the end, both
sides of cuts over the whole length, every graphic, card and B-roll picture, the longest view in which nothing changes,
the captions that are hardest to read, and flashes and black pictures. It gets them six at a time, 960 pixels across
where the draft has them (use the 720p draft), with one view as small as a phone and short strips of frames in a row. The
draft's report (`look`) says which seconds were seen and which were not. The review changes nothing by itself, and the
regular QA gates still check the finished edit.

The equivalent local taste is

```toml
[llm]
routing = "local"
frames = true
pins = ["review=auto", "ideas=off"]
```

Use `routing = "first"` or `"best"` and list approved IDs in `services` to allow external calls.
Each routed run records `ai_jobs` in `out/qa.json` or, for a draft, `work/draft/qa.json`.
Each attempt lists job, service, model, data types sent, outcome, version when available and the editing skills that went
with it. A cached stage makes no calls and keeps the attempts of the run that did its work. The questions of the
storyboard an edit came from are part of its report. What you say to a take (`rushes thread say`, `rushes feedback`)
is added to `work/ai_jobs.json` at once.

### Editing skills

Rushes puts the bundled instructions for each job in the system message. The transcript and images stay
in the user message. The job instructions, output format and taste take priority over a skill. No example
authorizes an unsupported claim. The `notes` job uses the video editing and caption guides for reviewer
feedback, typed directions and style requests that the built-in rules could not interpret.

After the last skill every job gets the house rules ([HOUSE.md](../skills/rushes/HOUSE.md)): one caption line with the
spoken word highlighted, no cards unless you ask for one, a reason for every change on screen and no quota, no text that
repeats the voice, and an ending on footage. Where a skill says otherwise, the house rules hold. Your own words override
both.

Signed-in programs and hosted APIs receive full skill texts with interactive steps and response templates
removed. For a local server Rushes checks the context window, budgets the request and reply, then tries
the full set followed by the short set. It uses the local tokenizer when available and otherwise budgets
one token per UTF-8 byte. It reserves 128 tokens for chat formatting and 1,024 per attached image.
For typed changes, Rushes also leaves room for a short correction. If the edit is too long, it keeps the
selected decision or those at the playhead and leaves out more distant decisions first.
An unknown window defaults to short. Rushes never clips a skill to fit and never lets a job run without its skills.
If neither set fits beside a request, Rushes tries these in order:

1. The next service you allowed for this job. A service you did not allow is never asked.
2. The same work in smaller parts, each with all the skills: a long take is read in parts and the answers are joined.
3. The job stops, the rules' result stands, and a message says how large a context the model needs.

A server that quietly cuts a long request is noticed when it reports far fewer tokens than the request has. That reply
is discarded. An explicit context overflow also triggers the next service or a split. Strict replay follows the recorded
splits and validates the saved answers for each part. Retake labels and co-pilot changes can refer only to items in
that part. If a single sentence still cannot fit, the retakes stage discards all proposed labels.
QA fails a run in which a model did a job without its skills (`first_choice`,
[stages/qa.md](stages/qa.md)).

In a conversation about a take every message is one complete request: the skills, your own rules (`style.notes` and
`locks`), what you already decided in this project, then the earlier messages, then the new one. Only the earlier messages
are ever shortened, from the oldest on. A program that keeps its own conversation gets the same things again with every
tool result ([how-to/mcp.md](how-to/mcp.md)).

In Studio, open **Outputs → Editing skills by job** to see the form and abbreviated source hash.
The job report includes the complete hashes. If a bundled file is missing or stale, restore the skills
directory or reinstall Rushes.

### Measuring the order

Run `uv run python scripts/bench_jobs.py --profile talking-head` from the source tree. Substitute a taste
with routing enabled to test its permitted services. External calls can use account credit. With routing
unset the benchmark uses only a detected local server and synthetic inputs, including test pictures.
Each job table compares correct answers in both choice orders, mean seconds and mean text bytes per
request without skills, with short forms and with full texts. Additional trials omit one skill at a time.
Check `variants` and `regressions` in the output. When omission improves the total correct answers across
services, the report excludes that version for that form and job. If that would leave the job with no skills,
Rushes keeps its full assignment. The normal disclosure gate still applies.
The command writes the date, versions, scores and
recommended order to `src/rushes/data/job-order.json`. Pass one or more QA report paths instead of
`--profile` to rank by the fraction of submitted proposals that passed validation. Use `--output FILE` to
inspect a result without changing the order used by this checkout.

Rushes ships without measured scores, so until you run the profile benchmark your own order applies. Without
arguments the command scores two offline controls (shortest answer and first answer) to check the scoring itself.
Write that result to another file with `--output`. A small benchmark can check basic choices, but it cannot predict how a viewer will like an edit.

### Measuring what a skill does to a storyboard

`uv run python scripts/bench_skills.py TAKE:PROFILE ... --out DIR` makes two storyboards of each recording with the local
model, one with and one without the skills under test (default: those of agent-video-editor). The same model then compares
them without skills and without being told which is which, once in each order. Only a storyboard preferred in both orders
wins. No service outside this computer is asked. Run it again with the same `--out` to continue or to add recordings, and
keep that folder out of the repository because it holds the words of the recordings. Changing the tested set or the
storyboard guidance starts a new comparison and rebuilds both storyboards.

Measured on 2026-12-23 with one local model (the server gives its name only as `local`): seven comparisons on six
recordings.

| Recording | In the first order | In the swapped order | Result |
|---|---|---|---|
| Walk | without | with | tie |
| Interview | with | with | the new skills |
| Documentary | with | without | tie |
| Second vlog | without | with | tie |
| Interview with silent clips | with | with | the new skills |
| Silent footage | without | with | tie |
| Silent footage with a note from the maker | with | with | the new skills |

Three wins, no loss, four ties, so `pacing-and-cuts` and `hook-and-retention` stay in the storyboard job. This is a weak
result: by chance alone three wins out of three happen one time in eight, the last two rows are the same footage, and in
every tie the model preferred the same place twice. The checks refused 18 of the model's proposals with the new skills and
20 without. The storyboards took about 10 % longer to make, leaving out the walk, whose time includes loading the model. The plan, the ideas, the critic and the notes use the new
skills too, and were not measured.

## Co-pilot

The co-pilot is off by default. Off starts no co-pilot program and sends no data for these jobs.
Other stage settings still apply. Try a full run with a local model first.

In Studio, choose **Off**, **Advise** or **Run it** on the last step of a new project or on the **Run**
tab. Studio remembers the choice for that project. If the control is unavailable, check the taste’s
allowed services and local model under **Settings → AI services**.

After the run, open **Review → [Agent](how-to/agent-panel.md) → Co-pilot**. Expand **Edit brief** for the full plan. Select a critic’s
time to jump to that moment in the player. **Apply** and **Undo** change one edit at a time and leave
your pending feedback alone. Run again with the co-pilot off to update the video.

```sh
rushes run examples/sample-take --taste talking-head --copilot advise
rushes run examples/sample-take --taste talking-head --copilot run-it
```

**Advise** leaves your decisions alone. Read `copilot` in `out/qa.json` or the run's `--json` output for the
brief, suggested decisions, reasons and critic findings. The brief uses the local draft, including available
screen text from the OCR scan. The critic gets a fresh request without the brief or proposed edits.

**Run it** can reject existing decisions such as a cut, chapter, move, music bed or B-roll insert, restore
a removed line and correct a small caption typo. The co-pilot uses the review pack and feedback tools.
It leaves pending feedback in place. Check `copilot.applied` for the decision IDs and reasons.
To revise one change, use [feedback](how-to/feedback.md) on that decision in the current review pack.
For example, reject the corresponding removed line to put it back. Run again with the co-pilot off.
After an edit, a successful critic can check a second draft. The second review is advisory.

Set `review.rounds` (0 to 8, off by default) to let it go on by itself: `--set review.rounds=5`. Each round names the
weakest thing, tries one repair and draws the draft again. Two questions, each with the two drafts in another order,
decide whether the new one stays; it has to win both, and a new flash, a new black picture, clipped sound or a much
shorter video loses without a question. It stops when nothing important is left, after two repairs in a row that were
no better, or after 15 minutes. You can stop the run at any time: the edit is always the best version so far.
`copilot.loop` in `out/qa.json` says for each round what was weak, what was tried and whether it stayed.

The finished video is looked at once more, now with its real graphics. `copilot.verdict` says two things apart: whether
the video is correct, which is what its check says, and what is still weak. What is weak goes back to the draft at most
once, for two rounds. When no model may see the pictures, the verdict says that nobody looked.
Normal sign-offs and final quality gates still apply. Neither job can publish.

Without saved job choices the co-pilot uses local routing. To allow another service, choose it under
**Settings → AI services**. The `copilot` and `critic` jobs follow separate pins. Signed-in programs get
text only. A compatible service can receive up to 12 sampled frames per draft request with frame permission
and the usual disclosure checks. No audio leaves for these jobs. Each request uses the model timeout.
The brief and direction have up to two service attempts each. Each review has one. A failed helper stops
and the regular run continues. Check `ai_jobs` in the report for attempts and what was sent.

## Caption fonts

Studio offers a Noto Sans download when the recording needs it. On the command line,
use `rushes models fetch noto-hi` for Hindi, or replace `noto-hi` with a pack below.

| Caption language | Pack |
|---|---|
| Arabic | `noto-ar` |
| Hindi | `noto-hi` |
| Japanese | `noto-ja` |
| Korean | `noto-ko` |
| Simplified Chinese | `noto-zh-hans` |
| Traditional Chinese | `noto-zh-hant` |

Choose the Chinese script in Studio or set `transcribe.language` to `zh-Hans` or
`zh-Hant`. This selects the shape of the letters. It does not translate the text.
Each pack contains the regular and bold faces and their SIL Open Font License 1.1.
The downloader checks every file's size and SHA-256 against the
[registry](../components/registry.yaml). Packs stay out of `--core`.
With `models.auto_fetch_core = true` the captions step downloads a needed pack on demand.

Without the pack or when a face cannot show the entire caption, Rushes keeps the
separate subtitle files and leaves captions off the picture. After downloading a font,
run the edit again to put the captions on the picture.
