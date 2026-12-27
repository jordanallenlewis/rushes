# Roadmap: the road to 1.0

Rushes is a free, open-source video editor that runs AI on your own machine: you steer every edit, or let it run hands-off.
Today it is in beta (0.x). Before 1.0 a minor release can change the CLI, profiles or output layout; patch releases
fix bugs. This page says what 1.0 means and where you can help. The live issue list for every milestone is in
[ROADMAP.md](../ROADMAP.md); GitHub milestones are the source of truth.

## What 1.0 promises

1. **Reliable, high-quality editing** of talking, screen and interview footage, on your own GPU. "Reliable" means every
   default format passes the quality gates on a public benchmark, with published speed and memory numbers.
2. **A command line and a local web app** that do the same job: start a run, read every decision, change it, re-run only
   what depends on it, sign off.
3. **A stable contract.** The CLI, profile schema, output layout and JSON/MCP interface do not break without a
   deprecation period and a migration command.
4. **Install and run on Linux, macOS and Windows**, documented, with `rushes doctor` output to compare against and the
   test suite green on all three in CI.
5. **Private by default.** Your footage and its transcript leave your machine only for something you set up or start: a hosted
   model, a worker, a source card, an agent or an upload. [Every case is listed](../SECURITY.md#what-can-use-the-network), and tests
   cover what is sent.
6. **Documented**: every page follows [Diátaxis](https://diataxis.fr/), with a check that catches drift.

Not part of 1.0: short-form action reels, planned for after it, and the [desktop app](desktop.md), which is
new: its installers come with the test versions of 0.4. Neither blocks 1.0. Rushes Cloud, the hosted service at
[rushes.cloud](https://rushes.cloud), is opening soon; it is separate from this roadmap, and Rushes OSS, the free, open
source version on your own computer, never depends on it. How the three compare: [which one to use](explanation/surfaces.md).

## Which milestones gate 1.0

| Milestone | Goal | Gates 1.0 |
|---|---|---|
| 0.3 Finish the first formats | Talking head, screen tutorial and the review loop end to end on every supported OS | Yes |
| 0.4 Steer the edit | The web studio: steer by conversation or notes, see progress, move between versions | Yes |
| 0.5 Short-form action reels | Action footage in, a vertical reel out | No, planned after 1.0 |
| 0.6 Edit anything | Every AI decision is an editable object that survives re-runs | No, ships when ready |
| 0.7 Formats proven on a public benchmark | Every default format passes the QA gates, with published numbers | Yes |
| 0.8 Publish and accessible outputs | Private-by-default publishing, accessible caption files | No, ships when ready |
| 0.9 Stable contract and trust | Stable CLI, schema, JSON/MCP and layout; install, docs and security on all three OSes | Yes |
| 1.0 Launch | Contract met, launch assets ready, announced | Yes |

## Where you can help now

The highest-priority open work is the P0 and P1 issues in milestone 0.3, then 0.4 and 0.9. Windows and macOS
testing ([#101](https://github.com/jordanallenlewis/rushes/issues/101), [#11](https://github.com/jordanallenlewis/rushes/issues/11))
and the install guides ([#119](https://github.com/jordanallenlewis/rushes/pull/119)) are the most direct way to bring 1.0 closer.
Everything else, from a first issue to a docs page to testing on your GPU, is on [Get involved](get-involved.md).

## Later

Ideas without a target release: export to editing suites, opt-in stock media and music services, generated media,
scheduled runs, watch folders and shared workspaces.

## How this page changes

Priorities are the `P0` to `P3` labels and the milestones on GitHub. The maintainer sets them and updates this page
when the 1.0 promise changes. The issue lists under each milestone refresh daily from GitHub.
