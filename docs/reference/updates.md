# Signed update list

See [Settings → Updates](../how-to/plugins.md#check-for-updates) for the controls. Only the studio schedules
checks. An edit, opening a project, reading the list and looking for a renderer work offline.

## Publish a list

The release steward maintains one public asset, `catalog.json` on the Rushes release tagged `catalog-v1`.
The [reader](../../src/rushes/update_catalogue.py) uses the same address for every system. Keep it a
pre-release so it cannot displace the desktop app's latest release.
[Serial 1](../../components/update-list.json) offers no upgrades and has no withdrawals. It expires at 00:00 UTC
on 1 April 2027. Publish a higher serial before then.

1. Wait seven days after discovery. Review the upstream changes, licences, permissions, fees, helpers
   and lockfiles. Get a clean install and a comparison against the accepted example on each listed
   system. Record the results in the release pull request. Keep a changed licence or runtime out of
   automatic eligibility until the studio supports its terms and the owner accepts them.
2. Update `components/update-list.json` using the table below. Use a higher serial even when only
   extending the expiry. Carry forward withdrawals. List each exact upgrade path separately.
   Publish the tested files before offering them. Download links must be public HTTPS links.
3. After review and merge, prepare and sign the bytes in the release environment. Use the existing
   [desktop update key](../desktop.md#what-is-signed-and-how-to-check-it) with the standard prehashed
   minisign format. Keep the private key in the signing environment. The packaging step verifies the
   detached signature using the public key that ships with Rushes.
4. Publish only the verified envelope. Check a clean installation and a machine with a previous list.
   For a withdrawal, give the reason and the safe replacement. Include a tested route away from the withdrawn version.

## First publication

From the merged checkout with the development environment active, point `SIGNING_KEY_FILE` at the
desktop update key in minisign format and `RUSHES_TEST_BLOODSHOT_PACKAGES` at the folder of
[reviewed ZIPs](bloodshot.md#reproduce-the-linux-release).
Run the following in Bash with `minisign` and an authenticated `gh`. Only the steward signs.

```bash
set -euo pipefail
work=$(mktemp -d)
python scripts/update_catalogue.py components/update-list.json "$work/payload"
minisign -S -s "$SIGNING_KEY_FILE" -m "$work/payload"
python scripts/update_catalogue.py "$work/payload" "$work/catalog.json" --signature "$work/payload.minisig"
python scripts/publish_catalogue.py "$RUSHES_TEST_BLOODSHOT_PACKAGES" "$work/catalog.json"
```

The [publisher](../../scripts/publish_catalogue.py) checks the size and SHA-256 of every ZIP marked
`reviewed: true` in the installer's catalogue and verifies the signed list against `components/update-list.json`
before contacting GitHub. It skips packages awaiting [native checks](bloodshot.md#check-both-scenes-on-each-system).
It publishes the reviewed ZIPs on `bloodshot-0.1.0`, then `catalog.json` on `catalog-v1`. Both are pre-releases
with `--latest=false`. It leaves existing files alone. For later reviewed lists, repeat the signing
steps and replace only the envelope with `gh release upload catalog-v1 "$work/catalog.json" --clobber`.

## Check a clean install

After 0.4.5 reaches PyPI, use Linux x64 with FFmpeg, ffprobe and jq. Empty data and cache folders
force both downloads. Check the result even when the command succeeds. A failed check also returns JSON.

```bash
set -euo pipefail
clean=$(mktemp -d)
python3 -m venv "$clean/venv"
source "$clean/venv/bin/activate"
python -m pip install 'rushes[serve]==0.4.5'
export RUSHES_DATA="$clean/data" RUSHES_CACHE="$clean/cache"
rushes updates check --json | jq -e '.ok and .data.checked != null and .data.why == null and all(.data.items[]; .update == false)'
jq -e '.serial == 1' "$RUSHES_DATA/updates/catalogue.json"
rushes plugins install graphics/bloodshot --yes
rushes plugins list --json | jq -e '.data.plugins[] | select(.id == "graphics/bloodshot") | .ready and .installed_version == "0.1.0"'
```

All three checks should print `true`. A ready film has passed its sample render.

## File format

The envelope has exactly `catalogue` and `signature`. The signature is the second line of the detached
minisign file, an `ED` packet with the release key ID. The signed bytes are the catalogue encoded by
Python's `json.dumps` with sorted keys, compact separators, ASCII escapes and no final newline.
The entire download is limited to 4 MiB. Signature comments carry no update instructions.

| Field | Required value |
| --- | --- |
| `schema` | `rushes.catalogue/1` |
| `serial`, `expires` | Positive integers below 2⁵³. Expiry is in Unix seconds. |
| `releases` | List of exact approved transitions. An empty list is valid. |
| `withdrawn` | List of objects with `id`, `version` and a short `reason`. |

Each release includes `id`, `system`, `rushes`, `from`, `version`, `licence`, `terms`, `notes` and
`files`. Use the installed ID and version from `rushes updates list --json`, the exact platform such as
`linux-x64`, and the exact Rushes package version. Use the registry licence and the plugin terms verbatim.
Use an empty string for terms on models and programs. Include plain release notes. Every file has a
single relative `name`, byte `size`, lowercase `sha256` and HTTPS `url`.

- Graphics plugins also require `adapter`, `unpacked_bytes` and `tree_sha256`. Supply one `plugin.zip`.
  At the root put the complete runtime, its licences and helpers, with regular files and no links.
  Exclude caches and the local `rushes-install.json`. Compute the tree hash as SHA-256 over the canonical
  JSON map from slash-separated relative names to file SHA-256 values. Sum the uncompressed file sizes.
  Cinetic needs its scripts and Python wheels installed privately. HyperFrames needs a complete locked
  installation including `runtime/node` and `runtime/browser/chrome-headless-shell` on Linux and macOS.
  Windows uses `runtime/node.exe` and `runtime/browser/chrome-headless-shell.exe`.
  Keep Node's `LICENSE` in `runtime`, the browser's `ABOUT` and `LICENSE.headless_shell` beside the
  executable, and the original npm and Python wheel licences with their packages.
- For a local model, keep the registry filenames in order. The original version is the first file's
  SHA-256. Only approved core formats with a local check qualify. For speech, include the model,
  vocabulary, configuration, tokenizer and a reviewed `check.wav` containing “Long silences” from
  the [public-domain sample](../../examples/sample-take/MANIFEST.md).
- A managed DeepFilterNet update supplies the executable under its original name. A private browser
  and Node travel with their plugin. External programs and personal copies keep their own installers.
  The list cannot introduce a new installer, command or plugin ID.

## Selection and recovery

A single daily attempt time is shared between studio tabs. A rejected list leaves the previous verified
list and date intact. Expiry stops new installs. It preserves existing copies and known withdrawals.
The signed list is independent of the app's own updater.

Rushes stages files in its data folder under `updates/versions`, named by the hash of the signed release
entry. The installer checks size, hashes and space, tries each candidate privately and checks the
approved list again before changing `updates/active.json` by atomic rename. A failure or interruption
before the rename leaves every prior selection in place. A failed sample suppresses another offer of
the same release entry. A complete cached download can be reused while the list is valid.

The original installation stays in place. The selection records the previous version and the history
of tested versions. Approved storyboards keep the selected release hashes. Older approvals use the
original files. Each plugin choice also carries the exact version, template and file evidence.
If you explicitly remove a plugin, its managed copies go too. A missing or withdrawn required version
cannot be silently replaced by a newer one.
