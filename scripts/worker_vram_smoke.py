#!/usr/bin/env python3
"""Real-CUDA worker smoke: ASR and matte must return GPU memory to their pre-job level."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import uuid
import wave
from pathlib import Path

from rushes.engines.asr import AsrReq
from rushes.engines.matte import MatteLowReq
from rushes.engines.matte_birefnet import INPUT_SIZE, MODELS, batch_frame_mib
from rushes.engines.ports import EngineError
from rushes.engines.remote import PROTOCOL, PROTOCOL_MINOR, Client, RemoteConfig, encode_value
from rushes.worker import Worker

TOKEN = "worker-vram-smoke-token"
BATCH = re.compile(r"matte batch (\d+) frames .* vram (\d+)/(\d+) MiB \(limit (\d+)\), ([0-9.]+) s/frame")


def gpu_used() -> int:
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
        encoding="utf-8",
        errors="replace",
    ).stdout.splitlines()[0]
    return int(float(out))


def sine_wav(path: Path) -> None:
    rate, seconds = 16000, 2
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, rate * seconds, "NONE", "not compressed"))
        wav.writeframes(
            b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(rate * seconds))
        )


def video_size(path: Path) -> tuple[int, int]:
    raw = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    stream = json.loads(raw)["streams"][0]
    return int(stream["width"]), int(stream["height"])


def matte_proxy(source: Path | None, path: Path, model_size: int) -> tuple[int, int]:
    if source is None:
        inp = ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30", "-t", "3"]
        size = (1920, 1080)
    else:
        inp, size = ["-i", str(source)], video_size(source)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *inp,
            "-vf",
            f"scale={model_size}:{model_size}",
            "-r",
            "30",
            "-c:v",
            "ffv1",
            "-pix_fmt",
            "rgb24",
            str(path),
        ],
        check=True,
    )
    return model_size, max(2, round(model_size * size[1] / size[0]))


class Runner:
    def __init__(self, url: str | None, root: Path) -> None:
        token = os.environ.get("RUSHES_REMOTE_TOKEN", TOKEN)
        self.client = Client(RemoteConfig(url=url, token=token)) if url else None
        self.worker = None if url else Worker(token=TOKEN, root=root / "worker", engines=["asr/faster-whisper", "matte/birefnet"])

    def run(self, eid: str, req: object, params: dict, logs: list[str]) -> dict:
        blobs: dict[str, Path] = {}
        wire = encode_value(req, blobs)
        if self.client:
            health = self.client.health(max_age=0)
            version = health["engines"][eid]["version"]
            for sha, path in blobs.items():
                self.client.put_blob(sha, path)
        else:
            assert self.worker is not None
            version = self.worker.engines()[eid].manifest.version
            for sha, path in blobs.items():
                shutil.copy2(path, self.worker.blob(sha))
        msg = {
            "rushes_worker": PROTOCOL,
            "rushes_worker_minor": PROTOCOL_MINOR,
            "job": uuid.uuid4().hex,
            "lease_s": 90.0,
            "engine": eid,
            "version": version,
            "backend": "cuda",
            "params": params,
            "req": wire,
        }
        if self.client:
            return self.client.run(msg, logs.append)
        lines: list[dict] = []
        done = threading.Event()

        def beat() -> None:  # the client does this for a real run; without it the lease expires after 90 s
            while not done.wait(10.0):
                self.worker.heartbeat_job(msg["job"])

        threading.Thread(target=beat, daemon=True).start()
        try:
            result = self.worker.run(msg, lines.append)
        finally:
            done.set()
        logs.extend(str(line["log"]) for line in lines if isinstance(line.get("log"), str))
        return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", help="worker base URL; token comes from RUSHES_REMOTE_TOKEN")
    parser.add_argument("--matte-video", type=Path, help="local video used to build the lossless matte proxy")
    parser.add_argument("--model", choices=tuple(MODELS), default="general-lite", help="BiRefNet model to exercise")
    parser.add_argument("--models", type=Path, help="model folder (RUSHES_MODELS) for an in-process run")
    args = parser.parse_args()
    if args.models:
        os.environ["RUSHES_MODELS"] = str(args.models)
    if not args.worker and not os.environ.get("RUSHES_MODELS"):
        print(
            "note: RUSHES_MODELS is not set; an in-process run uses the default cache. Pass --models DIR if a model is 'not downloaded'."
        )
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="rushes-worker-vram-") as raw:
        root = Path(raw)
        wav, proxy = root / "silence.wav", root / "proxy.mkv"
        sine_wav(wav)
        model_size = INPUT_SIZE[args.model]
        low = matte_proxy(args.matte_video, proxy, model_size)
        print(
            f"matte: {args.model} fp16 input {model_size}x{model_size}, "
            f"effective frame estimate {batch_frame_mib(model_size, 'fp16'):.0f} MiB"
        )
        runner = Runner(args.worker, root)
        jobs = [
            ("asr", "asr/faster-whisper", AsrReq(wav, model="tiny", language="en"), {}),
            ("matte", "matte/birefnet", MatteLowReq(proxy, *low, 30.0, 0), {"model": args.model}),
        ]
        matte_samples: list[tuple[int, int, float]] = []
        for label, eid, req, params in jobs:
            before, logs = gpu_used(), []
            try:
                result = runner.run(eid, req, params, logs)
            except EngineError as e:
                hint = " (set --models DIR or RUSHES_MODELS to the worker's model folder)" if "not downloaded" in str(e) else ""
                failures.append(f"{label}: {e}{hint}")
                continue
            startup = result.get("vram") or {}
            print(
                f"{label}: child startup first message {startup.get('first_message_s')} s, first batch {startup.get('first_batch_s')} s"
            )
            after = gpu_used()
            print(f"{label}: {before} MiB before, {after} MiB after exit; vram={result.get('vram')}")
            if after > before + 600:
                failures.append(f"{label}: retained {after - before} MiB (limit 600 MiB)")
            for line in logs:
                if match := BATCH.search(line):
                    batch, used, _total, limit, seconds = match.groups()
                    print(line)
                    matte_samples.append((int(used), int(limit), float(seconds)))
        if any(used > limit for used, limit, _ in matte_samples):
            failures.append("matte: a batch exceeded its CUDA arena limit")
        if len(matte_samples) > 1 and matte_samples[-1][2] > 2 * matte_samples[0][2]:
            failures.append("matte: last batch s/frame degraded by more than 2x from the first")
    for failure in failures:
        print(f"FAIL: {failure}")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
