# Two computers: make one video with both

Use a second computer on your local network, for example a desktop with a GPU, from the one you edit on. Both run
Rushes. You pair them once with a short code. After that, every run sends pieces of its heavy steps (matting, skin,
background blur and other model work) to each worker you chose, and to more than one at a time when you pair several.

What crosses the network: the footage each piece needs (for matting, a lossless proxy of the range) and the results.
Pairing pins the other computer's own certificate, so footage and the token always travel encrypted, and only to that
computer. Rushes lists and accepts only addresses on your own network (private, link-local, loopback or an overlay
VPN range).

## 1. Install Rushes on both computers

Install the **same Rushes version** on both ([install.md](install.md)), with the `lan` extra on the computer you share:

```bash
pip install 'rushes[serve,lan]'
```

On the shared computer, also install its GPU runtime and fetch the models its steps need, as for any GPU
([../hardware.md](../hardware.md)). A worker with another Rushes version is listed with the side to update ("Update the
worker" or "Update this computer") and gets no pieces until both match.

## 2. Share the computer with the GPU

On the computer with the GPU, either:

- in the studio (`rushes serve --open`): **Hardware**, then switch on **Share this computer**, or
- in a terminal: `rushes worker share`

Sharing is off until you switch it on. It listens on this computer's LAN address (port 8792) and says the address,
for example `https://192.168.1.20:8792`. It answers only computers on your own network, and only those you pair with
can send it work. Switching it off (or Ctrl+C) closes the listener; the pairs stay until you remove them.

## 3. Pair from the computer you edit on

In the studio: **Hardware**, **Add worker**. Type the other computer's address and choose **Show a code there**. The
other computer shows a six-digit code for two minutes (in its studio, under Share this computer, or in its terminal).
Type it and choose **Pair**.

From a terminal instead:

```bash
rushes worker pair 192.168.1.20            # the other computer shows a code now
rushes worker pair 192.168.1.20 --code 123456
rushes worker list
```

A wrong code is refused (three wrong tries close it), and so is an expired or an already used one: ask for a new code.
Each pair has its own token. If the other computer is set up again, its certificate changes and this computer refuses
it until you remove it and pair again.

## 4. Choose the devices

Each device of each worker is one row on the Hardware screen, with its own switch, its memory and its state (Ready,
Busy, Off, Offline, Update ...). **Test connection** asks it now and sends no footage. A switch applies to the next
run. **Remove this worker** forgets the pair here and asks the other computer to forget it too.

A worker set with `RUSHES_REMOTE_URL` ([../remote-workers.md](../remote-workers.md)) keeps working and is one more row.

## 5. Make the video

Run as usual, from the studio or with `rushes run`. A stage's pieces go to every chosen worker that can run it: each
worker takes the next piece as soon as it has room, and the faster one is offered pieces first, so it does more of
them. The stage record lists how many pieces each worker made (`worker_pieces`).

If a worker stops answering (it went to sleep, or its owner closed it), its pieces go to the other workers at once;
when none is left, the run goes on on this computer as before. A run never fails because a computer went to sleep.

The result does not depend on which computer made a piece: workers join a stage only when they run the same engine
version with the same output choices, so the cache keys, the pictures and the checks are the same as with one worker,
and a finished stage stays cached when one of the workers is switched off. Devices of another kind (CUDA beside
ROCm, say) are not mixed in one stage: the first worker's kind decides, and the tolerance checks between devices apply
as with one worker.

## Not yet

- Finding computers that share themselves without typing the address (mDNS) is not there yet.
- A shared computer's processor (CPU) is not offered: only its GPU.
- The desktop app has no switch of its own: use the studio inside it.
