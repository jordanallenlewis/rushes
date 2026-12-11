# Roadmap to 1.0

Rushes 1.0 is defined by what it can do and how well it does it, not by a date. Each milestone lists what it adds,
its checks and its polish bar. Status words: shipped (✓), **next**,
planned, later. The full task plan is in [docs/design/PLAN.md](docs/design/PLAN.md); released changes are in
[CHANGELOG.md](CHANGELOG.md); issues for each milestone are in
[GitHub milestones](https://github.com/jordanallenlewis/rushes/milestones).

Rushes is pre-alpha. Until 1.0, any minor release may change the CLI, profiles or output layout, and the changelog
says how to migrate. **North star:** the AI does the busy work and the heavy lifting; you steer as much or as little as you like, from
handing it the whole run to placing every cut, and you can edit anything directly. Everything stays local-first,
open source and gated by deterministic QA checks.

## 0.3: Finish the first formats (**next**)

Talking head, screen tutorial and the review loop work end to end, everywhere we claim support.

**Shipped**
- ✓ Full pipeline from ingest to render, QA, package and thumbnails; private-by-default YouTube upload
- ✓ Stage graph with CPU, GPU and remote-worker lanes; `rushes doctor`, `rushes bench`, model store with hashes
- ✓ Picture stages, voice chain, pacing, emphasis captions, presenter appearances, soundscape, chapter strip
- ✓ Review loop and the web studio with the agent pane (`rushes serve`); reproducible examples; PyPI and container
  release workflow

**Left:** open PRs #13 and #39, CLI polish (#16, #17, #25), the FFmpeg 9.1 AAC hang on macOS and Windows (#11), docs
index gaps (#18, #29).

**Done when**
- the 0.3.0 tag is published to PyPI and the container registry from the release workflow
- the sample take and the public NASA example reproduce with no drift
- no open bug labelled `bug` against talking-head or screen-tutorial

**Polish bar:** every error has a `kind` and a `fix` sentence; the README demo is reproducible from the repository.

## 0.4: Steer the edit (planned)

The web studio becomes the place you direct the edit, without touching the CLI.

- Conversation or notes per take that re-run only the affected stages (#40)
- Live checklist with real figures (#41); result cards per turn (#42); version history with compare and revert (#43)
- Add media in the browser and a guided first run (#44)
- Compute you can see and choose: the studio shows the device per heavy stage (local GPU, remote GPU worker or CPU)
  and lets you pick or override it; `rushes doctor` and a setup guide add a remote worker (#56)
- Autonomy level as a CLI flag and profile key that matches the UI dial

**Done when**
- a scripted browser test goes from drop files to signed-off render using only the studio
- steering a note re-runs only the stages named in the review pack (test on the sample take)
- reverting to a version restores byte-identical outputs (test)
- the CLI can do everything the studio does (contract test lists any gap)
- the studio shows the device for every heavy stage, and an override changes where that stage runs (test with a
  fake worker); `rushes doctor` guides adding a worker; a how-to documents local, remote and CPU-only setups

**Polish bar:** keyboard reachable; empty, loading and error states everywhere; dark and light themes; phone-width
layout; every action undoable or confirmed; no number shown that did not come from an event.

## 0.5: Edit anything (planned)

You are in the driver's seat, from hands-off to hands-on: every AI decision is an editable object on a timeline, as in
a classic editor. The AI still does the heavy lifting from your profile.

- Timeline editor in the studio (#57): move and trim cuts and clips; move, edit or delete cards, captions, zooms and
  moves, B-roll and sound effects; adjust audio levels
- Manual edits are locked: they are stored with the edit and survive re-runs, and the agent respects them (#58)
- Edits re-render only the affected range

**Done when**
- a scripted browser test drags a card and trims a cut, only the affected range re-renders, and a later agent re-run
  keeps both changes
- every decision type the pipeline emits has an edit control (a test lists the decision types and fails on any
  without one)
- a locked edit is never changed by a re-run; the agent reports a conflict instead (test)
- the CLI can lock, unlock and list manual edits

**Polish bar:** drag, trim and undo feel immediate on a draft-tier preview; every edit is undoable; the timeline is
keyboard operable; the UI always shows which items are the user's and which are the AI's.

## 0.6: Formats proven on a public benchmark (planned)

Every default format passes its QA gates on openly licensed footage, with speed numbers anyone can reproduce.

- Public benchmark set with a `SOURCES` file (#45)
- Performance budgets in `rushes bench` (#46)
- Podcast with speaker-driven camera switching; gameplay with highlight finder; subject-tracking reframe for shorts
- QA: VMAF against the composed picture, lip-sync offset check

**Done when**
- the scheduled CI run passes every built-in profile on the benchmark set and publishes a table
- each format has a tutorial or how-to page and property tests for its core rule
- budgets are published: a 60 s interview renders in 15 minutes or less on the reference machine with a GPU worker;
  the CPU-only budget is set from the first benchmark run and must not rise without a changelog entry

**Polish bar:** each stage page states what is simple and what is full; a failing gate names the stage, the
measurement and the fix.

## 0.7: Publish and accessible outputs (planned)

Get a finished video to where people watch it, with captions everyone can use.

- Idempotent, private-by-default publishing with read-back (#47); thumbnails, caption track, playlist, scheduled publish
- Draft-first publishers for TikTok, LinkedIn, Vimeo; verified platform presets (#22, #23, #27)
- SRT and WebVTT sidecars, caption QA for reading speed and contrast (#48)
- Analytics pull and suggestions that you accept as a profile diff, never applied silently

**Done when**
- a retried upload creates one video (fake-client test); every publisher refuses public without a confirm flag
- an upload to a test channel is read back field by field
- caption sidecars match the edited audio within one frame and pass the caption QA gate
- an analytics report builds from fixture data

**Polish bar:** every refusal explains itself; quota use is printed before upload.

## 0.8: Stable contract and trust (planned)

Freeze what 1.0 will promise, and prove install, docs and security on every platform.

- Stability contract and deprecation policy (#49); `profile_version` and `rushes profile migrate` (#50)
- Install on Linux, macOS and Windows tested in CI (#51)
- Docs complete per Diátaxis with a drift check (#52, #18, #19, #29)
- Security and privacy guarantees documented and tested (#53)
- Test hardening (#20, #21, #24)

**Done when**
- the contract test shows only additions to stable commands since the previous release
- fresh install, `rushes doctor` and the sample run pass on three OSes in CI
- tutorials run verbatim in CI; link check and generated-reference check pass
- a default run opens no network connection except to a configured worker or an enabled service (test)
- a full-history secrets scan is clean

**Polish bar:** no 0.x deprecation left unresolved; every documented command has an example that runs.

## 1.0: Launch (planned)

1.0 is the point where these are true. This section is the contract.

1. **Stable surface.** The CLI, the `rushes_json` envelope, the profile schema and the output layout do not break
   within 1.x. Removals need a deprecation of at least two minor releases with a warning and a migration command.
2. **Install anywhere.** `pipx install rushes`, `uv tool install rushes` and the container image work on Linux,
   macOS and Windows, checked in CI on every release.
3. **Docs complete.** Tutorials, how-to guides, reference and explanation per Diátaxis; every stage and built-in
   profile has a reference page and a how-to; tutorials run in CI.
4. **Proven formats.** All default formats pass their QA gates on the public benchmark set, in CI, with published
   speed and memory budgets.
5. **You steer.** A review UI where you steer the edit by conversation or notes, follow a checklist of real
   progress, open result cards and move between versions; hands-off still works.
6. **Edit anything.** Every AI decision is editable in a timeline editor; manual edits persist across re-runs.
7. **Compute is your choice.** Local GPU, remote GPU workers and CPU-only are all supported and selectable, and the
   studio shows where each heavy step runs.
8. **Publishing.** Private by default, read back after upload, public only with an explicit flag.
9. **Accessible outputs.** Captions delivered as SRT and WebVTT as well as burned in, checked by a QA gate.
10. **Security and privacy.** Local by default; no network use you did not enable; secrets never in logs or
   artifacts; loopback-only server by default; a published threat model.
11. **Launch assets.** A shareable repo card re-rendered per release and a README hero with the logo, a one-line
   description and a real screenshot of the studio mid-run (#54).

**Done when** every item above has its check green on the release commit and the 1.0.0 tag is published.

## Later (after 1.0)

Export to editing suites, opt-in stock, generated-media and music connectors, scheduled and watch-folder runs, shared
workspaces, a desktop application, more platforms.

## Needs the maintainer

A PyPI account that owns `rushes` with a trusted publisher (before the first PyPI release), and a test YouTube channel
with an OAuth client (0.7).
