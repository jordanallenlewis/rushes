# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately with GitHub's private vulnerability reporting:
the repository's **Security** tab, then "Report a vulnerability". Do not open a public issue, discussion or pull request for a suspected
vulnerability.

Please include the Rushes version (`rushes --version`), your OS, what you did, what you expected and what happened, and
a minimal way to reproduce it. You can expect an acknowledgement within a few days, and a fix or a plan as soon as
possible. We will credit you in the advisory if you want that.

## Supported versions

Rushes is pre-alpha software. Security fixes go to the latest release (and the `main` branch); older releases are not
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

An ordinary `rushes run` works without any network connection. These are all the things that can use one, and what sets
each of them off:

| What | When | What is sent |
|---|---|---|
| A hosted AI service | you name one in the profile (`[llm]`, `[generate]`, `thumbnails.creative`) | parts of the transcript, checked for secrets and private passages first; frames only with `send_frames` |
| A remote worker | you set `RUSHES_REMOTE_URL`, or you pair a computer | the engine's inputs, **whole rush files** included (see below) |
| A device of your mesh opens a project here | you allow it for that device ([two computers](docs/how-to/two-computers.md#open-the-projects-of-the-other-device)) | what its pages show: the project's edits, words, pictures and videos, only over the pair's encrypted connection |
| Source cards | you turn on `[cards]` | a request to the page you list, or whose address is spoken in the recording |
| An AI agent you connect (`rushes agent`, `rushes mcp`) | you start it | what the Rushes tools return, after the same check; files the agent opens by itself are not covered |
| Publishing | you run `rushes publish` | the finished video and its text |
| Shared styles | you use one of the `rushes profile` commands for them (`search`, `look`, `get`, `try`, `update`, `fork`, `publish`, `withdraw`, `rate`, `report`, `sign-in`, `sign-out`) or the same in the studio; never by itself and never during a run | the words you search for and the style's name. After you sign in and only for what you confirm: the style you publish, your rating, your report. No take data |
| Downloads | `rushes models fetch`, `rushes tools install`, example footage, a missing model you choose to download in the studio; a speech model the first time it is used | no take data |
| Looking for a newer Rushes | the desktop app: soon after it starts and every six hours, unless you switch that off (it asks at the first start), and once more right before it installs an update. Every other installation: when you press **Check for updates** in Settings, and once a day while the studio is open only if you switch that on there | a request to GitHub for the newest release. When there is a newer one, the desktop app also downloads it from GitHub by itself, unless you chose **Later** for it; it installs only when you say so. Nothing about you or your videos is sent. GitHub sees your IP address |
| Looking for newer versions of the parts (`rushes deps check`) | you run it; Rushes never does by itself | the names of the parts Rushes is built from, to the places they come from: GitHub, GitLab, PyPI, npm, Debian, Docker Hub, Hugging Face and the sites of some models. They see your IP address |
| Paired devices | when the studio opens and every minute while it is on screen, once a device is paired; also when you open **Hardware** and when an edit starts | the question whether the device is there and what it can do, with the token the two agreed on when you paired them, over their encrypted connection. The device's answer names its version and its parts. A worker you set with `RUSHES_REMOTE_URL` is not asked this |

Rushes looks for a language model server on your own machine (ports 8080, 11434 and 1234 on `127.0.0.1`) unless
`llm.provider = "none"`.

`rushes profile hub off` switches everything about shared styles off. The list that says which styles are real is signed;
Rushes checks the signature, and every rule for a [shared style](docs/reference/shared-styles.md) again, on your computer.

Rushes has no telemetry. Two libraries it uses do, in their newer releases, and Rushes keeps both quiet: ONNX Runtime
reports usage to Microsoft unless `ORT_DISABLE_TELEMETRY=1` is set, so Rushes sets it (a value you set yourself is
kept); MediaPipe reports usage to Google from 0.10.34 on and has no off switch, so Rushes installs 0.10.33.

To check it yourself on Linux: `strace -f -e trace=connect rushes run my-take --profile talking-head` lists every
connection, and `unshare -rn rushes run ...` runs with no network at all.

**Remote workers.** A remote worker receives the engine's inputs. A computer you paired
([two computers](docs/how-to/two-computers.md)) gets them, and the token for that pair, only over an encrypted
connection to its pinned certificate. The worker named by `RUSHES_REMOTE_URL` is different: the shared token is sent as
a bearer header over **plain HTTP** unless you put a TLS proxy in front of it. Run that one only on your own machine on
a trusted local network: bind a LAN address, restrict `--allow-ip`, scope a firewall rule to the client, never forward the port.
`hardware.remote = "off"` in a profile overrides the variable. See docs/remote-workers.md.

**A project kept off the device mesh** (its menu, or `rushes worker projects --keep FOLDER`) is not shown to paired devices,
and its runs send nothing to any other device, a worker named by `RUSHES_REMOTE_URL` included.

**Projects of a device mesh.** A paired device may open the projects here only after you allow it for that device; no
pair gets this by itself. It reaches a fixed list of the studio's addresses (`src/rushes/serve/mesh_table.py`): what
shows, changes and runs a project. Settings, accounts, keys, sign-ins, tools, updates, folders, deleting and publishing
are not on it. The permission is read again for every request, and only
a request from this computer itself can give it. A proxy here that removes its `Forwarded`, `X-Forwarded-*` or `Via` headers
looks like the person at this device: do not open the studio through one to people you would not let decide. Notes that
change a style for all videos are the owner's only. Somebody you allow can use this device's processor, and
can start runs and add files to your projects folder: allow it only for people you trust with the projects.
Your own devices (you say so on both) introduce each other: a device you add to one of them reaches the others with what
you allowed the one that introduced it. **Any of your devices can add and remove devices for all of them**, so call only a
device your own when you trust it with all of them. The two that are introduced prove their keys to each other (mutual TLS);
the one that introduced them can take the place of neither. When you remove a device, Rushes names those that joined through
it and removes them too, unless you say otherwise.
[The decision](docs/design/adr/0027-projects-stay-with-their-holder.md) and
[its threats](docs/design/plans/mesh-projects.md#4-threats-and-answers).
