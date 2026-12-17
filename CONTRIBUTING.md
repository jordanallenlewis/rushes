# Contributing to Rushes

Thanks for helping. Rushes is glue and judgement on top of mature open-source tools, so the most valuable
contributions are usually small and concrete.

## Where to start

- **Pick from the queue.** Work is ordered by priority, then milestone ([ROADMAP.md](ROADMAP.md)): see
  [docs/TODO.md](docs/TODO.md) (regenerated daily; `python3 scripts/gen_todo.py --stdout` prints the live list), or
  filter issues by `priority: P0`, `P1`, `P2`, `P3`. Take the first item not labelled `status: in progress`, and
  comment on the issue to claim it.
- **Priorities.** P0 broken or blocking, fix now; P1 current milestone, next up; P2 planned; P3 later or nice to have.
  A P0 found mid-milestone jumps the queue; maintainers set priorities and mark P0.
- Browse issues labelled **good first issue**; each one names the files and says how to test it.
- Using an AI coding agent? Point it at [AGENTS.md](AGENTS.md): it says how to pick work and what the PR rules are.
- Questions, ideas and "is this a bug?" go to the repository's **Discussions** tab
  first. Open an issue with a template once it is a concrete bug or request.
- Other welcome contributions: **a profile** for a video type you make (`src/rushes/data/profiles/`, with a line in its
  `changelog`), **a tool adapter** behind an existing stage (a new `engine` value, with a registry entry and a test),
  **a QA gate** that turns a review comment into code, and **docs** for a stage you know well.
- Please read the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems privately, see
  [SECURITY.md](SECURITY.md). How the project is run is in [GOVERNANCE.md](GOVERNANCE.md), and the rules for the name and logo are in [TRADEMARKS.md](TRADEMARKS.md).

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

## Development setup (about 10 minutes)

