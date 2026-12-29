"""Build the reviewed release archive. Never invoked by the studio or an editing job."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

from rushes.plugin_catalogue import digest, plugin


def extend_tracer(gpu: Path) -> None:
    """One extra pass for this exact fixed scene. Fail closed on source or layout changes."""

    def edit(name: str, before: str, after: str) -> None:
        path = gpu / name
        text = path.read_text(encoding="utf-8")
        if text.count(before) != 1:
            raise ValueError(f"Review the Bloodshot changes to {name}")
        path.write_text(text.replace(before, after), encoding="utf-8")

    # Objects 0..2 are the three solid rings in matte group 1. Object 3 is the key light.
    # The adaptive variance accumulator (next.w) is unused with fixed samples. It persists
    # across batches, so it can count primary hits from exactly the rays used for colour.
    edit("packet.c", "ext->matte_group ||", "ext->matte_group > 1 ||")
    edit(
        "packet.c",
        "if (e->matte) {",
        """
  if (!e->matte || w->count != 4 || w->c[BS_CAM_ADAPTIVE_ERROR] || w->c[BS_CAM_HISTORY_COUNT])
    return "unexpected three-layer scene";
  for (unsigned j=0; j<4; ++j) {
    const BsMatExt *me=w->objects[j].ext;
    if ((me ? me->matte_group : 0) != (j<3)) return "unexpected matte group";
  }
  if (e->matte) {""",
    )
    sample = "let s=path(lens(t),p,n,t,pixel.samples);"
    edit("path.wgsl.inc", sample, sample + "\n        pixel.next.w+=select(0.,1.,s.id<3u);")
    output = "} else e->output[offset+j]=p->total;"
    edit("dispatch.c", output, output + "\n      e->matte[offset+j]=v3(p->next.w/p->samples,0,0);")
    edit("dispatch.c", "*active=!err;", "e->has_matte=*active=!err;")
    # Forcing upstream wgpu alone can accept software Vulkan.
    check = "if (!g->device || g->software) {"
    edit("dispatch.c", check, check + '\n    if (force) return "no hardware adapter";')


def wgpu_candidate(root: Path, sdk: Path, zig: str) -> list[str]:
    """Link a candidate for the steward to test. Nothing here probes a device or publishes files."""
    licence = sdk.with_name("LICENSE.MIT")
    if digest(licence) != "c7fea58d1cfe49634cd92e54fc10a9d871f4b275321a4cd8c09e449122caaeb4":
        raise ValueError("Expected the wgpu-native MIT licence beside the SDK")
    shutil.copyfile(licence, root / "LICENSE.wgpu-native")
    unwind = Path(shutil.which(zig) or zig).resolve().parent / "lib/libunwind/LICENSE.TXT"
    if digest(unwind) != "b5efebcaca80879234098e52d1725e6d9eb8fb96a19fce625d39184b705f7b6d":
        raise ValueError("Expected the LLVM licence supplied with Zig 0.15.2")
    shutil.copyfile(unwind, root / "LICENSE.libunwind")
    if digest(sdk) != "95a4d90c071005a98d03eab348beaa6b07e16eb00d1dcdb9f8348f75eb97ec5a":
        raise ValueError("Expected wgpu-native v29.0.1.1 Linux x64 release")
    with zipfile.ZipFile(sdk) as package:
        for name in ("include/webgpu/webgpu.h", "include/webgpu/wgpu.h", "lib/libwgpu_native.a"):
            package.extract(name, root)
    gpu = Path("src/linux/trace/gpu")
    extend_tracer(root / gpu)
    return [
        "-DRUSHES_WGPU",
        "-Iinclude",
        "src/linux/compute.c",
        *sorted(str(gpu / p.name) for p in (root / gpu).glob("*.c")),
        "lib/libwgpu_native.a",
        "-lunwind",
        "-ldl",
    ]


def build(source: Path, dest: Path, zig: str, sdk: Path | None = None) -> None:
    spec = plugin("graphics/bloodshot")
    if subprocess.check_output([zig, "version"], text=True).strip() != "0.15.2":
        raise ValueError("Use Zig 0.15.2 for this film")
    with tempfile.TemporaryDirectory() as folder, source.open("rb") as archive:
        if (
            hashlib.file_digest(archive, "sha256").hexdigest()
            != "0b6b369cfce15f1ae00f5f8501ba4e92d1e1c43bd7a4291136172c01df2569f1"
        ):
            raise ValueError("Expected the pinned Bloodshot source archive")
        archive.seek(0)
        with tarfile.open(fileobj=archive) as tar:
            tar.extractall(folder, filter="data")
        root = Path(folder) / f"bloodshot-{spec['revision']}"
        trace = Path("src/linux/trace")
        # Exclude the embedded JPEG and PNG decoders. Our fixed geometry has no external assets
        # and the native tracer must never link a system copy of libavcodec or libswscale.
        maps = root / trace / "maps.c"
        code = maps.read_text(encoding="utf-8")
        code = code[: code.index("#ifdef _WIN32")] + code[code.index("static void drop") :]
        code = (
            code[: code.index("static bool png_complete")]
            + "static uint32_t *decode_view(const uint8_t *data,int len,unsigned *w,unsigned *h) { return NULL; }\n"
            + code[code.index("#endif", code.index("static bool png_complete")) + len("#endif\n") :]
        )
        maps.with_name("no-textures.c").write_text(code, encoding="utf-8")
        shutil.copyfile(Path(__file__).with_name("layers.c"), root / "layers.c")
        shutil.copyfile(Path(__file__).with_name("orbit.h"), root / "orbit.h")
        sources = sorted(
            str(p.relative_to(root))
            for p in (root / trace).rglob("*.c")
            if "gpu" not in p.relative_to(root).parts and p.name not in ("maps.c", "aov.c")
        )
        subprocess.run(
            [
                zig,
                "cc",
                "-target",
                "x86_64-linux-gnu.2.27",
                "-std=gnu23",
                "-O3",
                "-ffunction-sections",
                "-Wl,--gc-sections",
                "-s",
                f"-I{trace}",
                "-pthread",
                "layers.c",
                "src/linux/rows.c",
                *sources,
                *(wgpu_candidate(root, sdk, zig) if sdk else []),
                "-lm",
                "-o",
                "film",
            ],
            cwd=root,
            check=True,
        )
        if sdk:
            # No ZIP or capability marker until the licence and hardware checks are complete.
            dest.mkdir()
            for name in ("film", "LICENSE", "THIRD-PARTY-NOTICES.md", "LICENSE.wgpu-native", "LICENSE.libunwind"):
                shutil.copy(root / name, dest / name)
            return
        with zipfile.ZipFile(dest, "w") as release:
            for name in ("film", "LICENSE", "THIRD-PARTY-NOTICES.md"):
                data = (root / name).read_bytes()
                info = zipfile.ZipInfo(name)
                info.external_attr = (0o100755 if name == "film" else 0o100644) << 16
                release.writestr(info, data)
                print(name, len(data), hashlib.sha256(data).hexdigest())
        print(dest.name, dest.stat().st_size, hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--wgpu-sdk", type=Path, help="Build a card test directory instead of a release archive")
    args = parser.parse_args()
    build(args.source, args.dest, args.zig, args.wgpu_sdk)
