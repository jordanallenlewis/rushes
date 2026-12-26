# Inter

The Inter faces are covered by [SIL OFL 1.1](OFL-inter.txt). `inter/` holds the static Regular, Medium and Bold of the
[Inter 4.1 release](https://github.com/rsms/inter/releases/tag/v4.1), cut down to Latin, Greek, Cyrillic, Vietnamese,
punctuation, currency signs and arrows (1,334 characters a face). Captions, cards and the chapter strip all draw and
measure with these files. Other scripts use a font of the system. The WOFF2 files here are the smaller Latin set the
app's other pages use.

TrueType and not WOFF2: FreeType builds can omit Brotli, so ffmpeg's libass cannot rely on reading WOFF2. A directory of
their own lets libass load only these faces.

`ChauPhilomeneOne-Regular.ttf` and `AbrilFatface-Regular.ttf` are the numbers and words of made scenes (`scenes.style` paper and
ink, [docs/stages/scenes.md](../../../../docs/stages/scenes.md)): unchanged files from
[google/fonts](https://github.com/google/fonts) (`ofl/chauphilomeneone`, `ofl/abrilfatface`), OFL-1.1. A character they lack
is set in Inter.

## Rebuild

With `Inter-4.1.zip` unpacked (SHA-256 `9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e`), from its folder:

```sh
U="U+0020-007E,U+00A0-024F,U+0259,U+02BB-02BC,U+02C6-02DD,U+0300-0304,U+0306-030C,U+0323-0328,U+0370-03FF,U+0400-052F,U+1E00-1EFF,U+2000-206F,U+2070-209F,U+20A0-20C0,U+2116,U+2122,U+2190-2193,U+2212,U+2215,U+2248,U+2260,U+2264-2265,U+FB01-FB02"
for p in Regular:400 Medium:500 Bold:700; do uvx --from fonttools==4.69.1 pyftsubset extras/ttf/Inter-${p%:*}.ttf --unicodes="$U" --layout-features=kern,ccmp,locl,mark,mkmk --name-IDs='*' --notdef-outline --output-file=Inter-${p#*:}.ttf; done
```

# Instrument Serif

`instrument-serif/` holds Regular and Italic for the large spoken words (`graphics.type.fonts`), unchanged from
[google/fonts](https://github.com/google/fonts/tree/a313704ad294d2cf73bba5b12a3ce91464d1e520/ofl/instrumentserif), under
[SIL OFL 1.1](OFL-instrument-serif.txt). SHA-256: Regular
`498efd461f6ddfcb7a111bf9a565709d2085d48201d501ead960d93e84ffbb88`, Italic
`08939b8bdf534afec24ae0ef5e03f948940cd9a8fe08e7fecbad040e62327385`. Latin only: words in other scripts take a font that
covers them.

# JetBrains Mono

The small running heads on paper use `JetBrainsMono.woff2`, the unchanged Latin normal face
from `@fontsource-variable/jetbrains-mono` 5.3.1, under [SIL OFL 1.1](OFL-jetbrains-mono.txt).
Where the font cannot be read, the heads use Inter with fixed spacing.
