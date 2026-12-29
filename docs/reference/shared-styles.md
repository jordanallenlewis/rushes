<a id="shared-styles"></a>

# Shared tastes

A shared taste is a small text file of settings you can give to anyone. It holds no
paths, no media, no web or e-mail addresses, no programs, no account keys and no names of a computer or its user. This
page describes the file, what may be in it, its lock, and the commands. Why it is built this way is in the
[design](../design/plans/profile-sharing.md).

You can send the files any way you like. A **hub** is a site where people publish, find and rate tastes. The commands for
it are [below](#on-the-internet); they ask the hub at `rushes.cloud`. `RUSHES_HUB_URL` names a hub of your own, or `none`: then `--help` and
the studio do not mention them, and Rushes asks no site.

## Files

```bash
rushes taste export my-show                     # writes my-show.rushes-profile.toml and my-show@1.lock.json
rushes taste import my-show.rushes-profile.toml # checks both files, then writes my-show.toml into your tastes
```

| Flag | Command | What it does |
|---|---|---|
| `-o FILE` | export | The file to write. The lock goes beside it |
| `--yes` | export, import | Replace files that exist. Import keeps the old taste in its [history](../profiles.md#history-export-and-import) |
| `--lock FILE` | import | The lock, when it is not beside the file under its usual name |
| `--keep made` | import | Write out every setting as it was made, the ones the author left alone in a table of their own (`[share.made]`). Later versions of Rushes do not change the look (default). What you write above that table wins |
| `--keep today` | import | Settings the file does not name follow the installed Rushes, now and after each update |
| `--dir DIR` | import | The folder to write into (default: your profiles folder) |

Export lists every setting it left out, with the reason. If a setting may be shared but its value is wrong or private (a
web address in the description, a number outside the limits), the export stops and names the setting.

The taste's name is the name of the file. Rename the file (and its lock) to install it under another name. Import
refuses a name that is, or looks like, a built-in taste's; that looks like another taste of yours; that is a device on
Windows (`con`, `aux`, `lpt1`); or that is not made of plain letters, digits, dashes, dots and underscores.

Import never replaces a taste without asking. It names the settings of yours that would go, such as your own privacy
words, because no taste can bring them back. `--yes` is your answer in advance.

The rules hold without an import too: a file whose name ends in `.rushes-profile.toml` is checked the same way when you
use it directly, and Rushes does not edit it.

## The file

`<name>.rushes-profile.toml`, a normal taste with a `[share]` table:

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
| `schema` | Version of the taste settings: 1. A file for a newer one is refused: "Update Rushes to use this taste" |
| `made_with` | The Rushes version that wrote the file |
| `licence` | Always `CC0-1.0`: anyone may use and change the settings |
| `values_sha256` | SHA-256 of the lock file |
| `parent` | Optional. The taste it was made from, `handle/name@version`. Information only |
| `works_best_with` | Optional. Engine families the look needs, such as `matte`. Advice only |
| `fixed` | Optional. Settings the author locked and recommends keeping. Advice only: nothing is locked for you |

No stage reads `[share]`, so it never makes a stage run again. Rushes versions before 0.4.0 refuse the table, and so does
the beta 0.4.0b1.

Shared files always start from a built-in taste. Changes by another author cannot affect them.

## What may be in it

Every setting is in one of three classes. The list, with a reason for each, is `RULES` in `src/rushes/share.py`.

| Class | What | In the file | In the lock |
|---|---|---|---|
| Shared | A number, switch, fixed choice or colour that shapes the cut, picture, sound, captions or cards | Yes | Yes |
| Local | It belongs to one video, one computer or a file of yours: logo, music, texts on cards, checks | No | No. For 12 of them it says that you had one, see [the lock](#the-lock) |
| Never | It is private, costs money, contacts a service, runs a program or protects you: AI services, publishing, the privacy check | No | No |

A shared taste can never switch off the privacy check or loosen a quality check. One check follows the taste: when it
sets `cut.max_pause` or `cut.key_pause`, `qa.max_pause` becomes the longer of the two plus 0.1 s, at least the built-in
value and at most 2.0 s. Otherwise a calm taste would fail that check on every video.

What a taste cannot do, on any computer: start or choose a program, plugin or script; open a page or an address; name a
file, a folder, a model, a variable or another computer; use an AI service or a generator; or replace a check.
Some settings are left out for this reason alone:

| Left out | What you can do instead |
|---|---|
| `cut.engine = "auto-editor"`, `audio.denoise = "deepfilternet"` | They start a program that has to be installed. `denoise = "auto"` uses it where it is |
| `[cards]` (cards made from web pages) | They open web pages. The person who uses the taste switches them on |
| Templates, music and platform files of your own | Only the built-in ones travel |

A taste can switch on work that Rushes does on the computer itself, such as the person cut-out, more thumbnails or
shorts. If you have set up an AI service, a generator or a second computer for that work, it is used as for any taste
of yours: your settings decide, and their limits hold.

The description is free text by the author. Rushes shows it as plain text and puts it into no prompt. An agent session
does not get to see it.

Fonts travel by name. Inter, Instrument Serif, Anton and Abril Fatface come with Rushes for captions; install any other
missing font yourself. Your brand's colours and font name go into the file; its name,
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

Each shared number also has its own minimum and maximum, often narrower than the ones for your own taste. Frame sizes
are even, `render.fps` is 0 or at least 10, and a minimum is not larger than its maximum. Infinity, "not a number" and
numbers closer to 0 than 0.000001 are refused.

The file is always written again from its values, on export and on import. Comments, odd spacing and characters you
cannot see never pass through.

## The lock

Built-in tastes can change between releases. To keep the look, `<name>@<version>.lock.json` records the value
of every shared setting on the day the taste was made. Send the lock with the taste.

By default import writes all these values into your taste, also the ones that are the same today. A later Rushes then
changes nothing. `--keep today` writes only what the file names; the rest follows the installed Rushes. Import lists:

- settings Rushes has **changed** since the taste was made, with both values;
- settings this Rushes **no longer has**: that part of the look cannot be kept;
- settings that are **newer** than the taste: they have today's value;
- settings the author had set that **a taste never carries**, so your video can look or sound different there.

For the last list the lock has the word "set" and nothing else, and only for what a viewer sees or hears: your colour
table, equalizer, music and its folder, B-roll folder, intro, outro, watermark (text and picture), logo, font folder and
template folder. No number or name of yours is in it. An equalizer curve, for example, would tell your microphone and
voice.

A lock is refused when it belongs to another version, or when it says another value than the file. Without a lock the
import works, and says that settings the file does not name change with Rushes.

<a id="styles-kept-by-version"></a>

## Tastes kept by version

`hub:handle/name@version` names one version of a taste kept on this computer:

```toml
# ~/.config/rushes/profiles/my-cuts.toml
extends = "hub:example/quick-cuts@4"

[captions]
size = 0.06
```

It works wherever a taste name does, also in `extends` and in agent sessions. The files are in
`<user data>/hub/example/quick-cuts/`: read-only and checked by hash and by all rules each time they are loaded. Every shared setting has the lock's value, so
one version looks the same with every Rushes; your own file wins over it. Rushes only reads them
there. A run never downloads a taste. The run folder of a taste used directly is `_rushes/example--quick-cuts`, and
`state.json` records the version in `shared_styles`.

`rushes taste get` and `try` put tastes into this folder.

## On the internet

Looking around and getting a taste need no account. Every command takes `--json`. A run never uses the network for a
taste, and Rushes never contacts the hub by itself.

```bash
rushes taste search quick cuts --kind camera      # find tastes
rushes taste look example/quick-cuts              # one taste: versions, ratings
rushes taste try example/quick-cuts my-take       # a quick draft with it; installs nothing
rushes taste get example/quick-cuts               # shows what it changes, asks, then writes a taste of yours
rushes taste update                               # what is new
rushes taste update quick-cuts                    # shows the difference, asks, then takes the new version
```

| Command | What it does |
|---|---|
| `search [words]` | `--kind`, `--pace`, `--screen wide\|upright\|square`, `--sort best\|new\|name`, `--page` |
| `look handle/name` | Description, versions, ratings |
| `get handle/name[@version] [my-name]` | Creates your own file with `extends = "hub:handle/name@4"`. Your changes go there and take priority. Existing files stay untouched. |
| `try handle/name <take>` | A [quick draft](../how-to/draft.md) of one take |
| `update [my-taste]` | A new version is only taken when you say so. Your own settings stay; the old file is in its [history](../profiles.md#history-export-and-import) |
| `fork handle/name my-name` | Copies every setting into a taste of yours that follows nobody |
| `remove my-taste` | Deletes a taste you got; a copy stays in the history. `remove handle/name@4` deletes a stored version nothing here uses |
| `sign-in`, `sign-out` | In a terminal, confirm the code in your browser and check the name in Rushes. The OS credential store keeps the sign-in for the desktop and terminal. Sign-out works offline. Rushes retries the revocation at the next contact. |
| `publish my-taste` | Shows the whole file and everything that was left out, then asks you to type the taste's name. `--as`, `--changes`, `--good-for`, `--not-for` |
| `withdraw name[@version]` | Takes a taste of yours out of the hub. Copies people have stay. Publishing it again makes it public again, with the next number |
| `rate handle/name --stars 4` | `--aspect pacing=well` (`well`, `so-so`, `badly`), `--good`, `--better`, `--used-for` on a hub that keeps the kind of video. Public, with your handle |
| `report handle/name --reason spam` | `--note`. Read by the people who run the hub |
| `hub`, `hub off`, `hub on` | The state, and the one switch for all of this (`[hub] enabled = false` in `settings.toml`) |

`get`, `update`, `fork`, `remove` and `withdraw` ask before they do anything; `--yes` answers in advance. Without a
terminal and without `--yes` they only show. `sign-in`, `rate`, `report`, `withdraw` and `sign-out` act in your name: without a
terminal and without `--yes` they are refused. **Nothing but a person at a terminal, or in the studio, can publish**:
`--yes` does not count there, and an [agent session](../agents.md) can search and look, without the texts other
people wrote. It can `get` a taste only when you start it with `rushes mcp --shared-tastes`.

### What makes it safe

- The hub signs a list of all versions with their SHA-256. Rushes has the public keys built in (the one in use and the next) and refuses a list that is
  not signed by one of them, a list with a lower number than one the same key signed before, and a first list that is more than
  three days old. A list past its date is refused, and nothing new is installed until there is a newer one. A list older than three days still counts, but Rushes says how
  old it is: a site without the key could hold back a newer one that blocks a taste.
- A file is installed only when it is byte for byte the one in the list, and passes every rule on this page again.
- The list also names blocked versions, with a reason. `get`, `try` and `update` say it and stop. A version whose author
  has left is known by its SHA-256. One you have keeps working, offline too, and
  `rushes run` warns until you update or remove it.
- The list and one file with all tastes are kept in your cache folder. `search`, `look` and `get` use them when the hub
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

**Taste Library > Browse tastes** shows public tastes. You can also choose **Browse tastes** in a new project.
The engine contacts the site. You can browse, try and get tastes without an account.

### Your account

Press **Sign in** in the sidebar. Check the computer and name in your browser. To read website saves,
tick **Show my website saves here**. Confirm once to return to Rushes. **Use another device** and older
hubs use a code and ask **Is this you?** in Rushes. Decline any account you do not recognise.

**Settings > Account** checks your sign-in and permissions when you open it. **Connected apps** lets you
manage access from your browser. **Sign out here** leaves projects and installed tastes alone. The
[account guide](../how-to/account.md) explains offline sign-out, locked stores and session-only use.
A studio opened from [another device or through a proxy](serve.md#behind-a-proxy) cannot use your account.

<a id="styles"></a>

### Tastes

| You want to | Do this |
|---|---|
| Find one | Search or filter by kind of video, screen and pace. A larger list has shelves for each kind and for featured tastes. Point at a taste, focus it or tap play to see the sample. Without a clip, Rushes draws the shape, captions and pace from its settings using the chosen font if installed. |
| Keep one for later | **Save** keeps a bookmark **On this computer**. With your permission, **Saved** also shows **From the website**. Clearing the downloaded list leaves your local saves alone. |
| Recover a publication | **Mine > Published** lists what you shared, including withdrawn tastes. Get a verified public version from its page. |
| Know what it does | Read the measurements from the sample and open **All … settings of this taste** for details. The comparison starts with your latest project. You can pick another one. |
| Try it on a video | **Try this taste** previews the first 30 seconds of the open project on your own computers. It leaves out changes specific to that project. Nothing is uploaded or changed. **Not for me** deletes the preview. The settings and a private record of the version you tried stay here. |
| Use it | **Get taste** installs the version shown. You can then choose it for the project. If a new version appeared while you were reading, Rushes shows it and asks you to choose again. The same check applies to previews and updates. |
| Update it | **Check for updates** beside your tastes marks one that has a newer version. Rushes never checks by itself. Its page shows what the update changes and which changes of yours stay. **Back to version …** undoes it |
| Rate it | After trying or using a taste, give it stars and say what worked and what could improve. The rating applies to the newest version you tried, installed or used to finish a video. A new rating replaces your previous one. You cannot rate your own taste. |
| Comment, answer, report | Sign in. Every taste, rating and comment has a **Report** button |
| Share yours | **Share taste** on one of yours shows what becomes public and what stays with you. Type the taste's full name to publish it |
| Change its texts, share a new version, withdraw it | On the taste's page. **Change the text** also takes links to public videos you made with it, on a hub that keeps them. Rushes reads the whole address, also what is packed inside it. It refuses one that holds an e-mail address, a sign-in name, a key, or the name of your computer or its user. It refuses one that leads into a home network, too. People who have the taste keep it |

While nobody has shared a taste, the list says how to share the first one. When the site cannot be reached, the studio
shows its last copy with the date; tastes you have or saved are still there. While the site is open for reading only,
nothing offers to write. The menu of the list switches shared tastes off: Rushes then never contacts the site for them.

<a id="a-link-to-a-style"></a>

### A link to a taste

`rushes://style/<handle>/<name>` opens the page of that taste in the [desktop app](../desktop.md). The address of a
taste's page on the site, pasted into **Search**, does the same in every studio. A link only opens the page. It cannot
add, try, save or change anything, and nothing of the taste is stored on your computer before you ask for it yourself. The app
ignores a link that is cut off or mistyped, and **Search** takes one as ordinary words. A wrong address of a taste's page
in the studio itself (`#/styles/...`) says what is wrong with it.
