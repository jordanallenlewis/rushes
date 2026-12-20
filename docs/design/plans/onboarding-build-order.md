# Build order: onboarding, home computers and profile sharing

Status: plan. It covers [onboarding.md](onboarding.md), [home-computers.md](home-computers.md) and
[profile-sharing.md](profile-sharing.md). Each package is one pull request with code, tests, docs and a changelog
fragment. Names: `F` foundations, `O` onboarding, `H` home computers, `T` desktop app, `P` profile sharing, `C` the
connection to rushes.cloud. No dates are planned.

## 1. Order

A package can start when everything in its "After" column is merged. **Packages in the same row can be built at the
same time.** Packages already on `main` are left out of the rows.

| Row | Packages |
|---|---|
| 1 | F2, F3, F4, F6, O5, H1a, H18d, T3, P1 |
| 2 | F5, F7, O1, H1, H4, H5b, P2 |
| 3 | O2, O3, O4, O7, O9, H2, P3, P4 |
| 4 | O6, O8, H3, T4, P5, P12 |
| 5 | H5a, H6, H10, H12, T6a, T6b, T6c, P6, C2a |
| 6 | O10, H7, H8a, H9, H15, H16, H19a, P7, P9 |
| 7 | H11, H13, H19b, H19d, P10 |
| 8 | H19c, T5 |
| 9 | H20, C2c |
| 10 | H17a |

**Later:** H8b, H14a, H14b, H18a, H18b, H18c, H19e, P13.

