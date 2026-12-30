# Bloodshot film release

The [storyboard](../how-to/plugins.md) can suggest two scenes. Ask for a 3D orbit to see satellites circle a planet
against a moving star field. Ask for three layers to see three rings separate, pause and fit together over the
recording. Both scenes wait for approval. The processor builds work offscreen without a graphics card, a display,
a local model or a compiler on the editing computer.

| System | ZIP file | Bytes | Release check |
| --- | --- | ---: | --- |
| Linux x64 with glibc 2.27 or newer | `bloodshot-scenes-linux-x64.zip` | 706,661 | Reviewed |
| Windows x64 | `bloodshot-scenes-windows-x64.zip` | 774,498 | Passed on Windows 11 and awaiting release |
| Mac with Apple silicon and macOS 13 or newer | `bloodshot-scenes-macos-arm64.zip` | 602,533 | Waiting for a hosted Mac run |

Settings explains when a package is awaiting release or missing for this computer. There is no package
for Linux or Windows on ARM or for Intel Macs. The graphics card build has separate checks below.

## What ships

- [Bloodshot 0.1.0](https://github.com/anomalyco/bloodshot/tree/c39a3753b79a424d3648876a668f4be4cad7d021)
  supplies the native Scene3D tracer. The film builds the meshes, camera, lighting and movement for
  [layers](../../scripts/bloodshot/layers.c) and [orbit](../../scripts/bloodshot/orbit.h),
  then calls the [tracer](https://github.com/anomalyco/bloodshot/blob/c39a3753b79a424d3648876a668f4be4cad7d021/src/linux/trace/world.h)
  to prepare and render each frame.
  The tracer draws straight into memory. This path skips the viewer, canvas, texture decoders and GPU runtime.
- Keep [the MIT licence](https://github.com/anomalyco/bloodshot/blob/c39a3753b79a424d3648876a668f4be4cad7d021/LICENSE)
  including the 2026 Anomaly copyright and the complete
  [third-party notices](https://github.com/anomalyco/bloodshot/blob/c39a3753b79a424d3648876a668f4be4cad7d021/THIRD-PARTY-NOTICES.md)
  beside the film. The latter include the Apache 2.0 licence for the tracer's sheen lookup table.
  No upstream fonts, footage, example films or compiler ship in this archive.
- The native C interface needs no Blood code. For a build using Blood, keep the
  [matching library sources](https://github.com/anomalyco/blood/tree/f3fc22cb0beab5bef698feaf274a7d472deb61af)
  and [0.0.23 compiler](https://github.com/anomalyco/blood/releases/tag/v0.0.23) pinned together
  with this Bloodshot revision. Recheck all three on a bump.
- The Linux film links only libc, libm and libpthread. Rushes runs FFmpeg separately for ProRes and checks
  the result with ffprobe. Review every linked dependency before distributing a new build. Keep GPL programs
  in separate processes. Exclude the upstream Windows development build with GPL DLLs. If a film must link
  FFmpeg 8, use a reviewed LGPL build and include its corresponding notices and redistribution materials.
- The Windows film uses [Bloodshot's own Windows code](https://github.com/anomalyco/bloodshot/blob/c39a3753b79a424d3648876a668f4be4cad7d021/src/win/rows.c)
  for worker threads and per-thread memory. It writes binary
  output through a pipe. Rushes starts the adapter and film without opening a console. Zig links the MinGW-w64
  support code statically and the ZIP includes its licence in the notices. The only imports are KERNEL32
  and the Windows Universal C Runtime. There are no DLLs to install.
- The Mac film links only `libSystem.B.dylib`. It uses the same POSIX threads and memory allocation as Linux.
  The only missing thread barrier belongs to the fire simulation in `fire/clock.c`. Neither scene has fire.
  The Mac build omits that file and reports an error if anything asks for the simulation.
- Zig signs the Mac executable locally. The [release test](../../tests/test_bloodshot.py) reads
  `LC_CODE_SIGNATURE`, checks the ad hoc flag and verifies the SHA-256 of each page. This signature provides
  no publisher identity. The trusted installer downloads bytes directly with Python, checks the ZIP and
  writes fresh files with `zipfile` and `Path.write_bytes`. No browser marks the download with
  `com.apple.quarantine`, and the installer neither copies extended attributes nor removes quarantine marks.

## Reproduce the Linux release

In a source checkout with the Rushes development environment active, use Zig 0.15.2 on a release machine.
The [builder](../../scripts/bloodshot/build.py) checks the source archive's SHA-256 before extraction,
compiles the reviewed C files and makes a ZIP with fixed names and timestamps.

```bash
revision=c39a3753b79a424d3648876a668f4be4cad7d021
export RUSHES_DATA="$(mktemp -d)"
mkdir -p "$RUSHES_DATA/downloads/bloodshot"
source_file="$RUSHES_DATA/bloodshot.tar.gz"
export RUSHES_TEST_BLOODSHOT="$RUSHES_DATA/downloads/bloodshot/bloodshot-scenes-linux-x64.zip"
curl --fail --location "https://codeload.github.com/anomalyco/bloodshot/tar.gz/$revision" -o "$source_file"
export RUSHES_TEST_BLOODSHOT_PACKAGES="$RUSHES_DATA/downloads/bloodshot"
python scripts/bloodshot/build.py "$source_file" "$RUSHES_TEST_BLOODSHOT_PACKAGES" --all
sha256sum "$RUSHES_TEST_BLOODSHOT_PACKAGES"/*.zip
rushes plugins install graphics/bloodshot --yes
rushes plugins list
python -m pytest -q -rs tests/contracts/test_bloodshot.py tests/test_bloodshot.py tests/test_managed_graphics.py -k 'bloodshot or layers or orbit'
```

For a single build you can use the full ZIP path from the table as the destination and omit `--all`.
The Linux ZIP retains SHA-256 `7e598f09c5f975383aaf2a081d16c14a7e5e55ef4e9dfa91ad630ee06ece40ed`.
The [registry](../../components/registry.yaml) pins all three digests and each file inside the ZIPs.
Review the licence, notices, linked libraries and [example](../../src/rushes/data/plugin-samples/MANIFEST.md)
on each rebuild. The local recipe uses the verified download cache. For network installs, follow the
[steward's publication and clean install steps](updates.md#first-publication) with this exact ZIP.
The `bloodshot-0.1.0` pre-release must keep the previous layers-only ZIP for older versions of Rushes.

## Check both scenes on each system

The Windows 11 comparison with Linux passed for both scenes. That PC drew the layers in 0.20 seconds
and the orbit in 0.36 seconds.

On Windows 11 the steward can unpack the ZIP into a folder called `unpacked` beside
[check-windows.ps1](../../scripts/bloodshot/check-windows.ps1). Windows PowerShell includes everything needed.

```powershell
powershell.exe -NoProfile -File .\check-windows.ps1 .\unpacked
```

The check runs these two commands in order and saves the output as `layers.bin` and `orbit.bin`.
It keeps any existing files with those names and always reports the hashes of the new pictures.
It reads the pipe directly because Windows PowerShell can change binary data on redirection.

```text
film.exe --backend cpu --params-json [320,180,12,0.45,16764792,14018029,3957390]
film.exe --backend cpu --params-json [320,180,12,10735359,13296383,15070207]
```

Each output has 11,059,204 bytes including the four-byte `cpu\n` header. All 12 pictures must have finite
values and a mask with clear, solid and partially covered pixels. The script prints elapsed time and
SHA-256 for each scene. A failed check returns a nonzero exit code.

With the two Linux files in a separate folder, adding `-Reference .\packages` compares every pixel.
The maximum mean absolute difference per picture is **0.001 for each linear colour channel** and
**0.0001 for coverage**. Averaging within a picture allows a ray to fall on the other side of an edge
when two processors round slightly differently. Output hashes alone cannot establish picture agreement.

The [Windows workflow](../../.github/workflows/windows.yml) builds all three ZIPs on Linux, checks their
digests and draws the reference pictures. Windows and Mac runners unpack those builds and run the same
comparison. The Mac runner also checks the signature with `codesign`. Before publication, you can test a
matching ZIP in `downloads/bloodshot` under the Rushes data folder with `rushes plugins install graphics/bloodshot --yes`.
Rushes skips this package in Setup and makes no download. After the required run in the table passes for
that exact ZIP, the steward can set its `reviewed` field to `true`, record the approval in the
[package test](../../tests/test_plugin_catalogue.py) and follow the [publication steps](updates.md#first-publication).
The hosted Windows check does not replace the steward's run.

## Film input and output

Rushes runs a private executable through the [graphics adapter](../../src/rushes/engines/bloodshot.py).
The command takes `--backend cpu` and `--params-json` with a list of numbers. The first three numbers
give the width, height and frame count. The recording, personal fonts, source code and project paths stay
out of this command.

- [Layers](../../src/rushes/data/templates/three-layers/clean/params.json) takes four more numbers, the
  spacing and three packed RGB colours from front to back. The template limits the order to permutations
  of 123 and spacing to 0.1 through 0.6. The graphics card candidate can also take `--backend gpu` for layers.
- [Orbit](../../src/rushes/data/templates/orbit/clean/params.json) takes just the three packed RGB colours
  of the rings. The processor traces ten samples per pixel. One full turn spans the clip, without repeating
  the first frame at the end. The five-second preview runs at 60 frames per second.

The binary stream starts with `cpu` or `gpu` and a single line feed naming the renderer that actually ran.
Every pixel has four little-endian 32-bit floats. The first three contain linear colour on black with no
motion blur. All solid objects have `matte_group=1`. The fourth float comes from red in the matching
`matte` pass, taken before EXR encoding. Rushes rejects an absent or opaque mask, a non-finite value, a
partial frame or extra data. For layers, it divides by coverage in linear light, clears uncovered pixels
and converts to sRGB. For orbit, it uses the mask to place the stars behind the planet and adds a soft
glow from the rings with OpenCV. This fills the whole frame. Both scenes produce silent ProRes 4444
with straight alpha and a checked frame count of `round(duration × fps)`.

## Build a candidate for a graphics card

The upstream [WGSL tracer](https://github.com/anomalyco/bloodshot/blob/c39a3753b79a424d3648876a668f4be4cad7d021/src/linux/trace/gpu/packet.c)
skips the matte pass. The optional Linux x64 build adds that pass for these three solid meshes alone.
Each sample counts a primary hit on object 0, 1 or 2. Fixed sampling leaves one variance accumulator
free for this count across batches. The tracer divides the count by the number of samples to fill
the red channel of the mask. It rejects a different group layout, adaptive sampling, temporal history
and software adapters. Colour and coverage come from the same rays.

The Linux candidate compiled and passed a static check of the embedded shader change and notices.
Running it on a card, checking the shader with a driver and validating the result remain open.
Reuse the environment and source archive from the processor build above. These commands only compile
and inspect the candidate. The builder verifies the SDK and licence digests.

```bash
sdk="$RUSHES_DATA/wgpu-linux-x86_64-release.zip"
export RUSHES_TEST_BLOODSHOT_CANDIDATE="$RUSHES_DATA/card-test"
curl --fail --location https://github.com/gfx-rs/wgpu-native/releases/download/v29.0.1.1/wgpu-linux-x86_64-release.zip -o "$sdk"
curl --fail --location https://raw.githubusercontent.com/gfx-rs/wgpu-native/v29.0.1.1/LICENSE.MIT -o "$RUSHES_DATA/LICENSE.MIT"
python scripts/bloodshot/build.py "$source_file" "$RUSHES_TEST_BLOODSHOT_CANDIDATE" --wgpu-sdk "$sdk"
readelf -d "$RUSHES_TEST_BLOODSHOT_CANDIDATE/film"
python -m pytest -q tests/test_bloodshot.py::test_candidate_layout
```

This test build links [wgpu-native 29.0.1.1](https://github.com/gfx-rs/wgpu-native/releases/tag/v29.0.1.1)
under its [MIT licence](https://github.com/gfx-rs/wgpu-native/blob/v29.0.1.1/LICENSE.MIT) and the LLVM
libunwind supplied by Zig under Apache 2.0 with LLVM exceptions. It includes both notices. Review all
transitive dependency terms and include any additional required notices before redistribution.
The builder leaves a test directory without a release ZIP or capability marker.

## Enable a tested graphics card release

Run the checks below on Linux with headless Vulkan as well as on each new platform. Only a signed release
on a supported system can advertise both renderers. Package the tested film, all its notices and a regular
`gpu-overlay` file containing exactly the two bytes `31 0a` in hex at the root of the ZIP. Include every file
in the signed tree digest. A local marker alone cannot enable a card.

After verifying that release, automatic selection tries a 64 × 64 offscreen scene on the card. Failure,
a software fallback or an unusable mask leaves the processor available. Processor-only selections skip
the card probe. Installer checks and still previews use the processor. Each drawing records the actual
device and version in its receipt. An approved scene selects its own tested version before checking the
device, even after an update.

## Steward checklist for Windows x64 with a real graphics card

These checks are open. Record the Windows version, card, driver, graphics API, memory, render time and
release digests alongside screenshots and receipts.

- [ ] Build a headless `film.exe` for x64 with binary stdout, a working processor path and a mask-capable
      path on the card. Follow [upstream setup](https://github.com/anomalyco/bloodshot/blob/c39a3753b79a424d3648876a668f4be4cad7d021/docs/setup.md).
      Audit all DLLs, licences and notices. Sign the executable and pin the archive for that platform.
- [ ] Try Vulkan and Direct3D 12 independently. Check tracer diagnostics for the actual adapter and driver.
      Reject software emulation or a missing mask as evidence for a card. Repeat after changing drivers.
- [ ] From a fresh offline installation, test both processor-only and automatic selection. Repeat with
      no card, a disabled driver and low video memory. Check that stopping a job ends the film and encoder.
- [ ] Compare all six orders at minimum and maximum spacing. Check a light and a dark background for fringes,
      coverage at the edges, motion and the agreed timing at 30 and 30000/1001 fps. Check silence, dimensions,
      ProRes 4444, alpha and the exact frame count.
- [ ] Run a real storyboard choice, refusal and approved fallback. Check the final composite, QA evidence,
      device and version. Update and repeat an approved edit. Force a failed install check and verify the
      previous release is still usable. Confirm that plugging in a card changes the appropriate cache key.
- [ ] Only after these checks, add the Windows graphics card build to the reviewed installer and registry.
      Publish a signed update with the mask marker only for a build that passed both paths.
