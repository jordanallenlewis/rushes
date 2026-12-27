# Model weights

Rushes never hosts weights. `components/registry.yaml` (the `models:` list) points each model at its upstream release
file with a sha256 and a size. Downloading is a separate, explicit step; `rushes run` never touches the network.

```
rushes models list                  # id, tier, licence, size, status (fetched | missing | unavailable)
rushes models fetch --core          # every missing model of the core set (about 400 MB), with progress
rushes models fetch <id>            # download, verify size and sha256, then atomically move into place
rushes models fetch <id> --accept-licence   # plugin-tier (non-permissive) models only
rushes models fetch <id> --fp16    # BiRefNet only: also build the fp16 copy CUDA runs load (GPU worker images)
rushes models path <id>             # the verified local file; exit "missing_tool" with the fetch command if absent
```

Store: `$RUSHES_MODELS`, else `<user cache>/models/<id>/` (`$XDG_CACHE_HOME/rushes/models` on Linux).

## The core set

A fresh install has no models. The **core set** (`core_set: true` in the registry) is the permissively licensed
models a default run uses: face finding (`yunet`, `mediapipe-face-detector`), face landmarks
(`mediapipe-face-landmarker`), the MediaPipe segmenters (21 MB together) and the word aligner the built-in profiles'
filler and false-start cuts need (`wav2vec2-base-960h-onnx`, 378 MB; it also needs the `align` extra). About 400 MB in
all. `rushes models fetch --core` fetches all of them, and `rushes doctor` prints that command while any is missing
(and whether filler cuts can run).

`rushes run` still never downloads by default (runs stay offline-safe). When a stage degrades because a model is
missing (analyze finds no face engine; transcribe cannot align the words for filler cuts; the thumbnail cut-out has no
BiRefNet model and no remote worker offers it),
the run logs one `WARNING` per run naming the command, and emits a `notice` event (`kind`, `message`, `fix`,
`models`) the GUI can show with a fix button. To fetch instead, set `models.auto_fetch_core = true` in the profile:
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
| birefnet-portrait | MIT | core | 973 MB |
| birefnet-general-lite | MIT | core | 224 MB |
| birefnet-hr-matting | MIT | core | 1.1 GB |
| video-depth-anything-small-onnx | Apache-2.0 | core | 117 MB |
| video-depth-anything-small | Apache-2.0 | core | 116 MB |
| depth-anything-v2-small | Apache-2.0 | core | 99 MB |
| wav2vec2-base-960h-onnx | Apache-2.0 | core | 378 MB |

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
   detection: a local model is used only when the profile names it (`llm.provider = "openai-compatible"`). The local tier
   uses `llm.local_model`, else the first model the server lists. It never reads `llm.api_key_env` and sends no
   authorization header.
