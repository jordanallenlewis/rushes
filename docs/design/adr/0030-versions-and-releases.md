# 0030: Semantic Versioning, one feature release about every four weeks

## Status
Accepted.

## Date
2027-01-01

## Context
Rushes said it followed [Semantic Versioning](https://semver.org/), but between 29 and 31 December 2026 it published nine
versions. Most of them added features under a patch number, and 0.4.7.1 has four numbers, which the standard does not
allow. The number told people nothing, and the app kept asking them to update.

What others do, from their GitHub releases of the year up to 2027-01-01 (versions with new features only):

| Project | Feature releases | Middle gap |
|---|---|---|
| OBS Studio | 4 | 94 days |
| OpenShot | 4 | 62 days |
| Shotcut | 7 | 54 days |
| Immich | 9 | 36 days |
| Home Assistant | 9 | 28 days |
| VS Code | 46 | 7 days |

Kdenlive has [three feature releases a year](https://kdenlive.org/), each followed by three with fixes. VS Code ships
[later fixes of a version as patch numbers from its release branch](https://github.com/microsoft/vscode/wiki/Release-Process).
Between the feature releases they all publish fixes only, and eager people get a test version.

## Decision
**The number.** Three numbers, as in Semantic Versioning. Never a fourth.

| Change | Before 1.0 | From 1.0 |
|---|---|---|
| Something stops working as before | 0.**X**.0 | **X**.0.0 |
| Something new, or something works differently | 0.**X**.0 | 1.**X**.0 |
| Fixes only | 0.4.**X** | 1.4.**X** |

The number follows from what is inside. It is not reserved for a theme. 1.0 comes when [its promises](../../ROADMAP.md) hold.

**When.**
- **Feature release:** about every four weeks, never less than three weeks after the last one. Nothing worth it, no release.
  A release candidate is out for at least three days first.
- **Fix release:** fixes are collected and published together, at most once a week.
- **At once:** only for lost work, a security or privacy fault, or a Rushes that cannot be installed, started or finish a
  video. Its notes start with `Urgent fix:` and the reason.
- A feature release with a security fix may come sooner than three weeks.

**What is no reason for a release:** documentation, the website, tests, work inside the code that nobody notices, and new
versions of tools Rushes uses. They come with the next one.

**For people who want it sooner:** the [nightly](../../how-to/nightly.md). The app offers finished versions only.

A published version is never changed. A mistake is fixed in the next one.

## Consequences
- `scripts/release_notes.py check` refuses a tag that breaks these rules, before anything is published.
- New features wait up to four weeks for people who do not use the nightly.
- 0.4.7.1 stays readable for the apps that have it.

## Alternatives
- **Date as the number** (26.12, as Kdenlive does): says when, not whether an update is safe for a profile or a script.
- **Every week**, as VS Code: fits an editor for programmers with a large test team. A video project runs for days or weeks.
- **Ship when ready without limits**: what we did.
