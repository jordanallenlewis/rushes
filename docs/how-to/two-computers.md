# Two computers: make one video with both

Use a second computer on your local network, for example a desktop with a GPU, from the one you edit on. Both run
Rushes. You pair them once with a short code. After that, every run sends pieces of its heavy steps (matting, skin,
background blur and other model work) to each worker you chose, and to more than one at a time when you pair several.

Matte inference sends a lossless proxy of the requested range. Finishing a matte on a worker's processor sends
the **whole source file**, including unused footage, and the low-resolution alpha. The processor can belong to a
different worker from the GPU. Skin and blur can also send whole files. Results travel back to the editing computer.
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

On the shared computer, also install its GPU runtime and fetch the models its steps need, as for any GPU
([../hardware.md](../hardware.md)). A paired worker with another Rushes version, or with other engine versions, is
listed with the side to update ("Update the worker" or "Update this computer") and gets no pieces until both match. (The
worker `RUSHES_REMOTE_URL` names is compared by its engine versions only, as [../remote-workers.md](../remote-workers.md)
says.)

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

- in the studio (`rushes serve --open`): **Hardware**, then switch on **Share this computer**, or
- in a terminal: `rushes worker share`

Sharing is off until you switch it on. It listens on this computer's LAN address (port 8792) and says the address,
such as `https://ADDRESS:8792`. It answers only computers on your own network, and only those you pair with
can send it work. Switching it off (or Ctrl+C) closes the listener, stops the paired computers' jobs that are running
here and starts no new one; the pairs stay until you remove them. One sharing runs at a time: switching it on in the
studio while `rushes worker share` runs (or the other way round) says so and changes nothing.

### After a restart

The studio and the desktop app remember **Share this computer** for this computer. Left on, it is switched on again a few
seconds after the next start, and **Hardware** says so. Switched off, it stays off.

- It comes back only when a computer is paired, and never with a pairing code open: only paired computers get in.
- It comes back only in a network where you switched it on, told by its address range (such as `192.168.1.x`). In another
  one, Hardware says so; switch sharing off and on to share there too.
- If the address or the port is missing, for example before the Wi-Fi is up, Hardware says which and Rushes keeps trying.

`rushes worker share` in a terminal is not remembered: it shares until you stop it.

If sharing says it needs `spake2`, run `pip install "rushes[lan]"` in the environment that runs Rushes, then
restart Rushes. If the port is taken, close the other listener before trying again. In **Add worker**, enter
the address shown on the other computer.

## 3. Pair from the computer you edit on

On the computer you share, open a code: in the studio choose **Show a code** under Share this computer; in the
terminal, `rushes worker share` prints one when it starts and a new one each time you press Enter. The code lasts two
minutes. Only the person at that computer opens a code: nothing on the network can open, replace or close one.

On the computer you edit on, in the studio: **Hardware**, **Add worker**, **Find computers**. Select a computer
or type its address. Check the address against the sharing screen, enter the code it shows, then choose **Pair**. From a terminal instead:

```bash
rushes worker search
rushes worker pair ADDRESS --code 123456
rushes worker list
```

**Discovery and security.** Only while sharing, Rushes announces a random name, local address and port, GPU,
memory when known and Rushes version over mDNS on the listener's IPv4 interface. It omits the computer's system
name, personal details, footage, code and credentials. Search browses only `_rushes._tcp.local.` on the default
local IPv4 network. It never scans ports or contacts a listed worker. Anyone on the link can fake a listing.
Selecting one only fills in the address. Pairing checks the address again and still requires the code.
For IPv6, another interface or networks that block multicast, type the address.

How pairing works: both computers run SPAKE2 with the code, bound to the certificate this computer sees. The other
computer first proves that it knows the code, and only then does this computer store anything or pin its certificate;
then this computer proves it, and only then does the other one send the token for this pair. So a computer in the
middle with its own certificate, or one that only pretends to share, cannot pair, and nothing it sees lets it try codes
on its own. Each try is one guess at the other computer: three tries use a code up, and a wrong, expired or already
used code is refused: open a new one. Each pair has its own token. If the other computer is set up again, its
certificate changes and this computer refuses it until you remove it and pair again.

On the computer you share, the computers paired with it are listed under Share this computer, with when each was
added and last used, and each new pair is announced there (and in the terminal of `rushes worker share`). **Remove**
ends that pair: its jobs here stop, its connections close, and it can no longer use this computer. In a terminal:

```bash
rushes worker pairs                 # id, name, added, last used
rushes worker pairs --remove ID
```

## 4. Choose the devices

Each device of each worker is one row on the Hardware screen, with its own switch, its memory and its state (Ready,
Busy, Off, Offline, Update ...). **Test connection** asks it now and sends no footage. A switch applies to the next
run. **Remove this worker** forgets the pair here and asks the other computer to forget it too.

A worker set with `RUSHES_REMOTE_URL` ([../remote-workers.md](../remote-workers.md)) keeps working and is one more row.

## 5. Make the video

Run as usual, from the studio or with `rushes run`. Before the first heavy step, the run gives every chosen worker
(paired or named by `RUSHES_REMOTE_URL`) the same cold-start wait (`hardware.remote_cold_start_s`), all at once, and
asks each one whether it has the models the run needs: one that lacks a model is left out with the command to fetch it,
and the others take its pieces. `hardware.remote = "on"` and transcription without faster-whisper on this computer
count paired workers too.

Your paired computers work as one **device mesh**; each one in it is a **device**.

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

If a worker stops answering, its pieces go to the other workers: at once when its connection breaks (its owner closed
Rushes), and after about 45 seconds of silence when it just stops (a computer that went to sleep sends nothing); a busy
worker sends a line every few seconds, so it never looks silent. With only one worker the run waits for it as before.
When no worker is left, the run goes on on this computer as before.

The result does not depend on which computer made a piece: workers join a stage only when they run the same engine
version with the same output choices, so the cache keys, the pictures and the checks are the same as with one worker,
and a finished stage stays cached when one of the workers is switched off. Devices of another kind (CUDA beside
ROCm, say) are not mixed in one stage: the leading one's kind decides (below), and the tolerance checks between devices apply
as with one worker.

**The strongest device decides the matte model** when it is chosen automatically (`matte.params.model = "auto"`): the one
with the most graphics memory that has the model its card would take. The order you paired them in does not matter, and
a model you name always wins. A device without that model is left out of the matte and named, with the command that
fetches it; a smaller model is never mixed in to keep it busy. A finished matte is not made again because of this.

**A model starts only where it fits.** When a model needs more graphics memory than a card has free, its piece goes to
another device, or a smaller model takes over where the step allows one (the cut-out of a thumbnail). While other
Rushes jobs hold the memory it waits for them. The processor comes last, and the run says why.

## Not yet

- A shared computer's processor (CPU) finishes mattes and checks them for holes; other processor work stays on this
  computer.
- A graphics card in this computer does not count when the matte model is chosen for a paired one.
- The desktop app has no switch of its own: use the studio inside it.
