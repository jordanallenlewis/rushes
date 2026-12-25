# One mesh, one pool of projects

Status: part 1 (projects of a paired device) is built; part 2 (whole-mesh membership) is a design. The
decision in short is [ADR 0027](../adr/0027-projects-stay-with-their-holder.md). It extends
[home-computers.md](home-computers.md) (how two devices pair) and [both-computers.md](both-computers.md) (how a run uses
them). Related: #903, #910, #866.

## 1. What a person gets

Joining a device mesh works like connecting to a server. Home shows one list: the projects of this device and those of
every device in the mesh, each with the name of the device that holds it. A project opens, plays, is reviewed, changed
and run from any device, on the same screens. The footage stays where it is.

Terms: the **holder** is the device a project is on. A **member** is any device of the mesh; here mostly the one that
looks at a project of another one.

## 2. The choice

| | (a) The member's studio passes requests on to the holder's | (b) Copy or sync projects | (c) Send the browser to the holder's studio |
|---|---|---|---|
| Truth | One: the holder | Two or more; needs merging of `edits.json`, the edit log, runs and caches | One |
| Two people at once | The holder's locks and history, as with two windows today | Conflicts after the fact | As (a) |
| Footage | Stays; previews and ranges travel | 6 GB and more per project, on every device | Stays |
| Run | On the holder, which still spreads its heavy steps | Wherever the copy is; results have to travel back | On the holder |
| Encryption | The pinned channel of today | The pinned channel | None (plain HTTP), or a self-signed certificate the browser refuses |
| Rights | A short list of routes | A short list of files | The whole studio: settings, logins, tools, delete |
| Holder off | Listed, cannot be opened | Works | Nothing to see, not even the list |
| One list | Yes | Yes | No, one window per device |

**(a) is chosen.** The one thing (b) does better is work while the holder is off. That is not asked for, and it costs a
merge of formats that were made for one writer. (c) would give a member everything the owner has: the session token of a
studio opens all of it, and it would have to listen on the network without encryption.

What spoke against (a) and how it is answered:

- *A proxy is a door.* It opens only to a fixed list of routes, on both sides (section 4), and what is not on the list
  does not exist in the router that answers members.
- *Two versions of the studio meet.* The page of one version talks to the engine of another. A handshake decides what
  works (section 7).
- *A slow network.* Media travels in ranges of 4 MB, previews are the small copies the studio already makes (section 8).

## 3. How it works

```text
browser ── http, session token ──> member's studio ── TLS, pinned certificate, pair token ──> holder's sharing port
           /mesh/<device>/api/…      checks the list      /v1/projects/api/…                    checks pair, permission,
                                                                                                list, project
                                                                                                    └─> the same handlers
                                                                                                        the holder's own
                                                                                                        page uses
```

- **The page** speaks only to its own studio. A project elsewhere has the same addresses with `/mesh/<device>` in front, so
  every screen is the same code.
- **`<device>`** is the start (16 hex digits) of the sha256 of that device's certificate. It is the same on every device
  of the mesh and survives pairing again. A project is identified by device and folder name, so two projects called
  `demo` on two devices never mix, in addresses, in what the page remembers, or in the list.
- **The holder** answers on the port that shares it (`rushes.worker`), in the studio's own process. The request goes
  straight into the studio's handlers. No second port, no session token of the holder leaves it, and the handlers see a
  caller that is not this computer.
- **Nothing is passed on twice.** The routes that reach another device are not on the list, so a member cannot go through
  a holder to a third device. A run on the holder may use the holder's own paired devices, as its owner's runs do.

## 4. Threats and answers

What is worth protecting: private footage and words, the accounts and keys of the holder, its disk, its time, its other
devices. Who may attack: a stranger on the network, a web page in the member's or holder's browser, a member that is
hostile or taken over, a holder that is hostile, a device that was removed.

