#!/usr/bin/env bash
# Fails if the repository contains personal data, private hostnames/paths, tracking links or secrets.
# Runs in CI and before every commit; `--history` also scans all past commits (blobs, messages, emails). Extra private patterns (one regex per line) can be supplied in a file named by
# $RUSHES_SCRUB_EXTRA that is never committed.
set -euo pipefail
cd "$(dirname "$0")/.."

# Built from fragments so this file does not match itself.
P=(
  'jor''dan'                   # a maintainer's name must never appear in content (commit metadata is not content)
  '/ho''me/'                   # absolute home paths
  '\bax''1\b'                  # private hostnames
  'trin''ity'
  '\bhq''-'
  'utm''_'                     # tracking parameters
  'Schib''sted'                 # private fonts
  # Maintainer personal-brand assets: official Rushes material uses only the Rushes identity
  # (docs/assets/brand/README.md), never a maintainer's own logo, sting, palette or brand fonts.
  '\bJ''AL\b'                   # personal brand name (also its fonts, e.g. its Display face)
  'J-''mark'
  'ja''l-(playground|site|mono)'  # personal logo files
  'logo''-v3'
  'J''ALSerif'
  'headshot''-studio'
  'intro''_jal'                 # personal intro sting
  '\b(2e86''ff|ff5a''36|ffc9''14|1021''3f|a2b9''d5|3d5a''85|e2e9''f3|c4d3''e6|7038''3b|7064''2e|183d''75|f2a9''00|7db6''ff)\b'  # personal brand colours
  'BEGIN [A-Z ]*PRIVATE ''KEY'
  'gh[pousr]_[A-Za-z0-9]{3''0,}'
  'github_pat_[A-Za-z0-9_]{2''0,}'
  'sk-ant-[A-Za-z0-9_-]{2''0,}'
  'AKIA[0-9A-Z]{1''6}'
)
if [[ -n "${RUSHES_SCRUB_EXTRA:-}" && -f "$RUSHES_SCRUB_EXTRA" ]]; then
  while IFS= read -r l; do [[ -n "$l" && "$l" != \#* ]] && P+=("$l"); done < "$RUSHES_SCRUB_EXTRA"
fi
pat=$(IFS='|'; echo "${P[*]}")
# The project's own public addresses (repository, raw files, container image) carry the account name, and the owner's
# name (the maintainer) and links to his site that carry the three UTM parameters (campaign rushes) are allowed (project ownership, see GOVERNANCE.md);
# they are the only allowed forms of it. Exact-match only: any other use of the name still fails.
OWN='(github\.com|raw\.githubusercontent\.com|ghcr\.io)/''jor''danallenlewis/rushes(\.git)?([/#:@"'"'"'`)>[:space:]]|$)|Jor''dan Allen( Lewis)?|jor''danallenlewis\.com/\?ut''m_source=[a-z0-9-]+&ut''m_medium=[a-z0-9-]+&ut''m_campaign=rushes|jor''danallenlewis\.github\.io/rushes(/[^[:space:]"'"'"'<>)]*)?([[:space:]"'"'"'<>)]|$)'
HANDLE='jor''danallenlewis'
# The Sponsors page URL names the account's handle: allowed in that exact form (https://github.com/sponsors/<handle>) only.
SPONSORS='https://github\.com/sponsors/'"${HANDLE}"'([^[:alnum:]_-]|$)'
own() { sed -E "s,${SPONSORS},https://github.com/sponsors/<owner>\\1,Ig; s,${OWN},<repo>\\3,Ig"; }

# Test fixtures that exist to exercise the secret scanner are allowed their fake keys only.
files=()  # no mapfile: macOS comes with bash 3.2
while IFS= read -r f; do files+=("$f"); done < <(git ls-files --cached --others --exclude-standard 2>/dev/null || find . -type f -not -path './.git/*')
fail=0
for f in "${files[@]}"; do
  [[ -f "$f" ]] || continue
  case "$f" in *.mp4|*.wav|*.jpg|*.png|*.webp|*.gif|*.onnx|*.bin) continue;; esac
  hits=$(grep -nIiE "$pat" "$f" | own | grep -iE "$pat" || true)
  if [[ "$f" == .github/CODEOWNERS ]]; then  # owners are GitHub handles: the account's handle is allowed there
    hits=$(grep -nIiE "$pat" "$f" | own | sed -E "s,@${HANDLE}([[:space:]]|$),@<owner>\\1,Ig" | grep -iE "$pat" || true)
  fi
  if [[ "$f" == README.md ]]; then  # the owner's own cell in the Contributors table (scripts/contributors.py writes it): exact form only
    cell="<td align=\"center\" valign=\"top\" width=\"20%\"><a href=\"https://github\.com/${HANDLE}\"><img src=\"https://github\.com/${HANDLE}\.png\?size=100\" width=\"100px;\" alt=\"${HANDLE}\"/>"
    work="<a href=\"https://github\.com/${HANDLE}/rushes/pulls\?q=is%3Apr\+is%3Amerged\+author%3A${HANDLE}\" title="
    hits=$(grep -nIiE "$pat" "$f" || true)
    hits=$(sed -E "\\|^[0-9]+: *${cell}|{ s|${cell}|<owner's picture>|; s|${work}|<owner's work>|g; }" <<<"$hits")  # on its own: an error here stops the check
    hits=$(own <<<"$hits" | grep -iE "$pat" || true)
  fi
  if [[ "$f" == .github/FUNDING.yml ]]; then  # the Sponsor button names the account's handle: allowed there, exact form only
    hits=$(grep -nIiE "$pat" "$f" | own | sed -E "s,^([0-9]+:github: \\[)${HANDLE}\\]$,\\1<owner>],I" | grep -iE "$pat" || true)
  fi
  if [[ "$f" == tests/test_lint_scan.py || "$f" == src/rushes/stages/scan.py ]]; then
    hits=$(grep -viE 'AKIA|BEGIN|gh\[|sk-ant|github_pat' <<<"$hits" || true)
  fi
  if [[ -n "$hits" ]]; then echo "$f:"; sed 's/^/  /' <<<"$hits"; fail=1; fi
done

# Media metadata must not carry personal tags.
if command -v ffprobe >/dev/null; then
  for f in $(printf '%s\n' "${files[@]}" | grep -E '\.(mp4|mov|wav|m4a)$' || true); do
    tags=$(ffprobe -v error -show_entries format_tags -of default=nw=1 "$f" | grep -viE 'major_brand|minor_version|compatible_brands|encoder|creation_time' || true)
    [[ -z "$tags" ]] || { echo "$f metadata: $tags"; fail=1; }
  done
fi

# --history: also scan every blob in every commit and every commit message (run before making the repository public).
if [[ "${1:-}" == "--history" ]]; then
  revs=$(git rev-list --all)
  hist=$(git grep -nIiE "$pat" $revs -- . ':!*.mp4' ':!*.wav' ':!*.jpg' ':!*.png' ':!*.webp' ':!*.gif' 2>/dev/null \
    | grep -vE '^[0-9a-f]{40}:(tests/test_lint_scan\.py|src/rushes/stages/scan\.py):.*(AKIA|BEGIN|gh\[|sk-ant|github_pat)' \
    | cut -d: -f2- | own | grep -iE "$pat" | sort -u || true)
  if [[ -n "$hist" ]]; then echo "history:"; sed 's/^/  /' <<<"$hist"; fail=1; fi
  msgs=$(git log --all --format='%H %B' | grep -nIiE "$pat|co-authored-by|generated with|claude-session" || true)
  if [[ -n "$msgs" ]]; then echo "commit messages:"; sed 's/^/  /' <<<"$msgs"; fail=1; fi
  emails=$(git log --all --format='%ae%n%ce' | sort -u | grep -v '@users.noreply.github.com$' || true)
  if [[ -n "$emails" ]]; then echo "non-noreply commit emails:"; sed 's/^/  /' <<<"$emails"; fail=1; fi
fi

if command -v gitleaks >/dev/null; then
  gitleaks detect --no-banner --redact -s . || fail=1
elif [[ -n "${REQUIRE_GITLEAKS:-}" ]]; then
  echo "gitleaks is required here and not installed"; fail=1
else
  echo "note: gitleaks not installed locally; CI runs it"
fi

if [[ $fail -ne 0 ]]; then echo "scrub check FAILED"; exit 1; fi
echo "scrub check passed (${#files[@]} files)"
