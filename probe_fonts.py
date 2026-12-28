"""Which font libass, CoreText and Rushes take for text that Inter lacks, and how wide it is."""
import ctypes as C, re, shutil, subprocess, sys, tempfile
from ctypes import util
from pathlib import Path
import numpy as np
from PIL import ImageFont
from rushes.captions_place import text_measurer
from rushes.fonts import BOLD, REGULAR, INTER_DIR, covering_font, cell
from rushes.render.compose import ass_filter
from tests.test_default_font import H, W, _subs

TEXTS = {"armenian": "Բարեւ աշխարհ", "georgian": "გამარჯობა", "hebrew": "שלום עולם", "arabic": "مرحبا", "hindi": "नमस्ते", "thai": "สวัสดี", "chinese": "人们沿着河岸走", "japanese": "こんにちは世界", "korean": "안녕하세요", "emoji": "🙂", "amharic": "ሰላም"}
cf, ct = C.CDLL(util.find_library("CoreFoundation")), C.CDLL(util.find_library("CoreText"))
P = C.c_void_p
class Range(C.Structure): _fields_ = [("a", C.c_long), ("n", C.c_long)]
def fn(lib, name, res, *args):
    f = getattr(lib, name); f.restype, f.argtypes = res, args; return f
mk = fn(cf, "CFStringCreateWithCString", P, P, C.c_char_p, C.c_uint32)
get = fn(cf, "CFStringGetCString", C.c_bool, P, C.c_char_p, C.c_long, C.c_uint32)
length = fn(cf, "CFStringGetLength", C.c_long, P)
named = fn(ct, "CTFontCreateWithName", P, P, C.c_double, P)
for_string = fn(ct, "CTFontCreateForString", P, P, P, Range)
family = fn(ct, "CTFontCopyFamilyName", P, P); ps = fn(ct, "CTFontCopyPostScriptName", P, P)
attr = fn(ct, "CTFontCopyAttribute", P, P, P)
traits = fn(ct, "CTFontCreateCopyWithSymbolicTraits", P, P, C.c_double, P, C.c_uint32, C.c_uint32)
url_path = fn(cf, "CFURLCopyFileSystemPath", P, P, C.c_long)
URL = P.in_dll(ct, "kCTFontURLAttribute")
U8 = 0x08000100
def st(s):
    if not s: return None
    b = C.create_string_buffer(2048); return b.value.decode() if get(s, b, 2048, U8) else None
def show(f):
    if not f: return None
    u = attr(f, URL); return st(family(f)), st(ps(f)), st(url_path(u, 0)) if u else None
def faces(path):
    out = []
    for i in range(40):
        try: out.append(ImageFont.truetype(path, 100, index=i))
        except OSError: break
    return out
print("fc-match", shutil.which("fc-match"))
d = Path(tempfile.mkdtemp())
for script, text in TEXTS.items():
    for bold in (True, False):
        subs = _subs(text, {}); st0 = subs.styles
        for x in st0.values(): x.bold = bold
        subs.events[0].start, subs.events[0].end = 0, 2000
        size = max(x.fontsize for x in st0.values())
        subs.save(str(d / "c.ass"))
        r = subprocess.run(["ffmpeg", "-v", "verbose", "-f", "lavfi", "-i", f"color=black:s={W}x{H}", "-ss", "0.5", "-vf", ass_filter(d / "c.ass", str(INTER_DIR)), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
        _, xs = np.nonzero(np.frombuffer(r.stdout, np.uint8)[: W * H].reshape(H, W) > 128)
        drawn = int(xs.max() - xs.min() + 1) if xs.size else 0
        chose = sorted(set(re.findall(r"fontselect: .*", r.stderr.decode(errors="replace"))))
        prim = BOLD if bold else REGULAR
        print(f"\n== {script} bold={bold} size={size} drawn={drawn} rushes={text_measurer('Inter', bold)(text, size):.0f} with {covering_font(prim, text)}")
        for c in chose: print("  libass", c)
        c = next(x for x in text if x != " "); s = mk(None, c.encode(), U8)
        got = for_string(named(mk(None, b"Inter", U8), 0.0, None), s, Range(0, length(s)))
        w = traits(got, 0.0, None, 2 if bold else 0, 2)
        print("  coretext", show(got), "| wanted weight", show(w))
        for f in (w, got):
            p = (show(f) or (None,) * 3)[2]
            if p:
                try:
                    for i, face in enumerate(faces(p)):
                        k = size / (sum(face.getmetrics()) / 100) / 100
                        if face.getname()[1].lower() in ("bold", "regular", "semibold", "medium", "heavy", "demibold", "w6", "w3"):
                            print("   face", i, face.getname(), "width", round(face.getlength(text) * k), "cell()", round(face.getlength(text) * size / cell(Path(p)) / 100) if i == 0 else "")
                except Exception as e: print("   ", type(e).__name__, e)
                break