**On `main`:** H0 (#704), H0b (#711), H21 (#709), T0 and T1 (#708; the desktop app is not released).

**Longest chain:** H1a, H1, H2, H3, H6, H19a, H19b, H19c, C2c, H17a. `H1`, `H5b`, `H19a` and `P4` are the largest;
split them when that shows, and keep their tests.

**Files several packages touch.** Merge in this order and keep each change small:

| File | Packages, in order |
|---|---|
| `serve/main.py`, `serve/app.py` | F2, F4, O5, F5, H10, H19a |
| `engines/remote.py`, `worker.py` | H1, H3, H6, H9 |
| `pipeline.py` | H13, H19c |
| `HardwareChoice.svelte` | F3, O1, H10 |
| `schema.py` | P1, H13 |
| `picture/bokeh_torch.py` | H18d only, until later |

**Every package also meets these:** the AGENTS.md rules; `scripts/check-fast.sh`; regenerated reference docs when the
schema, API or CLI changes; both themes and the keyboard for any screen; colours only from the tokens; no new network
contact without its row in SECURITY.md.

## 2. Decided

| Subject | Decision |
|---|---|
| Desktop app | Rust and Tauri 2 around the same `ui/` build ([ADR 0022](../adr/0022-desktop-app-tauri-engine-from-one-commit.md)) |
| Skin, bokeh and export on another computer | The whole project runs there (`H19a` to `H19d`). Single steps only if measured (`H18b`, `H18c`) |
| Palette | One palette file, black and white; colour only for passed, unsure and failed |
| New dependencies | `cryptography` and `spake2` in a new extra `pair`, part of `serve` |
| Finding computers | `mdns-sd` in a helper program. `H1a` decides only how connections are carried |
| A PC while Rushes uses it | Pauses when a game starts; one switch to keep going |
| Updating Rushes on the PC | On, signed releases only, can be switched off on the PC |
| Licence of shared profiles | CC0-1.0. The author is still named |
| The hub | Open API, signed nightly snapshot, no account to browse and download |
| rushes.cloud and your own computers | The page sends an offer, the studio starts it, the service never sees media |
| Plain-HTTP worker with a shared token | Removed in a later release, with a warning from the release that brings pairing |

## 3. Packages

"After" lists only packages not yet on `main`. Issues are those the package closes or is part of.

### Foundations

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| F2 | Remember the setup | | | `studio.json` beside `settings.py`; `GET/PUT /api/setup` with step, answers, finished | Broken, old and unknown content starts at S0 and leaves `settings.toml` untouched; each step survives a restart |
| F3 | UI package boundary | | | Setup screens in `ui/src/setup/`; `SetupClient` through Svelte context instead of `app.client`; versioned package build | The existing `setup.spec.ts` passes unchanged; one contract test runs against the mock and the real server |
| F4 | An install that works | | #44 | Recommended install includes `serve`; the bundled take in the wheel (`spec.example_source`); plain `rushes` opens the studio; port and process id in a private file, so a second start opens the first one's window | `fresh-install.yml`: built wheel, no checkout, no network, bundled take finished on 3 systems; `--json` or no display prints help; a stale file after a crash is replaced |
| F5 | Model downloads in the studio | F2 | #44 | Routes over `models.fetch_core`; list by style and hardware with size and reason; continue after a break; refuse a visitor not on this computer (`_loopback(request)`) | Fake file server: cut connection, wrong hash, full disk, offline; a server bound to the LAN refuses a LAN visitor and serves the person at the computer |
| F6 | One palette | | | The palette file as the only source of `tokens.ts` and `tokens.css`; both themes | Tokens equal the palette file value for value; contrast of every pair in both themes; a check fails on a colour outside the tokens; no flash of the wrong theme |
| F7 | A sample worth watching | F4 | | Choose and pin a 1-minute public-domain clip with speech and its transcript; its `media.toml` in the wheel; measure the run on a 4-core computer without a GPU and write the target of [onboarding.md](onboarding.md) section 1 | Licence source recorded and checked by a second person; hash checked; the finished video passes all gates with two styles; the time is recorded |

### Onboarding

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| O1 | Setup flow, version 2 | F2, F3 | | Steps S0 to S5, progress bar, skip and resume | Unit test per state; end to end: main button only, skip all, leave and return at each step |
| O2 | Style step | O1 | #397 | Cards for the built-ins, file import, four questions from `profile_builder`; the choice replaces `DEFAULT_PROFILE` | A new project uses the chosen style; a bad file names the key; keyboard only |
| O3 | Check step | O1, F5 | | Automatic test, downloads, rows for computers and FFmpeg around `devices.check`; estimates only for measured steps | Each row of the S4 problem table with fakes; no number without a measurement |
| O4 | First video and result | O1, F7 | | S5 and S6: footage checks, plain stage names, hands-off set explicitly, result numbers, note field | Real server: press only the main button and get a video; a failed gate shows its fix; a note re-runs only the stages it touches |
| O5 | Uploads that continue | | #44 | Media uploads in parts with offsets; also used to send a take to another computer (`H19b`) | Kill the connection at 40 %: it continues there and the hash is equal; a 4 GB file with flat memory |
| O6 | Terminal parity | O2, O3 | | `firstrun.STEPS` gets style, check, downloads and sample | The same answers give the same files as the studio; without a terminal nothing is asked |
| O7 | AI step and keys | O1 | #597 | Same-shaped rows, what is sent, test button; contract for a key handed over by the desktop keychain; agent programs wait for #589 | Fake server and programs for each state; a planted key is not found in settings, logs or process arguments |
| O8 | Problems and accessibility | O2, O3, O4, O5, O7 | #44 | Copy details, live regions, focus, 320 px, 200 % text, reduced motion | `axe-core` on every screen and state, both themes; by hand once with NVDA and once with VoiceOver |
| O9 | Previews of the built-ins | F7 | | Render each built-in style on the sample: a poster and a 12 s clip; posters in the wheel, clips fetched by hash | A rebuild gives the same list; the wheel grows by less than 2 MB; a missing clip falls back to the poster |
| O10 | Clean-machine journey | O6, O8, O9, H10, T6a, T6b, T6c | | Run the whole journey on clean Windows, macOS and Linux, from the installers and from the terminal; watch five new users, two of them with a second computer | The default path takes 6 presses or fewer; time recorded; every step where two people stop is fixed |

### Home computers

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| H1a | Transport trial: iroh | | | Answer the four questions of [home-computers.md](home-computers.md) 5.3 with a small program on two computers | A written verdict per question, as an ADR; no packet leaves the local network in a recording |
| H1 | Identity and encryption | H1a | | Key and certificate per computer; TLS on both sides in `make_server` and `Client`; everything stored under the certificate that made it; limits before the certificate is shown; `input<ext>` on the wire; new extra `pair` in `serve` and the desktop environment | Every route without a certificate: 401; 200 stalled connections block nobody; a second studio cannot get the first one's file by hash; the take name is absent from the bytes sent; a plain `rushes[serve]` install can pair |
| H2 | Pairing | H1 | | SPAKE2 with a 6-digit code, confirmation over both certificates; closes after 5 wrong codes in total or 5 minutes, 3 tries per address; removal from either side ends jobs, connections and files | Wrong code, 6th try with the right code, expired code, a relay that swaps certificates: refused on both sides; removal during a run frees the GPU within 3 s |
| H3 | Several computers | H2 | | `computers.toml`; `wrap` asks the pool; environment variables still work; lanes by id | Two loopback workers with one GPU name stay apart; one dead worker costs one timeout; `test_remote.py` passes |
| H4 | Discovery | H1a | | `rushes-discover` with `mdns-sd`, in the desktop app and as a wheel; address field; firewall and network tests on both sides | Found by `avahi-browse` and finds an Avahi service; works beside Avahi, Bonjour and Windows; Fedora, and Ubuntu with `ufw` on, as studio and as worker; off means silent; broken helper output is refused |
| H5a | Worker command | H3, H5b | | `rushes worker setup, start, stop, status, pair, remove, pause`; start at login on 3 systems; names a Public network or a closed firewall; on Windows the docs name the desktop app only | CI on 3 systems: set up, login entry present, start; removing leaves nothing behind; a Public network is named with its button |
| H5b | GPU environment builder | F4 | | Private environment from a pinned lock per platform and GPU type, PyTorch included; each lock names its allowed package indexes; locks signed with the release | Every lock resolves nightly; one ONNX Runtime in each; PyTorch sees the GPU on Windows and Linux; a file from another index or with another hash is refused; a broken download goes back to the old one |
| H6 | Reservations | H3 | #595 | Routes and times of 8.2; the worker takes `gpu.lock` and checks it on each heartbeat; files kept 10 minutes after a lost run, deleted at once after a finished one | Two studios, one device: the second waits; the first goes silent, the second asks at 61 s and gets the GPU only after the old GPU process has exited; drops of 60 s and 170 s go on without a second upload; a deleted lock file is reported as lost; a local run on the PC sees it busy; cache keys equal |
| H7 | Lender's limits | H5a, H6 | | `worker.toml`: hours, memory, cores, power, idle; enforced by the worker | Fake clock and battery; the studio cannot change a limit; memory stays under it in `worker_vram_smoke.py` |
| H8a | Game detection, Windows | H6 | | GPU Engine counters, full-screen state, ignore list, reason log; on by default | Recorded counter traces of a game, a browser and a video call; one real game by hand |
| H9 | Stop in the middle | H6 | | Cancel, wait 2 s, end the GPU child; `busy` with a reason to the studio | GPU memory back within 3 s on a real card; finished pieces kept; no orphan process |
| H10 | Find and connect in the studio | O1, H3, H4 | | Rows, code field and address field; `/api/computers/*` | Two loopback workers: listed, wrong code, paired, removed; keyboard only; refused for a visitor from the LAN |
| H11 | Page on the lending PC | F3, H7, H9 | | `#/lend`: who, since when, memory, limits, Pause, Give it back, pairing code; behind `serve/guard.py` | Pause during a job frees the GPU; computer names only, no project; without token, foreign Host, foreign Origin: refused; both themes |
| H12 | Measured speeds | H3 | | `bench.py` at pairing, network test, moving average after each job, new `health()` fields; fills the estimates of S1 and S4 | An older studio ignores the fields; a changed driver version triggers a new measurement |
| H13 | Earliest finish and your choice | H9, H12 | #93, #56, #84 | New rule in `pipeline.placement`; `hardware.place`; live selects; reasons in `schedule.json`; a computer that leaves is replaced by one that runs the same model; with only the processor left, ask | Made-up machines with known best answers; a choice moves the stage on a fake worker; kill, sleep and game with only a processor left: the question appears and nothing runs before the answer; cache keys equal |
| H15 | Wake and stay awake | H5a, H10 | | Wake-on-LAN, `systemd-inhibit`, `caffeinate`, test button | Packet bytes; inhibitor gone after a killed run; one real PC woken by cable |
| H16 | Equal versions | H5a, H5b | | `POST /v1/update`. Desktop install: ask the desktop updater to check now. Command line: signed release manifest and lock, beside the old version, switch back on failure | Address, path, older version, changed manifest and wrong key refused; a failed check returns to the old version; on a desktop install the engine never changes without the app |
| H17a | Security review and guide | H11, H15, H16, H19d, C2c | | Adversarial review by people and agents who did not write the code: pairing, transport, local page, hosted projects, the connection to rushes.cloud; fuzz `decode_value`; the worker guide matches the code | Every row of the security table in [home-computers.md](home-computers.md) 12 has a named test; no open high finding |
| H18d | GPU path for depth bokeh and face sharpening | | #318 | Frame work for pieces with a depth map or `bokeh.face_sharpen` through PyTorch, as the static-plate path does | Same picture as the NumPy path within one 8-bit code; subject untouched outside the face ellipse; frames per second recorded on a real card; falls back when GPU memory is short |
| H19a | A separate project host on the PC | H2, H6 | | `rushes serve` for one paired studio with its own settings, data, profile folder and root; route allow-list; profile files copied by hash; the laptop's studio passes requests on | Each refused route; the PC owner's settings and profiles unchanged after a run; a second studio cannot see it; a profile with a logo, a colour table and a music folder renders as on the laptop; `plugins`, `generate` and `publish` keys refused by name |
| H19b | Take there, results home | H19a, O5 | | Upload the take once, fetch `out/` and the review files, deletion rules of 7.4; skin, bokeh and export on the PC's GPU | Cut the cable during upload, run and download: each goes on; the PC folder is empty after Done; stage records name the PC's GPU for matte, skin, bokeh and its encoder for export |
| H19c | Offer the faster way | H19b, H13 | | Compare the mixed plan and the whole project; ask the first time; choose by hand at any time | Planned and real time differ by under 30 % on the matrix |
| H19d | AI through the laptop | H19a | | The host sends text requests back through the paired connection; the laptop calls its own service with its own key; until then AI is off on a hosted project and the page says so | The key is absent from the PC's disk, the host's environment and the traffic; laptop away: the step is skipped with a notice |
| H20 | Real hardware matrix | H8a, H15, H18d, H19c, H19d, T5, T6a, T6b, T6c | | The matrix of [home-computers.md](home-computers.md) 14 | A sheet per pair: a 10-minute take on a laptop with skin, bokeh and export on the PC's GPU, against the laptop alone; clean Windows 11 on a Public network; drops of 60 s and 170 s; a game during matte |

Later:

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| H8b | Game detection, Linux and macOS | H6 | | `nvidia-smi pmon`, `fdinfo`; macOS full-screen and idle only | Recorded traces; a missing tool means "unknown", never "free" |
| H14a | Shared matte queue | H13 | | Pieces of one stage taken by any computer that runs the same model and precision | Fake speeds 3:1 give pieces near 3:1; the seam check passes at every join |
| H14b | Queue when one leaves | H14a | | Its pieces go to the others after 15 s; it rejoins at the next piece | Kill, unplug, sleep and full disk during matte: at most one piece per computer repeated |
| H18a | Depth from small pictures | | | Send proxies instead of the whole file in `DepthReq` | Upload at least 10x smaller; depth difference within a set tolerance on 3 clips |
| H18b | Skin as a worker step | H13 | | Only if `H20` shows a case where it beats the whole project: the torch part of `stages/skin.py` behind the engine interface | Local result identical; remote within one 8-bit code; faster end to end than `H19` on that case |
| H18c | Bokeh as a worker step | H18b, H18d | #147 | On the same condition as `H18b` | As `H18b`, plus the existing bokeh tests |
| H19e | Every stage home | H19b | | Copy each finished stage to the laptop, so a half-done run can go on there | Switch the PC off in the middle: the laptop goes on from the last finished stage |

### Desktop app

`T0` (`rushes serve --supervised`) and `T1` (the app) are on `main` (#708, not released). See
[docs/desktop.md](../../desktop.md).

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| T3 | Managed FFmpeg | | | A pinned separate FFmpeg build with libass per system, recorded in `components/registry.yaml`, instead of asking for winget or Homebrew | Hash checked; licence text shipped; captions render; a good installed FFmpeg is preferred |
| T4 | Keys, files, notices | O7 | | Keychain, files used in place, start at sign-in, coming forward for an offer from rushes.cloud | The key is only in the keychain; a moved file gives a clear message; native commands limited to the app page |
| T5 | Tray and lending role | H11 | | Tray with status, Pause, Open, Quit; role choice on first start | The tray follows the worker state within 2 s; Quit releases the reservation |
| T6a | Windows installer | T3, T4, H5b | | Signed installer with the firewall rule and the updater | Clean Windows 11: install without a warning, update, remove; the rule is Private only; a changed update file is refused |
| T6b | macOS app | T3, T4, H5b | | Signed and notarized app with the local network texts and the updater | Clean macOS 15: no warning; discovery works after the permission dialog |
| T6c | Linux packages | T3, T4, H5b | | AppImage and `.deb` | Clean Ubuntu and Fedora; every output format plays, or the browser opens instead |

### Profile sharing

The hub implements the API that `P4` describes. Packages that talk to it need it running for their end-to-end tests;
their unit tests use a fake hub.

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| P1 | Shareable file | | #396 | Every schema key in a class, own minimum and maximum for each shared number, `[share]` in `schema.TOP`, export, checks, limits, coupled checks; CC0-1.0 | An unclassified key or a number without limits fails; random profiles over every key: only shared keys survive; `picture.eq` with anything but `name=number` refused; the built-ins make the round trip; fuzzed `share.read` |
| P2 | Import and lock | P1 | #50 | `*.lock.json`; `hub:` in `profiles.find` and `_find_extends` before the path check; the `handle--slug` name; schema version and migrate | A changed built-in is detected, `cut.fillers` included; "as it was made" gives equal effective values; two styles at version 4 get two run folders; `hub:` works with `RUSHES_AGENT_GUARD=1`; a run opens no socket |
| P3 | History and restore | P2 | #396 | `.history/` snapshots in every write path; history, diff, restore | Each writer leaves one entry; a restore is itself an entry |
| P4 | Hub API | P2 | | `docs/reference/hub-api.yaml`; contract tests the client and the hub both run | The contract tests pass against a fake hub; client and hub refuse the same 200 bad files |
| P5 | Client and sign-in | P4 | | Device flow with separate permissions (`hub`, `compute`) and the confirmation page; `rushes profile get, try, update, fork, publish, remove` | Fake hub; a `hub` token opens nothing else; the page names what is approved, place and time; refused in agent sessions; switched off means no request |
| P6 | Styles pages | O2, P5 | #397 | Browse, one style, share; **See shared styles** in the setup and New project | Mock hub full, empty and down; script tags shown as text; both themes; keyboard |
| P7 | Ratings, likes, replies | P6 | | Stars, aspects, two texts, order, "used it" opt-in, a report button on every text | Score formula table; no self-rating; one per person; option groups by keyboard |
| P9 | Send a suggestion | P6 | | Rows with reasons from changed settings | A key outside the list or the limits refused; the author's fixed keys respected; base version kept |
| P10 | Review a suggestion | P9 | | Before and after when the author asks; accept by row; a new version with credit | Property test: accepted rows and nothing else change; moved-on rows ask again |
| P12 | Signed snapshot | P4, H1 | | Read the nightly file and its signed index (date, block list), two public keys, fallback when the hub is down | Hub off: browse and get work; a changed file, an older index and a wrong key refused; key change; a blocked version warns on update |
| P13 | Colour tables (later) | P10 | | `.cube` files rebuilt from their numbers | Fuzzed parser; comments gone; colour difference under one 8-bit code |

### The connection to rushes.cloud

| Id | Title | After | Issues | Build | Acceptance |
|---|---|---|---|---|---|
| C2a | Connect the studio to rushes.cloud | H3, P5 | | One outgoing WebSocket, off until pressed; the four messages of [home-computers.md](home-computers.md) 13; an offer becomes a new project that waits for footage and **Start** | Fake relay: any other message is dropped; an offer starts nothing; recorded traffic holds no file name, take name, path or address; off means no connection |
| C2c | Choose your own computer on rushes.cloud | C2a, H13, H19c, P6 | | **Where should this run?** with the person's computers; **Continue in my studio**; progress | End to end: choose the PC on the page, add footage in the studio, the run uses that PC, the page shows Finished; studio off, PC asleep and disconnect each have their sentence; desktop app and browser studio |

## 4. Existing issues

| Issue | What happens |
|---|---|
| #681 | Merged. Reservations build on its run ids and `lease.close_run` |
| #44 | Closed by O8, with F4, F5 and O5 |
| #56, #84, #93 | Closed by H13 |
| #147 | H18c, later. Its aim, bokeh on the other computer's GPU, is met by H19b |
| #318 | H18d builds on its GPU path |
| #595 | The local half is `lease.py`; the worker half is H6 |
| #597 | O7; agent programs stay with #589 |
| #50, #396 | P2 and P3 |
| #397 | Style pages are O2 and P6. The style editor itself stays open |
| #388, #391 to #395 | Stay open. #395 adds `llm.seed` and `style.lock`; they get a class in `share.py` like every key |

## 5. Risks of the plan

| Risk | Early sign | Answer |
|---|---|---|
| Pairing has a design error | Found late | Reviewers read the design in [home-computers.md](home-computers.md) before `H1` is written |
| CI cannot test GPUs, sleep or games | Green CI, broken PC | Fakes and recorded traces in CI; the real matrix (`H20`) before each release. H8a, H9, H15 and H18d each need one real PC |
| Shared profiles arrive before reporting works | P7 without its report button | Publishing and rating stay behind a setting until reporting and the block list work |

## 6. Not checked

- **Licences** of `spake2`, `mdns-sd`, iroh and `axe-core` are from this design's review, not from `components/registry.yaml`.
  The package that adds one records it in `pyproject.toml` or the registry, and `scripts/licence_check.py` must pass.
- **Speeds** in [home-computers.md](home-computers.md) 2 and 7 use the DESIGN.md budgets. Nothing was measured for this
  design, and nothing was tried on a real second computer.
- **PyTorch on Windows:** that the PyPI build is for the processor only is concluded from its size. `H5b` tests it.
- Read the live issue before closing one.
