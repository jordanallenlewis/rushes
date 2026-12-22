# 0023: Signed-in agent programs are the user's own choice; a key or a local model is the documented route

## Status
Accepted.

## Date
2026-12-22 (terms read on 2026-12-21 and 2026-12-22)

## Context
Rushes can start an agent program that the user installed and signed in to: Claude Code (`claude`) and Codex (`codex`).
A plan for one person may pay for that program. Issue #589 asks what each vendor says about another program starting it.
This is a reading of public pages, not legal advice.

### Claude Code: unclear for another program that starts it
From [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance) (no date shown):

- "Nor does it prevent an end user from signing in to the unmodified Claude Code binary with their own Claude
  subscription"
- "Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route
  requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users."
- "Developers building products or services that interact with Claude's capabilities, including those using the Agent
  SDK, should use API key authentication through Claude Console or a supported cloud provider."

The user signing in to the unmodified program is fine. Offering a login or handling credentials is not. Whether a local
program that starts the user's own `claude` counts as routing requests is not said.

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
- **A signed-in program stays available as the user's own choice**, never a default and never switched on by a profile
  someone else wrote. The studio and the docs say that the vendor recommends a key for automation, and link here.
- **Rules that hold whatever the terms say:** Rushes starts the vendor's unmodified program. It never offers a vendor
  login, never reads, stores or passes on a credential, never works around a limit, and never shares one person's plan
  with another person.
- **No release, README or launch material sells Rushes as a way to use a consumer plan.**
- **Re-check** before every minor release, and when a vendor announces a change. A vendor that says no loses its adapter
  in the next release; one that says yes gets this page updated.

## Consequences
- People who already use these programs keep the option, and know what is not settled.
- Rushes Cloud and shared installs use keys only.
- `rushes agent` leaves its spike status only when a vendor's answer is clear.
