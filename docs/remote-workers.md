# Remote workers

> Several computers on your own network, paired with a code over an encrypted connection and chosen per device in the
> studio: [how-to/two-computers.md](how-to/two-computers.md). This page is the worker set by `RUSHES_REMOTE_URL`, which
> keeps working as one more entry.

Run Rushes' heavy engines (matting, depth, speech recognition and other model inference) on another machine's GPU over your local network,
for example a desktop with an NVIDIA card, while the edit itself runs on a small always-on box.

A remote worker is `python -m rushes.worker serve` on the GPU machine. On the machine that runs Rushes, set
`RUSHES_REMOTE_URL`: every engine that has a GPU backend then tries the worker first, as the backend
`remote:<backend>` (for example `remote:cuda`), and falls back to the local backends (CPU last) when the worker is
unreachable, busy or fails. Results, cache keys and gates are the same as for a local GPU run (ADR 0011).

This is one of the few things that use the network ([SECURITY.md](../SECURITY.md#what-can-use-the-network)): with the variable set, the engine's inputs are
uploaded to the worker. Matte inference sends a downscaled lossless proxy of each requested range.
[Best edge](stages/matte.md#best-edge) also sends up to three close-ups per picture at the model's input size
and finishes the cut-out on this computer. Matte finishing
on a worker's processor sends the **whole source file**, including unused footage, and the low-resolution alpha.
Other engines can also send whole files. The token and footage travel over **plain HTTP** unless a TLS proxy is in
front of it. Use it only with your own machine on a trusted local network (see Security notes below).

## Checking a paired computer

A [paired computer](how-to/two-computers.md#check-for-missing-parts) exposes `GET /v1/readiness` and
`POST /v1/prepare` over the pinned connection. The environment worker and its ordinary bearer token cannot
install parts. The only request field is `ids`, a list of missing model identifiers. The receiving Rushes checks
its own registry, reserves free space on the model disk and verifies file sizes and hashes before publishing files.
A running worker job blocks preparation. A download blocks new worker jobs, except while it is paused for disk space. Setup never changes the Python
environment. Older workers can still answer health checks without supporting preparation.

While the computer checks its hardware, it can already answer a readiness request. The studio shows that
the available tasks are not known yet and checks again automatically.

In [**Settings → Local models**](models.md#local-models), the studio sends `POST /v1/prepare-models` with only the
identifiers of missing, reviewed models. The paired computer checks its own list and downloads the files itself.
Its owner has five minutes to choose **Allow** or **Not now** unless **Paired devices may add missing Rushes parts**
is on. The owner can still choose **Stop**. After refusal or a stop, the same device must wait ten minutes before
asking again. Other computers can finish their installations.

`POST /v1/model-test` asks the paired computer to run its own built-in sample offline. The studio uses
`POST /v1/model-control` to pause, resume or cancel a download. These requests use the paired connection and send no footage,
download address or account details. An unpaired worker can offer only models already installed there.

For [Hugging Face downloads](models.md#find-more-on-hugging-face), `POST /v1/hub-model` sends the job, model,
public repository name and pinned revision. The receiving computer looks up the files, checks they fit and
asks its owner to review the licence and approve this download in **Local models**. Permission to install
missing Rushes parts never skips this review. Any required Hugging Face sign-in stays on that computer.

## Set up the worker (GPU machine)

1. Install the **same Rushes version** as the client, plus the GPU runtime. NVIDIA on Windows or Linux:

   ```bash
   uv venv --python 3.12 worker-venv
   uv pip install --python worker-venv rushes "onnxruntime-gpu[cuda,cudnn]"
   ```

   Do not install `onnxruntime` (CPU) into the same environment: the two packages overwrite each other. The worker
   loads the CUDA and cuDNN libraries from those pip wheels at start, so no system CUDA install is needed.
   Client and worker releases are deployed together. Protocol 3 requires the client and worker to use the same
   protocol major, and matte engine outputs are not cross-version compatible. In particular, dynamic BiRefNet
   batching intentionally changes the source-derived `matte/birefnet` manifest version. `rushes doctor` reports
   `worker matte/birefnet version X, client Y: update the worker` and keeps that engine local until the worker matches.
2. Fetch the models the engines need, on the worker: `rushes models fetch birefnet-portrait --fp16` (set `RUSHES_MODELS`
   to choose where they go; `--fp16` builds the fp16 copy a CUDA worker loads now, not on its first job). The model registry ships inside the package, so this works from any folder.
3. Create a token (at least 16 characters) in a file only the worker's user can read:
   `python -c "import secrets; print(secrets.token_hex(32))" > worker-token`.
4. Start it, bound to the LAN and limited to the client:

   ```bash
   python -m rushes.worker serve --host 192.168.1.20 --port 8792 --token-file worker-token \
       --allow-ip 192.168.1.10 --engines matte/birefnet --idle-exit 1800
   ```

   Add `asr/faster-whisper` to `--engines` to transcribe there too: speech recognition is the `asr` engine family, so
   with the worker set it runs on its CUDA first and falls back to this machine like any other engine. Only
   faster-whisper goes out; whisper.cpp and sidecar transcripts stay local. Install it into the worker environment
   without its dependency on the CPU `onnxruntime` package (which would overwrite `onnxruntime-gpu`), plus cuBLAS 12
   for CTranslate2 4.x, which the CUDA 13 wheels of `onnxruntime-gpu` do not include:

   ```bash
   uv pip install --python worker-venv --no-deps "faster-whisper>=1.2"
   uv pip install --python worker-venv "ctranslate2>=4,<5" "huggingface-hub>=0.21" "tokenizers>=0.13,<1" av tqdm \
       nvidia-cublas-cu12
   ```

   The cuDNN 9 wheel `onnxruntime-gpu[cuda,cudnn]` installed serves CTranslate2 too; add `nvidia-cudnn-cu12` only on a
   worker without one, since the two cuDNN wheels share a folder. The worker loads these libraries from the NVIDIA
   wheels itself and advertises `asr/faster-whisper` on `cuda` only when they load; otherwise its health lists `cpu`
   only, its log names the missing library, and the client keeps transcription local with `the worker offers
   asr/faster-whisper on no GPU backend`. Install the speech model on the worker before its first transcription.
   Use **Settings → Local models** on that computer or prepare it from a paired studio.
   While the worker transcribes or mattes, this machine runs the stages that do not need it (audio, captions) at the
   same time (ADR 0020).
   In the desktop app, open Hardware on that computer and choose Add graphics filters
   ([what that is](desktop.md#what-the-app-does-then)); the rest of this step is for a worker you installed yourself.
   Skin evening and background blur run there too (`skin/torch`, `bokeh/torch`; add them to `--engines` when you use
   that option). They need PyTorch for the worker's GPU, built for the same CUDA version as `onnxruntime-gpu`
   (`uv pip install --python worker-venv torch --index https://download.pytorch.org/whl/cu135`; stop the worker first,
   Windows keeps its files open). Skin also needs the face runtime and its two models:
   `uv pip install --python worker-venv "mediapipe>=0.10.14,<0.10.34"` (not `rushes[face]`, which brings the CPU
   `onnxruntime`), then `rushes models fetch mediapipe-face-landmarker`
   and `rushes models fetch mediapipe-selfie-multiclass`. The camera file is uploaded once and each finished piece comes
   back lossless, so use a wired network for 4K. The worker keeps the skin pieces it made (within `--max-blob-gb`), so
   the blur does not upload them again. When the worker stops answering, the pieces left run on this machine and the run
   warns with the reason.
   Render's final encode can use the worker's hardware encoder (`encode/ffmpeg`, NVENC on an NVIDIA card; its
   `ffmpeg` must have the encoder). Every lossless frame of the edit is uploaded for it, so it runs there only with
   `hardware.where.render = "remote"` or when the bench measured it faster
   ([how-to/compute.md](how-to/compute.md#the-final-encode)).
5. Allow TCP 8792 **from the client's address only** in the host firewall. Never forward the port from your router.
   The worker speaks plain HTTP: keep it on a network you trust, or put it behind a TLS proxy.

## Use it (client)

```bash
export RUSHES_REMOTE_URL=http://192.168.1.20:8792
export RUSHES_REMOTE_TOKEN_FILE=~/.config/rushes/worker-token
rushes run ./take
```

`state.json` records the backend each stage used (`remote:cuda`) and any fallback (`{"from": "remote:cuda", "to":
"cpu", "kind": "unavailable"}`).

A worker whose model does not start (the runtime cannot create its GPU provider, seen on the first jobs after a
restart) is asked again for the same piece after 5, 15 and 45 seconds. Only then does the run fall back; the worker's
log, the run's messages and the fallback warning give the provider's own reason, and progress events name the device
that computes from then on.

At run start, before ingest, Rushes plans matte, depth and faster-whisper ASR completely. A configured worker gets a
bounded cold-start window (`hardware.remote_cold_start_s`, 90 seconds by default) with exponential-backoff health
retries. If it answers inside that window, its GPU lane is used. The worker health manifest advertises which
registry models are actually fetched; Rushes resolves `model = "auto"` separately for the worker and each possible
local fallback, then verifies all of them. A worker missing its selected model is skipped with the worker-side fix
(`rushes models fetch <id>`), and the local lane is planned. A missing local model is fetched before ingest only when
`models.auto_fetch_core = true`; otherwise the run fails immediately with that same exact command. On this computer `auto` goes on
with the best downloaded model that fits ([stages/matte.md](stages/matte.md)); a worker is asked for the model that fits
its card. One case does not stop the run: the graphics card here has its model and only the CPU behind it lacks the
smaller one. The run says so at its start, and stops at that step should the card fail.

The resulting engine, concrete model, lane, candidates, decision and cold-start wait are in the `run_start` event and
`work/schedule.json`, beside the plan of the whole run (`plan`: the device mesh, expected and real seconds per step, the
longest chain, who was left out and why; `rushes.runplan`); `rushes status --json` and the serve status endpoint expose the same planned values. `rushes
doctor` reports the planned lane/model without starting a run and explains a worker model mismatch.

| Variable | Meaning |
|---|---|
| `RUSHES_REMOTE_URL` | `http(s)://host:port[/prefix]` of the worker, or of a proxy in front of it. Unset = no remote worker. |
| `RUSHES_REMOTE_TOKEN` / `RUSHES_REMOTE_TOKEN_FILE` | The shared token, or a file holding it. Never put it in a profile. |
| `RUSHES_REMOTE_FAMILIES` | Comma list of families to send, e.g. `matte,depth`. Default: every family whose engine has a GPU backend. |
| `RUSHES_REMOTE_PROBE_TIMEOUT` | Seconds to wait for the worker's health check (default 10). Raise it when a proxy wakes the GPU machine first. |
| `RUSHES_REMOTE_WAKE` | A command that wakes the worker's machine and starts the worker (Wake-on-LAN, a supervisor call). Run once when the worker does not answer; health is then retried. |
| `RUSHES_REMOTE_WAKE_TIMEOUT` | Seconds to keep retrying after the wake command (default 180). |
| `RUSHES_REMOTE_TINY_FRAMES` | Remote proxy-frame threshold for coalescing concurrently prepared short matte pieces into one job (default 48; `0` disables). |
| `RUSHES_REMOTE_TRUSTED` | `1` when a worker on a public address is your own machine. Without it such a worker is refused (see Security notes); workers on your own network never need it. |

With `hardware.accel = "auto"` (the default) a configured, healthy worker is used whenever it helps, also on a
machine without any GPU:

- A model stage goes to the worker first when the worker advertises a GPU backend for its engine that ranks at least
  as high as this machine's best backend (order: cuda, rocm, coreml, directml, openvino, mps, CPU last). A worker GPU
  that ranks below a local GPU comes after the local GPU, still before CPU.
- An engine this machine cannot run at all (its runtime or weights are missing here) is still chosen when the worker
  offers it. If the worker then refuses the job (busy, gone) and `hardware.remote_busy` is not `fail`, the stage
  runs this machine's own choice instead and records the move (`fallbacks`, a `remote_busy` notice naming it).
- A worker that is unreachable or refuses the token is logged once (`remote: worker not used (...); ... run locally`)
  and the run stays on this machine.
- The stage cache key records the same choice (a busy worker keeps its key from its last known health answer).
- A finished stage stays finished when the worker goes away or comes back: its record keeps the engine, backend,
  precision and model that were chosen (`chosen` in `state.json`), and a later run uses that record while the engine
  version, the inputs and your settings are the same. To redo a stage on a worker that appeared later, use `--force`.
- When the worker is busy and the stage falls back to this machine (possibly to another engine, when the worker's
  engine cannot run here), the result is keyed by what actually ran, and the state record keeps the planned key as
  `planned_key`. While the worker stays busy (a gate answers 503, or the worker's health says `busy` because its
  `--busy-cmd` refuses jobs) a re-run is a cache hit (no CPU re-run every time); once the worker is free the stage
  runs again on it. A gate that refuses only `/v1/run` answers health normally, so a refused job is also kept as a
  busy mark next to the kept health answer (`remote-health/<id>.busy`) until its `retry_after` (300 s without one,
  at most 1 h) has passed; a job the worker runs clears it.
- Logged worker URLs never carry `user:password@`.
- `rushes doctor` checks the worker with a short timeout (5 s per network step, no wake command unless
  `--wake-remote`, which can wait up to 600 s for the wake command plus `RUSHES_REMOTE_WAKE_TIMEOUT`) and
  shows each family it would run as `remote:<backend>` with the worker's GPU name and a speed estimate, or why the
  worker is not used (unreachable, refused token, busy) and the local plan. See [hardware.md](hardware.md#another-machines-gpu).

- The thumbnail cut-out (one matte per candidate still) stays on this machine while `matte.enabled = false`, unless
  this machine cannot run it (BiRefNet's runtime or model missing): then it goes to a worker that offers
  `matte/birefnet`.

`hardware.accel = "cpu"` keeps everything local, unless `hardware.remote = "on"`. `hardware.accel = "cuda"` (or another model backend) uses the worker
only when it offers that backend.

Five profile keys control the worker per profile; the URL and the token stay in the environment, never in a profile:

| Key | Default | Meaning |
|---|---|---|
| `hardware.remote` | `"auto"` | `auto` uses the worker when `RUSHES_REMOTE_URL` is set. `off` keeps every engine on this machine, even with the variable set. `on` (what `rushes setup` writes when you choose the worker) also uses it with `hardware.accel = "cpu"`, which then only speaks for this machine, and lets `hardware.missing` stop a run whose worker is gone. |
| `hardware.remote_families` | `[]` | Families the worker may run. Empty includes GPU engines, `matte_finish` and `qa_alpha`. Use `["matte"]` for matte inference alone. With `RUSHES_REMOTE_FAMILIES` also set, a family must be in both. |
| `hardware.remote_busy` | `"wait"` | What a run does when the worker is busy: `wait`, `fallback` or `fail` (see below). |
| `hardware.remote_wait_max` | `1800` | Seconds a run may wait in total for a busy worker before it falls back. |
| `hardware.remote_cold_start_s` | `90` | Seconds run preflight retries unavailable health checks before it plans local lanes; `0` makes one attempt. A paired computer gets at most 5 seconds: it is on or off. |

### When the worker is busy

A worker is busy when its `--busy-cmd` refuses a job, or when a GPU gate in front of it answers HTTP 503 or 429 with
a `Retry-After` header, a `retry_after` field or an error that names "busy" (for example `{"error": "pc_busy",
"reason": "...", "retry_after": 300}`). A gate may also refuse the health check while busy. A busy worker is up, so
the wake command is not run. `hardware.remote_busy` decides what happens:

- `wait` (the default) tries again until the worker is free, for at most `hardware.remote_wait_max` seconds in total
  per run. Each try sends `X-GPU-Wait: <seconds left>`, so a gate that supports the header queues the request until
  the GPU is free. A worker that answers busy at once is asked again after its `retry_after` (or after 60 s). Every
  wait is a progress event ("waiting for the remote worker (busy: ...); retry in 300 s, up to 1500 s more"). When the
  time is up, the run falls back as with `fallback`, and later stages of the same run do not wait again.
- `fallback` runs on this machine at once, but loudly:
  - a `WARNING` line in the log;
  - a progress event;
  - a `remote_busy` entry under the stage's `notices` in `state.json`, which qa repeats in `qa.json` (`notices` and
    `info.engine_notices`). The entry has the reason, the seconds waited, the frames and an estimate of the local
    time at the engine's DESIGN 13 budget, for example "about 2.5 min". It is a budget: a real CPU can be much slower.
- `fail` stops the stage with `engine_unavailable`, a "remote worker busy" message and the fix. Nothing runs on this
  machine.

The same policy applies when another Rushes run on this machine holds its GPU (a `device_busy` notice; see "One run
per GPU" in [hardware.md](hardware.md)), so `fail` also stops a stage then. The two waits have budgets of their own.

Why `wait` is the default: a worker is configured because the GPU is wanted, and a busy GPU is usually free again soon.
Without a wait, a heavy engine such as BiRefNet silently becomes hours of CPU work that holds the machine. With a
bounded wait, an unattended run still finishes.

A few details:

- **Queue time counts.** When a gate holds a request in its queue (`X-GPU-Wait`), the time until it answers counts
  against `hardware.remote_wait_max`. Rushes measures it as the time to the answer's headers, because no answer says it
  was queued. Later tries send only the seconds still left.
- **No estimate at selection.** When the worker is already busy at the health check (the engine is chosen without it),
  the notice has no frame count and no time estimate. The stage has not built a request yet.
- **Cancelling stops a wait.** Press Ctrl-C, or cancel the run in the studio; the run then stops like any interrupted
  run, and finished stages stay cached.

The policy is never part of a stage key. It changes when and where a result is made, not the result (the backend class
is in the key already). Changing it never re-runs a finished stage. A busy worker never changes a key either:

- Computing a key can wait for a health check. It skips the wait for a busy GPU.
- When the worker answers busy, its last health answer stands in for it. That answer is kept in the user cache
  folder, under `remote-health/`, one small file per worker URL, holding the engines, versions, machine label and GPU
  memory, never the token.
- So a finished GPU stage stays a cache hit while the worker is busy. This holds under every policy, including
  `model = "auto"`, which resolves against the worker's GPU memory.
- The kept file is private to the user (mode 0600). Rushes ignores it once it is more than 30 days old, or when it is
  not a well-formed answer.
- With no answer kept yet (a fresh cache folder), the busy worker still counts as a GPU backend in the key. An engine
  with `model = "auto"` can then still miss: without the worker's GPU memory, `auto` resolves as for an unknown GPU,
  which gives a different model and so a different key. The stage then runs and follows `hardware.remote_busy`
  loudly (it waits, or falls back with a notice, or fails).
- A kept answer can be stale. Suppose the worker's GPU was swapped while it was busy. Until the worker answers again,
  keys still see the old GPU: they stay the same as before (consistent, even if the model they name no longer fits),
  and a stage that runs meanwhile follows the policy loudly. The first health answer after that brings the keys up
  to date.

## Worker options

| Option | Default | Meaning |
|---|---|---|
| `--host`, `--port` | `127.0.0.1`, `8792` | Address to bind: the worker machine's LAN address (never a public one). |
| `--token-file` | required | The shared token. |
| `--allow-ip` | any | Only these client addresses (repeatable). Add `127.0.0.1` for a local supervisor's health check. |
| `--engines` | all core engines | Engine ids to offer. Plugins are never served. |
| `--busy-cmd` | none | Run before every job, and again once the job holds the GPU (it may have waited behind another one): a non-zero exit refuses the job (its first output line is the reason) and the client falls back. Use it to keep the GPU for games or other work. |
| `--idle-exit` | `0` (never) | Exit after this many seconds without a request, so a supervisor can start the worker on demand. |
| `--max-blob-gb` | a quarter of the free disk space, at most `20` | Copies of input files kept for reuse, completed and in-progress uploads together. The ones unused longest are removed first, also between jobs when the disk gets short: 10 GB (5% of a small disk) stay free in any case. A copy unused for 3 days is removed whatever the limit. A file larger than the limit is refused. `rushes worker copies --root DIR` shows them, `--clear` removes those not in use. |
| `--max-inflight` | `2` | Requests allowed to decode/encode or transfer concurrently. GPU model calls stay bounded and ordered by the inference gate; values below 2 are raised to 2. |
| `--keep-warm` | `last` (`RUSHES_WORKER_KEEP_WARM`) | `last` keeps the most recent engine configuration loaded while the configured headroom remains; `none` releases it after every job. Isolated GPU jobs keep the model in their warm child process. |
| `--warm-headroom-gb` | `0.5` (`RUSHES_WORKER_WARM_HEADROOM_GB`) | Free GPU memory a kept-warm model must leave after its job; with less, the model is released at once. |
| `--root` | `<user cache>/rushes/worker` | Work folder: `blobs/` (inputs by sha256) and `jobs/` (one folder per job, deleted after the client fetches the result, or after an hour). |

`RUSHES_WORKER_CHILD_IDLE_S` sets how long an idle isolated GPU child remains warm (default 180 seconds). `0` ends it
after every job and disables reuse.

The Hardware screen requests `GET /v1/health?partial=1&live=1` for a fresh sample. The optional `meters` object maps
each backend to `used_mib`, `total_mib`, `util` (percent) and `temp_c`. Missing readings stay blank. Ordinary
health requests skip sampling, and live samples never enter the worker health cache.

`GET /v1/health` includes `machine`, the GPU's name when `nvidia-smi` can read it; `rushes bench` uses it to label
`remote:<backend>` rows (never a host name or address). It also includes `device_memory_gb`, the total memory of the
GPU per backend it offers (`null` when unknown), which the client uses to resolve `"auto"` parameters (below).

A paired computer answers with what it knows while it checks its graphics card. Other workers wait up to half
a second for the engines with `partial=1`. The reply lists missing details in `checking` (`engines` for capabilities
and memory, `devices` for names, `models` for installed files). Older clients receive the last complete reply when available.

A run asks again while the worker checks its engines, up to the probe timeout. After a wake command it uses
the remaining wake time instead. If the engines are still unknown, Rushes can use an answer from the same
version up to five minutes old. Without one, the studio shows “Not known yet” and the run skips that worker.

The programs that name graphics cards (`vulkaninfo`, `nvidia-smi`, `rocminfo`) get ten seconds each. On timeout
Rushes asks the system to stop the process group and pauses those checks for that program for a minute.
If a name check fails, Rushes can use its last successful result for up to five minutes. Unknown memory stays blank.

A worker's processor is a device of its own beside its GPU, with its own switch on the Hardware page. It takes pieces of
work that need no model: the second half of a matte piece (`matte_finish/tiles`), while this computer finishes
another one, and the search of a matte for frames that could have a hole (`qa_alpha/screen`). That search only names the
frames that cannot fail; the others are measured on the computer the project is on, so the check says the same. `cpu_jobs` in the health answer is how many it takes at once: one for every eight threads, as far as memory
allows; set `RUSHES_WORKER_CPU_JOBS` on the worker to change it. With `--engines`, add both to the
list. The stage record says how many pieces each computer finished (`finished`).

`GET /v1/ping` needs no token and returns `{"ok": true}`: use it for supervisor health checks.

## How it works

- **Same engine, same version.** The worker runs Rushes' own in-process engine. The client checks the engine id and
  its version (part of the cache fingerprint) against the worker's `/v1/health` before it sends anything. A different
  version is treated as "not offered".
- **`"auto"` is resolved by the client, for the worker's GPU.** An engine parameter such as `matte.params.model =
  "auto"` becomes a concrete value before the request is sent: the engine's own rule is applied to the device memory
  the worker reports in `/v1/health` (BiRefNet: 10 GB or more picks `portrait`, 24 GB or more `hr-matting`). The
  concrete value is what the worker runs, what the cache keys hold and what `state.json` records under `resolved`, so
  two workers with different GPUs never share a cache entry. A worker that does not report its memory (an older
  version) gets the engine's unknown-memory choice (BiRefNet: `general-lite`); update it, or name the model.
- **Matte inference sends a proxy (protocol 3).** For `matte/birefnet` the client decodes only the requested
  range (plus the temporal overlap), squashes each frame to the model's square input (1024 x 1024, or 2048 x 2048
  for `hr-matting`) exactly as a local run does, and writes it losslessly (FFV1). The worker infers each frame and
  returns the low-resolution alpha (1024 px wide, 16-bit FFV1). The client or a worker's processor then lifts it onto
  full-resolution frames, smooths, feathers and encodes it. A worker finishing the piece needs the whole rush, even
  when another worker ran inference. For inference alone on the 4K NASA interview, a 124-frame piece moves about 62 MB up (the proxy; 150 MB for 10 s) and
  about 4 MB down (the low-resolution alpha). Protocol 1 uploaded the whole 6.3 GB source file and downloaded the
  4K alpha (about 45-70 MB for the same piece).
- **Pieces overlap without changing pixels.** The client keeps the current piece plus at most three pieces ahead for one
  worker (one on its GPU, one arriving, one being prepared), and two more for each further worker,
  bounded by each piece's in-flight frame count x source resolution: room for all of them while the memory they
  really take (about 2.8 GB a piece at 4K) is at most half of what is free, or `RUSHES_MATTE_BUDGET_MB` for all pieces
  together when it is set. A piece holds that memory only while this computer prepares or finishes it and lends it to
  the next piece while it is at the worker, so the worker's GPU is fed even when one piece fits at a time. A piece's small frames are kept on disk (at most 8 GB) so that the source is decoded twice
  instead of four times; a longer uncut shot is decoded again. Thus upload and worker inference for piece N+1 can run while piece N is lifted, temporally filtered, feathered and encoded locally.
  Results are consumed in EDL order. Concurrent tiny pieces below `RUSHES_REMOTE_TINY_FRAMES` share one worker job and
  are split before the unchanged per-piece post-processing, so temporal state never crosses a cut. Any error cancels
  the other jobs.
- **Worker inference is batched and overlapped.** At least two requests may be in flight: their proxy decode,
  preprocessing, result encode and network transfer run around a single bounded model gate. A model that accepts a
  batch receives several ordered frames per call (`RUSHES_MATTE_BATCH`; otherwise 4 frames by default, 8 on a GPU
  with at least 24 GB). The worker advertises that limit and its frame-memory budget; before a request runs the client
  and worker derive the same effective width from those settings and the resolved model/source geometry. Batch
  boundaries restart at every piece, including pieces sharing one transport job. The batch is a performance setting,
  not part of the result: CUDA kernels differ per batch shape, so alpha may differ at the ULP level between widths
  (measured within one 8-bit code), and the range cache treats every width as the same result (it is not in the
  engine fingerprint). The requested width is recorded in `state.json` as `engines[].cache_material.inference_batch`
  and the widths the worker actually used as `engines[].worker_inference_batches`, for diagnostics only. Precision,
  model and stride stay in the key. A fixed-batch ONNX export safely falls back to one-frame calls.
- **CUDA precision is explicit and guarded.** `matte.params.precision = "auto"` resolves to fp16 on a CUDA worker
  that advertises `onnxconverter-common`, otherwise fp32; the concrete precision and converter version enter the
  range-cache fingerprint and are recorded in `state.json`. The worker caches the converted ONNX beside the
  source model by source SHA and converter version. On its first frame it compares fp16 with a low-memory CPU fp32
  reference (avoiding two resident CUDA sessions) and falls back to fp32 CUDA when the mean drift exceeds 0.5/255, the
  99.9th-percentile drift exceeds 4/255, any pixel drifts more than 64/255, or fp16 is not finite. If a later fp16
  batch has suspicious interior alpha, the worker frees fp16, checks only the worst frame with fp32 CUDA, and keeps
  fp32 only when that frame is clearly healthier. Otherwise it reloads fp16, remembers that dip shape, and makes at
  most two such comparisons per session. Non-finite fp16 output switches immediately. An all-black frame can be right
  (nobody is in it), so fp32 runs on that frame first and the worker switches only when fp32 finds something there (at
  most two such checks per session). The run passes each of the worker's warnings on once.
  `matte.params.cuda_algo` selects exhaustive or heuristic cuDNN search.
  `matte.params.trt = true` opts into TensorRT and its models-cache engine cache; leave it off unless minutes of
  first-build latency are acceptable. Verify the worker stream contains `onnxruntime providers`, `effective precision`,
  and `fp16 numerics check`, and verify `state.json` `engines[].cache_material.precision`.
- **Inputs once.** Files in a request are uploaded in chunks under their sha256 and reused by later requests, so an
  input (a whole file for other engines) is sent once even when it is processed in many ranges. The worker keeps a file
  for 30 minutes after it said that it has it. When a copy is gone later (its owner cleared the copies, or they were
  old), the worker answers `missing_input` and the client sends the file again, up to twice; then the run goes on
  elsewhere as with any worker that is `unavailable`.
- **Results as files.** The worker returns the result with file references, the client downloads them into the
  engine's scratch folder, and the result then looks exactly like a local one (the range cache, trimming and stitching
  are unchanged).
- **Typed errors cross the wire.** `bad_input` and `failed` from the worker fail the stage as they would locally.
  Network errors, a refused token, a busy worker or `unavailable`/`oom` on the worker's GPU cancel concurrent matte
  peers and restart every piece on one local backend; the fallback is recorded and late remote results are discarded.
- **One health answer per process.** A run keeps the result of the health check for each worker configuration
  (URL, token, timeouts), even if the worker never answers. It wakes a worker at most once. Each command-line run
  starts a new process. Long-lived programs can call `rushes.engines.remote.reset_clients()` for a fresh check.
- **Only work that is needed.** A disabled stage's cache key never contacts the worker. The thumbnail cut-out is an
  independent portrait-matte consumer and may use a configured worker even when the full-video matte stage is off.
- **One model configuration at a time.** Jobs with different engine, backend or parameter configurations are queued;
  same-configuration matte pieces may overlap their CPU preparation, while the cross-process inference lock orders
  their GPU model calls. The worker log (stderr) has a line per job start and end with GPU memory use, and prefixes
  every engine line (per-piece timings and the fp16 self-check) with the job id.
- **GPU memory between jobs.** GPU jobs run in a spawned isolated child process. Jobs with the same engine, backend and
  parameters reuse that child, so its process-local model session remains warm without putting CUDA state in the HTTP
  worker. A different configuration, cancellation or lease expiry, a child crash, an out-of-memory error,
  `--keep-warm none`, insufficient `--warm-headroom-gb`, the child idle timeout, or worker shutdown ends the child and
  waits for its GPU allocations to be reclaimed before another configuration starts. Ordinary typed engine errors do
  not discard a healthy child. If ONNX Runtime silently loses a requested provider while creating a session, the
  worker discards that child and retries the job once in a fresh child. `RUSHES_WORKER_CHILD_IDLE_S` controls the idle
  timeout (180 seconds by default; `0` restores one child per job). Every isolated job logs and diagnoses `vram`
  samples `before`, `child_peak`, and
  `after_exit`, plus whether the child was reused; the same object remains in the job result for clients that inspect
  it. Cancellation is cooperative first, then terminates a child that has not stopped after 10 seconds.
- **The batch follows free GPU memory.** A desktop GPU's memory is shared with its owner's apps, and on Windows a
  batch that no longer fits does not fail: it spills into shared system memory and crawls (BiRefNet portrait fp16 at
  batch 4 ran at about 26 s a frame instead of 1.5 s with 15.8 of 16 GB in use). When a matte job starts on CUDA the
  worker reads the free device memory (`nvidia-smi --query-gpu=memory.free,memory.total`) and uses the largest batch,
  up to the client's, whose frames fit it plus what its own session already holds, less a 1024 MiB margin
  (`rushes.engines.matte.VRAM_MARGIN_MIB`). BiRefNet's estimate is about 3500 MiB a frame in fp16 and 7121 MiB in
  fp32 at 1024 px, four times that at 2048 px (`matte_birefnet.BATCH_FRAME_MIB`); it follows the model input size,
  not the source-video resolution. Every job logs
  `inference batch N (requested M): F MiB free, ...`; a smaller multi-frame batch or genuinely insufficient free VRAM
  is also sent to the client as a warning event of the matte stage (once per change, not per piece). A large model
  that fits only batch 1 on an otherwise idle card is reported neutrally. The model is never switched on
  the worker: that would change the result under the same cache key; choose `matte.params.model = "general-lite"` on
  the client when the GPU is that short.
  ONNX Runtime's CUDA arena is also capped at the free memory at session creation minus 1.5 GiB (at least 1 GiB),
  grows with `kSameAsRequested`, and is asked to shrink after every run. Each inference batch logs its width, frame
  dimensions, used/total VRAM, arena limit and seconds per frame.

  For a real-card check, run `nice -n 10 python scripts/worker_vram_smoke.py --model hr-matting --models DIR`
  locally, or add `--worker URL` with `RUSHES_REMOTE_TOKEN` set. `--model` defaults to `general-lite`; the script makes
  an exact model-sized square proxy, prints the effective fp16 per-frame estimate, and relays every per-batch VRAM and
  seconds/frame line. Fetch the selected model into `DIR` first.
- **A model that cannot fit is refused before it loads.** A request with `must_fit` (the client has another device or a
  smaller model for it) is answered with `oom` when one frame of the model and the margin need more than what is free,
  after idle model processes were ended. It is refused at once, not after its turn in the queue, when the card never had
  that much free without a Rushes job on it. While other jobs hold the memory (`RUSHES_WORKER_GPU_CHILDREN` above 1) it
  waits. Without `must_fit` the job starts with batch 1, as above. Only BiRefNet on CUDA has a measured need
  (`rushes.engines.room`). An ONNX Runtime memory error is reported as `oom` too.
- **A crawl halves the batch.** If inference stays slower than 5 s a frame for 30 s (`RUSHES_MATTE_SLOW_S_PER_FRAME`,
  `RUSHES_MATTE_SLOW_SUSTAIN_S` on the worker; the first call at each batch width is warm-up and not counted), the
  worker halves the batch for the rest of the job, down to 1, and sends the warning `matte on the remote GPU slowed
  to X s/frame (likely VRAM pressure: N MiB free); batch 4 -> 2`. Later jobs of the same session keep the smaller
  batch for 10 minutes. Each job logs `inference batches used: 4, 2` and sends them to the client for the stage
  record; the cache key does not change (see above).
- **Leases and cancellation.** A protocol-3 client gives every job an id and a 90-second lease, renewed every 5
  seconds (a client machine thrashing on memory once delayed its heartbeats past the old 20 s lease and failed a
  matte 135 s into a piece). Heartbeats failing for half the lease log a warning. When the worker ends a job because
  its lease expired and this client did not cancel it, the client leases the same request again under a new job id,
  up to twice, with a warning event each time; it never falls back to a local backend for this. Errors name their
  side: `worker ended the job: lease expired: no heartbeat for N s` (or `client request`, `client disconnected`), or
  `cancelled by this Rushes (<why>)`. Ctrl-C, SIGTERM, a run cancellation, a peer-piece error, or a broken streaming connection sends DELETE and
  trips the same cooperative cancel flag. Cancellation stops that run's heartbeats before DELETE, retries a failed
  DELETE once, and never cancels another run that shares the process-global client. Thus lease expiry remains the
  backstop when DELETE fails. It stops matte decode and inference no later than the current model call plus the
  lease-check interval. A GPU job that does not react runs in its own process, which is ended: an aborted job is gone
  after at most 20 seconds (`ABORT_MAX_S` in `rushes.worker`).
- **Sleep.** On Windows the worker holds a "system required" power request while a job runs and releases it when the
  job ends, so the machine cannot sleep mid-job and an idle worker never keeps it awake. If it sleeps or the worker
  is stopped anyway, the broken connection counts as `unavailable` and the run falls back to local backends.

Protocol reference (version 3.0): see the module docstring of `rushes.engines.remote`. Client and worker must use the
same protocol major. A protocol 2 worker is refused at health with instructions to update it, and the run stays local.
Fields explicitly marked optional on the wire are ignored when an older request dataclass does not know them; a newer
request dataclass likewise supplies its default when an older sender omits one.
Protocol compatibility does not override engine-manifest compatibility: install the same Rushes build on the client
and worker. A manifest mismatch is named by doctor/preflight and that backend is not selected.

### VRAM smoke test

On the GPU PC, run `nice -n 10 uv run python scripts/worker_vram_smoke.py` to start an in-process worker, or add
`--worker http://127.0.0.1:8792` and set `RUSHES_REMOTE_TOKEN` to test a running worker. The script sends a generated
speech-free WAV through ASR and a short generated video through matte, and fails if either job leaves more than 600
MiB above its starting `nvidia-smi` reading. `--matte-video PATH` uses any local reproduction video without copying
it into the repository; it also reports per-batch VRAM and seconds/frame, failing if a batch exceeds its arena limit
or the last batch slows to more than twice the first.

## Measure it

`python -m rushes.matte_bench` runs one matte piece and prints seconds and frames per second per stage, the CPU
milliseconds per frame of the stages that run in Python threads (the same however busy the machine is), and the
bytes moved. `starved` is how long the model waited for its next input; near 0 means inference is the slowest step:

```bash
# on the client, through the worker (the worker's --busy-cmd still decides whether it takes the job)
RUSHES_REMOTE_URL=http://192.168.1.20:8792 RUSHES_REMOTE_TOKEN_FILE=~/.config/rushes/worker-token \
    python -m rushes.matte_bench take/main.mp4 --engine matte/birefnet --backend cuda --model portrait \
    --f0 900 --frames 124 --path remote
# on the GPU machine itself, the worker's half without the network (stops at once if --busy-cmd says busy)
python -m rushes.matte_bench main.mp4 --engine matte/birefnet --backend cuda --model portrait \
    --f0 900 --frames 124 --path split --busy-cmd "<the worker's busy command>"
```

Rows prefixed `worker` are the worker's own timings. `wall` is the elapsed time of the piece, and its fps is the
number that counts; the other rows are CPU seconds summed over threads.

`python -m rushes.stage_bench` measures skin and bokeh on this machine's CPU, its GPU and the worker, one short piece
each, transfers included, and times the upload of the rush to the worker:

```bash
python -m rushes.stage_bench take/main.mp4 --frames 120 --save
```

`--save` keeps the numbers on this machine. From then on the worker and this machine share each of the two stages:
longest piece first, each piece goes to the side that would finish it sooner, counting the measured upload of what the
worker does not hold yet (the rush once, a skin piece made here). Both work at the same time, each piece's record says
which made it (`frames_on`), and the run plan says `shared` with the numbers. That split is only the start: when one
side runs out of pieces it takes what the other has not begun, by the speeds of this run. When this machine is far too
slow with its last piece, the worker makes that piece as well and the first copy done is kept. The stage record
(`shared`) counts the pieces of each side, those that `moved` and those `raced`. When one side measured under 5 % of the
other's speed, all pieces go to the faster one. Without the numbers a GPU goes before the CPU. `hardware.remote = "on"`
always means the worker alone. A piece either side made earlier is taken from the range cache whichever side would
make it now.

## Security notes

- Rush files and proxies go to the worker whole, so they can hold sentences the scan dropped and frames it redacts.
  Rushes sends them only to a worker on your own network: every address the worker's host name resolves to must be
  loopback, private (192.168.x, 10.x, 172.16-31.x, IPv6 unique local), link-local or an overlay VPN address
  (the RFC 6598 shared range Tailscale uses). A worker on a public address is refused before any request, the run stays on
  this machine and says why, and `rushes doctor` shows `public`. No scan coverage clears pictures (OCR is only
  sampled), so if a worker on a public address is your own machine, say so with `RUSHES_REMOTE_TRUSTED=1`.

- The token is compared in constant time, and every request except `/v1/ping` needs it.
- The worker checks a request's parameters against the engine's own params schema before it runs anything (an unknown
  key or a bad value is `bad_input`), and refuses a run request body over 8 MB (uploads go through the chunked blob
  endpoint, at most 256 MB a chunk).
- The worker's ffmpeg opens a sent video only as a media container (MP4/MOV, MKV/WebM, AVI, MPEG-TS/MTS, MXF, MPEG, DV,
  WMV, FLV) or an audio file. A list that names other files (HLS, DASH, concat) is refused whatever its name or first
  bytes, so a request cannot read another file of the worker's computer through one.
- Request and result types are imported only from `rushes.*`, and a request must be of a type its engine takes. Result
  paths must stay inside the job folder, and the client refuses absolute paths or paths containing `..`.
- Bind to a LAN address, restrict `--allow-ip`, and add a firewall rule scoped to the client. On Windows, give the
  worker its own Python interpreter: existing "allow Python" rules created by firewall prompts otherwise open the port
  to the whole network. The firewall matches the interpreter's resolved path: when its folder is a junction or a
  symlink (uv-managed Pythons use one per minor version), name the resolved path in the rules too, and test from a
  second machine that the port is really closed.
- On a shared machine, use `--busy-cmd` so that the owner's games and applications always win.
