# Try the latest main (nightly builds)

Every day at 09:17 UTC, when `main` has changed and its required CI is green, a workflow tests it on Linux, macOS and
Windows (Python 3.11 and 3.13; the Linux results gate publishing, macOS and Windows are reported only until the suite passes there) and publishes a **nightly**: a rolling GitHub pre-release called
[`nightly`](https://github.com/jordanallenlewis/rushes/releases/tag/nightly) and a container image. Nothing goes to PyPI.

A nightly is **unstable**: it is whatever `main` was last night. Use a release for real work.

## In the desktop app

Open **Settings, Updates** and switch on **Get nightly versions**. The app looks at once and offers the newest nightly like
any other update: **Update and restart** installs it. While the switch is on, each new nightly is offered too, and a
release as soon as it is newer than the nightly you run.

**To go back,** switch it off and choose **Go back and restart**. That installs the newest release, which can be older than
the nightly. Your projects and settings stay, but a release may not know something that a nightly saved in a project.

- The switch is off unless you turn it on. Until then the app never asks for nightlies.
- The apps of a night appear about an hour after its wheel, when Windows, macOS and Linux have all been built, installed
  and started. If one of them fails, the last good nightly stays.
- If a nightly does not open the studio twice in a row, the next start offers the version that worked before, or the newest
  release if that was a nightly too.
- The `.deb` cannot update itself, so it has no switch. Nor does an app that is older than the switch.
- The installers are on the [`nightly`](https://github.com/jordanallenlewis/rushes/releases/tag/nightly) page too. Installing a
  nightly by hand does not turn the switch on: the app then offers the way back to the release.

## Versions

A nightly is a PEP 440 development release of the next version, with the build date as the dev number:
`0.3.0rc2.dev20261211` (after `0.3.0rc1`) or `0.4.0.dev20261211` (after `0.3.0`). It sorts after the release it follows and
before the one it leads to. `rushes --version` prints it. Each night replaces the last one: the `nightly` tag moves and
all assets are replaced.

## Install the wheel

```bash
pipx install --force https://github.com/jordanallenlewis/rushes/releases/download/nightly/rushes-<version>-py3-none-any.whl
```

`<version>` is in the release title and notes (for example `0.3.0rc2.dev20261211`). To get the name from the command line:

```bash
export GH_REPO=<owner>/rushes   # <owner>: the account that owns this repository
gh release view nightly --json assets --jq '.assets[].name'
gh release download nightly --pattern '*.whl' --pattern SHA256SUMS
```

With extras, install the downloaded file: `pipx install --force "rushes[asr,align] @ file:///path/to/rushes-<version>-py3-none-any.whl"`.
With uv: `uvx --from <wheel URL or file> rushes --help`. You still need FFmpeg on your `PATH` (README, Install).

## Run the container image

```bash
docker pull ghcr.io/jordanallenlewis/rushes:nightly              # the latest nightly
docker pull ghcr.io/jordanallenlewis/rushes:nightly-20261211     # one night (kept for 30 days)
docker run --rm ghcr.io/jordanallenlewis/rushes:nightly --version
```

It is the CPU image (linux/amd64 and linux/arm64), built the same way as the release image, with an SBOM and build
provenance attached by BuildKit.

## Check what you downloaded

The release carries `rushes-<version>-py3-none-any.whl`, `rushes-<version>.tar.gz`, `rushes-<version>.cdx.json` (a
CycloneDX SBOM of the locked runtime dependencies) and `SHA256SUMS`.

```bash
sha256sum --check --ignore-missing SHA256SUMS      # macOS: shasum -a 256 -c SHA256SUMS
gh attestation verify rushes-<version>-py3-none-any.whl --repo <owner>/rushes
```

`gh attestation verify` checks the signed build provenance: that GitHub Actions built this file from this repository
(`.github/workflows/nightly.yml`), at the commit named in the release notes.

## When the nightly breaks

A night with a failed job, or one cancelled at its time limit, opens one issue, "Nightly build failing", with the run link and those jobs; the next good night
closes it. The previous nightly stays in place meanwhile.

The build is the newest of the last 20 commits on `main` whose required CI is green and whose `.github/workflows` equal
`main`'s (GitHub does not let the workflow's token tag or release a commit with older workflow files), so a `main` that
keeps moving does not starve it. A night is skipped (not failed) when that commit is the one the `nightly` tag already
points at, or when none of the 20 qualifies.

To build one on demand: Actions, Nightly, Run workflow. Tick *force* to rebuild when nothing is newer, or give a full
commit id in *sha* to build that commit of `main` (its required CI must be green and its workflow files equal `main`'s).
