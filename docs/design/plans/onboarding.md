# Onboarding: from install to a finished first video

Status: design, not built unless a line says so. Work packages `F*`, `O*` and `T*` are listed with their dependencies
and checks in [onboarding-build-order.md](onboarding-build-order.md). Other computers: [home-computers.md](home-computers.md).
Styles: [profile-sharing.md](profile-sharing.md).

## 1. Goal

A person installs Rushes, opens it, and ends with a finished video they like. They read no documentation and open no
terminal after the install.

| Measure | Target | How it is checked |
|---|---|---|
| Decisions needed before the first video | 0: every step has a working default | An end-to-end test that only presses the main button |
| Setup start to finished sample, CPU only | Set by `F7`: the measured time on a 4-core computer without a GPU, plus 20 % | Timed in CI. The 120 s budget in [DESIGN.md](../DESIGN.md) section 13 is for the bundled 51 s, 640x360 test take, not for a 1080p minute |
| Terminal steps after install | 0 | A person on a clean machine of each system |
| Setup left and reopened | Same step, same answers | A test for each step |

Words in the UI: "style" for a profile, "computer" for a worker, "power" for compute. The CLI and files keep the
technical words.

## 2. What exists

The guided setup is built and this design extends it.

| Piece | Where |
|---|---|
| Setup view, four steps (`SETUP_STEPS`: hardware, AI, check, footage) | `ui/src/views/Setup.svelte` |
| Hardware and AI rows | `HardwareChoice.svelte`, `AiChoice.svelte` |
| Routes | `/api/setup`, `/api/hardware`, `/api/ai/*`, `/api/setup/check` in `serve/app.py` |
| Terminal setup | `firstrun.py` (`firstrun.STEPS`) |
| Device report and check | `devices.report`, `devices.check` |
| Engine started by an app | `rushes serve --supervised` with a JSON ready line (`url`, `token`, `api`, `api_min`, `version`) |
| Desktop app, not released | `desktop/` ([docs/desktop.md](../../desktop.md), [ADR 0022](../adr/0022-desktop-app-tauri-engine-from-one-commit.md)) |
| Theme follows the system | `ui/src/lib/theme.svelte.ts` |

The last three are on `main`.

What this design adds, all planned:

| Addition | Package |
|---|---|
| The recommended install includes the studio (`serve` extra); plain `rushes` opens it | `F4` |
| The small sample take ships in the wheel (0.9 MB, CC0); a real 1-minute public-domain clip is fetched by hash | `F4`, `F7` |
| Model downloads in the studio, with progress | `F5` |
| A style step; the chosen style is the default for new projects instead of `serve/app.DEFAULT_PROFILE` | `O2` |
| Finding and pairing other computers | `H4`, `H10` |
| API keys kept in the system keychain by the desktop app | `O7`, `T4` |
| Setup progress remembered halfway, in a small state file | `F2` |
| FFmpeg managed by the desktop app | `T3` |

## 3. The journey

Seven screens. The progress bar shows five names: **Computers, AI, Style, Check, First video**. The first and last
screens sit outside the bar. **Skip the setup** is on every screen.

### S0. Welcome

> **Let's get you to your first video.** Rushes looks at this computer, you choose a style, and it edits. Nothing is
> uploaded.   [ Start ]   [ Skip the setup ]

- Detection starts while this screen shows, so S1 is ready: `devices.report`, `agent.detect.agents`, `llm.detect_local`.
- After a setup left halfway: "Welcome back. You stopped at Style." [ Continue ]
- A small second row: **Lend this computer's power to another one**. It opens the worker setup
  ([home-computers.md](home-computers.md) section 3).
- Nothing can fail here. Detection problems show in S1.

### S1. Computers

> **Where should Rushes work?**
> ☑ This computer: RTX 4070, 12 GB. Runs the models and the video export.
> ☑ Gaming PC: RTX 5080, 16 GB. Found on your network. [ Connect ]
> This computer's processor: 16 cores. Always used.

