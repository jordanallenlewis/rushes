# AGENTS.md

Instructions for AI coding agents working on this repository. (Agents that *use* Rushes to edit video: read
`skills/rushes/SKILL.md` and `docs/agents.md` instead.)

## Pick work

1. Where to start, in order: [docs/get-involved.md](docs/get-involved.md). Live priority list:
   `python3 scripts/gen_todo.py --stdout` (`priority: P0` first, then milestone, then issue number).
2. Take the first item that is not labelled `status: in progress`. A P0 (broken or blocking) always jumps the queue;
   only a maintainer labels P0.
3. Comment on the issue to claim it before you start, and open the PR within a few days or release the claim.
4. Check open pull requests first so you do not duplicate one. If the work needs a design decision, ask on the issue.
5. Design docs: [ROADMAP.md](ROADMAP.md) (milestones and their "done when"),
   [docs/architecture.md](docs/architecture.md), [docs/stages/](docs/stages/), and the older
   [docs/design/DESIGN.md](docs/design/DESIGN.md) and [docs/design/PLAN.md](docs/design/PLAN.md).

## Do not

- Add secrets, tokens, personal data, home paths, hostnames or private IP addresses.
- Add AI trailers, "Generated with" lines or session links to commits, PR text or files.
- Add binaries or media (only reviewed CC0 / public-domain assets with a MANIFEST.md entry).
- Mix changes: one change per PR. Do not reformat or refactor files you are not fixing.
- Edit `CHANGELOG.md`, `docs/TODO.md` or other generated files by hand.
- Start an issue labelled `status: in progress`, or a big change (new stage, dependency, schema change) without an issue.

## Layout

- `src/rushes/cli.py` CLI; `pipeline.py` stage registry, layers, cache; `profiles.py` loading/validation;
  `schema.py` the single source of truth for profile keys; `hardware.py` GPU detection and encoder choice;
  `llm.py` optional model provider; `lint.py` text rules; `stages/*.py` one module per stage; `publish/` uploaders.
- `src/rushes/data/profiles/` built-in profiles (base, video types, `platforms/`, `hardware/`).
- `components/registry.yaml` every third-party component; `rushes deps docs` renders `docs/components/`.
- `skills/` agent skills (ours in `skills/rushes/`, vendored ones keep their LICENSE and UPSTREAM.md).
- `examples/sample-take/` CC0 test media used by the end-to-end test.
- Read a module's Invariants block before editing it and update each changed rule together with its test.

## Commands

```bash
uv sync --group dev --extra asr
uv run ruff check src tests
uv run ruff format --check src tests
uv run python scripts/check-change.py  # fast tests for this change (add --list to preview)
uv run ty check src                  # non-blocking
uv run pytest -q -n auto -m "not budget and not e2e and not smoke"  # units: what a PR's CI runs (fast tier)
uv run pytest -q                     # everything incl. the e2e video edit (needs ffmpeg): what runs on main after a merge
scripts/scrub_check.sh        # must pass before every commit
scripts/check-fast.sh            # run before every push: lint, format, lock, scrub, actionlint, zizmor (~1 min)
```

## Rules

1. Deterministic first. A model may propose; code validates and decides. Every stage works with no LLM.
2. Licences: core deps permissive only. GPL programs only as subprocesses. GPL/AGPL/source-available/non-commercial
   code or weights are opt-in plugins, never vendored, never defaults, flagged in the registry.
3. A new profile key goes in `schema.py` and `data/profiles/base.toml`, then regenerate
   `data/schema/profile.schema.json` and `docs/profile-reference.md` (`rushes profile schema [--markdown]`); tests
   check they are in sync.
4. A stage declares every profile section or key it reads in `@stage(reads=...)`; the cache depends on it.
5. Uploaders always send privacy explicitly, default private, read it back; public needs an explicit flag; tests cover it.
6. No personal data, hostnames, absolute home paths, secrets or tracking links anywhere in the repository.
7. Only CC0 / public-domain media (US government works such as NASA footage count), with a MANIFEST.md.
8. Pull requests: Conventional Commit title, one change per PR, tests and a `changelog.d/<PR number>.<type>.md` (or `+slug.<type>.md`) fragment (never a `CHANGELOG.md` edit) for `src/` changes, `scripts/scrub_check.sh` clean, the
   template filled in. CONTRIBUTING.md "How a PR gets merged" and "What the PR bot checks" are the merge rules; run
   `python3 scripts/pr_review.py --pr N --dry-run` to see what the PR bot will say. No tool trailers in commits or PRs.
9. CI has two tiers with the same check names: a PR runs the fast tier (units only, minutes); every push to `main`, so
   every merge, runs the full tier (end-to-end video edit, smoke, budgets). The coverage limit is enforced only with `full-ci`. There is no merge queue:
   a maintainer squash-merges a PR once its required checks are green. The full tier therefore sees your change only
   after it landed, unless the PR carries the label `full-ci`: ask for it on changes to the pipeline, stages or
   rendering. If the full tier fails on `main`, fixing or reverting comes before new work. A PR's checks leave out what
   the change cannot reach (`scripts/ci/affected.py`); a test that reads `docs/`, `ui/`, `site/`, `desktop/` or a
   top-level document must be listed in `tests/outside.py`, and fails until it is.
10. Our best examples live in one hub, `docs/assets/showcase.toml`: the README picture, the edited video, thumbnails,
    studio pictures, the feature list. When your change makes a better one, or adds a feature or screen users will see,
    update the hub and every place it lists (README, docs, website) without being asked. `scripts/showcase_check.py`
    fails while a place in this repository is behind; `--site` also checks the website and lists what to look at again.
11. New code that computes something goes into `blood/` from the start, as one whole block and not as one library call per
    small function. Blood stays optional and off by default, and a complete Python version stays beside it with equal
    results. Not for models, FFmpeg, the web interface or `stages/qa.py`. A pull request with new computing code outside
    Blood says why in one line. How: [blood/README.md](blood/README.md).