You need Git, Python 3.11 or newer, [uv](https://docs.astral.sh/uv/getting-started/installation/) and `ffmpeg` (with
`ffprobe`) on your `PATH`. Install ffmpeg with `sudo apt install ffmpeg` (Debian/Ubuntu), `brew install ffmpeg-full`
(macOS; it is keg-only, so add `$(brew --prefix ffmpeg-full)/bin` to your `PATH`, see the README's Install section) or
`winget install Gyan.FFmpeg` (Windows).

```bash
git clone <this repository or your fork> && cd rushes
uv sync --group dev --extra asr    # dev tools live in a dependency group, not an extra; asr is optional
uv run rushes --version            # prints "rushes <version>"
uv run rushes doctor               # what ffmpeg, GPUs and optional tools were found
```

`rushes doctor` reporting some optional tools as missing is normal; the tests do not need them.

Run the checks CI runs (the same commands, in the order CI runs them):

```bash
uv run ruff check src tests
uv run ruff format --check src tests     # `uv run ruff format src tests` to fix
uv run ty check src                      # type check; non-blocking in CI for now
uv run pytest -q -n auto                 # parallel; one end-to-end run on the CC0 sample take per session (needs ffmpeg)
scripts/scrub_check.sh
uvx prek install                         # optional: the fast checks on every commit (.pre-commit-config.yaml)
```

While you work, run only what you touched, for example `uv run pytest -q tests/test_profiles.py` or
`uv run pytest -q -k captions`. The full suite takes several minutes on a laptop.
Tests that assert a time or CPU budget carry `@pytest.mark.budget`; CI runs them alone after the parallel suite
(`pytest -m "not budget" -n auto`, then `pytest -m budget`), so a test that only measures speed never shares the CPU.
The self-hosted runners share their machine with heavier work at a lower priority, so there the budgets are looser
(`RUSHES_E2E_BUDGET_S`, `RUSHES_SMOKE_CPU_BUDGET_S`, `RUSHES_DRAFT_CPU_RATIO`); GitHub-hosted runs keep the defaults.

To see the tool work end to end, run the 51-second CC0 sample take (renders a video, about a minute on a laptop CPU;
use `rushes run ... --profile talking-head`, the result lands in `examples/sample-take/_rushes/talking-head/`, see
[the tutorial](docs/tutorials/first-video.md)).

After changing `src/rushes/schema.py`, regenerate the schema and reference:

```bash
uv run rushes profile schema > src/rushes/data/schema/profile.schema.json
uv run rushes profile schema --markdown > docs/profile-reference.md
```

After changing `components/registry.yaml`: `uv run rushes deps docs`.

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
   A pull request runs the **fast tier** (minutes): every check, with the unit tests only. The real video edit (the
   end-to-end edits of the sample take, the smoke tests, the time/CPU budgets) runs in the **full tier**, in the merge
   queue (step 8). To run the full tier on one PR before that, a maintainer adds the label `full-ci` (it starts a full
   run at once and on every later push).
7. **A maintainer reviews it** (a code owner's approval is required). Answer or resolve every conversation; a new push
   after an approval needs a fresh approval.
8. **The merge queue merges it.** An approved, green PR is added to `main`'s merge queue. The queue waits up to about
   five minutes to gather up to five PRs, builds each on top of `main` and the PRs ahead of it, and runs the **full
   tier** once on that bundle (plus `Fresh install`, informational). When every required check is green there, each PR
   lands as its own squash commit with the PR title as the subject (the only merge method on `main`; linear history).
   A PR that fails in the queue is taken out and the rest are rebuilt without it; fix it and add it again. Nothing
   reaches `main` without a green full tier.

### Required checks

All of these must be green on the PR (fast tier) and again in the merge queue (full tier) before it reaches `main`
(the branch ruleset enforces it). The job names are the same in both tiers:

| Check | What it runs | Locally |
|---|---|---|
| `lint` | `ruff check` and `ruff format --check` on `src` and `tests` | `uv run ruff check src tests && uv run ruff format --check src tests` |
| `test (3.11)`, `test (3.13)` | on Python 3.11 (with the model extras) and 3.13. Fast tier: the unit tests. Full tier: the whole suite incl. the end-to-end sample take (CPU), then the time/CPU budgets | fast: `uv run pytest -q -n auto -m "not budget and not e2e and not smoke"`; full: `uv run pytest -q -n auto -m "not budget" && uv run pytest -q -m budget` |
| `coverage` | changed lines under `src/` at least 80% covered (diff-cover). Enforced in the merge queue (against the queue's base, with the end-to-end tests counted) and with `full-ci`; on a plain PR it only reports, since lines only the end-to-end edit reaches look uncovered by units alone | `uv run --with pytest-cov pytest -q -n auto --cov=rushes --cov-report=xml && uvx diff-cover coverage.xml --compare-branch origin/main --include 'src/*'` |
| `ui` | the web UI: licence check, `svelte-check`, Vitest, build, Playwright smoke tests | see `ui/README.md` |
| `secrets` | `scripts/scrub_check.sh` and gitleaks | `scripts/scrub_check.sh` |
| `workflow-lint` | actionlint and zizmor on `.github/workflows`, every action pinned by commit SHA | `uvx prek run workflow-lint --all-files` |
| `pr-review` | the PR bot's rules, below (in the merge queue: the queued PR's own `pr-review` result, re-read) | `GITHUB_TOKEN=... python3 scripts/pr_review.py --repo <owner>/rushes --pr N --dry-run` |

`Fresh install` (packaging: on changes to packaging files, once per merge-queue bundle, and nightly) and `Container image` (on `main` and tags) are
not required for a PR, but a maintainer looks at them before a release.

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
- a new Python or npm dependency whose licence is copyleft or unknown (core dependencies must be permissive);
- a binary, media file or file over 1 MB is added (a maintainer can allow a reviewed CC0 asset with the label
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

On this repository, CI runs on the maintainer's self-hosted Linux runners: every job gets a fresh sandboxed container
that is destroyed afterwards, with no secrets and an internet-only network. Release and publishing jobs run on a
separate trusted pool that never takes a pull-request job. On your fork, the same workflows run on GitHub-hosted
runners, so you can see CI results before opening the PR. macOS and Windows install checks run on GitHub-hosted
runners. Workflow changes in a pull request are reviewed with extra care, and every action is pinned by commit SHA.