This extends `HardwareChoice.svelte`. Its rows, the reserve choice and the list of other programs on the GPU stay.

- Found computers appear by themselves in a live region. **Connect** opens the code field in the row, then a 1-minute
  speed test that can run in the background.
- **Have another computer?** is always there, folded when one was found: three lines on installing Rushes there,
  **Look again**, **Type its address**.
- With several choices, one sentence says what they mean: "With Gaming PC, a 10-minute video takes about N minutes.
  Without it, about M." The numbers come from measured speeds (`H12`). Until then the sentence has no number, as
  `estimateText` does now.
- Default: every device found on this computer is used. Another computer is never used without pairing.
- Remembered: `hardware.*` in `settings.toml` (as now), pairings in `computers.toml`.

| Problem | What the screen says | Way out |
|---|---|---|
| No GPU | "Rushes will run its models on the processor. It takes longer." | Continue, or add a computer |
| GPU found, no runtime for it | "Your GPU needs one download (about N MB) before Rushes can use it." | [ Get it ] in the desktop app; the exact command elsewhere |
| Device node not readable (Linux) | The existing `device_hints` text and command | Copy button, **Look again** |
| Wrong code | "That code did not match. Look at Gaming PC for the current one. 2 tries left." | The field keeps focus |
| Versions differ | "Gaming PC has Rushes 0.3.1, this computer 0.4.0." | [ Update Gaming PC ] |
| Nothing found | "No other computer running Rushes was found." | **Type its address**, and the reasons list of [home-computers.md](home-computers.md) 4.2 |

### S2. AI

> **Want help from an AI model?** Rushes edits without one. A model can suggest titles, chapters and cuts. Rushes checks
> every suggestion.
> ◉ On this computer: Ollama, qwen3 (found)   ○ A service you pay for   ○ No AI

This keeps `AiChoice.svelte` and the table `serve/ai.PROVIDERS`. Order: local first, then services, then none. All rows
are the same size.

- **Local.** Found: one press. Not found: "None is running", with a link to the local model page. Rushes never starts a
  download of a general language model.
- **Services.** Each row says what it would receive ("text only"). In the desktop app the key is pasted once and kept in
  the system keychain (planned, `T4`). The app passes it to the engine in the environment variable that
  `llm.api_key_env` names, so `settings.toml` still holds only the name. In the browser studio the row names the
  variable to set, as now.
- **Agent programs you already have** (from `agent/detect.KNOWN`) are listed with their sign-in state. Rushes never
  reads their login. They become selectable when #589 allows it. Until then the row says "Found. Use it from its own
  window", with the one command to connect.
- **Test** makes one small request and shows the answer (`serve/ai.test`).
- Default: local if found, otherwise none. Remembered: `llm.*` in `settings.toml`.
- Errors: key refused, no credit, wrong model name, service unreachable. Each has its own sentence, and **Continue
  without AI** is always there.

### S3. Style

> **How should your videos look?** Pick one to start. You can change everything later.
> [ Talking head ] [ Screen tutorial ] [ Vlog ] [ Podcast ] [ Short ] …   [ See shared styles ]

- The built-in styles as cards: poster, name, one line. The preview plays on hover, focus or press.
- **See shared styles** loads the hub. Nothing is contacted before that press.
- **Use a file** takes a `.rushes-profile.toml` ([profile-sharing.md](profile-sharing.md)).
- **Make my own** opens the existing `profile_builder` questions, cut to four here: pacing, caption style, accent
  colour, font. The rest are under **More choices**.
