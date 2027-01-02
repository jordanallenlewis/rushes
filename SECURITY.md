# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately with GitHub's private vulnerability reporting:
the repository's **Security** tab, then "Report a vulnerability". Do not open a public issue, discussion or pull request for a suspected
vulnerability.

Please include the Rushes version (`rushes --version`), your OS, what you did, what you expected and what happened, and
a minimal way to reproduce it. You can expect an acknowledgement within a few days, and a fix or a plan as soon as
possible. We will credit you in the advisory if you want that.

## Supported versions

Rushes is in beta. Security fixes go to the latest release (and the `main` branch); older releases are not
patched.

## Scope

In scope: the Rushes package, its CLI, the publishers (upload privacy handling in particular), the scan stage, the
remote worker (`python -m rushes.worker`), `rushes serve` and the CI workflows. Out of scope: vulnerabilities in
third-party tools Rushes calls (report those upstream; we will update the pin in `components/registry.yaml`).

## Design notes

- Credentials are never stored in profiles: API keys come from environment variables named in the profile
  (`[llm] api_key_env`), YouTube OAuth tokens live in the user's config directory with mode 0600.
- Uploads are private by default; privacy is always sent explicitly and read back after the upload.
- The scan stage looks for secrets and personal data in what an edit keeps before anything is rendered.

## What can use the network

An ordinary `rushes run` works without any network connection once the speech model is on the computer. These are all the things that can use one, and what sets
each of them off:

