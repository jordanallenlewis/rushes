# Hardware

Rushes runs on CPU everywhere (that is what CI tests) and goes faster on any GPU. `[hardware] accel = "auto"` (the
default) picks, per stage, the fastest backend that is installed **and passes a live probe**, and falls back to CPU
automatically if a GPU path fails at run time. `rushes doctor` shows what was detected and what each stage will use.

```bash
rushes doctor                 # GPUs, ffmpeg hwaccels, encoders that work, missing core models, memory budget, the per-stage plan
rushes doctor --accel cuda    # what a forced backend would give you
rushes doctor --wake-remote   # also wake a sleeping remote worker (RUSHES_REMOTE_WAKE) before planning
rushes run ./take --hardware nvidia      # overlay a hardware preset
rushes run ./take --set hardware.accel=\"cpu\"
```

What each device does is said the same way on the studio's Hardware page, in `rushes setup`, in `rushes doctor`
("devices (what each does)", `data.devices` in `--json`) and after a run: a GPU "Runs models and exports video",
"Runs models", "Exports video" (its video encoder works but no model runtime for it is installed), or is "Not used",
with the reason and the next step. Graphics built into the processor are labelled "Built-in graphics", with the
driver's full name where Vulkan or ROCm gives one. After a run, `rushes run` lists per device the steps that ran there
and for how long (`data.devices` in `--json`), and gives one hint when a step that can use a GPU ran a minute or more
on the processor while the chosen GPU was free.

## Settings

| Key | Values |
|---|---|
| `hardware.accel` | `auto`, `cpu`, `cuda`, `rocm`, `vulkan`, `vaapi`, `qsv`, `amf`, `metal`, `videotoolbox`, `directml`, `webgpu`, `openvino`, `mps`: where models run |
| `hardware.encode` | `auto` (default), `cpu`, `cuda`, `vaapi`, `qsv`, `amf`, `videotoolbox`: the delivery encoder, apart from `accel` |
| `hardware.schedule` | `dag` (default: stages start as soon as their inputs exist) or `serial` |
| `hardware.parallel` | stages at once on the CPU lane; 0 (default) = a quarter of the cores, 1 to 4 |
| `hardware.codec` | `h264` (default, plays everywhere), `hevc`, `av1` |
| `hardware.quality` | CRF / CQ / QP scale, lower is better (default 20) |

Hardware presets (`src/rushes/data/profiles/hardware/*.toml`): `cpu`, `nvidia`, `amd`, `intel`, `apple`. They set
`accel` and a sensible ASR model size; `cpu` also sets `encode = "cpu"`, so the tested baseline never touches a GPU.

### Models and the encoder are separate

`hardware.accel` says where **models** run; `hardware.encode` says which **encoder** makes the master and the shorts.
`accel` also decides whether an NVIDIA card decodes the recording for render (`auto` or `cuda`: yes, when its pictures are
exactly the same).
With `encode = "auto"` the render takes the best encoder that passed this machine's probe, whatever `accel` says (an
encoder-only `accel` such as `vaapi`, the AMD and Intel presets, is tried first). So `accel = "cuda"`, set to send
models to a remote worker's NVIDIA card, still encodes with VAAPI on a box whose iGPU has it, instead of asking for
NVENC it lacks and falling back to the CPU. Name an encoder (`encode = "vaapi"`) to insist on it; one that fails its
probe falls back to the CPU encoder.

### Stages at once