- **I have a video in my style**: pick your own finished video and get measured suggestions
  (`profile_builder.suggest_from_reference`, more with #393). The video stays on this computer.
- Default: Talking head. Remembered: the default style in `studio.json`. A style made or fetched here is an ordinary
  profile in `~/.config/rushes/profiles/`.
- Errors: hub unreachable: "Cannot reach the shared styles now. The built-in ones work." File refused: the first
  problem in words, with its key. Nothing is saved.

### S4. Check

> **Ready?** A short test of what you chose.
> ✓ Models on RTX 4070: 3 ms   ✓ Export: 9x real time   ✓ Gaming PC: ready   ✓ AI: answered in 1.2 s
> ↓ Speech and face models: 400 MB, 1 min left   [ Continue ]

- The test runs by itself when the screen opens. `devices.check` stays, with a row added for each paired computer and
  for FFmpeg.
- **Downloads** are listed with size, purpose and source before they start. They follow the style and the hardware,
  not "everything": a style without background removal does not fetch BiRefNet. They go on in the background. The next
  screen works with the sample meanwhile, because the sample carries its own transcript.
- **Estimate** for a 10-minute video, per heavy step, with the computer that will do it. Measured numbers only.
  `devices.check` measures the export speed now; the other steps follow with `H12`. A step without a measurement says
  "not measured yet".
- Skip: the downloads happen before the first run that needs them, with a progress bar there.

| Problem | What happens |
|---|---|
| No space | Says how much is missing and where; offers another folder (`RUSHES_MODELS`) |
| Download stops | Continues where it stopped; three tries, then **Try again**. A file with a wrong hash is deleted and named |
| Offline | "You are offline. The sample works. Your own footage needs 400 MB once." |
| A test fails | That row says what failed and what Rushes does instead; the other rows stand |
| Over 2 minutes | "Still testing", with **Continue without waiting** |

### S5. First video

> **Make your first video**
> [ Add my footage ]   drop files here
> [ Use the sample ]   1 minute of public-domain footage, 40 MB

- Two equal choices. Length, size and time come from the real file and the measured speed.
- **The sample** is one minute of 1080p public-domain footage of a person speaking, with its transcript. It is fetched by
  hash with the code of `examples.py` when the person presses the button. `F7` picks and pins the clip. Offline, the
  small bundled take stands in and says it is a test picture.
- **Own footage** goes straight to the second step of `NewProject.svelte`, with a suggested name and the chosen style:
  drop, then **Start**. A folder works too. In the desktop app a file can be used where it is, without a copy.
- **A first look** after adding: length, size, sound found, the estimate. Problems are named before the run: no sound
  track, a very short or silent file, HDR, a changing frame rate.
- The run screen is the existing one, with two additions for a first run: one plain sentence per stage, and the device
  name ("Finding your words, on Gaming PC").
- A first run is started **hands-off**, so it ends with a video. The setup sets this level explicitly; it does not rely
  on a stored or default level. The autonomy dial is introduced on the next screen.

### S6. Your first video

> **Here it is.** 1:52, from 3:40 of footage. 14 pauses and 6 fillers removed.
> [ Play ]  [ Open the folder ]   **Want something different?** "fewer cuts", "bigger captions" …

- The player, three numbers on what Rushes did, and the note field (`rushes.notes`). A change re-runs only the stages
  it touches.
- Then three suggestions, not a tour: **Edit my own footage** (after the sample), **Save this look as my style**,
  **Connect another computer** (if none is).
- If the run failed: the failed check by name and the step that fixes it, as `FinalCheck.svelte` does now, and **Try
  the sample**, to tell a setup problem from a footage problem.

## 4. Two ways to open it

The same screens, in the same order, from the same components.

| | Browser studio (`rushes`) | Desktop app |
|---|---|---|
| Before S0 | Install in a terminal, then `rushes` opens the browser | Download and open. The app installs the engine, and FFmpeg once `T3` is in |
| S0 | As above | Adds "Start Rushes when I sign in" (off) |
| S2 AI | Keys from the environment | Keys in the keychain (`T4`) |
| S5 Footage | Copied or uploaded into the projects folder | Used where it is; folders can be watched |
| S6 Result | Open the folder | Plus a system notification |
| Can lend power | Yes, `rushes worker setup` (on Windows: the desktop app) | Yes, with a tray icon (`T5`) |

**Browser studio start (planned, `F4`).** `rushes` with no arguments, in a terminal with a display, starts
`serve --open` on a fixed projects folder, `<Videos>/Rushes`, made after asking once. With no display, or with `--json`,
it prints the help, as scripts expect. A second start opens the window already running. The server writes its port and
process id to `<user data>/serve/<root hash>.json` (mode 0600). The second start checks that the process is alive and
answers with the saved token. A stale file is replaced. The token file alone is not enough, because it holds no port.

**Desktop app.** A thin Tauri 2 app around the page that `rushes serve` serves. It is on `main` and not yet released.
It has no copy of the studio and no editing logic: the same `ui/` build ships in the engine's wheel, the wheel ships in
the app, and both update together. How it installs, starts, updates and is signed is in
[docs/desktop.md](../../desktop.md). This design adds to it:

- Managed FFmpeg with libass from a pinned build named in `components/registry.yaml` (`T3`). It is GPL and is only ever
  started as a program (AGENTS.md rule 2). A good FFmpeg already installed is used instead.
- A GPU environment chosen by the hardware found (`H5b`).
- Keychain, files used in place, a finished notice, start at sign-in (`T4`), the tray and the lending role (`T5`).
- Installers for each system (`T6a` to `T6c`). An installer is published only signed, and on macOS notarized, so the
  system shows no warning.

## 5. Shared code

| Layer | Where |
|---|---|
| Colours, type, spacing, icons, buttons | `ui/src/lib/tokens.ts`, exported as `tokens.css` |
| Steps, texts, rules (pure, unit tested) | `ui/src/lib/setup.ts` (planned) |
| Screens S0 to S6, hardware and AI rows, style cards, footage drop | `ui/src/setup/` (planned, `F3`) |
| Styles pages | `ui/src/styles/` (planned, [profile-sharing.md](profile-sharing.md) section 12) |
| Engine API | `rushes serve` |

Today the components call a global (`app.client`). They get a small interface instead, `SetupClient`, through Svelte
context. Its methods: hardware, find, pair, ai, styles, check, download, footage, done. `rushes serve` implements it.
A backend that lacks an ability hides that screen, as the capabilities in `serve/spec.py` do now. `F3` also builds the screens as a
versioned package, so another host of the same screens can pin a release.

New routes in `rushes serve`, each with its entry in `docs/reference/serve-api.yaml`:

```text
GET/PUT /api/setup                state: step, answers, finished
GET     /api/models               list with size and reason      POST /api/models/fetch   progress as events
GET     /api/computers            POST /api/computers/find | pair | test | wake          DELETE /api/computers/{id}
GET     /api/styles               POST /api/styles/get | import | export
```

All keep the token, Host and Origin checks of `serve/guard.py`. A visitor from another device on the LAN is refused on
the routes that pair, fetch or install: those are for the person at the computer. The test is the visitor's address,
`_loopback(request)` in `serve/app.py`, as the open-folder route does. It is not `is_lan`, which looks at the address
the server listens on.

**The terminal keeps parity** (`O6`): `rushes setup` gets the same steps, texts and skips.

## 6. What is remembered

| What | Where | Leaves this computer? |
|---|---|---|
| Hardware and AI choices | `~/.config/rushes/settings.toml` (exists) | No |
| Setup step, default style, projects folder, hints already shown | `~/.config/rushes/studio.json` (new, `F2`) | No |
| Paired computers, keys | `<user data>/computers.toml`, `<user data>/identity/` (mode 0600) | No |
| Light or dark | The browser's storage; `studio.json` for the desktop app, whose port changes at every start | No |
| API keys | System keychain (desktop app), environment (others) | No |
| Styles you made | `~/.config/rushes/profiles/` | Only if you share one |

`studio.json` is a separate file because `settings.SECTIONS` allows only `[hardware]` and `[llm]`, and every key there
is a profile key. People who already have `settings.toml` do not see the setup again. They get one dismissible line
about styles and other computers. **Run the setup again** in Settings starts with the current answers.

A broken, old or unknown `studio.json` starts the setup at S0 and leaves `settings.toml` untouched.

## 7. Rules for problems

1. Say what happened, what Rushes does instead, and one thing to press. Every `RushesError` has a `fix`. The setup shows
   it as a button where the studio can do it, and as a command with a copy button where it cannot.
2. One failed part never blocks the next step.
3. A failure undoes nothing, and everything can be repeated.
4. Never quietly slow. If a chosen device is missing and only the processor is left, ask first (`hardware.missing`,
   #84).
5. **Copy details** gives a report without names, paths or keys, to paste into an issue. It reuses `secrets.SECRETS` and
   `remote.redact_url`. Rushes sends nothing by itself.

## 8. Accessibility

Target: WCAG 2.2 AA, checked by `axe-core` (MPL-2.0, tests only) in Playwright, for every screen and state, in both
themes.

- **Keyboard:** everything works with Tab, arrows, Enter and Esc. Focus moves to the heading of each step.
- **Screen reader:** found computers, download progress (every 10 %, not every second) and test results are in polite
  live regions. Steps use `aria-current`, as now.
- **Pairing code:** one input with `inputmode="numeric"` and `autocomplete="one-time-code"`. It can be pasted, gives at
  least 2 minutes, and is read digit by digit on the lending computer's page.
- **Not only colour:** every state has an icon and a word. With reduced motion, previews play only on request.
- **Size:** touch targets of 44 px; text up to 200 % without loss at 320 px width.
- **Language:** short sentences, no jargon, all texts in one file, so a translation can follow.

## 9. One palette, light and dark

Rushes has one palette, black and white, in a dark and a light theme. Colour carries meaning only: `success`,
`warning` and `danger` for passed, unsure and failed, and `danger` for the playhead. There is no brand accent. The main
button, the current step and links use `text`.

- **One source** (planned, `F6`): a palette file in the repository with the only colour names: `bg`, `surface`,
  `raised`, `hover`, `line`, `lineStrong`, `faint`, `muted`, `text`, `success`, `warning`, `danger`, each for `dark` and
  `light`. `tokens.ts` and `tokens.css` are generated from it. A check fails on a colour written anywhere else.
- **First start follows the system**, and the choice (System, Dark, Light) is remembered. This part is on `main`.
- **Contrast** is tested for every pair in use, in both themes: 4.5 for text, 3 for controls and their outlines.

## 10. Tests

- **Unit:** `setup.ts` for each state; a broken state file.
- **End to end** (`ui/tests/e2e/setup.spec.ts` grows; mock server): main button only; skip everything; choose
  everything; leave and return at each step; each row of the problem tables; keyboard only; both themes; 320 px.
- **Real server:** a clean home folder, the built wheel, no network: the bundled take finishes.
- **Clean machines:** `fresh-install.yml` grows to run the journey on Windows, macOS and Linux.
- **People:** five people who have never used Rushes, two of them with a second computer. Watch, do not help. A step
  where two people stop is a defect.

## 11. Risks

| Risk | Answer | Test |
|---|---|---|
| The first download feels long | The sample works without it; size shown first; downloads follow the style | Time to first video on a 50 Mbit/s line |
| Too many steps | Defaults, skip on every screen, five names in the bar | Presses on the default path: 6 or fewer |
| GPU runtimes break on some machines | Each is tested in its own process before it is chosen (`_measure_model`) | The matrix of `H20` |
| Web views differ (WebKitGTK on Linux plays fewer video formats) | Check playback per system; fall back to the browser | `T6c` |
| The two ways to open it drift apart | One `ui/` build, in the wheel and so in the app | `tests/test_desktop_sync.py` (exists) |
