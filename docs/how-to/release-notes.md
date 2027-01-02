# Write the release notes

The GitHub Release for a tag shows that version's `CHANGELOG.md` section, word for word
(`scripts/release_notes.py notes <tag>`). The release PR, labelled `release`, builds the section from the
`changelog.d/` fragments. Before it merges, add a short opening above the generated lists so the release reads well
on its own: people see it in their GitHub feed, often before they ever open the README.

## Is it time for a release?

[ADR 0030](../design/adr/0030-versions-and-releases.md) decides. In short: new features about every four weeks as 0.X.0, after a
release candidate. Fixes collected for a week as 0.x.Y. At once only for lost work, security or privacy, or a Rushes that does
not install, start or finish a video. Before you tag, run `python3 scripts/release_notes.py check vX.Y.Z`. The release
workflow runs the same check and stops when a rule is broken.

## Shape of a section

```markdown
## [0.4.0] - YYYY-MM-DD

Rushes 0.4 <one sentence on what is new for the person editing, in their words>.

**[Watch the 0.4 film](<release asset .mp4>)** · made with Rushes from one raw take

### Highlights

- **Cutting.** <what an editor notices, one or two sentences>
- **Captions.** <…>
- **Studio.** <…>
- **Speed.** <a measured number from the benchmark clips, with the hardware it was measured on>

### Install

    pip install -U rushes

Upgrading from 0.3: <one line, or a link to the migration notes>.

### Added
<generated from changelog.d>

### Changed
<generated>

### Fixed
<generated>

Thanks to @handle, @handle and @handle for their first contributions.
[Quick start](https://github.com/jordanallenlewis/rushes#quick-start) ·
[Docs](https://github.com/jordanallenlewis/rushes/tree/main/docs) · [rushes.cloud](https://rushes.cloud)
```

## Rules

- **Minor releases (0.x.0)** get the full shape: opening sentence, film link, three to five highlights, install,
  thanks and links. Aim for at least 1,500 characters.
- **Patch releases (0.x.y)** may keep just the opening sentence, the generated lists and the install line.
- Highlights are grouped by what a person editing a video notices, not by module. One bold label and one or two
  plain sentences each.
- Every number is measured, with its hardware and clip named. No estimates, no "up to".
- Thank every human contributor by handle. Never credit tools or AI assistants.
- Nothing is promised for a future date. Planned work belongs in [ROADMAP.md](../../ROADMAP.md).
- Official Rushes material only: the Rushes name and its own look, no personal branding.
- The film is a release asset (keeps the repository small), made with Rushes itself. Leave the line out if there is
  no film for this release.

## Desktop downloads

The Release workflow publishes to PyPI and creates the GitHub release with `--latest=false`.
It watches for a delayed switch and restores the previous release only if GitHub selects the unfinished tag.
Leave Latest alone while [Desktop release](../desktop.md#5-try-it-then-release) checks the public downloads.
Only a newer final tag can become Latest. Alpha, beta and release candidates stay pre-releases.

If the Mac build still fails after retries, the steward can announce the missing Mac app in the notes
and explicitly release Linux and Windows with `gh workflow run desktop-release.yml --ref vX.Y.Z -f without_mac=true`.
This skips the Mac build and keeps all other checks. There is no Mac update for this version.
After either route, check that `gh release view --json tagName` shows the expected tag and that
`releases/latest/download/latest.json` names that version and the systems shipped.