| Threat | Answer |
|---|---|
| A pair of today silently gets to see footage | **A new permission** per pair, in `pairs.json` (`projects`). Missing means: not asked yet, refused. Section 5 |
| A member reaches accounts, keys, settings, sign-ins, tools, updates, the hub, folders, delete, publishing | **A list of routes** (`serve/mesh_table.py`). Every route of the studio is in it with a decision, `passes` or `stays` and why. The router that answers members holds only what passes. A test compares the list with the studio's routes and fails for one without a decision |
| A route on the list does more with other parameters | A route can also name the values it takes (`/api/ai` only answers whether the co-pilot is there). Run options go through the reviewed key list as before (`setkeys.SAFE_SET_KEYS`): never a path, address, credential or plugin |
| Files outside the projects folder | The handlers take names, not paths, and open files beneath the project without following links (`serve/guard.py`). The project has to be **in the list the member may see, letter by letter**: that also stops another spelling (upper case, a short name on Windows, a trailing dot) of a project that was switched off |
| A web page uses another device through the studio | The studio's own guard (Host, Origin, session token). On top, every `/mesh/` address refuses a request that a page of another origin started (`Sec-Fetch-Site`), also from another port of the same computer. The token of the page is never sent on |
| The studio is made to call other addresses (SSRF) | The address is not in the request. It comes from the row of a paired device, the certificate is pinned, redirects are refused |
| A hostile holder answers with a page or a script | The member's studio sends on only a few headers, only media, text and JSON types (anything else as a download), and adds `sandbox` to the policy. Answers are bounded: 32 MB for data, 4 MB a piece for media |
| A hostile member fills the disk or the processor | 16 MB a request, six requests and four event streams at a time per pair, uploads bounded by the studio's rules (size, 1 GB kept free, two at a time), the heavy jobs behind the studio's own queue |
| Paths and private lines leak | Answers lose the holder's folders (names inside a project stay); the files of a project are sent as they are. Run records lose the command line, the process number and the log tail. A failure inside the holder is one plain sentence. Nothing a member asked for is logged beyond method, route pattern and pair id |
| Permission is taken away in the middle | It is read again for every request and every 2 s on an event stream. Media comes in pieces, so playback stops at the next one. The pair's connections stay: its device may still help with models. A run the member started goes on, unless its pair ended, or it uses the holder's AI services and the holder's owner no longer calls the member their own: then it is stopped within 2 s |
| A member changes what the owner makes all videos with | A note with the scope "always" writes into the owner's profile. For somebody else's device it is refused when it is saved and when it is applied, and its notes are not counted among the owner's |
| The permission is given from elsewhere | Only a request from this computer gives it: from loopback or its own address, and without a header a proxy adds |
| An answer that is made to break | Nesting without end and numbers JSON does not have are a bad answer; the device is asked again. Only the known fields of the project list, each of its kind, reach the page |
| Removed devices | The token is refused at once (today's rule); the kept list of its projects is deleted on the member |
| A stranger on the network | Today's limits of the sharing port: no token, no answer, 15 s, few connections |

**What a member with the permission can do**, said plainly in the dialog: see the footage and videos of the shared
projects, change their edits, start and stop runs there, copy footage in, make a new project. **What it cannot do:** delete a project or an original, see folders, change settings or styles, sign in to anything,
publish.

A member that may change projects can use the holder's processor. That is the point of the feature, and the reason it is
asked.

**AI services** (a plan or a key of the holder) are for one person, so they work on a project opened from another device
only between two devices of the same person: the holder's owner said that the member is their own device, and the
member's owner said the same of the holder (the member says so with each request; it can only make itself get less).
Otherwise the request runs with hosted services off (`rushes.hosted`), a run it starts too, and local models do the work.
The project says so where the agent is. A pair in one direction has nobody to say it on one side, so there they are off.

## 5. Permission

Kept on the holder, in the row of the pair: `projects` (it may open them) and `own` (it is this owner's own device too),
each `true`, `false` or missing. Missing means: not asked, which is no.

- **One question, for new pairs and those made before:** "Is Notebook your own device?" and then the switch "Notebook may open
  the projects on this device" with what that includes. The switch starts on for an own device and off for somebody
  else's. Nothing is allowed before **Save**; **Later** asks again the next time the studio opens. It stands in the dialog
  that just paired, on Home and in Hardware, and the answer can be changed in Hardware.
- The question comes from the holder itself, from its own list of pairs. The pairing exchange carries nothing about it, so
  no device can ask for it, claim it or repeat the question.
- **One project** can be kept back: **Keep off your device mesh** in its menu. It then does not exist for members, and its
  edits use no other device (`rushes.stays_here`). The list is
  kept beside the pairs by folder, so renaming the project in the studio does not open it.
- **On a device without a screen**: `rushes worker projects` lists and sets both.
- A project hidden from the holder's own list is not shown to members either.

The permission is one, not a ladder of view and change. Two people who share a project want both; whoever wants only
to show a video sends the video. A read-only level can be added as another value.

## 6. Two people, one project

The holder is the only writer, and most of the studio is ready for two windows today:

| What | How it is safe |
|---|---|
| Storyboard edits, undo, versions | Rows in the edit log under a lock; answers carry the rows the page has not seen |
| Approving | Exactly the version the page showed, else refused |
| A run and an apply at once | The take is held; the second gets "busy" with the reason |
| **Unsaved review choices (`feedback.json`)** | **Was: the last one wins.** Now the page sends which version it changed (`rev`). If another one was saved in between, nothing is written and the page says so, keeps your choices, and offers to load the other ones |
| Project name | The last one wins; it is one word and shown at once |

## 7. Versions

The handshake `GET /v1/projects` says: the number of this contract, the Rushes version, the device's name, whether the
projects are open to you, what the studio there can do, and the projects.

| Holder | What works | What the page says |
|---|---|---|
| Same release line (0.4.1 and 0.4.5) | Everything | Nothing |
| Another release line, same contract | Looking: list, watch, review pages, results | On the project itself, before anything is tried: "Look only. You can look at this project, but not change it: Studio PC runs another release of Rushes (0.3.9). Update Rushes on Studio PC." |
| Another contract, or none | The name in the list | "Update Rushes on Studio PC to see its projects." |

The side to update is the older one. The member checks before it sends a change, so a half-understood write never leaves, and
the holder refuses one all the same.

## 8. Slow, asleep, gone

- **The list comes at once.** `GET /api/mesh` answers from memory; devices are asked beside it, each on its own, with 3 s to
  connect. A device that is off is asked every 15 s.
- **Offline projects stay** in the list, from the last answer (names, states, lengths; kept with mode 0600 beside the pairs,
  deleted with the pair or the permission), marked **Offline** with when they were last seen.
- **Media:** the studio plays what it plays today: light copies in the storyboard, the draft or the master in Review. The
  browser asks for ranges, and the member's studio fetches 4 MB at a time and only as fast as the browser takes them. When
  the file changes in between (a new render), the pieces stop instead of mixing two files.
- **A holder that goes away** while a project is open: the page stays, says which device does not answer, and goes on by
  itself when it is back. The run on the holder is not affected.
- **Footage into a project elsewhere** (drop, or a new project on a chosen device): the page says where it goes and how much
  before it starts, then uses the upload that continues after a break. It is a copy; the original stays here.
- **Results to this device:** the download of the outputs page, through the same pieces.

## 9. Screens

- **Home:** one list. A project held elsewhere has the device's name beside its state, in the same quiet type. With more
  than one device a menu filters by device. A device that asks, is off or needs an update is one line above the list.
- **A project:** the same pages. The name of the device stands beside the project's name, and a line under it says when
  nothing can be changed now and why. What does not work from here
  (open the folder, delete) is not shown.
- **Hardware:** each device says whether it may open the projects here (a switch) and whether you can open its projects.
- Device names are the names of the computers.

## 10. Part 2: one mesh, not only pairs

### 10.1 Mine, or somebody else's

Whole-mesh joining is right for one person with four devices and wrong for a friend's laptop. The question of part 1
(`own`, section 5) already tells them apart.

- **Both say yes:** the device joins the mesh. Every member of the mesh gets to know it, and it gets to know them.
- **One says no:** today's pair between two devices. Nobody else hears of it, and it brings nobody in.

### 10.2 Introductions

M is the member that made the pair with the new device X. Y is any other member of M's mesh.

1. M sends Y and X a **ticket** for each other over the pinned channels: the other's certificate sha256, name, address, and a
   secret of 32 random bytes used for these two only.
2. X and Y call each other, over TLS with the certificate from the ticket. The caller proves the ticket (an HMAC over both
   certificates and the sha256 of the token it hands over) and gets the other's token. From then on it is a normal pair
   (`link`), with its own two tokens. M never sees them.
3. A ticket works once and ends when the pair exists. If Y is off, M keeps it and hands it over when Y is back.

Y accepts because its own owner said that M is their own device. M could introduce a device that is not theirs; that is
the meaning of trusting M, and the reason for the question. Y shows "Notebook joined through Studio PC" with **Remove**.
The projects permission of an introduced device is the one Y gave M.

### 10.3 Leaving

- Every member keeps for each device it knows a **record**: certificate, joined or removed, and a counter. Joining and
  removing add one to the highest counter seen for that device. The higher counter wins; at the same number, removed wins.
- Removing a device (on any member) or leaving (on the device itself) writes the record, ends the pair here, and tells every
  member. Members pass records on with their hello, so one that was off learns it from the first one it meets.
- **No silent return.** A ticket for a device whose record says removed is refused, whoever sends it. Only typing a code
  again makes a higher record.
- A removed device that was off is refused by every member that knows, and told so ("not paired"), as today.
- A member can remove others: it is one of your own devices. A pair with somebody else's device takes no records from it.

### 10.4 What is not decided by a majority

There is no leader, no shared key and no list signed by all. A shared key would have to be changed everywhere on every
removal, and a device that was off would hold the old one.

## 11. Not in these parts

A project that moves to another device; work on a project while its holder is off; a read-only permission; reaching a
mesh from outside the own network.

## 12. For the independent security review

1. The table: is anything on it that reaches further than its line says? Read `run`, `thread`, `feedback/apply`,
   `takes` (new) and `upload` against section 4.
2. The bridge from the sharing port into the studio's handlers: what a handler believes about its caller, bodies longer
   or shorter than announced, a request smuggled into the next one, exceptions, cancelled requests.
3. Project names: case, Unicode forms, links, a project replaced by a link between the check and the use.
4. What the member's studio sends on from a hostile holder: headers, types, sizes, endless answers, event lines.
5. The `/mesh/` addresses from a web page: other origin, other port, form, picture, socket, a rebinding name.
6. Taking the permission away during playback, a run, an upload and an event stream.
7. The pieces of media: does a changed file ever mix; can ranges be used to read beyond a file.
8. Redaction: which answer still holds a folder of the holder.
9. Part 2: a ticket used twice, by a third device, after a removal; records with made-up counters; what a member that was
   taken over can do to the others.