3. **Hosted.** `openai` or `anthropic`, only when `llm.provider` names one (the key comes from the environment
   variable named in `llm.api_key_env`, or the SDK's own login). You can also [choose a signed-in program](agents.md#using-a-signed-in-program-for-text)
   with `cli:claude-code` or `cli:codex`. A detected local server is still asked first.

**Privacy check before anything leaves the machine.** A hosted model, an `openai-compatible` model or image server
off loopback, a WanGP server off loopback and the signed-in CLI tiers are disclosures. (Tool results in an agent
session are too, with a rule of their own: [agent sessions](explanation/agent-sessions.md#what-the-agents-model-sees).)
Before each request, Rushes runs its local text detectors (the scan's secret and personal-data patterns, `scan.words`, gitleaks when installed) over
the whole transcript, across sentence boundaries too, and over the outgoing text itself. The request is refused, with
no outbound call, in any of these cases:
- there is no transcript yet, or gitleaks failed;
- a detector finds something;
- the request carries pictures (thumbnail frames) and OCR coverage of the take is not complete (it is only ever sampled);
- the project is restricted (a scan drop, or redaction boxes in `edits.json` or `work/scan.json`);
- no take is bound to the call: the check fails closed. Every stage is bound, and so is `rushes feedback apply --propose`.

The stage then keeps its local or rules result, and the attempt record says why. A model on loopback is not a
disclosure and is not checked. The scan writes coverage records (source digest, member, modality, interval, detector
and version, policy revision, state) to `work/scan.json`, also when it is disabled. Every network call in the code is
listed in `rushes.disclosure.OUTBOUND` (gated, or why it carries no take data); a test fails for one that is not.

A proposal that fails its checks (schema, ids, phrase and length rules, lint) gets one repair round, then the next
tier is asked; with no valid proposal the rules result stands. A local endpoint is probed before each request, so a
server that is down costs at most `llm.detect_timeout`, not `llm.timeout`.

**A local model that sleeps when idle** (llama.cpp with `--sleep-idle-seconds`) can need minutes to load again. A run
asks it for one token at the start so it loads while the recording is read. With job routing on, Rushes skips
detected tunnels before checking which local model to wake. The Run page and the log show how long the model has been loading.
A step that needs the model before it is ready waits up to `llm.timeout` (300 s). The steps before the cut share
one such wait. The title, thumbnails and Shorts beside the edit share another. When the wait ends
without the model, the built-in rules do that part, the result names it, and **Repeat these with the model** (or
`rushes run <take> --retry-model`) makes only those parts again.

### Give the memory back

A local server keeps its model in memory after the last answer: about 19 GB for a 35B model. On a machine whose
graphics card shares its memory with everything else, the other steps then have that much less. So after
the last step of a run that asks a local model, Rushes asks the server to free it. The server itself is never stopped, and
one on another computer is never asked.

**Other programs may use the same server.** With `llm.release = "auto"` (the default) a model goes only when Rushes can
tell that it takes it from nobody:

- Rushes loaded it. A model that was in memory before the first question stays, and so does one that another program
  asked something between two questions of Rushes, or since.
- Nobody is asking it something at that moment.
- The server loads it again by itself when somebody asks.

When one of these is not certain, the model stays and the run's log says why, once.

| `llm.release` | What goes |
|---|---|
| `"auto"` | only a model that Rushes loaded and that nobody else is seen to use |
| `"always"` | any model Rushes asked that is not busy, also on a server that has to be woken afterwards. For a server that works for Rushes alone |
| `"off"` | nothing |

What is asked depends on what answers:

| Server | What is asked | Under `"auto"` | Afterwards |
|---|---|---|---|
| Ollama | `POST /api/generate` with `keep_alive: 0` | yes. An empty request before it shows whether another one is open | it loads the model again when it is asked |
| llama.cpp `llama-server` in router mode | `POST /models/unload` | yes, when it shows its slots (`--slots`, on by default) or its `--metrics` | the same |
| the same with `--no-models-autoload` | the same | no: other programs could not load it again | with `"always"` Rushes loads it again when the run is over |
| vLLM with `--enable-sleep-mode` and `VLLM_SERVER_DEV_MODE=1` | `POST /sleep?level=1` | no: other programs could not wake it | with `"always"` Rushes wakes it when the run is over. The weights move to main memory: this helps a card with memory of its own, not one that shares it |
| anything else | an empty POST to `llm.release_url`, else the command `llm.release_cmd` | yes, once you set one of them. Rushes cannot see there who loaded the model, so set it only for a server that no other program uses | up to you |

`llm.release_url` must be on this computer. `llm.release_cmd` is a list, run without a shell: `["lms", "unload", "--all"]`.
Rushes skips the POST if it detects a tunnel at the release address. With neither setting, nothing happens and the run's log says so once.

**What Rushes cannot see.** A program whose answer ends while a question of Rushes is open, within a tenth of a second or two
after it, or just as Rushes looks who is asking, leaves no trace of its own. It waits once for the model to load again. A few milliseconds lie between the last
look and the request: a question that arrives just then is answered by Ollama first, and is cut off by a llama.cpp router.

**Several runs** of the same user can share a server: the last one frees the model. `rushes draft`, the co-pilot with the run
after it and the clips of `rushes eval` share a loaded model until the last question. Rushes remembers each server it
woke, even if the next clip uses a different port. For each model, the last clip that asked it a question sets the
release policy. A late reply to a wake request cannot change that choice. On the same port and path, `localhost`,
`127.0.0.1` and `::1` count as one server. Ollama treats `llama3.2` and `llama3.2:latest` as the same model.
If Rushes cannot tell whether two names refer to the same model, it leaves the model loaded and says why.
Freeing takes at most about 10 seconds, even if the server stops answering. Only steps that wait for the step that
asked last, or for its place on the processor, wait for that.

**A stopped run** frees the model it loaded. A run that is killed leaves it, and the next run still knows whose it is. With
`"always"`, a sleeping server is woken when a run is stopped or paused in the studio or by an agent, also when the run has to
be killed. If a run in a terminal is paused or killed, the server sleeps until the run goes on or Rushes asks its next question.
A model that is still loading when a run ends on the command line stays: nobody is there to free it.

**A tunnel** (`ssh -L`) makes a server on another computer look like one here. Rushes leaves it alone where the system shows
which program listens at the address: on Linux and macOS, for programs of your own user. Elsewhere use `llm.release = "off"`.

**Which steps have the memory then** depends on the last one that asks. By default that is the thumbnails, and the
matte, skin and blur steps do not wait for them: they mostly run beside the model. Neither does the render, which has
the memory only when the thumbnails are done by then (never with `--serial`, where they come after it). On a small machine,
let only the plan ask. Then the model is gone before the matte starts, and titles and thumbnails come from the built-in rules:

```bash
rushes run <take> --set package.llm=false --set thumbnails.creative.provider=none --set thumbnails.judge.provider=none
```

A llama.cpp server started with one model (`-m`) has no request for this. On a machine that shares its memory with
Rushes, start it in router mode (`llama-server --models-dir <folder>`, without `-m`) or give it a short idle sleep
(`--sleep-idle-seconds 60`).

`state.json` `llm_release` records which model went, how, after which step, and the memory that was available before and
after, or why the model stayed. `rushes bench llm --runs <folder>` shows it for finished runs. Steps that run at the same
time are in those numbers too.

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
| `llm.release = "off"` | a local model stays in memory after a run, also one that Rushes loaded ([above](#give-the-memory-back)) |
| `llm.thinking = true` | let a reasoning model think first (off by default: requests send `chat_template_kwargs.enable_thinking = false`, so Qwen3-style models on llama.cpp or vLLM answer directly instead of spending `llm.max_tokens` on reasoning; a reasoning-only reply is reported as such and falls through) |

A small instruct model is enough for chapter titles and title variants; for example, llama.cpp:

```
llama-server -m <model>.gguf --host 127.0.0.1 --port 8080
rushes run <take> --profile talking-head          # detected; plan.json text_tier says "local"
```

### Replaying model decisions

Every `rushes run` records each validated model reply under `work/reply-cache/`, keyed by the SHA-256 of the request
(system and user text, JSON Schema, retries, `[llm]` request parameters) and a model fingerprint: the gguf file's
SHA-256 when the local llama.cpp server's model file (`GET /props` `model_path`) is on this machine, else the
provider's model id plus its snapshot date. Where the model runs (URL, timeouts) is not part of the key.
`rushes run <take> --replay --force` answers from the cache, so two runs make the same decisions; a miss asks the
model and is recorded, `--replay=strict` fails instead. A cached reply that no longer passes the current checks is a
miss. The run's JSON summary carries `replay` (hits, misses, recorded).

## Choosing services by job

Open **Settings → AI services** and save a job choice. Until you save, your existing single-provider settings
continue to apply. Choosing a single service again clears the saved job choices.

* **Local only** asks only a server on this computer. If none answers, the editing rules take over.
* **Local first, ask a service for the hard jobs** tries local first. The content plan, thumbnail concepts,
  thumbnail judging, draft review and both co-pilot jobs can fall back to approved services. Other jobs stay local unless pinned.
* **Best available** follows measured job results. For unmeasured jobs the local server comes first, followed
  by the services you allowed in the order listed.

Choose an API model first if you want it alongside signed-in text programs. Check each external service you allow.
**Choose per job** lets you turn a job off, keep it on this computer (it then never goes to a service) or try one
allowed service first. A failure, sign-out or invalid response moves on to the remaining eligible services, then to
rules. Local only always excludes external services.
Stage switches still apply. Saving job choices enables retake proposals unless you switch that job off.

| Job key | Data shared with an eligible service | Result |
|---|---|---|
| `plan` | Transcript | Chapters and topic |
| `retakes` | Sentence batches | Take labels |
| `package` | Transcript and chapters | Titles, description and tags |
| `shorts` | Candidate transcript excerpts | First pick among valid windows |
| `ideas` | Kept sentences | Card and B-roll suggestions in `work/plan.json` |
| `concept` | Title, transcript and on-screen text | Thumbnail concepts and creative direction |
| `judge` | Headlines, scores and two frames | Pairwise thumbnail choice |
| `copilot` | Transcript excerpts, scene times, scanned screen text, draft cues, cuts, sound measurements, optional frames and review decisions | Edit brief and suggested changes |
| `critic` | Draft cues, cuts, sound measurements and optional frames | Independent draft findings |
| `storyboard` | Words of the light read, clip names and lengths, and optional stills | Point, opening, cuts and pictures per beat, and the check of its own result |
| `review` | Caption text, cuts, sound measurements and up to 12 frames | Timed draft suggestions |

Frame jobs need **Allow frames**. No raw audio is sent. The existing disclosure checks apply to every external
request. Sampled OCR cannot clear pictures, so a local vision model is the practical choice for frame jobs.
Signed-in programs receive text only. A model server still needs a model that understands the requested input.

To try a draft review, enable frames, set **Draft review** to **Automatic**, save and render a draft.
In Review, open **Draft suggestions**. Jump to a time, dismiss a finding, add a note, or propose a caption
correction. Apply uses the existing feedback path. One review runs per draft, with at most two service attempts
and no automatic re-render. Sampling can miss brief faults. The regular QA gates still check the finished edit.

The equivalent local profile is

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
in the user message. The job instructions, output format and profile take priority over a skill. No example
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

Run `uv run python scripts/bench_jobs.py --profile talking-head` from the source tree. Substitute a profile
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
tab. Studio remembers the choice for that project. If the control is unavailable, check the profile’s
allowed services and local model under **Settings → AI services**.

After the run, open **Review → [Agent](how-to/agent-panel.md) → Co-pilot**. Expand **Edit brief** for the full plan. Select a critic’s
time to jump to that moment in the player. **Apply** and **Undo** change one edit at a time and leave
your pending feedback alone. Run again with the co-pilot off to update the video.

```sh
rushes run examples/sample-take --profile talking-head --copilot advise
rushes run examples/sample-take --profile talking-head --copilot run-it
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
Normal sign-offs and final quality gates still apply. Neither job can publish.

Without saved job choices the co-pilot uses local routing. To allow another service, choose it under
**Settings → AI services**. The `copilot` and `critic` jobs follow separate pins. Signed-in programs get
text only. A compatible service can receive up to 12 sampled frames per draft request with frame permission
and the usual disclosure checks. No audio leaves for these jobs. Each request uses the model timeout.
The brief and direction have up to two service attempts each. Each review has one. A failed helper stops
and the regular run continues. Check `ai_jobs` in the report for attempts and what was sent.
