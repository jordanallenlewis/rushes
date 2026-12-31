# Contributing to Rushes

Thanks for helping. Rushes is a free, open-source video editor that runs AI on your own machine: you steer every edit, or let it run hands-off. It runs on a CPU and is faster with a GPU. It is glue and judgement on top of mature open-source tools, so the most valuable
contributions are usually small and concrete.

## Start in 5 minutes

[Get involved](docs/get-involved.md) is the one page that says where to start: issues by size, the official skills,
ways to help without code and where to ask questions. Then:

1. **Set up** (below): clone, `uv sync --group dev`, run the unit tests. No GPU, no model downloads.
2. **Pick an issue** and comment on it to claim it.
3. **Open a pull request** (rules under [How a PR gets merged](#how-a-pr-gets-merged)).

## Ground rules

- **Deterministic first.** If code can decide it, code decides it. LLM calls go through `rushes.llm.ask_json` with a
  schema and a code check, and every stage must work with `[llm] provider = "none"`.
- **Licences.** Core dependencies are MIT, BSD, Apache-2.0, ISC or similar. GPL tools are called as separate programs,
  never imported. GPL/AGPL libraries, source-available code and non-commercial weights are opt-in plugins only, never
  vendored, never a default, and flagged in `components/registry.yaml`.
- **Media.** Only CC0 or public-domain media in the repository, with a MANIFEST.md recording source and licence. No
  footage of identifiable people without a written release.
- **No secrets, personal paths or hostnames** in code, docs, tests or fixtures. `scripts/scrub_check.sh` runs in CI.
- **Publishing stays safe.** Anything that uploads defaults to private and reads the privacy back.

## Testing the latest main

To try what has merged without cloning, install the nightly wheel or pull `ghcr.io/jordanallenlewis/rushes:nightly` ([docs/how-to/nightly.md](docs/how-to/nightly.md)); it is built from `main` every night after the suite passes on Linux (macOS and Windows are tested too, reported only for now).

## Development setup (about 5 minutes)

You need Git, Python 3.11 or newer, [uv](https://docs.astral.sh/uv/getting-started/installation/) and `ffmpeg` (with
`ffprobe`) on your `PATH`; [docs/how-to/install.md](docs/how-to/install.md) has the FFmpeg steps for Linux, macOS and
Windows (`winget install Gyan.FFmpeg`).

```bash
git clone https://github.com/<you>/rushes && cd rushes    # your fork
uv sync --group dev                # about 40 s with an empty uv cache; dev tools are a dependency group, not an extra
uv run rushes --version            # prints "rushes <version>"
uv run pytest -q -n auto -m "not budget and not e2e and not smoke"   # all units, including those CI may leave out on a PR
```

The unit tests need no GPU, no model downloads and no network: media they need is generated in the test or comes from
small public fixtures in `tests/fixtures/` and the 51-second CC0 sample take in `examples/sample-take/`. Tests that
need a real model or Node are marked (`slow`, `node`) and skip themselves when it is missing. Add `--extra asr` to
`uv sync` if you work on transcription. `uv run rushes doctor` shows what ffmpeg, GPUs and optional tools were found;
optional tools reported as missing are normal.

**Run `scripts/check-fast.sh` before every push** (about 30 s to a minute): ruff check and format, `uv lock --check`, the
scrub check, the showcase hub, the documentation check (`scripts/docs_check.py`), the changelog build, the CI-policy
tests, action pinning, actionlint and zizmor. These are the gates that fail most pull requests; `--fix` formats first. CI splits broad test selections and the full suite 3 ways (`RUSHES_TEST_SHARD=2/3 uv run pytest`
runs one slice), balanced by the times in `tests/times.json` (`scripts/ci/test_times.py` writes them from CI's logs). With `-n`
each worker computes on one processor; a test that measures time belongs under `budget`, which runs alone.

Run the checks CI runs (the same commands, in the order CI runs them):

```bash
uv run ruff check src tests
uv run ruff format --check src tests     # `uv run ruff format src tests` to fix
uv run ty check src                      # type check; non-blocking in CI for now
uv run pytest -q -n auto                 # everything, incl. one end-to-end edit of the sample take (needs ffmpeg)
scripts/scrub_check.sh
uvx prek install                         # optional: the fast checks on every commit (.pre-commit-config.yaml)
```

While you work, run `uv run python scripts/check-change.py` to choose and run fast tests for changes since the merge base with
`origin/main`, including uncommitted and untracked files. Use `--base REF` to change the comparison or give explicit
files, for example `uv run python scripts/check-change.py src/rushes/stages/picture.py -- -q`. In an activated
environment use `python` directly. Add `--list` to preview the files and reasons. With `--json` the selection goes
to stdout and pytest output goes to stderr. Arguments after `--` go to pytest.
The selector caps importers and can miss runtime dependencies. CI still runs the wider suite.

Tests that assert a time or CPU budget carry `@pytest.mark.budget`; CI runs them alone after the parallel suite
(`pytest -m "not budget" -n auto`, then `pytest -m budget`), so a test that only measures speed never shares the CPU.
`RUSHES_E2E_BUDGET_S` and `RUSHES_SMOKE_CPU_BUDGET_S` loosen the budgets on a slow or shared computer; GitHub-hosted
runs keep the defaults. The draft test counts the
stages the draft skips instead of timing it, with one loose CPU bound that holds on every runner.

To see the tool work end to end, run the sample take (renders a video, about a minute on a laptop CPU):
`uv run rushes run examples/sample-take --profile talking-head`; the result lands in
`examples/sample-take/_rushes/talking-head/` ([the tutorial](docs/tutorials/first-video.md)).

After changing `src/rushes/schema.py`, regenerate the schema and reference:

```bash
uv run rushes profile schema > src/rushes/data/schema/profile.schema.json
uv run rushes profile schema --markdown > docs/profile-reference.md
```

After changing `components/registry.yaml`: `uv run rushes deps docs`.

### Page pictures in Chromium

The `page-pictures` CI job runs these tests on Linux and fails on any skip. You need FFmpeg and a Linux host
that lets Rushes create unprivileged user and network namespaces. The tests serve their own pages. Each test
gets a fresh cache, so set an absolute browser path **before installing Chromium** and keep it set for pytest.

```bash
uv sync --locked --group dev --extra cards --extra serve
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.venv/ms-playwright"
uv run --no-sync playwright install --with-deps chromium
uv run --no-sync python -m pytest -q -rs -n auto --dist worksteal tests/test_pages.py tests/test_storyboard_pages.py
```

Playwright may ask for sudo to install system libraries and fonts. Check for zero skips in the pytest summary.
`-rs` prints the reason for each skip. For the fast tier, add `-m "not budget and not e2e and not smoke"`.

### Real footage regressions

When a bug depends on camera noise, compression or a change of view that generated frames miss, add a small
example to `tests/fixtures/real/`. Review a contact sheet and check the selected frames at full size. Use only
CC0 or public-domain footage without recognisable people or readable name tags. Copy 1–1.5 seconds of silent
video from a keyframe. If you must re-encode or crop, compare native frame pairs with
`rushes.screen.screen_evidence` and record the margins in `MANIFEST.md`. Keep each file under 900 kB and the
collection under 5 MB.

Record the source, licence, times and SHA-256 in the manifest. Describe what you see in `facts.toml` before
running the code. Use a single `view` or timed `views` with the lead shot and any fades. The tests discover
entries automatically. Run `uv run pytest -q tests/test_real_footage.py` and check that the old code fails.

## Where does X live

| You want to change | Look in |
|---|---|
| A command or flag | `src/rushes/cli.py`; the JSON contract in `src/rushes/contract.py`; docs in `docs/reference/cli.md` |
| The order stages run in, caching | `src/rushes/pipeline.py` (stage registry, layers, cache keys), `src/rushes/sched.py` (scheduler, lanes) |
| One step of the edit | `src/rushes/stages/<stage>.py`, documented in `docs/stages/<stage>.md` (ingest, transcribe, retakes, plan, cut, scan, picture, audio, matte, skin, bokeh, camoverlay, graphics, captions, sfx, render, qa, package, thumbnails, shorts, ...) |
| A profile key (name, default, description) | `src/rushes/schema.py` (the single source of truth), defaults in `src/rushes/data/profiles/base.toml` |
| A built-in editing style | `src/rushes/data/profiles/<name>.toml`; platform presets in `platforms/`, hardware presets in `hardware/` |
| How profiles load and merge | `src/rushes/profiles.py` |
| A model or tool behind a stage (an engine) | `src/rushes/engines/` (ports, `select.py`, one module per engine); guide: [docs/how-to/write-an-engine.md](docs/how-to/write-an-engine.md) |
| Generated images, clips, music, voice, sound effects | `src/rushes/generate/` (providers), CLI provider manifests in `src/rushes/data/generate/`; guide: [docs/generate.md](docs/generate.md) |
| Card templates (lower third, chapter, end card, ...) | `src/rushes/data/templates/<kind>/<style>/`, lint in `src/rushes/templates/lint.py`; the stage in `src/rushes/stages/graphics.py` |
| Music beds, room tone, the starter sound pack | `src/rushes/audio/` (`soundpack.py`, `soundscape.py`, `chain.py`) |
| Words, fillers, phrase rules | `src/rushes/phrases.py`, `src/rushes/lint.py`, `src/rushes/trims.py` |
| GPU detection and encoder choice | `src/rushes/hardware.py` |
| The optional language model | `src/rushes/llm.py` |
| The web studio | backend `src/rushes/serve/`, frontend `ui/` (Svelte; `ui/src/views/`, `ui/src/lib/`; see `ui/README.md`) |
| Driving Rushes from an agent | `src/rushes/agent/` (MCP server and tools), `skills/rushes/SKILL.md` |
| Uploading | `src/rushes/publish/` |
| Third-party components and pins | `components/registry.yaml` (rendered to `docs/components/`) |
| Tests | `tests/test_<module>.py`; fixtures in `tests/fixtures/` |
| Why it is built this way | [docs/architecture.md](docs/architecture.md), the decision records in `docs/design/adr/` |

## Plug-in surfaces

These are the places Rushes is built to be extended. Each is a small, self-contained change with its own tests.

### Add a profile (an editing style)

1. Copy the closest built-in from `src/rushes/data/profiles/` (or run `uv run rushes profile new my-style --extends
   talking-head`) and write only what differs: `description`, `extends`, a `changelog` line, then the sections you
   change (`[cut]`, `[captions]`, `[audio]`, ...). Every key is in [docs/profile-reference.md](docs/profile-reference.md).
2. Check it: `uv run rushes profile validate my-style` and `uv run rushes profile explain my-style` (every effective
   value and where it came from).
3. Run it on the sample take: `uv run rushes run examples/sample-take --profile my-style`, and look at `out/qa.json`.
4. Add it to the built-in profile table in [docs/profiles.md](docs/profiles.md);
   `uv run pytest -q tests/test_profiles.py` checks every built-in loads and validates.

### Add a graphics template (a card style)

1. A template is a folder `src/rushes/data/templates/<kind>/<style>/` with `index.html` (the card, animated with the
   shared runtime in `_runtime/rushes-motion.js`) and `params.json` (name, kind, licence, the text params with limits,
   box size, anchors, hold). Start from the `clean` style of the same kind.
2. No remote URLs, fonts or scripts, eased motion only, text contrast of at least 4.5:1: the linter in
   `src/rushes/templates/lint.py` enforces it and fails the stage otherwise.
3. Test: `uv run pytest -q tests/test_graphics.py` (lints every built-in template). To see it, set it in a profile
   (`graphics.lower_third = { template = "lower-third/my-style", at = "first_sentence", title = "", subtitle = "" }`) and run the sample take; rendering needs
   `rushes tools install hyperframes` (Node 22.19+); without it the run skips the card and says why.
4. Rules for motion, placement and sizes: [docs/stages/graphics.md](docs/stages/graphics.md),
   [docs/how-to/graphics.md](docs/how-to/graphics.md).

### Add a provider (any transcription, voice, matte or generation model)

- **A model behind a stage** (matte, face, depth, transcription, card renderer) is an engine: one decorated function
  with a manifest, a probe and a run, checked by `rushes.engines.testing.engine_contract` on CPU without weights. In
  process for permissive code and weights; as a separate program for anything else. Step by step:
  [docs/how-to/write-an-engine.md](docs/how-to/write-an-engine.md).
- **A generator** (images, clips, music, voice, sound effects) is a provider in `src/rushes/generate/`: a `Provider`
  subclass that declares its capabilities, `available()` and `version()`, registered in `builtin.py`. A command-line
  tool can be added with a manifest entry in `src/rushes/data/generate/` instead of code. See
  [docs/generate.md](docs/generate.md); tests in `tests/test_generate_providers.py` show the pattern with a fake.
- Providers stay vendor-neutral and optional: Rushes never vendors a tool's code, installs it from its upstream, and
  every run works without it. Add the component to `components/registry.yaml` with its licence.

### Add a sound pack

- **Your own sounds, no code:** a folder with each audio file next to a `<name>.licence.json` (CC0, public domain or
  written terms; non-commercial is refused), named by `sound.library`. A file with a pack sound's id replaces it.
  Format and rules: [docs/stages/soundscape.md](docs/stages/soundscape.md).
- **A character for generated sound effects:** with the optional [earshot](https://github.com/Leonxlnx/earshot)
  provider installed (`uv sync --group earshot`), `sound.sfx_character` picks a preset of earshot's axes in
  `src/rushes/generate/earshot_sfx.py` (`CHARACTERS`); the plain-words prompt per sound is in
  `src/rushes/audio/soundscape.py` (`SFX_PROMPTS`). A new preset is a dict entry, the enum in `schema.py`, and a test
  in `tests/test_generate_sfx.py`.
- **A sound in the built-in starter pack:** the pack is synthesised in code (`src/rushes/audio/soundpack.py`, CC0, no
  recordings in the repository); add a recipe and bump `PACK_VERSION`. Tests: `tests/test_soundscape.py`.

### Add a language

Transcription is multilingual already (`transcribe.language`). The word rules around it are mostly English today:
fillers and phrase rules in `src/rushes/phrases.py`, caption line breaks in `src/rushes/stages/captions.py`, repeat
cleanup in `src/rushes/trims.py`. Issues labelled `area:captions` list the open language work; a native speaker's
word lists and test cases are the most valuable part.

## Commits and pull requests

PR titles follow [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): subject`, for example
`fix(captions): keep cards clear of the chapter strip` or `docs(contributing): add the dev setup`. Types: `feat`, `fix`,
`docs`, `test`, `refactor`, `perf`, `build`, `ci`, `chore`, `style`, `revert` and `deps`; `!` after the type or scope
marks a breaking change. The scope is a stage, component or area (`cut`, `captions`, `ui`, `profiles`, `worker`). Use
the imperative mood, start in lower case, no trailing full stop, at most 100 characters. The PR is squash-merged and its
title becomes the commit subject on `main`, so the title is what is checked; the optional commit-msg hook
(`.pre-commit-config.yaml`) checks your commit subjects the same way (`scripts/ci/check_pr_title.py`).

By contributing you agree your work is licensed under Apache-2.0. You are the author of what you submit: describe what
you verified yourself, and keep tool-generated trailers and session links out of commits and the PR text (human
`Co-authored-by:` lines are welcome).

## The bar for a contribution

We say yes to changes that clearly help people who edit video with Rushes, and we say it quickly. Every pull request
from outside the core team is checked against the five points below, and the answer tells you which one is not met yet.
A no is never about you: it is about the change, and it comes with the reason.

1. **Significant.** It solves a real problem for people who use Rushes or closes an open issue, and an edit, the studio
   or the docs is noticeably better afterwards. Pure churn is declined kindly: reformatting, renames, one-word
   rewrites and bulk generated changes. If you are unsure whether a change is wanted, open an issue first.
2. **Fits.** It works for any video, not for one project. An optional outside tool comes in only through the official
   plug-in points ([Plug-in surfaces](#plug-in-surfaces)). The licence is compatible with Apache-2.0, and nothing is
   copied from somewhere that does not allow it.
3. **Proven.** There is a test that fails without your change. For picture or sound, show a before and after clip from a
   real run, and tell us that quality and speed did not drop on the sample take (`examples/sample-take/`) and the
   benchmark clip (`examples/bench/`).
4. **Safe.** Anything that opens files, uses the network, touches devices or keys, or changes CI gets a security
   look. Changes to workflows, dependencies, the installer or signing are always also reviewed by the lead maintainer.
   CI for pull requests from forks never runs with secrets.
5. **Clean.** It is small enough to review, CI is green, the docs and a changelog fragment are included, and you keep
   the authorship: you are credited for what you contribute.

**What happens next.** You get a first answer within one day. A pull request is then reviewed twice, once by a maintainer
and once independently, and the result is one of three: it is merged, we ask for specific changes, or we say no and
explain why. While Rushes is young, the lead maintainer makes the final merge decision on every outside pull request.

Security problems are never reported in a public issue or pull request: follow [SECURITY.md](SECURITY.md).

## How a PR gets merged

1. **Big changes start with an issue** (or a Discussion): a new stage, a new dependency, a schema change, anything over
   a few hundred lines. Agree the approach there first, then link the issue from the PR (`Closes #123`).
2. **One change per PR.** A fix and a refactor are two PRs. Keep it reviewable: under about 400 changed lines and 15
   files where you can.
3. **Tests for behaviour changes**, a test that fails without the change. CI checks that the lines you add or change
   under `src/` are at least 80% covered.
4. **A changelog fragment** for any change under `src/`: one file `changelog.d/<PR number>.<type>.md` (or
   `changelog.d/+<short-slug>.<type>.md`) with one line saying what a user notices; see
   [changelog.d/README.md](changelog.d/README.md). Do not edit `CHANGELOG.md`: the release writes it from the fragments,
   so pull requests never conflict over it. A maintainer adds the label `no-changelog` when nothing user-visible changed.
5. **Fill in the template**: what and why, how you verified it, the checklist.
6. **CI must pass** (below). Pull requests from forks wait for a maintainer to approve the CI run; that is normal.
   The **fast tier** runs affected unit tests on Python 3.13. On 3.11 it installs Rushes, imports every module
   and runs a fixed compatibility sample. Each required job runs even when a step has no work.
   [The selection rules](#what-a-pull-request-leaves-out) explain which files run and why.
   For the **full tier** before merge, ask a maintainer for `full-ci`. A PR opened with it and every later push
   run the full tier directly. Adding it later starts a complete run under separate `full-ci / <job>` names
   unless a full run of this commit is already running or passed. Wait for those checks too. Other labels leave CI alone.
7. **A maintainer reviews it** against [the bar](#the-bar-for-a-contribution) (a code owner's approval is required). Answer or resolve every conversation; a new push
   after an approval needs a fresh approval.
8. **A maintainer merges it** once every required check is green. Each PR lands as its own squash commit with the PR
   title as the subject (the only merge method on `main`, linear history). There is no merge queue. Every push
   to `main` requests the **full tier**. A running build finishes. Only the latest waiting push runs next, since
   it includes the earlier changes. Fix or revert a failure before merging anything else. Ask for `full-ci` first
   on changes to the pipeline, stages or rendering. Tag a commit only after its own full CI push on `main` passes.
   Release verification blocks a tag with a missing, pending, cancelled or failed run, even if a later commit passed.
9. **You are credited in the README** without doing anything: a check names everyone with merged work who is missing
   from the Contributors table, and a maintainer adds them with `python3 scripts/contributors.py --write`.

### Required checks

All of these must be green on the PR (fast tier) before it reaches `main` (the branch ruleset enforces it), and they
run again on `main` (full tier). The job names are the same in both tiers:

| Check | What it runs | Locally |
|---|---|---|
| `lint` | `ruff check` on `src`, `tests` and `scripts`, `ruff format --check` on `src` and `tests`, `uv lock --check`, the changelog build | `scripts/check-fast.sh` |
| `test (3.11)`, `test (3.13)` | Fast tier as above. Full tier runs both complete suites including end-to-end edits, smoke tests and separate budgets. 3.13 includes the model extras and coverage. | units with `uv run pytest -q -n auto -m "not budget and not e2e and not smoke"` or full with `uv run pytest -q -n auto -m "not budget" && uv run pytest -q -m budget` |
| `coverage` | changed lines under `src/` at least 80% covered (diff-cover). Enforced on full PRs and merge groups. A fast PR reports coverage of its selection. On main this check verifies that all slices passed | `uv run --with pytest-cov pytest -q -n auto --cov=rushes --cov-report=xml && uvx diff-cover coverage.xml --compare-branch origin/main --include 'src/*'` |
| `ui` | the web UI: licence check, `svelte-check`, Vitest, build, Playwright smoke tests | see `ui/README.md` |
| `secrets` | `scripts/scrub_check.sh` and gitleaks | `scripts/scrub_check.sh` |
| `workflow-lint` | actionlint and zizmor on `.github/workflows`, every action pinned by commit SHA | `uvx prek run workflow-lint --all-files` |
| `pr-review` | the PR bot's rules, below | `GITHUB_TOKEN=... python3 scripts/pr_review.py --repo <owner>/rushes --pr N --dry-run` |

`Fresh install` (packaging: on changes to packaging files, and nightly) and `Container image` (on `main` and tags) are
not required for a PR, but a maintainer looks at them before a release.

### What a pull request leaves out

Hosted runners are shared across pull requests.
[`scripts/ci/affected.py`](scripts/ci/affected.py) reads the changed files and leaves out:

- Python files outside the affected set. CI builds a fresh reverse import graph from the merge checkout. It runs
  changed test files and follows imports through source, test helpers and other tests without a depth limit.
  It includes stage registration, literal dynamic imports and checks that read the source. Shared inputs such as
  `conftest.py`, workflows, `pyproject.toml`, `uv.lock`, missing files, unknown paths or an unreadable graph run
  all units. The lint job logs the decision and the file list. Computed imports and indirect subprocess calls can
  escape static analysis. The full tier tests every file on both Pythons and checks the ASR dependency floors on 3.11.
  For changes to documents, the studio, website or desktop, CI adds the readers listed in
  [`tests/outside.py`](tests/outside.py). A test that reads these files without being listed fails.
  Write paths read by native libraries as `ROOT / "docs/a.png"` so the static check can find them.
- the studio's own job (`ui`), and its unit tests on Windows, when none of its inputs changed. The job checks out nothing but those inputs, so a test that
  starts to need another file fails until you add it to `UI_INPUTS` and to the job;
- the Windows installer and the desktop core's tests when neither the desktop app nor its packaging changed;
- in `Fresh install`, which repeats the suite with every dependency's newest release, the unit tests while the dependencies
  did not change. The real transcriptions, the edits and the budgets always run there.

A required check still starts, says why and ends green. On `main`, every night and whenever the script is in doubt,
nothing is left out. A PR that has the label `full-ci` when its CI starts leaves out nothing in `ci.yml`; `Fresh install`,
the desktop app's checks and the studio's tests on Windows still leave out what the change cannot reach.

### What the PR bot checks

`scripts/pr_review.py` reads the pull request (title, description, file list, patches, commits) and posts **one**
comment that it edits in place on every push or edit, plus the `pr-review` check. It never runs your code. The rules
are deterministic and the same for everyone, maintainers included. A maintainer still reviews the change itself.
It runs after the small `PR review trigger` workflow finishes, so on a first-time contributor's pull request it
waits, like CI, until a maintainer approves the workflow runs.

Must fix (the check fails):

- the title is not a Conventional Commit subject (rules above);
- the description does not say what the change does and why;
- `src/` changed without a changelog fragment in `changelog.d/` (unless labelled `no-changelog`), a fragment with the
  wrong name, or an edit to `CHANGELOG.md` (only a release PR, labelled `release`, writes it);
- a new Python or npm dependency whose licence is copyleft, a vendor's own or unknown (core dependencies must be
  permissive; a maintainer can allow an optional one with the label `licence-ok`);
- a binary, media file or file over 1 MB (5 MB for `uv.lock` and `ui/package-lock.json`) is added (a maintainer can allow a reviewed CC0 asset with the label
  `binary-ok`);
- the added lines contain private data: a personal home path, a private IP address, an email address (other than
  `@example.com` or a GitHub noreply address), something that looks like a key or token, or one of the patterns in
  `scripts/scrub_check.sh`;
- a commit or the PR text carries an AI tool trailer, a "Generated with" line or a session link (human co-authors are
  fine);
- the branch conflicts with `main`.

Suggestions (the check passes, the comment notes them):

- more than about 400 changed lines or 15 files (lockfiles not counted), or one PR touching three or more areas
  (package, UI, CI, packaging, scripts): consider splitting;
- code under `src/` changed with no test changed;
- a feature or a larger change with no linked issue;
- the template's checklist is missing or nothing is ticked;
- a CLI option added without `docs/reference/cli.md`, or a schema change without a regenerated
  `docs/profile-reference.md`;
- new permissively licensed dependencies (listed for the maintainer);
- the branch is behind `main`; WIP or fixup commits (squash merge makes these a note only).

### Where CI runs

CI runs on GitHub-hosted runners, on this repository and on your fork, so you can see CI results before opening the PR.
That includes the macOS and Windows install checks and the Windows tests (`windows.yml`): a short set on every pull
request, the whole suite after a merge. The maintainer's own Linux runners check and build a
release and write its page, make the container image and check the dependencies every night; they never take a
pull-request job. The uploads to PyPI and the desktop app are made on GitHub's runners.
Workflow changes in a pull request are reviewed with extra care, and every action is pinned by commit SHA.
