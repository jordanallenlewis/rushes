# Invocation contract coverage

Generated from `components/registry.yaml` by `python -m rushes.contracts`. Do not edit by hand.

43 of 43 components that Rushes calls have an invocation contract (100%). See [invocation contracts](../explanation/invocation-contracts.md).

| Component | State | Detail |
|---|---|---|
| auto-editor | contract | rushes.stages.cut:auto_editor_pieces |
| birefnet | contract | rushes.engines.matte_birefnet:_new_session |
| bloodshot | contract | rushes.engines.bloodshot:command |
| cinetic | contract | rushes.engines.graphics_cinetic:render_brief |
| claude-code-cli | contract | rushes.agent.claude_code:build_argv |
| codex-cli | contract | rushes.agent.codex:build_argv |
| colour-science-ffmpeg-lut3d | contract | rushes.stages.picture:picture |
| ctranslate2 | contract | rushes.engines.asr:faster_whisper |
| deepfilternet3 | contract | rushes.audio.chain:denoise |
| earshot | contract | rushes.generate.earshot_sfx:EarshotProvider.generate |
| faster-whisper | contract | rushes.engines.asr:faster_whisper |
| ffmpeg | contract | rushes.hardware:encoder_args |
| ffmpeg-detectors | contract | rushes.stages.qa:_read_pictures |
| ffmpeg-normalize | contract | rushes.stages.audio:audio |
| ffmpeg-voice-chain | contract | rushes.stages.audio:audio |
| ffprobe-start-time-offsets-ffmpeg-axcorr | contract | rushes.stages.ingest:ingest |
| flux2-klein | contract | rushes.generate.scene:SceneProvider.generate |
| gitleaks | contract | rushes.detect:gitleaks_scan |
| google-api-python-client | contract | rushes.publish.youtube:upload |
| hyperframes | contract | rushes.engines.graphics:hyperframes_command |
| libass | contract | rushes.render.compose:ass_filter |
| local-llm-via-llama-cpp-server | contract | rushes.llm:Provider.complete |
| lumen | contract | rushes.generate.lumen:_child |
| mediapipe | contract | rushes.engines.face:mediapipe |
| node | contract | rushes.tools:find_node |
| onnxconverter-common | contract | rushes.engines.matte_birefnet:_fp16_converters |
| onnxruntime | contract | rushes.hardware:ort_session |
| open-clip-siglip-2 | contract | rushes.footage_log:_shot_scorer |
| opencv-python-headless | contract | rushes (every cv2 call) |
| opentimelineio | contract | rushes.stages.cut:write_otio |
| playwright | contract | rushes.cards_browser:_capture |
| pysubs2-libass | contract | rushes.stages.captions:build_subs |
| pytesseract | contract | rushes.screen:ocr_boxes |
| pytorch | contract | rushes.picture.skin_torch |
| rapidocr | contract | rushes.stages.scan:_ocr_engine |
| video-depth-anything | contract | rushes.engines.depth:vda_small |
| vmaf-ffmpeg-quality-metrics | contract | rushes.stages.qa:vmaf_scores |
| wangp | contract | rushes.generate.wangp:WanGPProvider.generate |
| whisper-cpp | contract | rushes.stages.transcribe:whisper_cpp |
| zeroconf | contract | rushes.discovery:announce |
| hardware-encoder-auto-select | covered by | ffmpeg |
| svt-av1 | covered by | ffmpeg |
| tesseract | covered by | pytesseract |
| ace-step-1-5 | none | not called by Rushes: no call |
| agent-video-editor-skill | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| animation-sfx-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| audalign | none | not called by Rushes: no import; offsets come from ffprobe start_time and own numpy lag search (sync_probe.py) |
| auto-editor-official-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| autoclip | none | not called by Rushes: no call |
| beat-this | none | not called by Rushes: no call |
| cap | none | not called by Rushes: reference only |
| caption-metadata-lint | none | Rushes' own code, no third-party call (lint.py) |
| chapter-copy-generator | none | Rushes' own code, no third-party call |
| charlie947-social-media-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| crisperwhisper | none | not called by Rushes: no reference beyond docs; plugin only |
| davinci-resolve-mcp | none | not called by Rushes: no call |
| deepgaze-iie | none | not called by Rushes: no call; plugin only |
| dotlottie-web-lottie-web | none | not called by Rushes: no call |
| dvc | none | not called by Rushes: no call |
| gyroflow | none | not called by Rushes: no call |
| highlight-scorer | none | Rushes' own code, no third-party call, absent |
| hyperframes-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| imagehash | none | not called by Rushes: own _phash in stages/thumbnails.py, library not imported |
| input-event-logger | none | Rushes' own code, no third-party call, no pynput/evdev call |
| kenneth-liao-ai-launchpad-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| kenney-audio-packs | none | not called by Rushes: asset pack only |
| kokoro-82m | none | not called by Rushes: no call |
| listmonk | none | not called by Rushes: no call |
| lsp-plugins | none | not called by Rushes: no lv2apply call |
| manim-community | none | not called by Rushes: no call |
| matanyone-2 | none | not called by Rushes: only generic plugin adapter and bench mentions; no call in tree |
| microsoft-presidio | none | not called by Rushes: no import; PII scan is own regex (scan.py) |
| mlt-melt | none | not called by Rushes: no call |
| nvidia-cuda-libraries | none | libraries loaded by faster-whisper and ONNX Runtime: no import of ours |
| openmontage | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| openscreen | none | not called by Rushes: no call |
| openshorts | none | not called by Rushes: no call |
| parakeet-tdt-0-6b-v3-via-onnx-asr | none | not called by Rushes: no onnx_asr import; ASR engine is only faster-whisper |
| pedalboard | none | not called by Rushes: no call (GPL, plugin only) |
| postiz | none | not called by Rushes: no call |
| pyannote-audio | none | not called by Rushes: no call |
| pycaps | none | not called by Rushes: watch list |
| pyloudnorm | none | not called by Rushes: only listed in hardware.py capability probe; loudness via ffmpeg ebur128 and audiolab |
| pyscenedetect | none | not called by Rushes: no call |
| python-audio-separator | none | not called by Rushes: no call |
| real-esrgan-ncnn-vulkan | none | not called by Rushes: no call |
| remotion | none | not called by Rushes: no call |
| remotion-official-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| retake-false-start-detector | none | Rushes' own code, no third-party call (stages/retakes.py) |
| retention-to-transcript-learner | none | Rushes' own code, no third-party call, absent |
| revideo | none | not called by Rushes: watch only |
| rf-detr | none | not called by Rushes: no call (face detection is yunet/mediapipe) |
| sam-3 | none | not called by Rushes: only generic out-of-process plugin adapter; no sam3 call in tree |
| scarlet | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| scarlet-editing-intent-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
| screen-studio-effects | none | not called by Rushes: no vendored math or call found |
| silero-vad | none | not called by Rushes: no import; VAD is own numpy mask in audiolab/chain |
| skin-retouch | none | Rushes' own code, no third-party call (picture/skin.py) |
| speaker-driven-camera-switcher | none | Rushes' own code, no third-party call, absent |
| thumbnail-scorecard | none | Rushes' own code, no third-party call (thumbs/score.py) |
| typed-ffmpeg | none | not called by Rushes: no import of typed_ffmpeg; filter graphs are hand-built strings |
| uniseg | none | pure Python text boundaries, no external program |
| vid-stab | none | not called by Rushes: no vidstabdetect/vidstabtransform in src |
| video-use-packed-transcript-hard-rules | none | vendored into Rushes and tested as its own code |
| video-use-rules-timeline-view | none | vendored into Rushes and tested as its own code |
| wgpu-native | none | Linked only in the optional Bloodshot test executable on the release machine. |
| whisperx | none | not called by Rushes: no import |
| youtube-analytics-api-reporting-api | none | not called by Rushes: no analytix/Analytics API call (publish/youtube.py is upload only) |
| youtube-audio-library | none | not called by Rushes: asset download only, no call |
| youtube-search-suggest-keyword-probe | none | not called by Rushes: no HTTP call to suggest endpoint |
| youtube-strategy-skills | none | not called by Rushes: skill/doctrine, excluded or roadmap-only entry; no call in src/rushes |
