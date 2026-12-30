# Your Rushes account in the desktop app

Plan, 29 December 2026. A **taste** is a set of editing choices you can use again, from the length of a pause to
the colour of a caption. The **Taste Library** is where you make, find and keep tastes.

In the **first release**, save a taste on your phone, sign in at your desk and choose to see your saves.
Try it on your own footage without sending a frame. The site already keeps the list and Rushes can already
preview a taste locally. The **second release** lets you make a private taste on one computer and use it on
another, once we can protect it, recover it and handle changes made in both places.

## What a creator gets, in order

Rank balances time saved against work beyond sign-in. “Anyone” includes people who stay signed out.

| Rank | What you get | Use | Effort | Release |
|---|---|---|---|---|
| 1 | Save a taste on the website and find it under Saved in the app. | High | Small | 1 |
| 2 | Choose **Use this taste** on the website to open its preview in Rushes on this computer. | High | Tiny | 1 · Anyone |
| 3 | On a new computer, get back a taste you published without remembering its name or finding the file. | High | Small | 1 |
| 4 | See which computers are signed in and sign out a lost laptop from your phone. | High | Tiny | 1 |
| 5 | Keep your own unpublished tastes on both computers and recover them after a reinstall. | High | Large | 2 |
| 6 | Teach Rushes a name or spelling once and use it in captions everywhere. | High | Small | 2 |
| 7 | See what improved in a taste you use without telling the site which ones you installed. | Medium | Small | 2 · Anyone |
| 8 | Keep your usual project defaults and keyboard shortcuts when you change computers. | Medium | Small | 2 |
| 9 | Give each episode the same logo, colours and end card wherever you edit. | High | Medium | 2 |
| 10 | Recognise the account you are about to publish from by its name and picture in the corner. | Medium | Small | 1 |
| 11 | Pick your other computer on the same network and approve the pair without typing six digits. | Occasional | Large | 2 · last |

## One button and one confirmation

Today's sign-in is for sharing tastes only. The interactive CLI opens a browser, but the desktop
[panel](../../../ui/src/components/styles/SignIn.svelte) makes you open it, check a code on the site,
allow access, then confirm the account back in Rushes. Reserve that longer path for a second device.

1. Press **Sign in** from the sidebar, Account or the action you started. Keep the project, selection and any
   unsent text in place. Rushes opens the system browser itself. No copied code or password box in Rushes.
2. Use the existing website session. If necessary, sign in or create your Rushes account with Google or GitHub
   there first. Show the account, **Switch account**, system, app version, approximate country, time and rights.
   “Only continue if you just pressed Sign in on this computer.” **Show my website saves here** starts unchecked.
   Choose **Continue as …** to grant the permissions shown or **Cancel** to grant nothing.
3. The browser returns to this computer. Rushes verifies the answer, saves the sign-in, restores the window
   and puts keyboard focus back where you left off. Say “Signed in” with the account name. Resume a draft,
   never submit it. The browser says “You're signed in. You can close this tab.” No second question.