| What | When | What is sent |
|---|---|---|
| A hosted AI service, or an AI program you are signed in to | you choose one: in the studio under **Settings, AI services**, or in the profile (`[llm]`, `[generate]`, `thumbnails.creative`) | text: the transcript or parts of it, titles and captions, where the cuts are, measurements of the sound and of thumbnail pictures, the names of your clips, your notes, rules and messages to Rushes, your decisions and settings, what Rushes chose and why, text read from the screen (for the co-pilot, with `scan.ocr` on), and what a model on your computer saw and read in stills (for the storyboard, with `llm.frames` on) ([which job sends what](docs/models.md#choosing-services-by-job)). It is checked for secrets and private passages first. **Not checked** is what goes to a program you name with `cli:` in `[generate]`: the wording of a picture (except for drawn scenes) and the text it speaks. Pictures only when you allow them (`llm.frames`, and `send_frames` for generated pictures and thumbnails) |
| A remote worker | you set `RUSHES_REMOTE_URL`, or you pair a computer | the engine's inputs, **whole rush files** included (see below) |
| Source cards | you turn on `[cards]` | a request to the page you list, or whose address is spoken in the recording, and to what that page loads, also from other public addresses |
| An AI agent you connect (`rushes agent`, `rushes mcp`) | you start it | what the Rushes tools return, after the same check; files the agent opens by itself are not covered |
| Publishing | you run `rushes publish` | the finished video with its title, description, tags, first thumbnail and captions, or one Short with its title, its words and the tags of the video |
| Shared tastes | you use one of the `rushes taste` commands for them (`search`, `look`, `get`, `try`, `update`, `fork`, `publish`, `withdraw`, `rate`, `report`, `sign-in`, `sign-out`) or the same in the studio, or open **Settings > Account**, **Published** or an approved website list in **Saved** while signed in, or choose your public picture and name, or an agent you connected searches for tastes or looks at one, or gets one when you started the server with `--shared-tastes`; never by itself and never during a run | the words you search for and the taste's name. After you sign in and only for what you confirm: the taste you publish, the texts and video links you give with it, your rating, your comment, your report. Signing in sends your system (such as Linux) and the version of Rushes, which the site shows you. After a sign-out the site could not be told of, the ended sign-in goes along with your next request, so that it is ended there too. No take data |
| Finding footage | you press **Search** on a part of the storyboard, run `rushes footage find` or `use`, or your agent does; never by itself, never during a run, never for recordings marked private (in any taste or folder), nor where a project file is damaged | the search words, to NASA, Wikimedia Commons and the Internet Archive; words that hold a secret or private data are refused. Then requests for the small pictures, previews and files those libraries named. They see your IP address and that Rushes asks. No other take data |
| [Hugging Face models](docs/models.md#find-more-on-hugging-face) | You open the search for a job, request a download or choose to sign in for a model that requires access | Hugging Face sees the search words, job type and requests for model details and files. Only the downloading computer sends its sign-in to Hugging Face. A paired request shares the public model reference, progress and any short confirmation code. Device readings, projects and recordings stay out of the Hub search. |
| Downloads | `rushes models fetch`, `rushes tools install`, example footage, a missing model or the graphics filters (from PyPI and pytorch.org) you choose to download in the studio; the first start of the desktop app (FFmpeg and the engine) and the NVIDIA support it offers; the reviewed default speech model on first use and a local picture model you choose to install; missing core models during a run with `models.auto_fetch_core = true` | no take data |
| Looking for a newer Rushes | On by default after the welcome or Setup question. The app checks at startup, when shown again from the tray or Dock, every six hours and before installation. Other installations check when the local studio opens and daily while open. Automatic checks can use metered connections, at most once per installation in ten minutes including failures. Turn off **Look for updates automatically** in **Settings → Updates** or the app menu to stop them. **Check for updates** always checks now. No release checks from commands, hosted studios or paired viewers | GitHub sees your IP address and a request for `latest.json` (app) or the latest release via its API (release page if rate limited). No installed version, device ID or project data. The app can download the offered file from GitHub automatically on an unmetered connection unless deferred with **Later**. It installs only on request |
| Checking installed plugins, models and supporting programs | when the studio is idle, at most daily under the same switch, or when you choose to check. Automatic checks wait while offline or metered | GitHub receives the same request for a [signed list](docs/reference/updates.md) from everyone and sees your IP address. Rushes compares versions locally. Only a chosen download contacts that file’s publisher |
| Looking for newer versions of the parts (`rushes deps check`) | you run it; Rushes never does by itself | the names of the parts Rushes is built from, to the places they come from: GitHub, GitLab, PyPI, npm, Debian, Docker Hub, Hugging Face and the sites of some models. They see your IP address |
| Paired devices | when the studio opens and every minute while it is on screen, once a device is paired; also when you open **Hardware** and when an edit starts | the question whether the device is there and what it can do, with the token the two agreed on when you paired them, over their encrypted connection. The device's answer names its version and its parts. A worker you set with `RUSHES_REMOTE_URL` is not asked this |
| Finding devices (needs `rushes[discovery]`) | you search for devices, with `rushes worker search` or in the studio, or share this one | a search on your local network. A device that is shared answers with its address, its graphics card and memory, and its version of Rushes |

Rushes looks for a language model server on your own machine (ports 8080, 11434 and 1234 on `127.0.0.1`) unless
`llm.provider = "none"`.

An optional [Rushes account](docs/how-to/account.md) uses the system browser. The engine receives a single-use
code on a temporary IPv4 loopback listener and exchanges it using PKCE. The studio receives display fields only.
The device code fallback also needs your confirmation in Rushes. The engine and CLI use the OS credential store.
An older `hub.json` may still contain credentials until the store is available for migration. Keep that file private.
After migration it holds references, display information and downloaded lists. Website saves require a separate
read permission. Local saves stay on this computer. The maker picture is optional and is decoded and repainted locally.

`rushes taste hub off` switches everything about shared tastes off, with one exception: signing out, or leaving a
sign-in half done, is still told to the site, so that the sign-in ends there too (`RUSHES_HUB_URL=none` stops that as
well). The list that says which tastes are real is signed;
Rushes checks the signature, and every rule for a [shared taste](docs/reference/shared-styles.md) again, on your computer.

Rushes sends no usage data. It holds the code for anonymous [usage reports](docs/reference/telemetry.md), but there is no
address to send them to. Two libraries it uses do send some, in their newer releases, and Rushes keeps both quiet: ONNX Runtime
reports usage to Microsoft unless `ORT_DISABLE_TELEMETRY=1` is set, so Rushes sets it (a value you set yourself is
kept); MediaPipe reports usage to Google from 0.10.34 on and has no off switch, so Rushes installs 0.10.33.

To check it yourself on Linux: `strace -f -e trace=connect rushes run my-take --taste talking-head` lists every
connection, and `unshare -rn rushes run ...` runs with no network at all (when the speech model is there).

**Remote workers.** A remote worker receives the engine's inputs. A computer you paired
([two computers](docs/how-to/two-computers.md)) gets them, and the token for that pair, only over an encrypted
connection to its pinned certificate. The worker named by `RUSHES_REMOTE_URL` is different: the shared token is sent as
a bearer header over **plain HTTP** unless you put a TLS proxy in front of it. Run that one only on your own machine on
a trusted local network: bind a LAN address, restrict `--allow-ip`, scope a firewall rule to the client, never forward the port.
`hardware.remote = "off"` in a profile overrides the variable. See docs/remote-workers.md.
