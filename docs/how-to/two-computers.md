# Your device mesh: make one video with two or more devices

Your **device mesh** is this device and the ones paired with it: for example the laptop you edit on and a desktop with a
GPU, on the same local network. All of them run Rushes. You pair two of them once with a short code, and then each may
use the other. After that, every run sends pieces of its heavy steps (matting, skin, background blur and other model
work) to each device you chose, and to more than one at a time when you pair several.

Matte inference sends a lossless proxy of the requested range. Finishing a matte on another device's processor sends
the **whole source file**, including unused footage, and the low-resolution alpha. The processor can belong to a
different device from the GPU. Skin and blur can also send whole files. Results travel back to the editing computer.
Pairing checks that the computer at the address you typed is the one showing the code, and pins its own certificate:
after that, footage and the token always travel encrypted, and only to that computer. Rushes lists and accepts only
addresses on your own network (private, link-local, loopback or an overlay VPN range).

## 1. Install Rushes on both computers

Install the **same Rushes version** on both ([install.md](install.md)), with the `lan` extra on both (the certificate,
and the pairing exchange):

```bash
pip install 'rushes[serve,lan]'
```

To find computers automatically when you ask, install the optional `discovery` extra on both computers
(`pip install 'rushes[serve,lan,discovery]'`). Without it you can still type the address.

