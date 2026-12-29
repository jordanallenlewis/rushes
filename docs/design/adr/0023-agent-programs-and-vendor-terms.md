# 0023: Signed-in agent programs are the user's own choice; a key or a local model is the documented route

## Status
Accepted.

## Date
2026-12-22 (terms read on 2026-12-21 and 2026-12-22)

## Context
Rushes can start an agent program that the user installed and signed in to: Claude Code (`claude`) and Codex (`codex`).
A plan for one person may pay for that program. Issue #589 asks what each vendor says about another program starting it.
This is a reading of public pages, not legal advice.

### Claude Code: allowed with conditions
From [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance) (no date shown, read 2026-12-22). Its
section "Can customers offer Claude Code in their products?" covers running Claude Code in a product:

- It "requires agreeing to our Commercial Terms of Service and complying with the conditions below".
- "**The Claude Code binary must not be modified.**" No sign-in method built into it may be removed or restricted.
- "Each end user must authenticate with their own Anthropic API key, Claude subscription plan credentials, or 3P
  inference provider credential".
- The name may be used in plain text, not as part of a product name or logo.

The limits, from the same page:

- "Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route
  requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users."
- "sign-in to a Claude account must complete through Anthropic's own flow."
- "Developers building products or services that interact with Claude's capabilities, including those using the Agent
  SDK, should use API key authentication".

So a user's own plan is fine inside the unmodified program that the user signed in to. Rushes may open that program's own
sign-in, but may not have a Claude login of its own or handle the token. Where running the program ends and routing
requests begins is not spelled out for single text requests.

### Codex: unclear for another program that starts it
- The [non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) and
  [sign-in](https://learn.chatgpt.com/docs/auth) pages (no date shown) say that `codex exec` uses the saved sign-in, and
  recommend an API key for automation. The [plans page](https://learn.chatgpt.com/docs/pricing) lists `codex exec` and
  scripted workflows for paid plans.
- [Terms of Use](https://openai.com/policies/row-terms-of-use/) (effective January 1, 2026): "You may not share your
  account credentials or make your account available to anyone else". Under what users cannot do: "Automatically or
  programmatically extract data or Output (defined below)."

Scripts of the user's own are described. An application that starts the user's `codex` is not mentioned.

## Decision
- **An API key or a local model is the documented route** for AI services in Rushes. Local stays the default.
- **A signed-in program is available as the user's own choice**, never a default and never switched on by a profile
  someone else wrote. The studio may start the program's own sign-in, which finishes in the vendor's window or page.
- **Rules that hold whatever the terms say:** Rushes starts the vendor's unmodified program. It never offers a vendor
  login, never reads, stores or passes on a credential, never works around a limit, and never shares one person's plan
  with another person.
- **No release, README or launch material sells Rushes as a way to use a consumer plan.**
- **Re-check** before every minor release, and when a vendor announces a change. A vendor that says no loses its adapter
  in the next release; one that says yes gets this page updated.

## Consequences
- People who already use these programs keep the option, and know what is not settled.
- `rushes.cloud` and shared installs use API keys only.
- The maintainer accepts Anthropic's commercial terms before a release bundles or offers Claude Code as a feature.
- `rushes agent` stays a beta command until then, and for Codex until OpenAI's answer is clear.
