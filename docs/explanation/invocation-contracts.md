# Invocation contracts

Rushes calls a lot of other people's software: Whisper builds, ONNX Runtime, ffmpeg encoders and more. Each of
these has options that change the result (word timestamps, voice-activity filtering, precision, rate control), and
a refactor that quietly drops one still runs. It just runs differently. An invocation contract pins down how
Rushes calls a component, and a test fails when the code stops honouring it.

## Where they live

A component's `invocation` block in `components/registry.yaml` states the call: the entry point in Rushes, and the
keyword arguments, command-line flags or session options it must pass. For example, faster-whisper:

```yaml
invocation:
  entry: rushes.engines.asr:faster_whisper
  precision: {cuda: float16, cpu: int8}
  flags: {word_timestamps: true, vad_filter: false, condition_on_previous_text: false}
```

`tests/contracts/test_<component>.py` captures the real call, with the library entry or the command replaced by a
recorder, and compares it with the block (`rushes.contracts`). Each test also mutates the captured call to show that
the check catches a changed or missing option.

Covered so far: faster-whisper, whisper.cpp, BiRefNet's ONNX Runtime session, and the ffmpeg delivery encoders
(libx264, SVT-AV1, NVENC, VAAPI, QSV, VideoToolbox, AMF).

## What ran

Engines also record what they actually called, beside the engine entry in the stage record (`ran`):

- faster-whisper: the model, device, compute type and flags;
- BiRefNet: the precision and the ONNX Runtime providers in use;
- whisper.cpp: the flags in `work/transcribe.json`;
- the delivery encoder: its codec arguments in the master record.

A prompt is recorded as present or absent, never by its text.

## Layers

This is layer 1 (argument capture). Two more layers are planned:

- **Layer 2** runs the pinned upstream version on a long fixture, which catches option combinations upstream rejects.
- **Layer 3** checks output and device in nightly runs on real hardware.