You can [check for missing parts](#check-for-missing-parts) after pairing. If the Rushes versions differ, update
the older copy before the computers can share work. Even with the same version number, the code for a step can
differ between builds. Rushes skips that computer for that step until the code matches. A device that
`RUSHES_REMOTE_URL` names is compared by its engine versions only, as [../remote-workers.md](../remote-workers.md) says.

## Name your computers

**Hardware** shows this computer first, then the other computers and their devices. Windows supplies the processor
model for both the local and paired rows when it is available. A computer that is offline or needs an update keeps
its last known devices. Select a device for details. Use the arrow keys to move between rows.

Choose **Rename** beside any computer, including one set through `RUSHES_REMOTE_URL`. Enter up to 60 printable
characters. Press Enter to save or Escape to cancel. Save an empty field to use the reported name again. If none
is available, Rushes uses the GPU name or address.

Names are saved here only. Renaming another computer does not change its settings. When pairing, the other
computer sees the name you chose for this one. Network discovery still uses a random name.

## 2. Share the computer with the GPU

On the computer with the GPU, either:

- in the studio (`rushes serve --open`): **Hardware**, then switch on **Others may use this device**, or
- in a terminal: `rushes worker share`

Sharing is off until you switch it on. It listens on this computer's LAN address (port 8792) and says the address,
such as `https://ADDRESS:8792`. It answers only computers on your own network, and only those you pair with
can send it work. Switching it off (or Ctrl+C) closes the listener, stops the paired computers' jobs that are running
here and starts no new one; the pairs stay until you remove them. One sharing runs at a time: switching it on in the
studio while `rushes worker share` runs (or the other way round) says so and changes nothing.

### When Windows, macOS or Linux asks

Most computers keep other devices out until you allow a program. The program that listens for Rushes is Python, so the
system's own words say Python, not Rushes. Rushes says what will happen before it does, on the same page or dialog where
you let others use this device: **Hardware**, or **Add device**, which asks before it pairs anything.

**Windows.** Nothing is shared until you allow it. Rushes explains the question, and asks Windows when you press
**Continue**. Windows then asks if **Windows PowerShell** may make changes to this device: choose **Yes**. Rushes uses it to
add a firewall rule named **Rushes sharing**, for the program that shares, on TCP port 8792 and UDP port 5353 (so that
**Find devices** sees this one), from your own private network only. If you choose No, sharing stays off on the first
attempt. If Windows asks again while sharing is on, choosing No leaves sharing on, but the firewall can still keep
other devices out. You can press **Continue** again. If someone pressed Cancel earlier when Windows asked about
Python, Windows stored that as a block.
**Continue** removes those blocks for this one program.

In **Add device** you can also choose **Pair one way** instead: this device then uses the other one, but not the other way
round until you allow it under **Hardware**.

If Windows calls your network public, Rushes does not open anything. It shows how to mark your home network as private.
If Rushes cannot read the firewall settings, it says so first. Choose **Continue** to share all the same.
If the question changes, Rushes explains the new one and waits for **Continue** again.
If Windows adds the permission but Rushes cannot check it, sharing starts and Rushes says what it could not check.

**macOS.** If its firewall is on, macOS asks about a program such as **python3.13**. Choose **Allow**. If you chose
Don't Allow, open System Settings, Network, Firewall, Options, and allow it there.

**Linux.** Nothing asks. For ufw or firewalld, Hardware shows a command for the network of the shared address.
If the network lists just this computer (`/32` or `/128`), the command covers the whole private address range
that contains it. Rushes uses the narrower Tailscale range for Tailscale addresses.
If Rushes cannot tell which addresses belong to that network, it leaves out the command and says why.
If the device has nftables or iptables rules of its own, Hardware says so: only an administrator can read them.

A computer cannot test from the inside whether others reach it. Hardware says what the firewall allows, and says so when
the first other device connects. The paired devices do the test: when you pair, and every two minutes while both are on,
the other device tries to get through. If it gets no answer, for example because Windows calls the network public now,
Hardware names that device and shows the steps, a notice says so on the other pages, and the other device says that this
one does not answer. If the next check cannot run, the warning stays until the device gets through.
`rushes worker share` prints the same.

Switching sharing off closes the ports: nothing listens, no code is open and nothing is announced. The Windows rule stays for the next time, with nothing listening behind it.
**Remove the permission** deletes it. Uninstalling Rushes does not: remove the permission first, or delete
**Rushes sharing** in Windows Defender Firewall with Advanced Security. On Linux, Hardware shows the command that closes the
port again after you switch sharing off if it could identify the network. On macOS, remove Python from the list under Network, Firewall, Options.

### After a restart

The studio and the desktop app remember **Others may use this device**. Left on, it is switched on again a few
seconds after the next start, and **Hardware** says so. Switched off, it stays off.

- It comes back only when a computer is paired, and never with a pairing code open: only paired computers get in.
- It comes back only in a network where you switched it on, told by its address range (such as the one your router uses at home). In another
  one, Hardware says so; switch sharing off and on to share there too.
- If the address or the port is missing, for example before the Wi-Fi is up, Hardware says which and Rushes keeps trying.
- If the firewall no longer lets others in, nothing listens. Hardware asks again; Rushes never opens the system's question
  by itself.

`rushes worker share` in a terminal is not remembered: it shares until you stop it.

If sharing says it needs `spake2`, run `pip install "rushes[lan]"` in the environment that runs Rushes, then
restart Rushes. If the port is taken, close the other listener before trying again. In **Add device**, enter
the address shown on the other computer.

## 3. Pair from the computer you edit on

On the computer you share, open a code: in the studio choose **Show a code** under Others may use this device; in the
terminal, `rushes worker share` prints one when it starts and a new one each time you press Enter. The code lasts two
minutes. Only the person at that computer opens a code: nothing on the network can open, replace or close one.

On the computer you edit on, in the studio: **Hardware**, **Add device**, **Find devices**. Select a device
or type its address. Check the address against the sharing screen, enter the code it shows, then choose **Pair**. From a terminal instead:

```bash
rushes worker search
rushes worker pair ADDRESS --code 123456
rushes worker list
```

### Each may use the other

The one code pairs both directions, and both screens say so before you confirm. The dialog also holds the switch
**Others may use this device** for the device you are on:

- On (suggested the first time): the other device can use this one too.
- Off: this device uses the other one. The other one lists it as **Not shared**, with the reason, until you switch it on.

Each device's own edits come first. While one runs, the device takes no work from others, and the device that asked does
that work itself. Work is never passed on to a third device, and two devices paired with the same third one are not
paired with each other.

If this device's firewall keeps others out, the dialog says so before it pairs
([what it asks](#when-windows-macos-or-linux-asks)).

**An older Rushes on the other device** pairs in one direction. Update Rushes there, then use the next section.

### Pairs made before

A pair made with an older Rushes keeps working in its one direction. To add the other one, select the device in
**Hardware** and choose **Use both ways**. The other device shows the question with a number: choose **Agree** there when
both screens show the same number. In a terminal: `rushes worker both ID`, and on a device shared with
`rushes worker share`, type `both` and the id it prints.

**Discovery and security.** Only while sharing, Rushes announces a random name, local address and port, GPU,
memory when known and Rushes version over mDNS on the listener's IPv4 interface. It omits the computer's system
name, personal details, footage, code and credentials. Search browses only `_rushes._tcp.local.` on the default
local IPv4 network. It never scans ports or contacts a listed worker. Anyone on the link can fake a listing.
Selecting one only fills in the address. Pairing checks the address again and still requires the code.
For IPv6, another interface or networks that block multicast, type the address.

How pairing works: both computers run SPAKE2 with the code, bound to the certificate this computer sees. The other
computer first proves that it knows the code, and only then does this computer store anything or pin its certificate;
then this computer proves it, and only then do the two exchange one token for each direction. The proofs cover the
certificates of both. When the connection breaks in between, neither device is paired. So a computer in the
middle with its own certificate, or one that only pretends to share, cannot pair, and nothing it sees lets it try codes
on its own. Each try is one guess at the other computer: three tries use a code up, and a wrong, expired or already
used code is refused: open a new one. Each pair has its own token. If the other computer is set up again, its
certificate changes and this computer refuses it until you remove it and pair again.

On the computer you share, the devices paired with it are listed under Others may use this device, with when each was
added and last used, and each new pair is announced there (and in the terminal of `rushes worker share`). **Remove**
ends that pair on both devices: its jobs here stop, its connections close, and neither can use the other. A device that
is off learns it when it is back. In a terminal:

```bash
rushes worker pairs                 # id, name, added, last used
```

```bash
rushes worker pairs --remove ID
```

## The copies this device keeps

A device that helps keeps a copy of each file it was sent, so that the next piece of the same edit needs no second
upload. They are only copies. The originals stay on the device that sent them, and removing a copy never touches an
original: a device that needs one again sends it again by itself.

The copies go away without your help:

- One that no edit used for 3 days is removed, also while nothing runs and right after a start.
- Together they take at most a quarter of the disk space that is free without them, and never more than 20 GB. When
  your disk fills up later, the ones unused longest are removed within a minute or so.

To remove them now, choose **Clear copies** in **Hardware**, under Others may use this device. The row shows how much
they take, also while sharing is off. Afterwards it says how much was freed and how much was kept because it is in use:
a job reads it, it is still arriving, or a device used it in the last 30 minutes and may ask for it next. A file that
another program holds open is removed as soon as that program lets go. In a terminal:

```bash
rushes worker copies                # how much they take
```

```bash
rushes worker copies --clear        # remove all that are not in use
```

```bash
rushes worker copies --clear --json
```

Only the person at the device can do this. A paired device cannot, and neither can a studio opened from another device.
Old copies are removed while the studio, the desktop app or `rushes worker share` runs. If you use none of them any more,
run the command once.

## Check for missing parts

After **Pair**, Rushes says for both computers whether they are ready to help, and with what: "Partly ready. It can export
video. Parts are missing to separate a person." **Hardware** shows the same under each computer.
Each missing part is listed by what it does, with its size and licence. Open **Details** for every step and part.
For example, a computer without a suitable graphics card can still finish the edges of a cutout on its processor.
The check uses the default model choices. A project that asks for a different model still gets its own check before work starts.

Clear any models you don't need. **Download what's missing** shows the combined size and asks the selected
computer to get those files. You can close the dialog and follow progress in **Hardware**.

On this computer, **Pause** keeps the files that have arrived. **Resume** continues the download.
**Cancel** discards unfinished files. Completed models stay available. You can keep editing on the processor.
The graphics filters become available once Rushes has checked them and the current work has finished.

- **The disk is full:** the download pauses and says how much space to free. What has arrived is kept, and it goes on by
  itself. Edits can run meanwhile. If there is no room from the start, nothing begins and Rushes says so.
- **The connection breaks:** choose **Try again**. It keeps your choices even if you closed the pairing dialog and
  skips finished files. You can uncheck more parts before trying again, including models used by the graphics filters.
  The owner does not have to approve the same parts twice. If Rushes cannot tell which parts
  you chose, it asks you to choose again.
- **The computer is off:** the page asks again by itself, or choose **Retry**.

**On the shared computer**, a notice says that a device asks. Open **Hardware** and choose **Allow** or **Not now**.
Requests expire after five minutes. To allow it once and for all, switch on **Paired devices may add missing Rushes parts**.
It stays on after a restart, until you switch it off or remove the last paired device. If you share in a terminal, type
`allow`, `no` or `always` with the request number it prints. Only a request still waiting for approval can change that
permission with `always`. Each download prints its own `stop` command, even when it
starts without asking. `ask` makes it ask each time again.
After **Not now** or **Stop** the same device can ask again after ten minutes.

The two computers exchange only ids, sizes and states. What is downloaded comes from Rushes' own list, chosen by id and checked
by its hash. A paired computer cannot name an address or a command, and none of its text about a download is shown here.

Only missing, permissively licensed models with checked downloads are offered to a paired device.
The owner of each computer chooses its software in **Hardware**. The desktop app offers NVIDIA support,
graphics filters, extra tools and FFmpeg where available. **Details** explains any missing part, including
an unsupported graphics card or driver. Speech recognition gets its own weights on first use.
Package sizes vary by system. See [Hardware](../hardware.md) for installation options.

In a terminal, use the id from `rushes worker list`, or `local` for this computer.

```bash
rushes worker check
rushes worker check ID --json
rushes worker prepare ID
rushes worker prepare local --json
```

`rushes worker pair` prints right away what both computers are ready for. `prepare` lists the missing parts and asks once: `y`
downloads all, `s` asks about each, Enter none. `--yes` takes all without a question here; the owner of a paired computer still
decides there. With `--json`, prompts go to standard error and the final report goes to standard output. Ctrl+C stops waiting;
run the same command again to go on.

If the Rushes releases differ, **Device mesh** shows both versions and names the computer that needs an update.
A beta counts as older than its release. When this computer is behind, **Check for updates** opens **Settings**
and checks for the latest release where this installation allows it. If only the code for
a step differs, the version numbers cannot tell you which copy is older. Install the same build on both computers.
Only that step needs the update. You can still use the other steps and download missing parts.

## 4. Choose the devices

Each GPU or processor of each device is one row on the Hardware screen, with its own switch, its memory and its state (Ready,
Busy, Off, Not shared, Offline, Update ...). **Test connection** asks it now and sends no footage. A switch applies to the next
run. **Remove this device** ends the pair on both devices.

A device set with `RUSHES_REMOTE_URL` ([../remote-workers.md](../remote-workers.md)) keeps working and is one more row.

## 5. Make the video

Run as usual, from the studio or with `rushes run`. Before the first heavy step, the run gives every chosen device
(paired or named by `RUSHES_REMOTE_URL`) the same cold-start wait (`hardware.remote_cold_start_s`), all at once, and
asks each one whether it has the models the run needs: one that lacks a model is left out with the command to fetch it,
and the others take its pieces. `hardware.remote = "on"` and transcription without faster-whisper on this computer
count paired devices too.

**The run is planned first.** Before any heavy work Rushes asks every device at once what it has (memory now free,
graphics cards, models, how fast the connection is), estimates each step, and lays out the whole run: what runs where,
what runs at the same time, and which steps decide when the video is done. The log and `rushes status` show it. A time
is marked `measured` when an earlier run timed that step on those devices, `budget` or `guess` when not, so the first
run's plan is rough and the next one's is better. A device that does not answer costs one short wait. The plan is made
again when a device joins or leaves, and when a step takes much longer or shorter than expected; finished work stays.
At the end the real times stand beside the planned ones.

**Pieces go where they are done first.** With several devices on a step, each piece goes to the one that finishes it
earliest, by speed, connection and what it already has to do. A slow device gets the short pieces while there is
enough left for the others, and none at the end, so it never makes the step finish later. A piece that is late on one
device is also started on an idle, faster one, and the first copy done is kept. How fast a device is, and how fast
files get there, is learned from the pieces it makes and kept for the next run.

**Every paired device is named at the end**, with what it did (pieces, frames, seconds) or why it did nothing and how
to change that, for example that it does not have a model, with the command that fetches it. The same is in the
stage records (`mesh`) and in `work/schedule.json` (`plan.mesh`).

If a device stops answering, its pieces go to the others: at once when its connection breaks (its owner closed
Rushes), and after about 45 seconds of silence when it just stops (a computer that went to sleep sends nothing); a busy
device sends a line every few seconds, so it never looks silent. With only one other device the run waits for it as before.
When none is left, the run goes on on this computer as before.

The result does not depend on which computer made a piece: devices join a stage only when they run the same engine
version with the same output choices, so the cache keys, the pictures and the checks are the same as with one device,
and a finished stage stays cached when one of the devices is switched off. Devices of another kind (CUDA beside
ROCm, say) are not mixed in one stage: the leading one's kind decides (below), and the tolerance checks between devices apply
as with one device.

**The strongest device decides the matte model** when it is chosen automatically (`matte.params.model = "auto"`): the one
with the most graphics memory that has the model its card would take. The order you paired them in does not matter, and
a model you name always wins. A device without that model is left out of the matte and named, with the command that
fetches it; a smaller model is never mixed in to keep it busy. A finished matte is not made again because of this.

**A model starts only where it fits.** When a model needs more graphics memory than a card has free, its piece goes to
another device, or a smaller model takes over where the step allows one (the cut-out of a thumbnail). While other
Rushes jobs hold the memory it waits for them. The processor comes last, and the run says why.

## Not yet

- The switch in the desktop app's icon menu opens **Hardware** when the firewall has a question: it is answered there.
- A shared computer's processor (CPU) finishes mattes and checks them for holes; other processor work stays on this
  computer.
- A graphics card in this computer does not count when the matte model is chosen for a paired one.