Independent stages run at the same time, each on a lane: `cpu`, `gpu:<backend>` or `remote:<machine>` (ADR 0020,
[architecture](architecture.md#the-stage-graph-and-the-scheduler)). `hardware.max_memory_gb` (60 % of RAM, or of the
cgroup limit when Rushes runs in one) bounds the sum of the running stages' memory, not each stage alone. A stage
sent to a remote worker still claims its local fallback's memory unless `hardware.remote_busy = "fail"`. Lanes are per
backend, not per device: the VAAPI encoder lane and a ROCm or Vulkan model lane can run at the same time on one iGPU.

### One run per GPU (device leases)

The first time a run is about to run a model on a local GPU (an engine, or skin's PyTorch filters), it takes the GPU
lease and keeps it until the run is over, so two Rushes runs (or `rushes serve` and a terminal run) never share the
GPU. "Over" includes a QA repair re-run, and an interrupted run whose stage thread is still inside a long GPU call: the
lease goes when that thread ends, with the run folder's lock.

The lease is an OS file lock, `gpu.lock`, in a folder that does not follow `RUSHES_CACHE` or `XDG_CACHE_HOME`:
`/tmp/rushes-leases-<uid>` (a folder only this user can write) on Linux and macOS, `%LOCALAPPDATA%\rushes\leases` on
Windows, or `RUSHES_LEASE_DIR` when it is set. It is shared by every Rushes process of the same user on the machine,
needs no administrator rights, and frees itself when the run ends, is cancelled, crashes or is killed. Runs in
separate containers, or as different users, do not see each other's lease unless they share that folder (mount the
same folder and set `RUSHES_LEASE_DIR`). If the folder cannot be used, the run logs a warning and goes on without a
lease.

There is one lease for the machine's GPUs, whatever the backend (CUDA, ROCm, Vulkan, DirectML, CoreML, MPS). Rushes
cannot reliably tell which physical card a Vulkan, ROCm or DirectML runtime picks, or follow a CUDA index through
`CUDA_VISIBLE_DEVICES` and `CUDA_DEVICE_ORDER`, and two names for one card would let two runs share it or stall each
other. On a machine with several GPUs, two runs therefore take turns even when each would use a different card.
OpenVINO does not take the lease: Rushes sets no OpenVINO device, so it runs on the CPU.

A second run that finds the GPU reserved says which process holds it and follows the same policy as a busy remote
worker (so `hardware.remote_busy = "fail"` also fails when another local run holds the GPU):

- `"wait"` waits for at most `hardware.remote_wait_max` seconds per run (all its stages together; this budget is
  counted apart from the remote worker's), then runs that stage on the engine's next backend (usually the CPU). Later
  stages of the run do not wait again, though they still take the GPU if it is free by then. While it waits, the stage
  shows as `waiting` on `lease:gpu` in `work/schedule.json` and gives up its lane slot and memory claim, so the run's
  other stages go on. It says so when the wait starts and once a minute, and Ctrl-C (or a cancel in `rushes serve`)
  stops the wait at once.
- `"fallback"` does that at once.
- `"fail"` stops the stage with `engine_unavailable`.

A fallback is never quiet: a `WARNING` line, a warning event, and a `device_busy` notice in the stage record and
`qa.json` with the holder, the seconds waited, the frames and an estimate at the engine's DESIGN 13 budget. Skin falls
back to its NumPy path. A result made on the CPU because the GPU was busy is keyed by what ran, so a later run redoes
it on the GPU once it is free (while the GPU is still reserved, the CPU result stands in, as for a busy worker). CPU
work never takes the lease, and video encoders and render's video decoder do not either.

The studio can keep the GPU for longer: with `hardware.reserve = "studio"` (chosen in the studio's Settings or
`rushes setup`) it is reserved from the moment the studio opens until it closes. The studio's own runs still take turns;
a run started in a terminal finds the GPU busy, as above. `rushes setup --release`, or "Release the GPU" in Settings,
gives up every reservation at once, whoever holds it. It stops nothing: a run that is using the GPU goes on, and others
may then share the GPU with it. On Windows, the reservation of another process ends only with that process.

A `rushes worker` serving another machine does not take the lease: its jobs share the GPU with a local run.

Rushes cannot stop other programs from using the GPU. Before the first model runs on an NVIDIA GPU, and in
`rushes doctor`, it names other programs using 1 GB or more of its memory (where the driver reports per-process
memory; a Windows desktop GPU often does not). It never closes them.

### Choosing devices

`rushes setup` (or the studio's first run, and Settings later) asks which devices Rushes may use and writes the answer
as ordinary profile keys to `~/.config/rushes/settings.toml`, which every profile builds on. A profile that names its
own value, `--hardware` and `--set` still win.

| Choice | Keys written |
|---|---|
| Use this computer's GPU | `hardware.accel` = its backend (`cuda`, `rocm`, `metal`, `directml`) |
| Do not use it | `hardware.accel = "cpu"`, `hardware.encode = "cpu"` |
| Use the worker set up by address, or not | `hardware.remote = "on"` or `"off"` |
| Reserve the GPU while a run is active, or while the studio is open | `hardware.reserve = "run"` or `"studio"` |

Rushes runs models on one GPU at a time. On a machine with several, it uses the first one `CUDA_VISIBLE_DEVICES` (or
`HIP_VISIBLE_DEVICES`) shows.

A device chosen this way is waited for, not replaced (`hardware.missing = "stop"`): if it is gone when a run starts, and
only the CPU is left for the model stages, the run ends before any work and names the device. Bring it back, choose
again, or go on once without it: `rushes run <take> --set hardware.missing=fallback`. Model stages that are already
finished do not need the device, so a run that only has other work left goes on without it. A profile that names a GPU
itself keeps the default, `"fallback"`: the run goes on with a warning.

## Per-stage backends

| Stage | Backend family | Order tried with `auto` (CPU always last) |
|---|---|---|
| transcribe | whisper.cpp | CUDA, Vulkan, Metal, ROCm/HIP (whichever your build has), CPU |
| transcribe | faster-whisper (CTranslate2), the `asr` engine family | a remote worker's CUDA, CUDA (float16), CPU (int8) |
| render, shorts | ffmpeg encode | NVENC (`cuda`), VideoToolbox, QSV, VAAPI, AMF, then libx264 / libx265 / SVT-AV1 |
| matte, measured depth, the thumbnail cut-out, audio tagging | ONNX Runtime execution providers | CUDA, ROCm/MIGraphX, CoreML, DirectML, CPU |
| scan OCR, face finding, matte with MediaPipe | ONNX Runtime, MediaPipe | CPU |
| skin, bokeh (static-plate frames) | PyTorch device (`rushes[gpu]`) | CUDA, ROCm (HIP), MPS (bokeh also XPU), then each stage's NumPy CPU path |
| picture plugins (roadmap) | PyTorch device | CUDA, ROCm (HIP), MPS, CPU |
| audio | ffmpeg filters, DeepFilterNet | CPU (real-time on one core) |

Encoders are probed with a 0.2 s test encode and the result is cached (`~/.cache/rushes/encoder_probe.json`): an
encoder that ffmpeg lists but the driver cannot open is never chosen. The cache is keyed on the ffmpeg build, which GPU
device nodes (`/dev/dri/renderD*`, `/dev/nvidia*`) your user can read and write, and your group ids, and it expires
after 7 days. So after `sudo usermod -aG render $USER` and a new login, the next run probes again and picks up VAAPI.
When a device node exists but your user cannot open it, `rushes doctor` says so and names the node's group, for
example `VAAPI / QSV unavailable: /dev/dri/renderD128 is not accessible (not in group render): sudo usermod -aG render
$USER, then log out and back in`.

## By vendor

| Vendor | Encode | ASR | Models | Install |
|---|---|---|---|---|
| NVIDIA | `h264_nvenc`, `hevc_nvenc`, `av1_nvenc` (RTX 40+) | faster-whisper CUDA, whisper.cpp `-DGGML_CUDA=1` | ONNX Runtime CUDA EP | `pip install "rushes[cuda]"` (CUDA 13 for ONNX Runtime, cuBLAS 12 for speech) |
| AMD | VAAPI on Linux (`h264_vaapi`, `hevc_vaapi`, `av1_vaapi` on RDNA3+), AMF on Windows | whisper.cpp `-DGGML_VULKAN=1` or `-DGGML_HIP=1` | ONNX Runtime WebGPU (Vulkan) on Linux, DirectML on Windows; ROCm / MIGraphX if you build it | `pip install "rushes[webgpu]"` on Linux, `"rushes[directml]"` on Windows |
| Intel | QSV or VAAPI | whisper.cpp CPU / Vulkan / SYCL | CPU on Linux (no engine uses OpenVINO yet; `rushes[webgpu]` is not tried there), DirectML on Windows | `pip install "rushes[directml]"` on Windows |
| Apple | VideoToolbox | whisper.cpp (Metal by default), mlx-whisper (roadmap) | ONNX Runtime CoreML EP | `pip install "rushes[apple]"` |
| CPU | libx264, libx265, SVT-AV1 | faster-whisper int8, whisper.cpp | ONNX Runtime CPU | `pip install "rushes[asr]"` |

Windows DirectML: `pip install "rushes[directml]"`.

`rushes[webgpu]` replaces the plain ONNX Runtime: remove it first (`pip uninstall onnxruntime`), both use one folder. On
a Radeon AI PRO R9700, cutting out a person takes 0.6 seconds a picture instead of 7.9, and the depth of 32 pictures 0.4
instead of 5.4, with the same result as on the processor. The sound classes stay on the processor, because WebGPU gets
them wrong. On the same card (RDNA 4) the ROCm build of ONNX Runtime 1.22 was fast and wrong, so compare it before you
use it.

### Desktop app

The [desktop app](desktop.md) installs its own packages. Its optional NVIDIA download combines
[ONNX Runtime 1.32](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider) (CUDA 13, cuDNN 9)
with [CTranslate2 4.9.2](https://github.com/OpenNMT/CTranslate2/blob/v4.9.2/python/tools/prepare_build_environment_linux.sh)
for faster-whisper (also needs cuBLAS 12). The GPU runtime and its libraries live in a separate folder. Only a
checked installation takes precedence over the processor runtime, so recovery works offline.

Skin and bokeh run on the processor until you add the graphics filters (PyTorch), a
[download of its own](desktop.md) in Hardware. On Windows the locked DirectML build would downgrade ONNX Runtime from
1.32 to 1.24 and add a dependency on SymPy, so AMD and Intel cards keep processor inference.

## Check what each computer can do

Open **Hardware** and expand **Details** under a computer to check its tools and models.
[Prepare a paired computer](how-to/two-computers.md#check-for-missing-parts) explains download choices,
owner approval and the terminal commands.

## Another machine's GPU

A box without a good GPU can send heavy engines (matting, depth, speech recognition) to a desktop's GPU on the same network: run
`python -m rushes.worker serve` there and set `RUSHES_REMOTE_URL` here. Engines try `remote:<backend>` first and fall
back to local backends. `hardware.remote = "off"` in a profile keeps that profile local even with the variable set, and
`hardware.remote_families` limits which families go out. See [remote-workers.md](remote-workers.md).

`rushes doctor` checks a configured worker's health with a 5 s timeout on each network step (connect, each
read; a slow answer can take longer in total) and without waking its machine, and plans with it. `--wake-remote` runs
`RUSHES_REMOTE_WAKE` and uses the configured probe timeout instead: that can take up to 600 s for the wake command
plus `RUSHES_REMOTE_WAKE_TIMEOUT` (default 180 s) of retries. A family the worker would run shows its backend, the worker and its GPU, and a speed
estimate from the DESIGN 13 budgets, instead of this machine's CPU estimate:

```text
remote worker: http://192.168.1.20:8792: ok (NVIDIA GeForce RTX 5080, 15.9 GB); offers matte/birefnet on cuda
per-stage plan:
  matte: matte/birefnet on remote:cuda (worker http://192.168.1.20:8792, NVIDIA GeForce RTX 5080)
    speed: about 1.5x real time (DESIGN 13 budget for a discrete GPU; not measured here)
```

A worker that is unreachable, refuses the token or is busy is named with the reason, and the plan below it is the
local one a run would fall back to. `rushes doctor --json` carries the same as `data.remote` (`state`: `none`, `ok`,
`busy`, `unreachable`, `refused`, `protocol`, `off` or `invalid`; `reason`, `worker`, `machine`, `engines`,
`device_memory_gb`) and, per remote family, `stage_plan.<family>.remote` and `.estimate`. The token and any
`user:password@`, query or fragment of the URL are never printed; a value that is not an http(s) URL is shown only as
"(not an http(s) URL)". Text the worker sends (its GPU name, a busy reason) is printed without control characters.

## Notes

- Debian/Ubuntu's ffmpeg builds include VAAPI, NVENC and QSV wrappers; the probe tells you which actually work.
- Debian's ffmpeg has no `libvmaf`; the informational VMAF score in qa needs a static ffmpeg build.
- HyperFrames motion graphics need Node 22.19 or newer (Debian 13 ships Node 20). `rushes doctor` says so plainly
  ("graphics: off, Node 20 is too old (need 22.19+)") and names `rushes tools install hyperframes`, which offers to fetch a
  pinned private Node (sha256-checked) into `<user data>/node/<version>`: `~/.local/share/rushes` on Linux,
  `$XDG_DATA_HOME/rushes` when that is set, or the folder `RUSHES_DATA` names. `--yes` fetches without asking.
  `RUSHES_NODE` still names any other Node. `data.graphics` (`on`, `reason`, `fix`) in `rushes doctor --json`.
- Heavy stages are memory-bounded by design (streamed ffmpeg filters, no per-pixel Python): one part of a 4K
  master takes about 2 to 4 GB of RAM. Render makes up to 8 parts at a time, as many as fit into
  `hardware.max_memory_gb` and into the memory that is free.
- The memory budget of the steps that run at the same time (`hardware.max_memory_gb`, 0 = auto) is 60 % of the RAM Rushes may use: physical RAM, or
  the limit of its cgroup when that is lower (a container, a systemd slice). Rushes reads its cgroup v2 path from
  `/proc/self/cgroup` and takes the lowest `memory.max` or `memory.high` at that path and every parent. `rushes doctor`
  prints the budget and where it comes from (`host RAM` or the cgroup file).
