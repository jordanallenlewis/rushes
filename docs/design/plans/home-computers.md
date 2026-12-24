# Home computers: using the other computers on your network

Status: design. Built parts are named as such; everything else is planned. Work packages `H*`, `T5` and `C2*` are
listed with their dependencies and checks in [onboarding-build-order.md](onboarding-build-order.md). Screens:
[onboarding.md](onboarding.md). Related issues: #56, #84, #93, #147, #318, #595.

## 1. In short

The second computer, for example a gaming PC, runs the same Rushes in a second role.

1. On the PC, install Rushes and choose **Lend this computer's power**. No projects and no AI setup there.
2. On the computer you edit on, the setup shows "Gaming PC, RTX 5080, 16 GB" within a few seconds.
3. Type the six digits shown on the PC. That is the only pairing step, once per pair of computers.
4. From then on every run uses the PC when it is there, reserves it while the run is active, gives it back at the end,
   and carries on without it when it is asleep, off or busy with a game. If only the processor is left, Rushes asks
   first.

**What "reserved" can mean.** Rushes can guarantee that no other Rushes run takes the GPU, and it can hold the memory
its model needs. No ordinary program can stop a game from using a GPU. So the design reserves what Rushes controls,
detects everything else, and lets the person who lends the PC choose who wins (section 8).

Terms: the **studio computer** is where the project lives. A **worker** is a computer that lends power. One computer
can be both. In the UI both are "computers"; "worker" stays in the CLI and the docs.

## 2. What exists

