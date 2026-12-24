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

The devices of a mesh can also open each other's projects, when their owners allow it:
[open the projects of the other device](#open-the-projects-of-the-other-device).

## 1. Install Rushes on both computers

Install the **same Rushes version** on both ([install.md](install.md)), with the `lan` extra on both (the certificate,
and the pairing exchange):

```bash
pip install 'rushes[serve,lan]'
```

To find computers automatically when you ask, install the optional `discovery` extra on both computers
(`pip install 'rushes[serve,lan,discovery]'`). Without it you can still type the address.

You can [check for missing parts](#check-for-missing-parts) after pairing. A paired device with another Rushes
version, or with other engine versions, is listed with the side to update ("Update the other device" or "Update this
computer") and gets no pieces until both match. (A device that `RUSHES_REMOTE_URL` names is compared by its engine
versions only, as [../remote-workers.md](../remote-workers.md) says.)

## Name your computers

**Hardware** shows this computer first, then the other computers and their devices. A computer that is offline or
needs an update keeps its last known devices. Select a device for details. Use the arrow keys to move between rows.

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
**Find devices** sees this one), from your own private network only. If you choose No, nothing changes and you can press
**Continue** again. If someone pressed Cancel earlier when Windows asked about Python, Windows stored that as a block.
**Continue** removes those blocks for this one program.

In **Add device** you can also choose **Pair one way** instead: this device then uses the other one, but not the other way
round until you allow it under **Hardware**.

If Windows calls your network public, Rushes does not open anything. It shows how to mark your home network as private.

**macOS.** If its firewall is on, macOS asks about a program such as **python3.13**. Choose **Allow**. If you chose
Don't Allow, open System Settings, Network, Firewall, Options, and allow it there.

**Linux.** Nothing asks. If ufw or firewalld is on, Hardware shows the command that opens the port to your own network.

A computer cannot test from the inside whether others reach it. Hardware says what the firewall allows, and says so when
the first other device connects. When you pair, the other device tries at once: if it gets no answer, the dialog says that
only one direction works, and Hardware changes by itself once it gets through.

Switching sharing off closes the ports. The Windows rule stays for the next time, with nothing listening behind it.
**Remove the permission** deletes it. Uninstalling Rushes does not: remove the permission first, or delete
**Rushes sharing** in Windows Defender Firewall with Advanced Security.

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
rushes worker pairs --remove ID
```

## Open the projects of the other device

A paired device can open the projects on this one, like on a server: they stand in its list beside its own, with the name
of the device that holds them, and open on the same pages. The project and its footage stay on the device that holds it.
Runs happen there too.

**You are asked once**, on each device, after you pair (and once for pairs made before): is the other one your own
device, and may it open the projects here. Until you answer, it sees nothing. The answer is under **Hardware**, beside
the device, where you can change it any time. Only a studio open on this device itself can say it, not one you opened from
another computer or through a proxy.

- **It can** see, play, change, rename and run every project here, make a new one and add footage.
- **It cannot** delete anything, open your other files, or reach your settings, accounts, keys, tools and styles. It
  cannot publish, and somebody else's device cannot change your styles for all videos. It cannot go on through this device
  to a third one.
- **To keep one project to this device**, choose **Keep off your device mesh** in its menu in the list. Paired devices then
  do not see it, and its edits send them nothing: every step runs here, also when another device is chosen for it, and also
  in a run that has already begun (a piece that is there already is finished). It stays so when its folder gets another
  name. Only when you rename the folder and also delete the `_rushes` folder in it before Rushes has seen the new name,
  choose it again. What was sent to a helper before stays among [the copies that device keeps](#the-copies-this-device-keeps) until
  it is cleared there. The choice is about your devices only: AI services and publishing work as you set them.
- **AI services** you signed in to, or set a key for, work on a project opened from another device only when both owners
  said **Yes, it is mine**. For anybody else's device they stay off and the project says so. Local models work.

**A device that is off** keeps its projects in the list, marked **Offline**. They open again when it is back. Rushes has to
be open there (the desktop app, or `rushes serve`) with **Others may use this device** on.

**Different releases.** With another release (0.4 and 0.5), you can look at a project but not change it. The project
says so at the top, and which device to update.

**Two people in one project** see each other's changes. If somebody saved review choices while you made yours, nothing is
replaced: Rushes tells you, and you can load theirs.

**Your own devices become one mesh.** Pair a new device with one of them and say on both that it is yours: the others get
to know it by themselves, without another code, and may open each other's projects as you allowed the device that brought
them together. **Hardware** says "Joined through ..." beside a device that came this way. Somebody else's device stays a pair
with the one device you paired it with. **Remove** on any device takes a device out of the whole mesh; one that is off
learns it from the first of your devices it meets, and it comes back only with a new code. Any of your devices can add and remove devices for all of them, so when you remove one,
the question names the devices that joined through it and removes them too, unless you switch that off
(`rushes worker remove ID --also` in a terminal). **Leave your mesh**, in
**Hardware** on the device itself (or `rushes worker leave`), does the same.

**Taking it back** works at once for everything that is asked from then on, and within a few seconds for a page that is
open. A run says which device started it (**Started by ...**). It stops when you remove that device, and when you say that it is
not yours while the run uses your AI services. Otherwise it goes on, and you can stop it. In a terminal:

```bash
rushes worker projects                      # who may open the projects here, and what is kept
rushes worker projects ID --allow --mine    # ID from: rushes worker pairs
rushes worker projects ID --refuse
rushes worker projects --keep FOLDER        # and --show FOLDER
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
rushes worker copies --clear        # remove all that are not in use
rushes worker copies --clear --json
```

Only the person at the device can do this. A paired device cannot, and neither can a studio opened from another device.
Old copies are removed while the studio, the desktop app or `rushes worker share` runs. If you use none of them any more,
run the command once.

## Check for missing parts

After **Pair**, Rushes checks the shared computer. **Hardware** shows the same check under each computer.
Open **Details** to see what can run, which parts are missing and which work needs different hardware.
For example, a computer without a suitable graphics card can still finish the edges of a cutout on its processor.
The check uses the default model choices. A project that asks for a different model still gets its own check before work starts.

Clear any models you don't need. **Download what's missing** shows the combined size and asks the selected
computer to get those files. You can close the dialog and follow progress in **Hardware**.
If the computer goes offline, reconnect and choose **Retry** to check what finished. Free disk space on the
computer receiving the download if needed. A retry skips verified files.

**On the shared computer**, open **Hardware** and choose **Allow** or **Not now**. Requests expire after five minutes.
If you started sharing in a terminal, type the decision and request number it prints. To allow further requests
while the studio shares this computer, switch on **Paired devices may add missing Rushes parts**.
It starts off each time. Turn it off to ask again, remove a pair to revoke access, or stop sharing.

Only missing, permissively licensed models with checked downloads are offered. For optional software, follow
the instructions in **Details** on the computer that needs it. The desktop app offers **Install NVIDIA support**
on eligible computers and asks you to review NVIDIA's licence. Speech recognition gets its own weights on first use.
Package sizes vary by system. See [Hardware](../hardware.md) for installation options.

In a terminal, use the id from `rushes worker list`, or `local` for this computer.

```bash
rushes worker check
rushes worker check ID --json
rushes worker prepare ID
rushes worker prepare local --json
```

Preparation asks about each downloadable item. With `--json`, prompts go to standard error and the final
report goes to standard output. Press Enter to skip an item.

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
