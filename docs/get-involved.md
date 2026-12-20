# Get involved

Rushes is a free, open-source video editor that runs AI on your own machine: you steer every edit, or let it run hands-off.
It gets better when more people use it, break it and fix it. This is the one page that says where to start, with or
without code. Where the project is heading is on the [roadmap](../ROADMAP.md).

## With code

1. **Set up** in about five minutes: [CONTRIBUTING.md](../CONTRIBUTING.md#development-setup-about-5-minutes). No GPU and
   no model downloads are needed for the unit tests.
2. **Pick an issue.** Each one names the files to touch, how to test it and when it is done. Comment on it to claim it;
   anything labelled `status: in progress` is taken.

   | Size | Label | Roughly |
   |---|---|---|
   | Small | [good first issue](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3A%22good+first+issue%22) | about an hour, self-contained |
   | Medium | [help wanted](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3A%22help+wanted%22) | about a day |
   | Large | [project](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3Aproject) | about a week, with a maintainer mentoring you |

3. **Open a pull request.** The rules are in [CONTRIBUTING.md](../CONTRIBUTING.md#how-a-pr-gets-merged). Your first
   merged PR adds you to the README's contributors table, and the release notes thank you by name.

More places to start:

- **The official agent skills** ([#577](https://github.com/jordanallenlewis/rushes/issues/577),
  [#578](https://github.com/jordanallenlewis/rushes/issues/578),
  [#579](https://github.com/jordanallenlewis/rushes/issues/579),
  [#580](https://github.com/jordanallenlewis/rushes/issues/580)): a `SKILL.md` to edit a take end to end, one to make
  Shorts from a long video, one to review a finished video and apply notes, and `rushes skills install`. Good if you
  work with an AI agent every day.
- **Plug-ins**: a profile, a graphics template, a provider, a sound pack or a language, with no change to the pipeline
  ([CONTRIBUTING.md](../CONTRIBUTING.md#plug-in-surfaces)).
- **A quality gate** that turns a review comment into code.
- **The queue by priority.** Work is ordered `P0` (broken, fix now) to `P3` (later), then by milestone. Filter issues
  by `priority: P0`, or run `python3 scripts/gen_todo.py --stdout` for the live list.
- **A coding agent?** Point it at [AGENTS.md](../AGENTS.md).

## Without code

- **Test on your GPU and your OS.** Run `rushes doctor` and a take of your own, then report what happened in
  [Discussions](https://github.com/jordanallenlewis/rushes/discussions) or, if it is a bug, in an issue with the
  output of `rushes doctor` (plain text: look it over first, and replace any path that has your user name in it). macOS and Windows reports are the most wanted
  ([#101](https://github.com/jordanallenlewis/rushes/issues/101)).
- **Share an edit.** Post what you made in
  [Show and tell](https://github.com/jordanallenlewis/rushes/discussions/categories/show-and-tell), with the profile
  and the keys you changed.
- **Improve the docs.** Fix a step that did not work, or write the page you wished existed. Pages follow
  [Diátaxis](https://diataxis.fr/): [how the docs are laid out](README.md).
- **Triage.** Reproduce a bug and say so on the issue, close duplicates with a link, or ask the reporter for the one
  missing detail.
- **Ask or answer.** The [Start here](https://github.com/jordanallenlewis/rushes/discussions/322) discussion is the map;
  answering someone else's question counts.
- **Request a profile or a tool** with the [issue templates](https://github.com/jordanallenlewis/rushes/issues/new/choose)
  if there is a kind of video or a model Rushes should handle.
- **Sponsor** the work through the Sponsor button on the repository.

## Getting help

See [SUPPORT.md](../SUPPORT.md): questions and ideas go to Discussions, concrete bugs and requests go to issues,
security problems go privately ([SECURITY.md](../SECURITY.md)).

Please read the [Code of Conduct](../CODE_OF_CONDUCT.md). How the project is run is in
[GOVERNANCE.md](../GOVERNANCE.md), and the rules for the name and logo are in [TRADEMARKS.md](../TRADEMARKS.md).
