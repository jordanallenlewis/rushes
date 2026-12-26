# Profile sharing: share, rate and improve editing styles

Status: the file, its checks, the lock, `hub:` names and history are built (`P1` to `P3`; see [shared
styles](../../reference/shared-styles.md)), and so are the client of the hub, its contract tests, the signed list and the
pages of the studio (`P4` to `P6`, `P12`; [what they do](../../reference/shared-styles.md#on-the-internet)). `rushes profile
migrate` is not: there is one version of the settings, so there is nothing to migrate from (#50). Until it exists,
`tests/test_share_later.py` fails when a setting a style may hold goes away. Work packages `P*` are listed with their dependencies and checks in
[onboarding-build-order.md](onboarding-build-order.md). Related issues: #388 (house style), #391 to #397, #50.

In the UI a profile is a "style". Files and the CLI keep "profile".

## 1. Main decisions

1. **A shared profile is one small text file of settings.** No code, paths, media, network or account keys. Only keys
   on a reviewed list can be in it. Everything else is refused.
2. **It looks the same next year.** Each version carries a lock of its effective values, so a later change to the
   built-in profiles does not change the look you picked.
3. **Your own changes survive updates.** Installing writes a thin profile of yours that extends the shared one.
4. **The hub has an open API and a signed public snapshot.** Browsing and downloading need no account. Anyone can run
   another hub.
5. **Users never upload media.** Preview clips are rendered by the hub from public sample footage.

## 2. What exists

| Piece | Where | Used for |
|---|---|---|
| Layered TOML profiles, `extends`, `builtin:` prefix | `profiles.load`, `profiles.find`, `profiles._find_extends` | The shared file, and a new `hub:` prefix |
| Typed schema, errors with suggestions | `schema.SPEC`, `profiles.validate` | Checks on both sides |
| Reviewed list of harmless keys | `setkeys.SAFE_SET_KEYS`, `tests/test_setkeys.py` | The way of working, not the list: that list answers "may an agent change this for one take" |
| `locks`, `provenance` | `schema.TOP`, `profile_edit.set_keys` | Kept locally; never shared |
| Key-by-key comparison | `profiles.diff`, `rushes profile diff` | Updates and proposals |
| Style targets and score | `style_match.measure`, `[style]` | Numbers on the profile page |
| Guided builder | `profile_builder.py`, `/api/profile/*` | "Make your own", then share it |
| Secret patterns | `secrets.SECRETS`, `scripts/scrub_check.sh` rules | The publish check |

Not there yet: export, import, history (#396), a schema version (#50), and anything online.

## 3. The shared file

### 3.1 Format

`<slug>.rushes-profile.toml`. It is a valid Rushes profile with one extra table:

```toml
description = "Fast talking head, big captions, no music"
extends = "builtin:talking-head"

[share]
format = 1                      # version of this table
id = "example/quick-cuts"       # handle/slug; empty in a file exported without a hub
version = 4                     # whole numbers, counted by the hub
schema = 1                      # profile schema version (#50)
made_with = "0.4.0"             # Rushes version that wrote it
licence = "CC0-1.0"
parent = "another/interview@7"  # what it was forked from; information only
values_sha256 = "…"             # hash of the lock, 3.3
works_best_with = ["matte"]     # engine families it needs to look right; advice, not a switch
fixed = ["captions.size"]       # keys the author recommends keeping; advice, 3.2

[cut]
max_pause = 0.4

[captions]
size = 0.055
```

`share` becomes a new key in `schema.TOP`, treated like `provenance`: no stage reads it, so it cannot change a cache key.
A test proves that. Older Rushes versions refuse a `[share]` table as an unknown section, so the export and the hub page
say "Needs Rushes X or newer", with the first version that reads it.

Shared profiles are CC0-1.0. They are settings, and forks and copies stay simple. The author is still named.

### 3.2 What may be in it

`share.py` (new) puts **every** schema key in one of three classes. There is no default. A test fails when a key of
`schema.SPEC` is in none, so a new setting cannot be forgotten in either direction.

| Class | Rule | In the shared file | In the lock (3.3) |
|---|---|---|---|
| **Shared** | A number, on/off, fixed choice or colour that shapes cut, picture, sound, captions or graphics | Yes | Yes |
| **Local** | Changes the result, but belongs to one video, one computer or a file | No | No; for the 12 in `LOCK_TELLS`, which a viewer sees or hears, only the word "set" |
| **Never** | Private, spends money, contacts a service, runs a program, or protects the person | No | No |

By section (each key is still listed one by one in `share.py`):

| Sections | Class | Exceptions |
|---|---|---|
| `cut` | Shared (`cut.engine = "auto-editor"` stays: it starts another program), with `fillers`, `false_starts`, `repeats`, the trim limits and the length of a shot (`shot_min_s`, `shot_max_s`) | Local: `include`, `selector*`, `target_s`, `filler_words` |
| `retakes`, `plan`, `chapters` | Shared | Local: `retakes.filler_words`, `retakes.editor_phrases` (free text can remove sentences). Never: every `*.llm` |
| `picture`, `matte`, `skin`, `bokeh` | Shared. `picture.eq` is free text, so only `name=number` pairs of the known `eq` options pass | Local: `picture.lut`, `skin.device`. Never: `picture.plugins` |
| `cards` | Local: they are made from web pages, and an agent session refuses the section | Never: `cards.enabled`, `cards.sources` |
| `audio`, `sound` | Shared (`audio.denoise = "deepfilternet"` stays, for the same reason) | Local: `audio.eq` (made for one voice and microphone), `audio.music`, `sound.library`, `sound.sfx_source`, `sound.sfx_mute`. Never: `audio.music_generate*` |
| `captions` | Shared, with `animate`, `case`, `keyword_colour` | Local: `accent_words` (phrases of one video) |
| `graphics`, `transitions`, `layout`, `moves`, `camoverlay`, `screen`, `intro`, `broll` | Shared, with `moves.flow` and the numbers and choices of `broll` | From `lower_third`, `title_card`, `end_card` and `end_screen` only the template, place and times, and only built-in templates. Local: their texts, `callouts`, `graphics.links`, `broll.inserts`, `broll.library`, `screen.source` |
| `thumbnails`, `shorts` | Shared, with `thumbnails.style`, `shorts.enabled` | Local: `thumbnails.creative` (a brief for one video) |
| `render` | Shared: size, shape, frame rate | Local: `render.intro`, `render.outro`, `render.audio_bitrate` |
| `style`, `platforms`, colours and font family name of `brand_values` | Shared | Never: `brand_values.links` |
| `ingest`, `rushes`, `analyze`, `transcribe`, `stages` | Local | |
| `package` | Local, `tags` and `hashtags` too: they would be added to every video of everyone who uses the style | Never: `package.llm` |
| `qa` | Local: a style cannot loosen a check. See "Coupled checks" | |
| `hardware`, `plugins`, `cache`, `generate`, `models`, `scan`, `publish`, `lint`, `review`, `llm`, `provenance`, `changelog`, `locks`, every `*_env` | Never | |

Two things the UI says out loud: a shared profile can never switch off the privacy scan or the quality gates, and it
never sends anything anywhere.

**`locks` are not shared.** They would silently drop the person's own changes for a take (`with_take_values`). The
author's locked keys travel as `share.fixed`, shown as advice: "The author recommends keeping these".

**Own limits.** Each shared number has a minimum and a maximum in `share.py`, inside what the schema allows. The schema
alone is not enough: it has no maximum for `cut.max_pause`, for example. A test fails on a shared number without both.

**Coupled checks.** `cut.max_pause` is shared, but the `pauses` check compares with `qa.max_pause`, which is not. A calm
style would otherwise fail that check for everyone who gets it. So the importer derives the check: when the file sets
`cut.max_pause` or `cut.key_pause`, `qa.max_pause` becomes the larger of the built-in value and the longer of the two
pauses plus 0.1 s, never above 2.0 s. `share.py` keeps these pairs in one table. A new pair needs a reason and a test.

**Round trip.** Each built-in profile is exported as if it were a person's own profile on top of the base, then imported
again. The effective values are equal, or the key is on the list of things left out that the person sees. Each one runs
the sample and passes the gates.

**Fonts** travel by name. If a font is missing, Rushes offers the closest bundled one, or says where to get it.
**LUTs, music, logos and bumpers** are never shared. Colour tables may come later (`P13`), rebuilt from their numbers.

**Limits:** 64 KB; 400 keys; depth 4; a string up to 300 characters; a list up to 100 items; a description up to 200
characters. TOML is parsed by Python's `tomllib`, which runs nothing. The file is always **rewritten from the parsed
values**, on export and again by the hub, so comments, odd spacing and hidden characters never pass through. Control
and direction-changing characters are removed, by the rule of `remote.printable`.

### 3.3 The lock

`extends = "builtin:talking-head"` is short and readable, but a built-in changes between releases: its changelog shows
filler cuts (`cut.fillers`) switched on, and new pause lengths. So the export and the hub keep a second file:

`<slug>@<version>.lock.json`: every **shared** key with its effective value at publish time, sorted. Of the local keys it
names the few in `LOCK_TELLS` that the author had set, without their values: numbers such as an equalizer curve or a
camera delay would identify a person's setup. Its SHA-256 is `values_sha256`.

On install, `share.check_lock` loads the profile with the installed Rushes and compares. If nothing differs, done. If
something does, the page says so: "Rushes changed 3 settings this style builds on since it was made", lists them, and
offers **Keep it as it was made** (default) or **Use today's values**. The choice is `keep` in the `[share]` table of the
person's own profile, so it holds for later updates and can be changed at any time. "As it was made" writes every shared
key of the lock, also those equal to today's defaults, so that an update of Rushes after the install changes nothing. A `hub:` style
gets the lock's values on every load. The values the author had not set stay apart from the author's own (`[share.made]`,
`share.parted`) and count as inherited: some stages, such as the Shorts' captions, use a setting of their own unless the
profile chose one, and a lock must not look like a choice. An export of an installed style holds the author's settings
again and the same lock. The local keys are listed apart, because the style cannot set them.

The importer cannot tell whether the lock's other values really were the defaults of `made_with`. The hub can: it must
make the lock itself, with that version of Rushes, and refuse a file whose hash differs.

Also part of "the same look": `llm.seed` and `style.lock` from #395, once they exist. AI steps can still vary between
runs. The page says so and shows the style-match score range instead of promising identical videos.

### 3.4 Versions

- Versions are whole numbers and never change after publishing. A fix is a new version.
- Each has a one-line "what changed" and a computed list of changed keys.
- `schema` lets an older file be migrated (`rushes profile migrate`, #50). A file for a newer schema is refused with
  "Update Rushes to use this style".
- A withdrawn version stays downloadable for people who already use it, unless it was removed for breaking the rules.

## 4. Using shared profiles

### 4.1 Where they are stored

```text
<user data>/hub/example/quick-cuts/4.toml       downloaded, read-only, checked by hash on every load
~/.config/rushes/profiles/quick-cuts.toml       yours:  extends = "hub:example/quick-cuts@4"
```

`profiles.find` and `_find_extends` get a `hub:` branch beside `builtin:`. It is tested **before** the check that takes
anything with a `/` for a path; otherwise an agent session would refuse it. It reads local files only, so `rushes run`
never uses the network ([SECURITY.md](../../../SECURITY.md)). Your file holds only what you change, with your brand,
locks and notes. `_agent_guard` treats any layer that is not built in as untrusted, and that stays true for hub layers.

**Names.** A profile's name is normally its file name, and the run folder is `_rushes/<name>`. For a hub file that
would be `4`, so two styles tried on one take would share a folder. A `hub:` profile is therefore named
`example--quick-cuts`, and its version is recorded in the run. A new version replaces the old result, as a changed
profile does today.

A shared profile may only extend `builtin:`. Otherwise one person's update could change another person's style. A fork
copies the values and names its parent instead.

### 4.2 Get, update, fork, remove

| Action | What happens | Command |
|---|---|---|
| Try | Downloads the file if needed, then runs the draft tier on your take or the sample, in `_rushes/example--quick-cuts`. Nothing is installed | `rushes profile try example/quick-cuts@4 …` |
| Get | Download, check, write the thin profile | `rushes profile get example/quick-cuts` |
| Update | Shows the changed keys, and which of your own changes win. Never automatic | `rushes profile update quick-cuts` |
| Fork | Copies all values into a profile of yours and fills in `parent` | `rushes profile fork example/quick-cuts my-cuts` |
| Share a file | No hub at all: send the file any way you like | `rushes profile export`, `rushes profile import` (#396) |
| Remove | Deletes your thin file; asks first if you changed it | `rushes profile remove quick-cuts` |

History and restore work on your file as #396 describes (`.history/<name>/<UTC time>.toml`).
An update is a write recorded there, so going back is one click.

### 4.3 Publishing

1. **Share** on a profile page, or `rushes profile publish my-cuts`.
2. Rushes builds the shared file and shows **exactly what will be public**: the file itself, and beside it what was left
   out and why ("`render.intro`: your files are never shared").
3. Checks run on your computer first: allowed keys, limits, `SECRETS` patterns, paths, e-mail addresses, web addresses,
   and your computer's and user's name in any text. A finding stops the publish and names the key.
4. You write a name and a description, and pick tags: kind of video (from the built-ins), pace, platforms.
5. The hub repeats every check, stores version 1, and renders the previews.

## 5. Ratings

### 5.1 A rating

- **Stars**, 1 to 5: "Would you use it again?"
- **Aspects**, each optional: *does this well*, *so-so*, *does this badly*.

| Aspect | What it covers | Settings behind it |
|---|---|---|
| Pacing | Cuts, pauses, fillers | `cut.*`, `retakes.*` |
| Captions | Size, style, place, timing | `captions.*` |
| Picture | Colour, skin, background | `picture.*`, `skin.*`, `bokeh.*` |
| Movement | Punch-ins, layout changes | `moves.*`, `layout.*`, `transitions.*` |
| Graphics | Cards, lower thirds, chapters | `graphics.*`, `chapters.*` |
| Sound | Voice, music, effects | `audio.*`, `sound.*` |
| Shorts and thumbnails | Vertical versions, pictures | `shorts.*`, `thumbnails.*` |
| Easy to use | Works without changes | all |

- **Two short texts**, optional: "What it does well" and "What could be better", up to 500 characters each. Plain text
  only, no links.
- **The version** it is about, and the kind of video. Old ratings stay visible, marked with their version.
- **"Used it"**: the app may add "used for 3 videos", counted on your computer from finished runs. It is shown before you
  post and is off unless you tick it. It is labelled as what the person says, not as proof.

One rating per person and profile; editing replaces it. Nobody can rate their own profile.

The aspect table also leads to improving a profile: after *does badly* for Captions, the form offers **Suggest a
change**, opened at the caption settings.

### 5.2 Likes and replies

- A rating can be liked ("Helpful") once per person. Likes order the ratings.
- A rating has one level of replies. The profile's author is marked.
- The profile itself has no like. **Save** keeps it in your list and is private.

### 5.3 Order and summary

- The score is the average pulled towards the site mean: `(C * m + sum) / (C + n)` with `C = 8`. A profile with one
  5-star rating does not beat one with 200 ratings at 4.7. Under 3 ratings the page shows "New", not a number.
- Aspects show as bars: "Pacing: 41 well, 3 so-so, 2 badly". The text summary is made by counting, not by a model.
- Default order: score, then recent use. **New** has its own shelf, so new authors are seen.

## 6. Proposed changes

Like a pull request for settings, in words a creator understands.

1. On any profile you have, change settings as usual, then press **Suggest these changes to the author**.
2. A proposal is a list of rows against one version: key, old value, new value, reason. The reason is required.

   ```json
   {"profile": "example/quick-cuts", "base": 4, "title": "Longer pauses before a new topic",
    "rows": [{"key": "cut.max_pause", "from": 0.4, "to": 0.55, "why": "Topic changes feel rushed"}]}
   ```

3. Each row shows the setting's name, its description from `schema.SPEC`, and where it sits in its range.
4. **Before and after.** When the author presses **Show me the difference**, the hub renders the same 12 seconds of
   sample footage with both versions, side by side with a wipe (`BeforeAfter.svelte` exists). The page also shows
   measured differences from `style_match.measure`, such as cuts a minute and words per caption. **Try on my own
   video** runs locally and uploads nothing.
5. The author accepts or declines **row by row**, or replies. Accepting makes a new version that names the contributor.
6. If the profile has moved on, rows on untouched keys still apply. A row whose key changed meanwhile is marked
   "changed since" and needs a new decision. Rows are keys, so there are no text conflicts.
7. If the author does not answer in 30 days, the proposer is offered a fork. Nobody can take over a profile.

Rows may hold shared keys only, inside the limits of 3.2, so a proposal cannot add anything a profile could not hold.
A row on a key in `share.fixed` is shown as "the author keeps this one fixed".

## 7. Preview renders

Every version gets the same preview, so profiles can be compared: one 12-second clip of one speaker, and one still
poster.

- **Source:** a public-domain or CC0 clip with a fixed hash and a stored transcript, pinned like the setup sample
  (`F7`).
- Rendered at 720p, once per version, cached by `values_sha256`, so an identical republished or forked profile renders
  nothing new.
- A profile is public before its preview is ready. Until then, and if rendering is paused, the page shows the poster of
  the built-in it extends.
- If the preview fails the quality gates, the page says "This style did not pass Rushes' checks on the sample", with the
  reason.

## 8. The hub API and the snapshot

The client and the API description live in this repository. The hub implements the API.

1. **Open API.** [`hub-api.yaml`](../../reference/hub-api.yaml). The client reads the hub address from `RUSHES_HUB_URL`. Set
   to `none` it works with files only; `rushes profile hub off` does that for good.
2. **Public snapshot.** Every night the hub publishes **one file** with the published profiles, locks and rating totals,
   at a fixed public address. Anyone may copy and republish it. If the hub is unreachable, browse and get read the
   snapshot. It is a single current file, not a history, so what people removed is gone. Comments and raters' handles are
   not in it.

**Signatures.** The snapshot and each download come with an index signed by an Ed25519 key. The index holds the date,
the hash of every profile version, and the **block list**. The client refuses a wrong signature, an index older than
one it has already seen, and a blocked version. When no newer index came for 3 days it says how old the index is, and
after the index's end date it takes nothing new from it. Rushes carries two public keys, the current one and the next one,
so a key can be replaced without an urgent update. Checking uses `cryptography` from the `hub` extra, which the studio
includes.

```text
GET  /hub/v1/profiles?kind=&sort=&q=          GET  /hub/v1/profiles/{handle}/{slug}
GET  /hub/v1/profiles/{…}/versions/{n}.toml    GET  …/{n}.lock.json    GET …/{n}/preview/{clip}
POST /hub/v1/profiles/{…}/versions             PUT  /hub/v1/profiles/{…}/rating
POST /hub/v1/ratings/{id}/like | replies       POST /hub/v1/profiles/{…}/proposals
POST /hub/v1/proposals/{id}/decisions          POST /hub/v1/reports
```

## 9. Accounts and sign-in

| Action | Account |
|---|---|
| Browse, search, read ratings, get, update, fork locally, export and import files | None |
| Rate, like, reply, save online, publish, propose, report | A Rushes account |

- The first write asks for a **handle**: 3 to 30 letters, digits and dashes. E-mail and real name are never shown.
- **Sign-in from the studio or the CLI** uses the OAuth device flow (RFC 8628). The app shows a code and you confirm it
  in the browser. The app never sees a password. The token has only the `hub` permission. It is stored like the serve
  token (mode 0600), or in the system keychain by the desktop app.
- **Someone could send you their code** to get into your account. So the confirmation page says in large type what it
  allows ("This lets a Rushes app publish and rate styles as @handle"), where and when the request was made (country,
  system, time), and "Only continue if you started this yourself, just now". Codes last 5 minutes. The account page
  lists connected apps, each with **Remove**.
- **Deleting the account** removes its ratings and replies, and either removes its profiles or hands them to "former
  user", as the person chooses. A deleted account is gone from the next snapshot.

## 10. Privacy

- **A profile never carries media paths, file names, take names or host names.** This is enforced three times: the
  class list has no such keys, the local publish check, and the same check at the hub.
- Downloads are counted per version and day, with no address, device id or account.
- The studio contacts the hub only when the person opens **Styles**, presses **Get**, or checks for updates. This is a
  new row in SECURITY.md's table of what can use the network. A setting switches it off.
- The studio server fetches hub data, not the page, so the page's `connect-src 'self'` rule stays. Previews pass
  through `/api/hub/media/…`, so an author cannot learn who looked.
- In agent sessions (`RUSHES_AGENT_GUARD=1`) publishing, rating and proposing are refused. Reading is allowed.

## 11. Rules that keep it safe

| Problem | Rule |
|---|---|
| Harmful settings | Three classes with no default, own limits for every number, gates cannot be switched off. A bad version goes on the signed block list, and installed copies warn at the next update check |
| Text used to attack the page | Plain text only, no Markdown or HTML, no links in ratings; the existing CSP |
| TOML tricks | Size limit before parsing; the file is rewritten from its values |
| Fake ratings | One rating per person; no rating of your own profile |
| Reports used to silence someone | A report never hides a text by itself; a person decides, gives a reason, and tells the author, who can object |
| Pretending to be a known creator | No names of real people or channels in titles, unless it is the author's own; "inspired by" is fine in the description |
| A copied profile | `parent` is shown; near-identical values are flagged against earlier versions |

A model may sort reports by urgency. It never removes anything by itself: a model may propose, code and people decide.
The rules are one short public page.

## 12. In the app

A new view, **Styles** (`#/styles`).

1. **Styles.** Tabs: **Mine**, **Built in**, **Shared**. Cards show the poster, name, handle, score or "New", and one
   line on the best aspect. The preview plays on hover or focus, never by itself; with reduced motion only on click.
   Filters: kind of video, pace, platform, runs without a GPU. Offline: "Cannot reach the shared styles. Yours are here."
2. **One style.** Preview; **Use this style**; "What it does well" and "What could be better" from the aspect counts;
   the dozen settings that matter, in words; versions; proposals; ratings. All settings are folded away.
3. **Share.** The exact public content, what was left out, and the checks (4.3).
4. **Rate.** One page, under a minute. Offered once, after the third finished video with that style, and never again if
   dismissed.
5. **Suggest a change** and **Review a suggestion** (section 6): rows on the left, before and after on the right. On a
   phone the rows come first.

In the setup, the style step shows the built-ins first and 6 shared styles only after the person asks. In a new project,
the style list gets **Find more styles**.

Accessibility: the stars are a radio group with text labels; aspects are three-option radio groups, not colour alone;
before and after has a slider usable with the arrow keys and a text description of the measured difference. Every
colour comes from the shared tokens.

## 13. Risks

| Risk | Answer | How it is tested |
|---|---|---|
| Nobody publishes at first | Seed the hub with strong profiles made by the project, credited to it: the ten [starter styles](../../styles/README.md) in `examples/styles` | Count before the hub opens |
| A key on the list turns out to be unsafe | Every key classified; review rule as in `test_setkeys.py`; signed block list | Property test: random profiles over every schema key; only shared ones survive export; an unclassified key fails |
| A style loses what defines it | Classes by what a key does, not by who may change it; the lock names what the style could not carry | Round trip of the built-ins (3.2) |
| A look drifts because code changed, not values | The lock covers values only, so previews are rendered again for each release and compared | Nightly: 10 profiles, style-match difference under 5 points |
| Text used to attack the page | Plain text only; the CSP | Script tags in every text field, in end-to-end tests |
| TOML tricks | Size limit before parsing, rewrite from values | Fuzzing of `share.read` |
| The hub is down | Signed snapshot; local files keep working | End-to-end test with the hub off: run, get, browse |
| The signing key leaks | The next key is already in Rushes; dated index | Switch keys in a test; an old index and a file with the old key are refused |
