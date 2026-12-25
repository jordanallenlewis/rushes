#!/usr/bin/env bash
# Run before every push: the fast gates CI runs first (about 30 s), so a push does not fail on lint, format, a stale
# lockfile, the scrub check, an unpinned action or a workflow error. Needs uv. `scripts/check-fast.sh --fix` formats first.
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
step() { local name=$1; shift; if out=$("$@" 2>&1); then echo "ok    $name"; else echo "FAIL  $name"; echo "$out" | tail -25 | sed 's/^/      /'; fail=1; fi; }

if [ "${1:-}" = "--fix" ]; then uv run --only-group dev ruff check --fix src tests >/dev/null 2>&1; uv run --only-group dev ruff format src tests >/dev/null 2>&1; fi
step "ruff check" uv run --only-group dev ruff check src tests
step "ruff format --check (fix: scripts/check-fast.sh --fix)" uv run --only-group dev ruff format --check src tests
step "uv lock --check" uv lock --check
step "scrub check" scripts/scrub_check.sh
step "one word, style (fix: python3 scripts/style_word.py --fix)" uv run --only-group dev python scripts/style_word.py
step "showcase hub" uv run --only-group dev python scripts/showcase_check.py
step "changelog fragments build" uvx --from 'towncrier==26.9.0' towncrier build --draft --version next
step "CI policy tests (title rules, pr-review rules)" uv run pytest -q -p no:cacheprovider tests/test_ci_scripts.py tests/test_pr_review.py
pinned() { ! grep -nE '^\s*(-\s*)?uses:\s*[^.][^@]*@' .github/workflows/*.yml | grep -vE '@[0-9a-f]{40}( |$)'; }
step "every action pinned by SHA" pinned
if command -v actionlint >/dev/null; then step "actionlint" actionlint
else step "actionlint (via uvx)" uvx --from 'actionlint-py==1.7.12.25' actionlint; fi
step "zizmor" uvx 'zizmor==1.33.1' --offline --min-severity low .github/workflows

[ $fail = 0 ] && echo "all fast gates pass: push" || { echo "fix the above before pushing"; exit 1; }