Use the [native app browser flow](https://www.rfc-editor.org/rfc/rfc8252.html#section-7.3)
with an authorisation code and [PKCE S256](https://www.rfc-editor.org/rfc/rfc9700.html#section-2.1.1).
For each attempt the engine makes a fresh secret, sends its hash first and uses an independent random
`state` to recognise the reply. There is no secret built into the app.

- Before launch, listen on a free port reachable only from this computer, separate from the studio.
  The site allows only a numeric loopback address, that port and the fixed `/return` path for this attempt.
- Open a single-use random local start path. It sets a short-lived, path-limited, HttpOnly, SameSite=Lax
  cookie and redirects to the configured HTTPS site. The browser approves by same-origin POST, tied to the
  displayed account and request. A GET, a pasted code or an incoming `rushes://` link cannot approve anything.
- Redirect back with a one-use code and state only. Check loopback peer, Host, path, cookie, state, issuing
  site and live attempt. Reject duplicates and stale answers. Exchange within 60 seconds over HTTPS with the
  secret and exact return address. The site checks all three and trades the code for one token in a single step.
  A forwarded link returns to the reader's computer. The sender cannot poll for this grant, and the reader
  lacks the sender's secret. A code from another attempt fails here too.
- Check rights, account ID and expiry against `GET /hub/v1/desktop/me` before keeping the token. Clear
  the return URL and cookie and close the listener. Disable caching, referrers and request logging here.
  Never put the token in a URL, browser, studio response, command line, environment variable or log.
- Keep one attempt under the lock in `serve/shared.py`. End it on Cancel, denial, quit, replacement or
  five minutes without approval. Discard late answers. Record the private cancellation secret before launch
  so a lost reply or crash can be followed by revocation. Keep the old sign-in until its replacement succeeds.

### Without a working browser here

**Use another device** cancels the first attempt and starts the [device flow](https://www.rfc-editor.org/rfc/rfc8628.html).
Visit `/hub/device` on the other device and type the eight letters shown here. Never enter a code sent by someone
else. Show the code on both screens, request details and permissions. Require “My Rushes shows this code now”
before **Allow**, even for an old prefilled link. Limit guesses. Poll every five seconds for up to five
minutes, slowing down when asked. Anyone who sees your code could approve it with their own account.
So the app still asks **Is this you?** with the same account label as the browser. **No** or ten minutes
of silence revokes it. Keep the CLI and older hubs' existing code flow, handle requirement and permissions.

### What stays on the computer

The engine owns one credential store shared by the app and CLI, separated by OS user, exact hub address and
account. Use [Windows Credential Manager](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credwritew),
[macOS Keychain](https://developer.apple.com/documentation/security/keychain-services) and
[Linux Secret Service](https://specifications.freedesktop.org/secret-service/latest/) through an unlocked keyring.
Keep tokens, pending cancellation secrets and private sync keys there, with device-only storage where available.

Today `hub.json` (mode 0600) holds tokens and pending revocations. Under its lock, move each secret, read it
back, then atomically replace the file with references and display state only. Resume safely after interruption.
If the store is locked or missing, offer **Unlock** or **This session only**. Leave unmigrated records
inactive. Never write new secrets in plain text. Memory-only sessions disable private sync, revoke on quit
if possible and can remain listed until expiry after a crash or offline sign-out.

On sign-out, account change or revocation, stop transfers, discard late replies, clear account caches and
queues and forget the local sync key. Keep local work. Store pending revocations securely while offline and
retry at the next permitted contact with that site. A 401 clears only the rejected sign-in. A timeout keeps it.

## What never changes

- Once the tools are installed, you can edit, export and exchange taste files offline without an account.
  Anyone can browse and get public tastes. Keep installed copies and dated lists usable offline.
  No account check on launch, during a run or before export.
- **Signing in and syncing never send recordings, transcripts or finished videos off this computer.** Exclude
  project names, paths, frames, edits, prompts, usage history, credentials, network addresses and hardware
  settings from sync. Separately requested publishing and work on a paired computer keep their own permissions.
- Every switch starts off on each computer. Show the exact fields, direction, size, last success, waiting
  changes and **Delete from account** before the first upload. Turning off stops reads and writes and clears
  waiting uploads for that group. A deletion cancels stale uploads on every computer at reconnect and turns
  that group off until chosen again. Keep local originals. Show **Waiting to delete** until confirmed.
- Keep [the network switch](../../../SECURITY.md#what-can-use-the-network). Hub off stops all account and
  library traffic except explicitly ending a sign-in. `RUSHES_HUB_URL=none` stops even that. No surprise polls.
  Keep the studio token, Host and Origin checks, `here`, forwarded-request refusal, `--no-account` and
  `person_only`. Remote tabs, proxies and agent sessions get no identity, private lists, sync access or sign-in.

| On the Account screen | What travels when chosen | Can the server read it? |
|---|---|---|
| Website saves | Public taste cards from the website to this app only | Yes, the site already holds the private bookmark list |
| Public picture and name | Your public maker page to the app, with the initial as fallback | Yes |
| My tastes | Selected names, safe editing values, fixed base version and overrides | No |
| Project defaults | Default taste and picture shape for new projects | No |
| Words | Only names and spellings you enter in `transcribe.vocabulary` and `lint.proper` | No |
| Shortcuts | Command IDs and key combinations, translated for each keyboard | No |
| Brand | Chosen colours, a cleaned still logo and reusable end card text and template | No |
| Find my computers | Approved public keys and certificate fingerprints, with optional nicknames | No |

In **Saved**, leave **On this computer** and the tried versions in `hub-kept.json` local. Cache **From the
website** separately by site and account. Give duplicates both labels. Removing a bookmark on the website
leaves any local save intact. Offer **Manage website saves** and **Clear downloaded list**.

For private tastes reuse the [reviewed settings](profile-sharing.md) and checks in `share.py` on both
computers. Rebuild from allowed values and show omissions. Exclude words and brand even inside inherited
values unless chosen separately. Never copy whole files, per-project overrides, generated vocabulary, safety
rules, fonts, custom templates or programs. Check decoded image dimensions and re-encode without metadata.
Syncing a taste never publishes or licenses it. Public sharing still shows the exact export and requires the
typed name and matching hash. Getting a public taste still checks the signed index, block list, file and lock.

For **end-to-end encryption**, generate a random key on this computer before the first private upload. Use a
reviewed authenticated encryption library with fresh nonces, binding each group to site, account, format and
revision. Give the owner a recovery key to keep offline. Enter it locally on a second computer or transfer it
directly from an unlocked one. The site never gets it. Losing every copy means deleting the unreadable backup
and starting again. Removing a lost computer revokes future access. Offer to change the key and encrypt again
for the remaining computers. Already downloaded data cannot be recalled.

Keep the last common copy locally to **resolve conflicts**. Compare by stable taste ID and field, word or command.
Merge independent changes, check the result again and save a local history entry before applying it.
If both changed the same value, a shortcut collides, or one deleted what the other edited, keep both versions
until a person decides. A clock never decides. Leave an open draft and an active run alone. Offer **Undo**.

In **Hardware**, match local discoveries against the encrypted list. One **Connect** here and **Allow**
there replace typing a code. Verify both devices against their approved certificates over the local connection
before saving either half. A listing, sign-in or mutual neighbour proves nothing. Keep sharing off by default,
firewall consent, separate tokens each way, removal on both ends and the offline pairing code. Sign-out and
**Remove pair** are separate. [Paired computers](../../how-to/two-computers.md) can exchange footage directly
when you lend one. The account never relays it or changes [how work is divided](both-computers.md).

## What the site and app need

Keep every existing [`/hub/v1`](../../reference/hub-api.yaml) address, request and reply unchanged.
API paths below are relative to that prefix, except pages and local routes. When you press Sign in,
probe the new `GET /desktop/features`. A missing route offers the old code flow. Only the engine calls
the site's API, with the existing time and size limits and no redirects.

### Already there

- The site has `users`, `identities`, browser sessions and optional `hub_people` handles. `POST /device`,
  the page `/hub/device`, browser-only `POST /device/look` and `/device/answer`, then `POST /device/token`
  turn a `hub_devices` row into a `hub_tokens` row. The site stores a hash. The `hub` token expires after
  180 days without refresh. `DELETE /device/token` accepts the bearer or the private `device_code`.
- `GET /me` gives a handle if chosen, its date and any reason you cannot write. Today the device flow
  requires a handle and permission to write. `GET /me/styles` lists your publications from `hub_styles`,
  including withdrawn tastes. Show these under **Mine → Published**. Offer **Get** only for a verified public version.
- The page `/styles/saved` uses `hub_saves`. `GET /me/saved` and `PUT` or `DELETE /styles/{handle}/{slug}/save`
  are browser-only. So are follows, private collections and drafts. Keep those permissions unchanged.
  The page `/account#apps` already lists and removes apps via `GET /me/apps` and `DELETE /me/apps/{id}`.
  Link there for system, version and last use. Keep `GET /me/export`, `PUT /me/handle` and `DELETE /me` in the browser.

### Add for the first release

- Extend `hub_devices` with method, request ID, exact return, challenge, state, approved rights and one-use
  code hash and expiry. `POST /desktop` starts a browser or code request and returns a private cancellation
  secret. Only the browser method opens the new page `/hub/connect` with an opaque request ID. Allow that
  exact page through the site's existing sign-in return checks. Browser-only `POST /desktop/answer` decides.
  The fallback reuses the code page, warning and comparison, with its own check for active accounts.
  The old `/device/token` exchange accepts only legacy requests. No code endpoint accepts a browser request.
- `POST /desktop/token` requires the browser proof above or a private device code for the code method only.
  Add permissions to `hub_tokens`. Return a token, opaque account ID, label, expiry and permissions. Check
  `GET /desktop/me` on opening Account or changing permissions. `DELETE /desktop/token` accepts
  the token or private cancellation secret and is safe to repeat. Sign-out everywhere cancels grants too.
  Keep ten apps per account, oldest removed first. Use 180 days, or one hour for memory-only grants.
- Allow active accounts to sign in without a handle even while public writing is paused. Ask for the permanent
  handle on the site at the first action needing it. Keep public write checks and moderation. Show a short
  account number until then, never email or a provider picture. Stop using a handle as proof of sign-in.
- Add `GET /desktop/saved` for the approved read permission only. Page through live public cards, 50 at a time.
  Add or remove this permission on the connected app's website page. Old tokens never gain access. Read on
  first opt-in, opening Saved or **Refresh**. For an optional picture, use the public `GET /people/{handle}`
  and `GET /people/{handle}/picture`. Repaint the image (64 KiB maximum) locally.
- Locally extend `POST /api/hub/signin` and `GET /api/hub` with method, progress and safe identity. Reuse
  `/signin/answer` under that prefix for cancel and code confirmation, `/account` for a live check and
  `/signout` to leave. Add guarded `GET /api/hub/library` for website saves and publications. Leave local
  `/api/hub/saved` alone. Call `comeForward()` on success. If hidden, let the shell watch for completion
  and restore the window directly because the page's timers slow down.

### Add for the second release

Require both browser approval for private sync and a local choice for each group. Check the account and
permission on every call. `GET /me/sync` lists revisions, sizes and deletion marks for chosen groups. `GET`, `PUT` and
`DELETE /me/sync/{group}` read, replace and clear one. The browser can delete without a recovery key.
Keep one `hub_sync` database row in D1 per account and group with revision, size, time and a random file name.
Put only encrypted files in private R2 storage. Switch to a new file only if the revision still matches
(`If-Match`). On 412 fetch and compare. Remove replaced and abandoned files. Keep an empty revision after
deletion so old uploads fail. Include encrypted files in export. Purge rows and files on account deletion.

Sync on opening the library, **Sync now** or after saving chosen settings. Combine quick edits, queue offline
changes by account and check revisions before sending. For update notices replace the individual lookups in
`hub_styles.overview()` with one verified public snapshot on opening Browse. Compare locally and keep the
existing bell. Missing from a partial list means unknown. Show the change and ask before updating.

### Capacity and cost for 10,000 people

Current limits include 60,000 accounts, 45,000 tokens, 300 simultaneous requests to connect and 500 saves
per person within 80,000 saves, follows and collection entries together. Daily limits include 1,000 signups,
3,000 website sign-ins, 5,000 connection starts (60 per network address), 1,500 answers (10 per person,
60 per address) and 900 saves or related changes. New accounts share up to 60% of the answer allowance.
Share these counters across both sign-in paths. Roll out in batches. Ten thousand people cannot join on day one.

Proposed limits are 256 KiB per encrypted group, 512 KiB total per account, 5.5 GB total including temporary
objects, and 20 group writes per account, 60 per address and 2,000 overall per UTC day. Keep edits local
at the limit. Respect `Retry-After` on 429 or 503. Reserve room to delete and revoke even when full.

Assume two computers per person, one used daily and five website saves each. Measure these estimates for
account features alone in the server's budget tests, including indexes and cleanup.

| Resource | Example load | Free allowance |
|---|---|---|
| [Workers](https://developers.cloudflare.com/workers/platform/pricing/) | Daily 10,000 Saved views + 10,000 revision checks + 2,000 downloads + 1,000 uploads + 200 connections × 10 calls = 25,000 | 100,000/day, 10 ms CPU per call |
| [D1](https://developers.cloudflare.com/d1/platform/pricing/) | 100 rows read per call on average = 2.5 million/day. Writes 200 × 120 + 1,000 × 12 + 12,160 last-use rows = 48,160/day | 5 million reads and 100,000 writes/day |
| [D1 storage](https://developers.cloudflare.com/d1/platform/limits/) | 20,000 tokens × 500 B + 50,000 saves × 180 B = 19 MB. Allow 100 MB including accounts, revisions and logs | 500 MB per database, 5 GB total |
| [R2 Standard](https://developers.cloudflare.com/r2/pricing/) | At the account cap, 5.24 GB plus temporary space. In 31 days about 31,000 writes and 62,000 reads | 10 GB-month, 1 million writes, 10 million reads/month |

**Estimated extra charge is $0/month** within those limits. The library has a third of the site's $5/month
infrastructure budget. The worst case in `lib/hub/budget.ts` already uses 16,661,920 of 16,666,666 monthly
D1 writes and 3.16 of 3.33 GB of R2. Before enabling sync, allocate at least 744,000 more writes/month at
the daily cap plus deletions and 5.5 GB of storage. Test peak traffic and CPU against the combined budget.

### Proposed privacy page text for owner approval

> Signing in is optional. You can edit offline. Your Rushes account never receives your recordings,
> transcripts or finished videos. We use your system, Rushes version, approximate country and the time to
> help you recognise a sign-in. We keep a token fingerprint and connection and last-use dates until you
> disconnect or the sign-in expires, at most 180 days. We keep connection and removal records for 30 days.
>
> Sync starts off. You choose what to sync on each computer. Signing in publishes nothing.
> We can read website bookmarks and public tastes. Your computers
> encrypt private tastes, defaults, words, shortcuts, brand and computer details before sending them.
> We can see the account, category, size, revision and time of each change. We cannot read the contents or
> recover a lost key. You can download or delete your data and disconnect any app. Deleting a synced copy
> leaves your local files and copies other people already downloaded in place.

## Six screens

Keep sign-in folded in setup. Show progress inline, announce changes to screen readers and keep Cancel
reachable by keyboard. Never cover the timeline to ask for an account.

```text
Signed out    Taste Library     [Mine] [Built in] [Saved] [Browse]
              Bring over tastes you saved on the website. [Sign in] [Keep editing]

Signing in    Waiting for your browser… [Open again] [Use another device] [Cancel]
Browser       Connect Rushes on this Mac?   [Switch account]   □ Show my website saves here
              May publish, withdraw, rate, comment and report as you.  [Continue as @example] [Cancel]

First minute  Signed in as @example                          [Back to project]
              Saved on the website · Quick cuts              [Try on this project] [Get]
              Private sync is off.                           [Choose what to sync] [Later]

Account       (E) @example    This computer   [Connected apps ↗] [Sign out here]
              Website saves  On ↓  [Manage ↗]     Public picture  Off
              My tastes  Off   Defaults  Off   Words  Off   Shortcuts  Off   Brand  Off
              Find my computers  Off     [Review changes] [Sync now] [Delete from account]

Conflict      Quick cuts · Longest pause      Here 0.4 s     Laptop 0.8 s
              [Keep this one] [Use laptop's] [Keep both as separate tastes] [Decide later]

Trouble       Offline · last synced yesterday · 2 changes waiting   [Try again] [Keep editing]
              Sign-in expired. Your project is safe.                 [Start again]
```

Show only available choices. If focus is blocked, offer **Return to Rushes** via bare `rushes://`. If the wrong
account appears, cancel and switch there. Explain a locked keyring, full storage or a wait with a specific
next step and retry time. For a missing or blocked taste keep the local copy and explain why Get is unavailable.

## Where the words change

Use **a taste**, **tastes** and **Taste Library** for the same thing whether built in, local, saved or shared.
Keep “profile” as a technical name for the settings file. Match the meaning in each sentence.

| Where people see it today | What changes |
|---|---|
| Profiles in the sidebar, narrow rail, mobile menu, View commands, palette and shortcuts | Rename the one entry **Taste Library**. Open Mine and Built in at `#/profiles`, with Saved and Browse leading into `#/styles`. Stay selected on both routes. Keep the local editor when sharing is off. Old search words still find it. |
| Profiles editor, title, breadcrumbs, inspector, builder, questions, file preview, copy a look, duplicate, save, revert and history | Use **New taste**, **Duplicate taste**, **Save taste as…** and **Taste settings**. Call the Style tab **How it fits** for comparison, notes, targets and learned choices. |
| Setup, New Project, project list, switcher, run, review, Shorts, outputs, keep changes, undo and delete | Change the Style picker to **Taste**, “this profile” to **this taste** and “Find more styles” to **Browse tastes**. Preserve people's own names. |
| Shared styles, search, shelves, cards, maker pages, Saved, comparisons, updates, forks, sharing, ratings, comments and reports | Use **Browse tastes**, **Try this taste**, **Get taste**, **Make a copy** and **Share taste**. Distinguish saving a bookmark, installing a copy and publishing. |
| Settings, Account, service choices, sign-off, chat and permissions | Use **For all tastes** or **For this taste**. Include dialogs, empty states, errors, notifications, hints, window titles, tooltips and accessible names. |
| Website navigation, search, collections, drafts, maker and account pages, sign-in and help | Use the same words and **Use this taste**. Set the existing `HUB_APP_LINK` to `rushes://style/{id}`. Keep the file option and old web links. |
| Terminal help, examples, headings, prompts, plans, warnings, fixes, reports and tool descriptions | Lead with **taste**. Show the old spelling in help. Teach parsers of suggested fixes both forms before changing the text. |
| README, site, docs indexes and search, glossary, desktop, setup and GUI guides | Update navigation, captions, screenshots, alt text and the showcase. Explain once that older versions called these profiles or styles. |
| Tutorials, use cases, first-run-profile, your-own-style, house-style, copy-a-look, words, stages, review, publishing, security and agent guides | Update instructions and examples, including first-party skills and `llms.txt`. Keep historical plans, decisions and release notes as written. |
| `docs/profiles.md`, `docs/styles/`, `examples/styles/`, `docs/reference/shared-styles.md`, CLI, serve, schema and API references | Change titles and prose, preserve paths and old anchors. Regenerate `docs/reference/cli.md` and `docs/profile-reference.md` from their sources. |

Add `rushes taste` as an alias for all `rushes profile` actions in `cli.py` and `hub_cli.py`, from list, new,
suggest, notes, learn, history, import and export to search, try, get, update, publish, sign-in and hub.
Add `--taste` and `--taste-path` wherever supported, including run, draft, doctor, project, telemetry and serve,
and `mcp --shared-tastes`. Keep `--profile`, `-p`, `--profile-path`, `--shared-styles` and `RUSHES_PROFILE_PATH`
indefinitely. Both spellings use the same handlers, checks, JSON names and exit codes.
`rushes style import` takes a brand kit. Keep it, `style audio`, `style sting`, `style-match` and `suggest --style`.
Caption and thumbnail styles, hardware presets, colour profiles and a person's profile keep their meanings.

No file moves. Keep `profiles/`, `_rushes/<profile>`, `.history`, `.toml`, `.rushes-profile.toml`, `@N.lock.json`,
`.look.json`, `[share]`, `[style]`, `extends`, `builtin:`, `hub:`, hashes and signatures. Keep shortcut and tool IDs,
JSON fields, `/api/profile`, `/api/profiles`, `/api/hub/styles`, `/hub/v1` including `/profiles` and `/me/styles`,
`/styles` pages and `rushes://style/{handle}/{name}`. A link opens a preview only. Try and Get still require
the version shown. It cannot sign in, install a taste or start an edit.

## Build order

Each row is one pull request, in order. Include the affected contract, help and tests with each change.
Ship only the approved privacy wording for features that are live.

| First release | Test before merging |
|---|---|
| 1. Engine and CLI aliases and human wording | Compare both spellings, JSON, exit codes and permission checks. Open an old project and import an old export offline. |
| 2. Studio wording and Taste Library navigation | Follow old links, search for Profiles, use a rebound shortcut and create a taste with the hub off. Check labels with a screen reader. |
| 3. Site wording and preview link | Open a valid link with Rushes closed and running. Reject malformed links. Verify no write or run and a usable file fallback. |
| 4. Secure credential storage and migration | Test all three systems, interrupted migration, locked store, offline sign-out, restart and eventual revocation. Scan files and logs for test secrets. |
| 5. Site browser exchange and explicit permissions | Test a forwarded link, wrong return, wrong secret, replay, denial, expiry, concurrent exchange, code fallback and an account without a handle. |
| 6. Engine and local sign-in routes | Extend `test_hub_account.py` and `test_serve_hub.py` for cancellation races, lost replies, old hubs, wrong site, proxy, agent and remote refusal. |
| 7. Sign-in panel, Account and sidebar | Extend `account.spec.ts` for Cancel, keyboard focus, a wrong fallback account and remote sign-out. On Windows, Mac and Linux confirm once, restore from tray and resume a draft. |
| 8. Site's read-only Saved list | Test paging, withdrawn entries and revocation. Reject old tokens, another account and unapproved reads. Measure database work. |
| 9. Library lists and public identity | Save on the web, try locally, recover a publication, go offline and switch accounts. Verify no private cache crosses accounts or local save is sent. |
| 10. Guides, screenshots and examples | Build docs, check links and showcase, run both command spellings and audit remaining old words by meaning. |

| Second release | Test before merging |
|---|---|
| 1. Local update notices | Compare a signed snapshot with pinned versions. Test an incomplete list and prove no automatic upgrade or private list upload. |
| 2. Site storage, limits, export and deletion | Simulate 10,000 people, stale writes, quotas, failed object swaps and account deletion. Check costs and cleanup. |
| 3. Encryption, consent and recovery | Restore on another computer. Reject a wrong key or altered copy. Inspect traffic for clear text and prove all switches start off. |
| 4. Private tastes, defaults and conflict screen | Edit offline on both computers, merge, keep both, undo and reconnect after deletion. Preserve local-only settings and the current run. |
| 5. Words | Round-trip chosen spellings. Verify words found in a recording never enter sync. |
| 6. Shortcuts | Move between Mac and Windows and resolve a collision without losing a binding. |
| 7. Brand | Rebuild a clean logo and end card offline. Reject oversized images, paths and executable templates. |
| 8. Approved computer discovery | Test false announcements, changed certificates, refusal, interrupted pairing and removal. Verify code pairing still works without an account. |
