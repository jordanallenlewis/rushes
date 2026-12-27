# Shared styles

A shared style is an editing style in a form that is safe to give to anyone: one small text file of settings. It holds no
paths, no media, no web or e-mail addresses, no programs, no account keys and no names of a computer or its user. This
page describes the file, what may be in it, its lock, and the commands. Why it is built this way is in the
[design](../design/plans/profile-sharing.md).

You can send the files any way you like. A **hub** is a site where people publish, find and rate styles. The commands for
it are [below](#on-the-internet); they ask the hub at `rushes.cloud`. `RUSHES_HUB_URL` names a hub of your own, or `none`: then `--help` and
the studio do not mention them, and Rushes asks no site.

## Files

```bash
rushes style export my-show                       # writes my-show.rushes-style.toml and my-show@1.lock.json
rushes style import my-show.rushes-style.toml     # checks both files, then writes my-show.toml into your styles
```

| Flag | Command | What it does |
|---|---|---|
| `-o FILE` | export | The file to write. The lock goes beside it |
| `--yes` | export, import | Replace files that exist. Export then also renews the same style (same name, same version) with the other ending, because both share one lock, and warns when a plain `<name>.toml` export beside it no longer fits the lock. Any other file beside it stays as it is. Import keeps the old style in its [history](../profiles.md#history-export-and-import) |
| `--lock FILE` | import | Choose a lock if two names fit or you keep the lock elsewhere |
| `--keep made` | import | Write out every setting as it was made. Later versions of Rushes do not change the look (default). In an ordinary style file, the settings the author left alone go in `[share.made]`. What you write above that table wins |
| `--keep today` | import | Settings the file does not name follow the installed Rushes, now and after each update |
| `--dir DIR` | import | The folder to write into (default: your styles folder) |

Export lists every setting it left out, with the reason. If a setting may be shared but its value is wrong or private (a
web address in the description, a number outside the limits), the export stops and names the setting.

The style's name is the name of the file. Rename the file (and its lock) to install it under another name. Import
refuses a name that is, or looks like, a built-in style's; that looks like another style of yours; that is a device on
Windows (`con`, `aux`, `lpt1`); or that is not made of plain letters, digits, dashes, dots and underscores.

Import never replaces a style without asking. It names the settings of yours that would go, such as your own privacy
words, because no style can bring them back. `--yes` is your answer in advance.

The betas 0.4.0b2 and older know only the old ending. For one of them, export with the old name of `rushes style`:
`rushes profile export my-show` writes a file with the old ending, `my-show.rushes-profile.toml`. There,
`rushes profile import my-show.rushes-profile.toml` opens it, with the old name of `rushes style` too. In a folder that
holds the export with the new ending already, add `--yes`: both files share one lock.

The rules hold without an import too: a file whose name ends in `.rushes-style.toml` (or in the old `.rushes-profile.toml`) is checked the same way when you
use it directly, and Rushes does not edit it.

## The file

`<name>.rushes-style.toml`, a normal style with a `[share]` table:

```toml
description = "Fast talking head, big captions, no music"
extends = "builtin:talking-head"

[share]
format = 1
id = ""
version = 1
schema = 1
made_with = "0.4.0"
licence = "CC0-1.0"
values_sha256 = "…"

[captions]
size = 0.055

[cut]
max_pause = 0.4
```

| Key of `[share]` | Meaning |
|---|---|
| `format` | Version of this table: 1 |
| `id` | `handle/name` on a hub; empty in a file you export yourself |
| `version` | A whole number. A version never changes; a fix is a new version |
| `schema` | Version of the style settings: 1. A file for a newer one is refused: "Update Rushes to use this style" |
| `made_with` | The Rushes version that wrote the file |
| `licence` | Always `CC0-1.0`: anyone may use and change the settings |
| `values_sha256` | SHA-256 of the lock file |
| `parent` | Optional. The style it was made from, `handle/name@version`. Information only |
| `works_best_with` | Optional. Engine families the look needs, such as `matte`. Advice only |
| `fixed` | Optional. Settings the author locked and recommends keeping. Advice only: nothing is locked for you |

No stage reads `[share]`, so it never makes a stage run again. Rushes versions before 0.4.0 refuse the table, and so does
the beta 0.4.0b1.

A shared style always builds on a built-in one, never on another person's, so nobody else's update can change it.

## What may be in it

Every setting is in one of three classes. The list, with a reason for each, is `RULES` in `src/rushes/share.py`.

| Class | What | In the file | In the lock |
|---|---|---|---|
| Shared | A number, switch, fixed choice or colour that shapes the cut, picture, sound, captions or cards | Yes | Yes |
| Local | It belongs to one video, one computer or a file of yours: logo, music, texts on cards, checks | No | No. For 12 of them it says that you had one, see [the lock](#the-lock) |
| Never | It is private, costs money, contacts a service, runs a program or protects you: AI services, publishing, the privacy check | No | No |

A shared style can never switch off the privacy check or loosen a quality check. One check follows the style: when it
sets `cut.max_pause` or `cut.key_pause`, `qa.max_pause` becomes the longer of the two plus 0.1 s, at least the built-in
value and at most 2.0 s. Otherwise a calm style would fail that check on every video.

What a style cannot do, on any computer: start or choose a program, plugin or script; open a page or an address; name a
file, a folder, a model, a variable or another computer; use an AI service or a generator; or replace a check.
Some settings are left out for this reason alone:

| Left out | What you can do instead |
|---|---|
| `cut.engine = "auto-editor"`, `audio.denoise = "deepfilternet"` | They start a program that has to be installed. `denoise = "auto"` uses it where it is |
| `[cards]` (cards made from web pages) | They open web pages. The person who uses the style switches them on |
| Templates, music and platform files of your own | Only the built-in ones travel |

A style can switch on work that Rushes does on the computer itself, such as the person cut-out, more thumbnails or
shorts. If you have set up an AI service, a generator or a second computer for that work, it is used as for any style
of yours: your settings decide, and their limits hold.

The description is free text by the author. Rushes shows it as plain text and puts it into no prompt. An agent session
does not get to see it.

Fonts travel by name. Install a missing font yourself. Your brand's colours and font name go into the file; its name,
links, credits and logo do not.

### Limits

| What | Most |
|---|---|
| Size of the file | 64 KB, checked before it is read |
| Settings | 400 |
| Nesting | 4 levels |
| One text | 300 characters |
| Description | 200 characters |
| One list | 100 items; for a setting 5 to 12 |
| Dots in one line | 400 |

Each shared number also has its own minimum and maximum, often narrower than the ones for your own style. Frame sizes
are even, `render.fps` is 0 or at least 10, and a minimum is not larger than its maximum. Infinity, "not a number" and
numbers closer to 0 than 0.000001 are refused.

The file is always written again from its values, on export and on import. Comments, odd spacing and characters you
cannot see never pass through.

## The lock

A shared style is short because it builds on a built-in one. The built-in ones change between releases, and the look would
change with them. So `<name>@<version>.lock.json` keeps the value of every shared setting on the day the style was made. Send it together
with the style.

Older exports sometimes kept a mixed-case ending or even lowercase `.rushes-style` as part of the name.
If `my-show.rushes-style.toml` came with `my-show.rushes-style@1.lock.json`, import keeps the name
`my-show.rushes-style` and leaves `my-show.toml` alone. The imported file still has a shared ending, so the
locked settings go alongside the author's settings.

Import checks which lock fits the settings, even when older files remain in the folder. If two locks fit different
names, choose one with `--lock FILE`. If the lock is missing or has been renamed and Rushes cannot tell which
style it would replace, it changes nothing, even with `--yes`. Give the lock its original name and try again.

By default import writes all these values into your style, also the ones that are the same today. A later Rushes then
changes nothing. `--keep today` writes only what the file names; the rest follows the installed Rushes. Import lists:

- settings Rushes has **changed** since the style was made, with both values;
- settings this Rushes **no longer has**: that part of the look cannot be kept;
- settings that are **newer** than the style: they have today's value;
- settings the author had set that **a style never carries**, so your video can look or sound different there.

For the last list the lock has the word "set" and nothing else, and only for what a viewer sees or hears: your colour
table, equalizer, music and its folder, B-roll folder, intro, outro, watermark (text and picture), logo, font folder and
template folder. No number or name of yours is in it. An equalizer curve, for example, would tell your microphone and
voice.

Rushes refuses a lock for another version or one that disagrees with the file. When the name is clear, import works
without a lock and says that settings the file does not name change with Rushes.

## Styles kept by version

`hub:handle/name@version` names one version of a style kept on this computer:

```toml
# ~/.config/rushes/profiles/my-cuts.toml
extends = "hub:example/quick-cuts@4"

[captions]
size = 0.06
```

It works wherever a style name does, also in `extends` and in agent sessions. The files are in
`<user data>/hub/example/quick-cuts/`: read-only and checked by hash and by all rules each time they are loaded. Every shared setting has the lock's value, so
one version looks the same with every Rushes; your own file wins over it. Rushes only reads them
there. A run never downloads a style. The run folder of a style used directly is `_rushes/example--quick-cuts`, and
`state.json` records the version in `shared_styles`.

`rushes style get` and `try` put styles into this folder.

## On the internet

Looking around and getting a style need no account. Every command takes `--json`. A run never uses the network for a
style, and Rushes never contacts the hub by itself.

```bash
rushes style search quick cuts --kind camera        # find styles
rushes style look example/quick-cuts                # one style: versions, ratings
rushes style try example/quick-cuts my-take         # a quick draft with it; installs nothing
rushes style get example/quick-cuts                 # shows what it changes, asks, then writes a style of yours
rushes style update                                 # what is new
rushes style update quick-cuts                      # shows the difference, asks, then takes the new version
```

| Command | What it does |
|---|---|
| `search [words]` | `--kind`, `--pace`, `--screen wide\|upright\|square`, `--sort best\|new\|name`, `--page` |
| `look handle/name` | Description, versions, ratings |
| `get handle/name[@version] [my-name]` | A small style of your own: `extends = "hub:handle/name@4"`. Your changes go into that file and win over the shared one. It never replaces a style you have |
| `try handle/name <take>` | A [quick draft](../how-to/draft.md) of one take |
| `update [my-style]` | A new version is only taken when you say so. Your own settings stay; the old file is in its [history](../profiles.md#history-export-and-import) |
| `fork handle/name my-name` | Copies every setting into a style of your own that follows nobody |
| `remove my-style` | Deletes a style you got; a copy stays in the history. `remove handle/name@4` deletes a stored version nothing here uses |
| `sign-in`, `sign-out` | A code that you confirm in the browser. Rushes never sees a password. The sign-in is kept in `hub.json` beside your settings, readable only by you. Before anything is saved it asks whether the account is yours; no gives the sign-in back. `sign-out` ends it here and on the hub; when the hub cannot be asked, it says so and tells the hub the next time |
| `publish my-style` | Shows the whole file and everything that was left out, then asks you to type the style's name. `--as`, `--changes`, `--good-for`, `--not-for` |
| `withdraw name[@version]` | Takes a style of yours out of the hub. Copies people have stay. Publishing it again makes it public again, with the next number |
| `rate handle/name --stars 4` | `--aspect pacing=well` (`well`, `so-so`, `badly`), `--good`, `--better`, `--used-for` on a hub that keeps the kind of video. Public, with your handle |
| `report handle/name --reason spam` | `--note`. Read by the people who run the hub |
| `hub`, `hub off`, `hub on` | The state, and the one switch for all of this (`[hub] enabled = false` in `settings.toml`) |

`get`, `update`, `fork`, `remove` and `withdraw` ask before they do anything; `--yes` answers in advance. Without a
terminal and without `--yes` they only show. `sign-in`, `rate`, `report`, `withdraw` and `sign-out` act in your name: without a
terminal and without `--yes` they are refused. **Nothing but a person at a terminal, or in the studio, can publish**:
`--yes` does not count there, and an [agent session](../agents.md) can only search and look, without the texts other
people wrote. It can also `get` one when you start it with `rushes mcp --shared-styles`.

### What makes it safe

- The hub signs a list of all versions with their SHA-256. Rushes has the public key built in and refuses a list that is
  not signed by it, a list with a lower number than one the same key signed before, and a first list that is more than
  three days old. A list past its date is refused, and nothing new is installed until there is a newer one. A list older than three days still counts, but Rushes says how
  old it is: a site without the key could hold back a newer one that blocks a style. **Until the key
  exists, Rushes refuses every list and installs nothing.**
- A file is installed only when it is byte for byte the one in the list, and passes every rule on this page again.
- The list also names blocked versions, with a reason. `get`, `try` and `update` say it and stop. A version whose author
  has left is known by its SHA-256. One you have keeps working, offline too, and
  `rushes run` warns until you update or remove it.
- The list and one file with all styles are kept in your cache folder. `search`, `look` and `get` use them when the hub
  cannot be reached, is busy or has answered enough for one day. Any copy of these two files, on any site, serves as well as the original.
- A preview picture or clip is shown only when it is byte for byte the one in the list. A picture is then painted again on your computer.
- What a hub says twice is shown once, and what makes no sense is left out, so no answer stops a page.
- Every answer is limited in size and time, redirects are refused, and texts lose control and invisible characters.

| Variable | Meaning |
|---|---|
| `RUSHES_HUB_URL` | Another hub, or a mirror (`https://…`). `none` switches everything off |
| `RUSHES_HUB_KEY` | The public key of that hub: 32 bytes in base64 |

What a hub answers is described in [hub-api.yaml](hub-api.yaml). Checking the list needs the `hub`
[extra](../how-to/install.md).

## In the studio

**Find more styles**, under the list on the Styles page and in the choices of a new project, opens the list of shared
ones. Looking needs no account. The studio's own server talks to the site; your browser loads nothing from elsewhere.

### Your account

An account is only for sharing styles, rating them and commenting. Rushes edits, finds and gets styles without one, and
never asks you to make one.

**Sign in** at the foot of the sidebar opens **Settings, Account**. Rushes shows a code and a button that opens the site
in your browser. The site shows the system and version of the Rushes that asks. Check that it also shows the same code, which
Rushes shows until you answer, and choose **Allow** there. Rushes goes on by itself, and the
desktop app comes back to the front. It then names the account and asks whether that is you. Nothing is saved before you
say yes: whoever else saw the code could have confirmed it with an account of theirs. **No** ends the sign-in. You type no
password in Rushes. Once you are signed in, the page shows:

- your handle, the name others see. The site gives Rushes no other name, no picture and no e-mail address;
- what this computer may do in your name: publish and withdraw styles, rate, comment and report. It cannot change your account;
- **Open account**, your page on the site, which also lists every Rushes that is signed in;
- **Sign out**, which ends the sign-in here and on the site, also while shared styles are switched off. If the site cannot be told, Rushes says so and tells it
  the next time you use shared styles. Until then the ended sign-in stays in `hub.json`, readable only by you.

When you cannot publish, rate or comment, the page says whether that is so for everyone or for you alone. In the second
case the reason is on your account page on the site.

Opening this page asks the site once whether it still knows the sign-in. The account belongs to the computer Rushes runs
on: a studio opened from [another device or through a proxy](serve.md#behind-a-proxy) does not see who is signed in and cannot act in that name.

The first start offers the sign-in once, as one folded line under your footage. Leave it folded and nothing asks again.

### Styles

| You want to | Do this |
|---|---|
| Find one | The first page has a shelf for each kind of video that somebody shared a style for, and one for the styles the site picked, when it names some. Choose a kind of video, what people watch it on and a pace, or search. Point at a style, focus it or tap its play button to see the sample move. A style without a sample yet is drawn from its settings: its shape, its captions and how often it cuts. The letters are the style's own when this computer has that font |
| Keep one for later | **Save** on its page, or the bookmark on its picture. **Saved** lists them, also without the internet. The list is private: it is a file on this computer |
| Know what it does | Its page says what was measured on the sample, what it does in plain words, and **All settings of this style**: every setting that is different once you have it, read from the style itself. A setting without plain words stands there by its name. Below that is what it changes compared with the style of your newest project; choose another one there |
| Try it on a video | **Try it on my video** shows the first 30 seconds of the project you had open in this style. It is made on your own computers and nothing is uploaded. Changes you made to that project yourself are not in it. Your project stays exactly as it is. **Not for me** leaves nothing behind |
| Use it | **Use this style** adds the version you are looking at to your styles and, if you like, picks it for that project. It never changes by itself. If the author has published another version since you opened the page, nothing is added: the page shows the new one and you choose again. **Try it** and an update work the same way |
| Update it | **Check for updates** beside your styles marks one that has a newer version. Rushes never checks by itself. Its page shows what the update changes and which changes of yours stay. **Back to version …** undoes it |
| Rate it | Once you have tried or used it: stars, what it does well, what could be better, and what kind of video it was for. It is about the version you tried last, have, or finished a video with, whichever is the newest. One rating a person; a new one takes the place of the old. Nobody rates their own style |
| Comment, answer, report | Sign in with the code the studio shows. Every style, rating and comment has a **Report** button |
| Share yours | **Share this style** on one of yours shows what becomes public and what stays with you. Type the style's full name to publish it |
| Change its texts, share a new version, withdraw it | On the style's page. **Change the text** also takes links to public videos you made with it, on a hub that keeps them. Rushes reads the whole address, also what is packed inside it. It refuses one that holds an e-mail address, a sign-in name, a key, or the name of your computer or its user. It refuses one that leads into a home network, too. People who have the style keep it |

While nobody has shared a style, the list says how to share the first one. When the site cannot be reached, the studio
shows its last copy with the date; styles you have or saved are still there. While the site is open for reading only,
nothing offers to write. The menu of the list switches shared styles off: Rushes then never contacts the site for them.

### A link to a style

`rushes://style/<handle>/<name>` opens the page of that style in the [desktop app](../desktop.md). The address of a
style's page on the site, pasted into **Search**, does the same in every studio. A link only opens the page. It cannot
add, try, save or change anything, and nothing of the style is stored on your computer before you ask for it yourself. A link
that is cut off or mistyped says what is wrong with it.
