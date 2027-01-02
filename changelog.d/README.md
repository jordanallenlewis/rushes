# Changelog fragments

Every pull request that changes what a user notices adds one file here instead of editing `CHANGELOG.md`. Separate
files never conflict, so pull requests stop blocking each other. The release turns them into the next `CHANGELOG.md`
section ([towncrier](https://towncrier.readthedocs.io/)) and deletes them.

Name: `<PR number>.<type>.md`, for example `27.added.md`. Before the PR has a number, use `+<short-slug>.<type>.md`
(for example `+linkedin-preset.added.md`); either is fine.

Types: `added`, `changed`, `deprecated`, `removed`, `fixed`, `security`.

Content: one line, what a user notices, written for users rather than for the code. For example:

```
`rushes status` on a take folder that does not exist now fails with `take folder not found` and exit code 2.
```

Preview the next section: `uvx --from towncrier==26.9.0 towncrier build --draft --version next`.

At release (maintainers, [when](../docs/design/adr/0030-versions-and-releases.md)): a pull request labelled `release` runs
`uvx --from towncrier==26.9.0 towncrier build --yes --version X.Y.Z`, which writes the section into `CHANGELOG.md` and
deletes the fragments; it is merged before the tag is pushed, so the release notes come from that section.
Run `python3 scripts/contributors.py --check` before you tag: the release stops while someone with merged work is
missing from the README's Contributors table (`--write` adds them).
