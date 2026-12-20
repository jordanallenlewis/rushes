<!-- Title: a Conventional Commit subject, e.g. `fix(captions): keep cards clear of the chapter strip`. It becomes the
commit message on main (squash merge). The PR bot comments with anything to fix; see CONTRIBUTING.md. -->

## What and why

<!-- What does this change and why? Link the issue it closes, e.g. "Closes #123" (big changes start with an issue). -->

## How I verified it

<!-- Commands you ran and what you saw. For a behaviour change, say which test covers it. -->

## Checklist

- [ ] One change in this PR; the title is a Conventional Commit subject: `type(scope): subject`
- [ ] Tests added or updated for behaviour changes (CI wants changed lines under `src/` at least 80% covered)
- [ ] `uv run ruff check src tests` and `uv run ruff format --check src tests`
- [ ] `uv run pytest -q -n auto` (including e2e; needs ffmpeg). PR CI runs units only; e2e runs on `main` after the merge, or on the PR with the label `full-ci`
- [ ] `scripts/scrub_check.sh`
- [ ] A changelog fragment `changelog.d/<PR number>.<type>.md` for a change under `src/` (not an edit to `CHANGELOG.md`)
- [ ] Docs updated (stage page, CLI reference, profile reference regenerated if the schema changed, registry entry for a new tool)
- [ ] New dependencies are permissively licensed, or an opt-in plugin flagged in `components/registry.yaml`
- [ ] No secrets, personal paths or hostnames, no binaries or media (only reviewed CC0 / public-domain assets)
- [ ] I wrote or reviewed every line; no tool-generated trailers or session links in commits or this description