| Piece | Where |
|---|---|
| Worker program, isolated GPU children, warm models | `python -m rushes.worker serve` (`worker.py`: `Worker`, `make_server`) |
| Whole project on another computer, by hand | `rushes serve --host <LAN address>` on the PC, opened in the laptop's browser ([surfaces](../../explanation/surfaces.md)) |
| Client for one worker | `engines/remote.py`: `Client`, `RemoteEngine`, `wrap`; set by `RUSHES_REMOTE_URL` (`config_from_env`) |
| Trust | Shared token, `--allow-ip`, public addresses refused (`worker_refusal`) ([remote workers](../../remote-workers.md)) |
| Only files sent with a request; sent media opened only as real containers | `_refuse_wire_paths`, `media.MEDIA_INPUT` (on `main`, #704 and #711) |
| Job lease | 90 s per job (`LEASE_S`), heartbeat every 5 s (`HEARTBEAT_S`); `JobControl`, `_watch_leases` |
| GPU lease on one machine | `lease.py`: one OS lock per machine, owned by a run (#681) |
| Veto by the PC | `--busy-cmd`, checked before a job |
| Placement | `sched.py` lanes; `pipeline.placement`; `remote._order` ranks by backend |
| Losing the worker | Finished pieces kept (`range_cache.py`); 180 s reconnect (`RECONNECT_S`) |
| Finished stages stay finished when a worker goes away | `state.json` records `chosen` (on `main`, #709; [caching](../../explanation/caching.md)) |
| Version match | A different engine version is not used |
| Wake | `RUSHES_REMOTE_WAKE` runs a command of yours |

All of this stays. The environment variables keep working, and a worker set that way is listed as "Not encrypted".

### Why some steps still run on the studio computer

**Some steps have no GPU code yet.** Bokeh with a depth map or with face sharpening does its frame work on the
processor (`_bokeh_piece` in `stages/bokeh.py`). `H18d` adds that GPU path, after #318.

**Some steps cannot leave the computer the project is on.** Budgets from [DESIGN.md](../DESIGN.md) section 13
(processing time over footage time, 10-minute 1080p30 take). They are targets, not measurements.

| Stage | CPU | Discrete GPU | Can a worker take this one step? | With the whole project on the PC |
|---|---|---|---|---|
| matte `birefnet` | 15 | 1.5 | Yes, as small lossless proxies | GPU |
| transcribe | 0.25 | 0.03 | Yes, 16 kHz audio only | GPU |
| depth | not budgeted | not budgeted | Yes; the whole file is sent (`DepthReq`); proxies later (`H18a`) | GPU |
| skin | 1.5 | 1.0 | No | GPU |
| bokeh | 1.5 | 0.8 | No (#147) | GPU; with depth or face sharpening after `H18d` |
| render, shorts | 1.0 | 0.2 | No: the studio computer's encoder | The PC's encoder |
| analyze (faces) | 0.10 | 0.05 | No: the face engines are CPU only | The PC's processor |
| audio, captions, graphics | small | none | No; a GPU does not help | The PC's processor |

**So skin, bokeh and export reach the PC by running the whole project there** (section 7.4, `H19a` to `H19d`). The take
is copied once, and all three steps use code that exists. Sending single steps would move full pictures both ways: by
an estimate from the proxy size in 7.2, about 18 GB each way for 10 minutes of 1080p, four times that for 4K. Skin and
bokeh as single worker steps (`H18b`, `H18c`) come later, and only if a measurement shows a case where they beat the
whole project.

## 3. What is installed on the PC

The same package, in a worker role. A separate worker product would drift: the engine version is part of every cache
key (`Manifest.version`), so both sides must run the same code anyway.

| PC | What the person does | What runs |
|---|---|---|
| Windows, macOS, Linux desktop | Install the desktop app, choose **Lend this computer's power** | Tray icon; the engine starts at login |
| macOS or Linux without the desktop app | `uv tool install "rushes[worker]"`, then `rushes worker setup` | A per-user service and a local page |
| Linux without a screen | The same two commands over SSH | `systemd --user` unit, control by CLI |

On Windows the desktop app is the only documented way to lend power: its installer sets the firewall rule (section 11),
which the command line cannot do without administrator rights.

`rushes worker setup` does, in order: pick the GPU runtime for the hardware found, fetch the models it will need, test
whether other computers can see this one, run the speed test (section 6), ask for the lender's limits, install the
start-at-login entry, open the local page.

New commands, all with `--json`: `rushes worker setup | start | stop | status | pair | computers | remove | pause |
resume | limits`. `python -m rushes.worker serve` stays as the low-level entry point.

**Two new extras.**

- `pair`: `cryptography` and `spake2`, for certificates, pairing and signature checks. Both sides need it, so `serve`
  and the desktop app's environment include it. It is imported only when a computer is paired or connected, or a signed
  file is checked. Writing our own cryptography is not an option.
- `worker`: `pair` plus the GPU packages for the machine.

**The GPU environment** (`H5b`) is built by setup from a pinned lock per platform and GPU type; nobody types those
commands. A lock lists every file with its hash and names the package index it may come from, because PyPI alone is not
enough: PyTorch's CUDA builds come from pytorch.org and its ROCm builds may come from AMD's index. Each lock holds only
one ONNX Runtime package (`onnxruntime` and `onnxruntime-gpu` overwrite each other), and faster-whisper is installed
with `--no-deps`. The locks are part of a release and are signed with it (section 9).

**The tray and the local page.** The worker serves a small page on `127.0.0.1` from the same Svelte build (route
`#/lend`). The tray (desktop app only, `T5`) has four items: a status line, **Pause**, **Open**, **Quit**. The page
shows who is using the computer, since when, how much GPU memory, the limits, the paired computers, and today's
history. The page shows the pairing code and can change limits, so it has the studio's protection: `serve/guard.py`
checks a private token, the Host header and the Origin header on every request.

## 4. How computers find each other

### 4.1 On the local network: DNS-SD over mDNS

Service type `_rushes._tcp.local` (RFC 6762, RFC 6763). The worker answers only while **Let my other computers find
this one** is on. It is on after worker setup, because the person just chose to lend. It is never on for a computer
that is only a studio.

TXT record: `v=1`, `id=` the first 16 hex digits of the key fingerprint, `name=` the name the person typed (default:
the GPU's name, never the host name), `gpu=`, `mem=`, `ver=`, `pv=` (protocol). Nothing about projects, users or paths.

The search is started by a person (the setup screen or **Look again**), runs for 3 seconds, and finds Rushes workers
only. It sends one DNS question to the multicast address and reads the answers. It never scans ports or addresses.

**How it is built.** A small helper program, `rushes-discover`, built on the Rust crate `mdns-sd` (Apache-2.0 or MIT).
It answers for the worker and asks for the studio, and speaks JSON lines with Python. It ships inside the desktop app
and as a small wheel per platform, so a worker without a screen has it too. `python-zeroconf` is not used: it is
LGPL-2.1-or-later, which AGENTS.md rule 2 keeps out of core. The crate calls itself beta, so the helper runs as its own
process with a time limit. If it fails, the list is empty and the address field is there. Its output is checked again in
Python: lengths, number of computers, and names through `remote.printable`.

### 4.2 When discovery finds nothing

Guest Wi-Fi, some mesh routers, VLANs and VPNs drop multicast. A firewall on either computer can hide it: on the worker
the question never arrives, on the studio the answer is dropped. The screen then offers, in this order:

1. **Type its address.** The worker page shows it in large type, for example `pc.local` or its numeric address. Port 8792 is implied. This
   also covers private VPNs: `own_network` accepts the shared address range of RFC 6598, which such VPNs use.
2. **Why can't it see my PC?** A short list: same network, worker running, network set to Public, guest network,
   firewall on that computer, firewall on this one. The studio names the system firewall it found and shows the exact
   command or settings page.

**The lending computer names its own problem too.** Worker setup and the `#/lend` page test the state and show it, for
example: "This network is set to Public, so your other computer cannot see this one. [ Open network settings ]".

A public address is still refused by `worker_refusal`. Nothing here opens a router port, and UPnP is never used.

## 5. Pairing, trust and encryption

### 5.1 What each computer holds

- **Identity:** an ECDSA P-256 key and a self-signed certificate, made on first use, in `<user data>/identity/` (mode
  0600, the pattern of `serve/tokens._write_private`). The fingerprint is the computer's id.
- **Computers file:** `<user data>/computers.toml` (mode 0600). Per paired computer: id, name, certificate, last
  addresses, network hardware address for waking, role, on or off, last measured speeds. It is not a profile file, so
  addresses never travel with a profile. `settings.toml` keeps its rule of holding no secrets.

### 5.2 Pairing

1. Studio: choose the PC in the list and press **Connect**.
2. On the PC, the person presses **Connect a computer** (tray, page or `rushes worker pair`). Pairing mode opens and
   shows a 6-digit code. With nobody at the PC, nothing can be paired.
3. The person types the code on the studio computer.
4. Both sides run **SPAKE2** with the code, then exchange a confirmation that covers both certificates:
   `HMAC(K, role | sha256(worker cert) | sha256(studio cert))`. Each side stores the other's certificate.

**Limits.** Pairing mode closes after **5 wrong codes in total** or after **5 minutes**, whichever comes first, and opens
again only by a press on the PC. One address gets 3 tries, so one device on the network cannot use up all the tries.
One attempt runs at a time. A code is used once, and each wrong try makes a new one. The worker page lists every failed
try with its address.

Why a PAKE and not a hash of the code: with a plain hash, someone in the middle records one exchange and tries all
million codes offline in seconds. With SPAKE2 each guess needs a live attempt, so an attacker gets at most 5 tries in a
million each time pairing is opened. Library: `spake2` (MIT). It is not constant time; with one-use codes and five tries
that does not matter here.

### 5.3 Every later connection

TLS 1.3 with certificates on both sides, from Python's `ssl` module:

- The studio accepts only the stored certificate: its own trust store with that one certificate, and no host name
  check. DNS rebinding and a copied address get nowhere.
- The worker lets a connection without a certificate reach `/v1/ping` and `/v1/pair/*` only. Everything else needs a
  paired certificate, checked per request in `Handler._gate`.
- **Everything a computer makes belongs to its certificate.** Uploads, jobs, results and reservations are stored under
  the fingerprint that made them, and every route looks there only. A second studio that knows a file's hash gets "not
  found".
- Each accepted connection does its handshake in its own thread with a 10 s limit, so a stalled client blocks nobody,
  and the trust store can be swapped without a restart. Connections that have not shown a paired certificate are
  limited to 16 in all and 4 per address.
- A sent file is named `input<ext>` on the wire, never by its real name.

**Transport trial (`H1a`).** iroh (Apache-2.0 or MIT) gives encrypted connections between computers named by their key.
It could replace the hand-written TLS part. The trial comes before `H1` and answers four questions: can public relays be
switched off completely; does the Python package find computers on the local network; does it install on every
supported system; is a 6 GB upload as fast as TLS. One "no" and the TLS design above is built. Pairing, ownership and
limits stay the same either way.

The shared token and plain HTTP stay only for `RUSHES_REMOTE_URL` users. A later release removes them, with a warning
first from the release that brings pairing.

**Removing.** Either side can remove the other. The remover deletes the certificate, **cancels that computer's running
jobs and its hosted project run, closes its open connections and deletes its files**, and, if it can, tells the other
side, which then shows "Gaming PC was disconnected". A check per request is not enough by itself, because one run is
one long request.

### 5.4 Both directions from one code

What is built (`rushes.lan`, `rushes.mesh`). One code makes a **link**: each device gets a token for the other and pins
the other's certificate. A is the device where the code is typed, B the one that shows it.

| Step | Message | Protected by | When it fails |
|---|---|---|---|
| 1 | A to B `/v1/pair`: SPAKE2 message, name, `v: 2`, and the offer: A's certificate sha256, its port, whether it is shared | nothing yet; what B reads here is proven in step 2 | nothing is stored anywhere |
| 1 | B to A: SPAKE2 message, name, proof | B's proof is an HMAC with the SPAKE2 key over both certificates, both messages, both names and the offer. A relay's certificate or one changed field breaks it | A stops: wrong code or wrong device. Nothing is stored |
| 2 | A to B `/v1/pair/confirm`: A's proof and the token B will use for A | A's proof covers the same text and the token's sha256; TLS with B's certificate, which step 1 proved | B counts a try and stores nothing. A has a pending row, which counts for nothing |
| 2 | B to A: the token A will use for B | the same connection | B has pending rows, which end after 60 s. The same proof gets the same answer again, so a lost answer is asked for again |
| 3 | A writes its rows, then A to B `/v1/pair/here` with the new token | the token and the pinned certificate | A takes its rows back and says that nothing was paired. A kept notice ends whatever B still holds |
| 3 | B's rows count now. B calls A once to see whether it can | A's token and certificate | the pair stands, and A says that B does not reach it (a firewall) |

- **One decision.** A's write in step 3 decides. Before it neither direction works. After it B follows, at once or with
  the next hello of A. Each device writes two files (who may use it, whom it may use); the first is always written
  before the second, and the next start finishes or undoes what a crash left between them.
- **Listening is the owner's.** The offer says whether A is shared. The dialog holds that switch, and pairing works with it
  off: B then lists A as not shared, with that reason, and does not ask it.
- **The firewall comes first.** Switching sharing on, from the switch, the dialog or an offer, looks at this device's
  firewall before anything listens or leaves this device. If the firewall keeps others out, the answer is the explanation
  and nothing was sent: the code is still good. **Continue** opens the system's own question and then pairs, **Pair one
  way** pairs without sharing. A restart looks too but never opens the question. macOS asks only once a program listens,
  so there the reach test of step 3 decides.
- **Reached or not is kept.** When B could not call A, A stores that beside the pair. Its screens then say that only one
  direction works, until a call from B arrives.
- **Moving.** Each device says hello to the devices it is linked with when something changes, and every two minutes. B takes only
  the port from the message and the address from the connection, so a device can say where it is and nothing else. A wrong
  address leads nowhere, because the certificate is pinned. A studio on a server and the desktop app do the same.
  When both devices get a new address at the same time, pair again.
- **Removing** ends both directions here at once and sends a notice, kept until the other device takes it. That device also
  learns it from the answer to its own hello.
- **Versions.** An older device sends or answers no `v`, and the pair is made in one direction as before, with that said.
- **Pairs made before** keep their one direction. The other one takes a click on each device: A offers (token and
  certificate, over the pinned connection), B's owner agrees. Both screens show six digits made from both certificates and
  the token, because the old token alone could be a stolen one.
- **Loops.** Work that came from another device is never sent on. A device refuses work while its own edit runs, and
  the asking device then does it itself at once, so two devices never wait for each other.
- **Three devices.** A link holds for two devices. Nothing tells a device about the others of its mesh.

## 6. What a worker says about itself

`Worker.health()` grows. Old fields keep their meaning. Protocol minor 1: an older studio ignores the new fields.

```json
{"rushes_worker": 3, "rushes_worker_minor": 1, "version": "0.4.0", "id": "9f2c…", "name": "Gaming PC",
 "devices": [{"id": "gpu0", "name": "NVIDIA GeForce RTX 5080", "backend": "cuda", "memory_mib": 16303, "free_mib": 14100}],
 "cpu": {"cores": 16, "lendable": 12}, "ram_gb": 32, "disk_free_gb": 410,
 "speeds": {"matte/birefnet": {"model": "portrait", "precision": "fp16", "frames_per_s": 0.0, "measured": "…"}},
 "network": {"up_mb_s": 0.0, "down_mb_s": 0.0},
 "state": "free | reserved | paused | off_hours", "until": null, "reason": "", "power": "ac | battery"}
```

**Where the numbers come from.** `bench.py` measures engines on a synthetic clip (`synthetic_clip`, `_isolated`).
Worker setup runs it for each offered engine and stores the result with the engine version. After each real job the
speed is updated with a moving average, so a driver change or a thermal limit corrects itself. The network speed is a
64 MB upload at pairing, then the measured rate of real uploads. `hardware.stage_plan`'s "not measured here" goes away
for measured machines. The DESIGN.md budgets stay as the fallback.

**Lanes by id.** A remote lane is `remote:<id>`, with the name kept beside it for display, so two PCs with the same card
never share a lane.

## 7. Scheduling: the earliest finish

### 7.1 More than one worker

`computers/pool.py` holds one `Client` per paired, enabled computer. `wrap` keeps its signature and asks the pool
instead of `config_from_env`. A run asks all computers for health at once, so one that is off costs one timeout, not
one each.

### 7.2 Choosing where a stage runs

The new rule is the earliest finish, as in HEFT list scheduling:

```text
finish(stage, device) = wait until the device is free
                      + load the model (0 when warm)
                      + max(upload / up_speed, work / speed, post-processing on the studio computer)   # they overlap
                      + download / down_speed
```

`pipeline.placement()` is called when a stage's inputs exist, so this is one function with the same return type. Ties
keep today's order. Rules on top:

- A device without a measured speed uses its budget, and is used once to learn the real one.
- A plan is never changed mid-stage for a small gain: a move needs at least 20 % and 30 s.
- The person's choice wins: a new key `hardware.place` holds `family = "auto" | "cpu" | "gpu" | "<computer id>"` (#93).
  It joins `NON_OUTPUT_KEYS`.
- Finished work stays finished: the record of #709 is used, so computers can come and go without making finished work
  old. If a stage must run again, the device is chosen fresh, and the CPU question of section 9 applies.
- `work/schedule.json` records every candidate with its estimate, so "why did this run here?" has an answer in the UI.

**A worked example**, 10 minutes of 1080p30, matte. The proxy is about 0.5 MB a frame (62 MB for 124 frames, measured
in [remote workers](../../remote-workers.md)), so 9 GB for 18,000 frames. At the budget, inference takes 15 minutes on a
discrete GPU.

| Link | Upload | Stage time | Against the CPU budget (150 min) |
|---|---|---|---|
| Gigabit cable, about 110 MB/s | 82 s | about 15 min; the GPU is the limit | 10x faster |
| Wi-Fi, about 30 MB/s | 5 min | about 15 min; still the GPU | 10x faster |
| Weak Wi-Fi, 5 MB/s | 30 min | about 30 min; the network is the limit | 5x faster; the UI suggests a cable |

### 7.3 One stage, one computer

Each stage runs on one computer at a time. If that computer leaves, the rest of the stage moves to the next best one
(section 9). The pieces it finished are kept, because `range_cache` stores each piece as its own entry.

**One stage uses one model.** `model = "auto"` depends on GPU memory, so a 16 GB and an 8 GB card would pick different
models. The choice is made once and recorded, and another computer takes over only if it can run that same model and
precision. If none can, the person is asked. Different cards may differ in the last bit; the remote workers page
accepts this ("within one 8-bit code"), and the cache treats it as the same result.

Several computers on one stage at once (`H14a`, `H14b`) comes later and changes nothing above.

### 7.4 Running the whole project on the PC

For a thin laptop and a strong PC this is the fast way, and it is how skin, bokeh and export reach the PC's GPU. The take
is copied once (6.3 GB is about a minute on a cable) and everything runs there.

1. The worker starts `rushes serve` for **one paired studio**, on `127.0.0.1` only. The laptop reaches it through the
   paired connection.
2. The laptop's studio passes the requests on, so the browser talks only to its local studio. The project looks like
   any other, labelled "on Gaming PC".
3. The take is uploaded with the uploads that continue after a break (`O5`). When the run ends, `out/` and the review
   files are fetched home. Changes and notes run on the PC again, while it still has the project.
4. The original take never leaves the laptop's disk, so nothing is lost if the PC disappears: the project can run again
   on the laptop. Copying each finished stage home, so a half-done run can go on on the laptop, comes later (`H19e`).
5. The PC deletes the project when the person marks it done, when the studio is removed, or after 7 days without use.

**The host is apart from the PC owner's own Rushes** (`H19a`). It has its own settings file (`RUSHES_SETTINGS`), data
folder (`RUSHES_DATA`), profile folder and project root, all under `<user data>/hosted/<studio fingerprint>/`.
`profiles.py` reads profiles from the home folder, so `H19a` adds a profile folder setting. Only the model folder and the
GPU lease are shared. The host answers an allow-list of routes: takes and their files, upload, run, events, review,
feedback, sign-off, outputs, media. It refuses everything about the PC itself: `/api/hardware*`, `/api/ai*`,
`/api/setup*`, `/api/profile/*`, `/api/computers*`, hub routes, and opening a folder.

**The profile travels with its files.** A private profile may name files on the laptop: `brand.logo`, `sound.library`,
`picture.lut`, `render.intro`. Before upload the laptop resolves the profile, copies each named file by hash, and
rewrites the path to the copy. The host accepts a path only inside its own project folder. Above 2 GB of such files the
person is asked first. Keys that start other programs or contact services (`plugins.*`, `generate.*`, `publish.*`, every
`*_env`) are refused by name, and the person can run that project on the laptop as before.

**AI steps use the laptop's choice.** The host has no AI service and never uses the PC owner's. Until `H19d` the project
says "AI suggestions are off while this runs on Gaming PC". With `H19d` the host sends the text request back through the
paired connection, and the laptop makes the call with its own service and key. Keys never reach the PC.

**When it is offered.** The estimate compares copy time plus the PC's total with the mixed plan. The first time, it is a
question with both measured times: "Run this project on Gaming PC?" The answer is remembered per computer and can be
changed in **Where steps run**.

## 8. Reserving the computer

### 8.1 What "reserved" means

| Resource | How it is held | Strength |
|---|---|---|
| GPU, against other Rushes runs | Reservation table in the worker, plus `lease.try_acquire("gpu", …)` on that machine | Guaranteed |
| GPU memory | Checked at grant, then held by the warm model process | Held once loaded; a program starting at the same moment can win the check |
| GPU time | Consumer cards cannot reserve it | Detected and shown, not guaranteed |
| CPU cores | The job runs with a thread share (`rushes.compute`) at lower priority | Rushes stays inside it |
| RAM, disk | Limits per reservation (`max_memory_gb`, `--max-blob-gb`) | Rushes stays inside them |
| Being awake | A keep-awake request for the reservation's length | Guaranteed against idle sleep, not against a person |

### 8.2 The reservation

New routes, above the per-job lease:

```text
POST   /v1/reservations                {"run": "<opaque id>", "families": ["matte","asr"], "memory_mib": 14000, "cores": 8}
       -> 201 {"id", "ttl_s": 60, "granted": {"memory_mib", "cores"}}   or 409 {"busy": {"by": "Studio laptop", "since"}}
POST   /v1/reservations/{id}/heartbeat -> {"ttl_s": 60, "state": "held | pausing | lost", "reason"}
DELETE /v1/reservations/{id}
```

- **Taken** in `preflight_plan`, after the plan is known and before ingest, only for families the plan sends there. A
  hosted project takes one for its whole run.
- **Renewed** every 10 s by one thread per run. A heartbeat of any job in the run (every 5 s) renews it too, so there is
  one clock, not two.
- **Released** in `lease.close_run`, which runs after success, failure, cancel and Ctrl-C.
- **Owned by a run, not a process**, as #681 does for the local lease. In the worker the table, not the process lock,
  keeps two studios apart.
- **The worker takes its own machine's GPU lease** while a reservation is held, so a Rushes run started on the PC sees
  the GPU as busy and follows `hardware.remote_busy`.
- **A hold can be taken away.** `lease.release_everything` removes the lock file. So on every heartbeat the worker checks
  that the file is still there and still its own. If not, it answers `lost`; the studio stops sending work and says
  "Gaming PC was released by its owner".
- **Who holds it** is shown as the computer's name, never a project or file name.
- `hardware.reserve = "studio"` keeps the PC for as long as the studio is open.
- A reservation never enters a cache key.

**When the studio goes silent.** Three times must agree, in this order:

| After | What happens |
|---|---|
| 60 s without a heartbeat | The reservation ends. The worker cancels its jobs, even if a job's own 90 s lease has time left |
| The GPU process has exited (asked first, ended after 2 s) | Only now can another studio get the GPU |
| Up to 180 s (`RECONNECT_S`) | The studio keeps trying. Once back, it asks for a new reservation and goes on with the next piece |
| 10 minutes | Uploads and job files are kept this long for the same certificate, then deleted |

60 s is not shorter because a computer short of memory has delayed heartbeats past 20 s (the note at `LEASE_S`). When a
run ends normally its files are deleted at once, unless **Keep files for faster re-runs** is on.

A second studio that finds the PC reserved sees "In use by Studio laptop, about 6 min left" and waits, falls back or
fails by `hardware.remote_busy`.

### 8.3 Visible on both machines

- **Studio:** the run page's device card and **Where steps run** (`WhereStepsRun.svelte`) name the computer, what it is
  doing, its GPU use (`utilization.py` samples the remote GPU) and **Stop using it**.
- **PC:** the tray icon changes and the page says "Rushes on Studio laptop is using this computer: 11 GB of GPU memory,
  since 14:02", with **Pause** and **Give it back now**. A start notice is shown at most once a day.

### 8.4 The lender's limits

Stored on the PC in `<user data>/worker.toml`. The studio can read them, never change them.

| Limit | Default | How |
|---|---|---|
| Hours | Always | Start and end per weekday; a running piece finishes, then the work moves |
| GPU memory | All but 1.5 GB | Passed to `cuda_arena_limit_mib` and the batch choice |
| GPU time | 100 % | Below 100 % the worker rests between batches. Labelled "about" |
| CPU cores | All but 4 | The thread share |
| Pause for games | **On** | 8.5 |
| Only when plugged in | On | Laptops |
| Only when nobody is using it | Off | 10 minutes idle |

Wanting the PC fully devoted to Rushes and playing games on it are one switch: **While Rushes is using this computer:
pause when a game starts / keep going**. The default is pause, because a slower export is easier to forgive than a
ruined game.

### 8.5 Knowing that a game needs the GPU

- **Windows** (`H8a`). The performance counter `GPU Engine(*)\Utilization Percentage` gives 3D use per process without
  administrator rights, and `SHQueryUserNotificationState` reports a full-screen 3D program. `nvidia-smi` gives no
  per-process memory on desktop Windows.
- **Linux** (`H8b`, later). `nvidia-smi pmon` for NVIDIA; `/proc/<pid>/fdinfo` (`drm-engine-gfx`) for AMD and Intel.
- **macOS** (`H8b`, later). No per-process figure without administrator rights: full-screen state and idle time only,
  and the setup says so.

Windows comes first, because that is where games are played. Until `H8b`, Linux and macOS have **Pause**, hours and
`--busy-cmd`, and the setup says so.

Rule: another program above 25 % 3D use for 6 seconds, or a full-screen 3D program, pauses the work. It resumes after
60 quiet seconds. Browsers and the desktop are on an ignore list the person can edit. `--busy-cmd` still works, and wins.

**Stopping in the middle** (`H9`). The worker sets the job's cancel flag, waits up to 2 s, then ends the GPU child, which
frees its memory at once. Target: the game has its memory back within 3 seconds. The studio gets `busy` with
`reason: "a game is running"`, keeps all finished pieces, and moves on (section 9).

## 9. When things go wrong

The rule: **nothing finished is ever lost, and nothing is ever silently slow.** `range_cache` stores each piece on the
studio computer as it arrives, so at most the piece in flight is repeated. `stages/matte.py` already stops and keeps its
pieces when the worker is gone.

**The CPU question.** Whenever the only device left is the processor, Rushes stops and asks (`hardware.missing`, #84):
how long it would take, **Wait**, **Run anyway**, **Stop**. This holds for every row below, games included.

| What happens | What Rushes does | What the person sees |
|---|---|---|
| PC asleep when a run starts | Wakes it (section 10), waits `hardware.remote_cold_start_s` | "Waking Gaming PC…", then the plan |
| PC off or away | Plans without it, or asks the CPU question. Finished stages stay finished | "Gaming PC is not there. Without it: about 2 h 30. Wait / Run anyway" |
| PC sleeps or Wi-Fi drops mid-piece | Another computer with a GPU that runs the same model takes the rest after 15 s. If none, reconnect for 180 s, then the CPU question | "Gaming PC left. Continuing on this computer's GPU" |
| It comes back | Used from the next stage, or goes on with the same stage if nothing else took it | "Gaming PC is back" |
| A game starts | `busy` mid-job (8.5). Another GPU takes over, or wait, or the CPU question | "Gaming PC is being used for a game. Wait until it is free, or carry on here in about 2 h 30?" |
| Studio crashes or loses power | Reservation ends after 60 s; the next run reads finished pieces from the cache | "Continue where it stopped" |
| A hosted project's laptop goes away | The run on the PC goes on to its end; the host renews its reservation | "Finished on Gaming PC" when the laptop is back |
| PC's GPU runs out of memory | Batch halving, then a typed `oom` and the next device | A notice with the cause |
| Different Rushes version | Shown with an update offer, never dropped silently | "Gaming PC has an older Rushes. Update it" |
| Worker disk full | The upload is refused before it starts (`_room`) | The disk and the size needed |
| Clocks differ by hours | Nothing: leases use each machine's monotonic clock; certificates are valid for 20 years from a day before | Nothing |

**Keeping versions equal** (`H16`). A paired studio may send `POST /v1/update {"version": "0.4.1"}`: a version number,
never code or a URL. What happens depends on how the PC got Rushes:

- **Desktop app:** the request only asks the desktop updater to check now. App and engine always update together
  ([docs/desktop.md](../../desktop.md)). The updater checks its own signature.
- **Command line:** the worker fetches that release's engine manifest, checks its signature against the public key
  built into Rushes, and installs exactly the files in the signed lock, beside the old version. It tests the result with
  `devices.check`, switches, and can switch back.

A hash fetched from the server that also has the file proves nothing about who made it; the signature does. Only
released versions, never an older one. It is on by default and can be switched off on the PC. Development builds show
the mismatch and are never updated this way.

## 10. Waking, sleeping and power

- **Wake-on-LAN.** The magic packet is 102 bytes sent by UDP broadcast, in `computers/wol.py`. The hardware address is
  learned at pairing. It becomes the built-in wake hook where `command_waker` is now; `RUSHES_REMOTE_WAKE` still wins.
- Setup says honestly whether waking can work: cable or Wi-Fi (rarely works), adapter setting, sleep type. **Test
  waking** lets the person put the PC to sleep and try.
- **Staying awake** while reserved: `keep_awake` covers Windows. Add `systemd-inhibit --what=sleep:idle` on Linux and
  `caffeinate -i -w <pid>` on macOS. Released with the reservation.
- A PC that Rushes woke may sleep again by its own settings. Rushes never shuts down or sleeps a computer.
- On battery the worker refuses work by default.

## 11. Per system

| | Windows | macOS | Linux |
|---|---|---|---|
| Start at login | The user's registry `Run` entry, through the tray app | `LaunchAgent` | `systemd --user`; `loginctl enable-linger` is shown for machines without a login |
| Firewall | The installer adds one rule: this program, TCP 8792 and UDP 5353, **Private** profile, local subnet. The only step that needs administrator rights | System dialog for incoming connections | Prints the `ufw` or `firewall-cmd` line for the worker and for the studio; never runs `sudo` |
| Network permission | The network must be Private. Setup tests this and shows **Open network settings**; Rushes never changes the network type | Local Network access: `NSLocalNetworkUsageDescription`, `NSBonjourServices` | None |
| GPU runtime | CUDA or DirectML | CoreML | CUDA or ROCm |
| Known trap | Several Pythons share one "allow Python" rule; a private interpreter avoids it ([remote workers](../../remote-workers.md)) | The app must be signed, or the network dialog repeats | Containers and other users do not share the lease folder |
| Not a system service | A service cannot see full-screen games | Same | Same |

The worker listens on private interfaces only, with the checks of `serve/guard.check_bind`, and stops announcing when
Windows marks the network Public.

## 12. Security

**What is protected:** footage, the PC itself, and its owner's control over it. **Not trusted:** any other device on
the network, anyone who can send a web page to either computer, the internet.

| Threat | Rule | Test |
|---|---|---|
| A stranger on the Wi-Fi uses the GPU or reads footage | Client certificate on every route but ping and pair | Each route without one: 401 |
| A stranger keeps the worker busy with connections | 16 connections without a certificate in all, 4 per address, 10 s handshake limit | 200 idle connections: a paired studio still connects |
| Someone in the middle while pairing | SPAKE2; the confirmation covers both certificates | A relay that swaps certificates: pairing fails on both sides |
| Guessing the code | Pairing closes after 5 wrong codes in total or 5 minutes, and opens only by a press on the PC | The 6th try is refused even with the right code; a new code does not reset the count |
| Using up the tries | 3 tries per address; failures shown on the PC | Two addresses: the second can still pair |
| Another web page reads the code or presses Pause | `serve/guard.py` on `#/lend` and its API: token, Host, Origin | Without token, foreign Host, foreign Origin: 401, 421, 403 |
| A fake "Gaming PC" in the list | The list grants nothing; the code comes from the real PC's screen | Two workers with one name are shown apart by id |
| A crafted mDNS packet | The helper is a separate process; its output is checked again; names go through `remote.printable` | Fuzzing; terminal escape codes in names |
| A web page calling the worker | Browsers have no client certificate; no CORS headers | An Origin header with a valid session: refused |
| A studio asks the PC to read other files | A file field takes only a file sent with the request; a model name cannot be a folder; sent media is opened only as a real container (on `main`) | Absolute path, `http:`, `concat:`, `\\host\share`, HLS, DASH and concat lists, as text, as files and in a batch: refused |
| A studio asks for unusual work | Only offered engines, with checked parameters (`_check_params`), and only request types that engine takes; no shell | A `rushes.*` type that is not a request: refused; fuzzing of `decode_value` |
| A studio uses a hosted project to change the PC | Separate settings, data, profiles and root; route allow-list; no plugins, generators or environment keys | Each refused route; a profile with each refused key; the owner's settings file unchanged |
| One paired studio reads another's files | Everything is stored under the certificate that made it | The second studio asks for the first one's hash and job: 404 |
| A crafted media file against the PC's decoders | Decoding happens only in the job's child process, as the normal user, with the allowed formats and a pinned FFmpeg | Fuzzed containers in the media tests |
| Footage left on the PC | Files are deleted when a run ends, 10 minutes after a lost one, and after 7 days for a hosted project | End a run: the folder is empty; lose one: empty after 10 minutes |
| File names reach the PC | A sent file is named `input<ext>` | The take's name is absent from the bytes sent |
| A stolen laptop | Remove it on the PC's page: its certificate, connections, running jobs and files go at once | Remove during a run: the GPU is free within 3 s and the folder is empty |
| An update request used to install bad code | Version number only, signed release manifest, hashed lock, never older than the installed version | A URL, a path, an older version, a changed manifest, a wrong key: refused |
| The hosted service is used to reach home | It can only offer a project; a person presses **Start** in the studio (section 13) | Every message type not on the list is dropped; an offer alone starts nothing |

Sections 4, 5 and this table are the security note for the pull requests that build them. An adversarial review by
people and agents who did not write the code (`H17a`) is a release condition for pairing, hosted projects and the
service connection.

**Privacy.** Footage goes directly between the person's own computers. Discovery, pairing and jobs never touch a Rushes
server. The worker keeps no transcript; its log has job ids, engine names and times only.

## 13. Choosing your own computers from rushes.cloud

On rushes.cloud a person can pick a computer of their own for a run instead of the hosted GPUs (planned):

> **Where should this run?**
> ◉ Rushes Cloud   ○ Gaming PC: RTX 5080, 16 GB, free   ○ This studio's computer: RTX 4070
> On your own computers your footage stays at home. Rushes Cloud never receives it.

A web page cannot safely reach into a home network, and opening a router port is ruled out. So the studio connects
**outwards**, and only small messages pass.

1. In the studio: **Connect to rushes.cloud**, off until pressed (`C2a`). Sign-in uses the device flow of
   [profile-sharing.md](profile-sharing.md) section 9, with its own permission, `compute`. While the studio runs, it
   keeps one outgoing WebSocket.
2. rushes.cloud lists the studio's computers: its own and the ones paired with it. The PC never talks to the service.
3. The person picks a style and a computer and presses **Continue in my studio**. This sends an **offer**: the style's
   id and version, and the chosen computer. Nothing else.
4. The studio shows the offer as a new project with both choices made. The person adds the footage **there** and
   presses **Start**. The desktop app comes to the front; for the browser studio the page links to it.
5. rushes.cloud shows the stage, percent and time left, then "Finished. It is in your studio."

| Direction | Messages, 4 KB at most each; anything else is dropped |
|---|---|
| Studio to service | `hello`: computers with a random id, the name the person gave, GPU, memory, free or busy. `progress`: offer id, state, stage, percent, seconds left |
| Service to studio | `offer`: id, style id and version, computer id. `withdraw`: id |

**What the service sees:** the names and GPUs of the computers, the style chosen, and progress. **What it never sees:**
footage, results, transcripts, file or project names, addresses, keys. The messages have no field for them, and a test
on recorded traffic proves it. The setup screen says both lists in plain words.

**If the service were compromised** it could show false progress and put up to 5 offers in front of the person. It
could not start a run, because only **Start** in the studio does. Either side can disconnect, which ends the socket and
deletes the list.

**The link to the browser studio** is an ordinary link to `http://127.0.0.1:<port>/#/offer/<id>`. The studio's own
cookie signs the person in; without it, the page says to run `rushes`. The service never gets the studio's token, and
`serve/guard.py` keeps refusing requests from other sites, so no new door opens on the local API.

**What it does not do:** take footage on the web page for your own computer, or play the result there. The studio must
be open on one computer at home.

## 14. Risks

| Risk | Sign | Answer |
|---|---|---|
| Discovery fails on some routers or beside a system service | Support reports; tests on Fedora, and on Ubuntu with `ufw` on | The address path is one click away; the lending PC names its own problem |
| Transfer dominates on Wi-Fi | `up_mb_s` below 15 | The estimate includes it; suggest a cable; run the whole project on the PC |
| Game detection is wrong | Pauses during video calls, or no pause | Ignore list, a log of each decision with its reason, manual pause on every system |
| Two lease systems disagree | A GPU shown free but held | One owner per machine: the worker takes `gpu.lock` and checks it on each heartbeat; tested with killed processes |
| Estimates are wrong | Planned and real time differ | Both are recorded per stage; the nightly run fails when the median error passes 30 % |
| `remote.py` and `worker.py` keep growing | Slow reviews | New code goes into `computers/` and `workerd/`, imported lazily, to stay out of stage cache keys |

**Real-hardware matrix** (`H20`): a Linux studio with a Windows NVIDIA worker; a Windows studio with a Linux worker; a Mac
studio with a Windows worker; two workers with different cards; cable and Wi-Fi. Each runs the sample take and a
10-minute take. On the way: sleep, a game in the middle of matte, Wi-Fi drops of 60 s and 170 s, and a second studio
asking 61 s after the first went silent. One run is a laptop with skin, bokeh and export on the PC's GPU, against the
laptop alone. One starts on a clean Windows 11 whose network is set to Public.
