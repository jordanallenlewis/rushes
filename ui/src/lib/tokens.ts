// Design tokens for the studio and desktop shell. OKLCH sets the neutral scale in both themes.
// tokensCss() themes the page before any script runs. theme.svelte.ts only sets attributes on <html>.

export type Mode = 'dark' | 'light';
export type Contrast = 'normal' | 'more';

/** The primary button uses the text colour as its fill. */
export const INPUTS = { hue: 270, chroma: 0.006, accent: 'text' } as const;

/**
 * Gold marks the playhead. Soft blue marks keyboard focus, a choice or a pending edit.
 * Keep both small and off surfaces. Done uses a tick in the text colour. Red marks failure or deletion.
 * See docs/design/DESIGN.md 8.10 and tests/unit/accents.test.ts.
 */
export const HERE = '#ffc300';
export const HERE_ON_LIGHT = '#a07a00';
export const YOU = '#6cc5ff';
export const YOU_ON_LIGHT = '#0066a8';

export interface Palette {
  bg: string;
  surface: string;
  raised: string;
  hover: string;
  line: string;
  lineStrong: string;
  faint: string;
  muted: string;
  text: string;
  accent: string;
  accentText: string;
  accentSoft: string;
  here: string;
  you: string;
  youText: string;
  success: string;
  warning: string;
  danger: string;
  dangerFill: string;
  successTint: string;
  warningTint: string;
  dangerTint: string;
}

type Lch = readonly [l: number, c: number, h?: number];
const C = INPUTS.chroma;
const NEUTRAL: Record<Mode, Record<'bg' | 'surface' | 'raised' | 'hover' | 'line' | 'lineStrong' | 'faint' | 'muted' | 'text', Lch>> = {
  dark: { bg: [0.155, C], surface: [0.185, C], raised: [0.215, C], hover: [0.25, C], line: [0.275, C], lineStrong: [0.52, C], faint: [0.66, C], muted: [0.76, C], text: [0.945, 0.003] },
  light: { bg: [0.985, 0.002], surface: [1, 0], raised: [0.97, 0.003], hover: [0.935, C], line: [0.905, C], lineStrong: [0.62, C], faint: [0.5, C], muted: [0.44, C], text: [0.2, C] },
};
/** What failed or destroys is the one state with a hue. Done and "needs a look" are drawn in the text colour: icon, word and shape tell them apart. */
const DANGER: Record<Mode, Lch> = { dark: [0.7, 0.16, 25], light: [0.52, 0.17, 25] };
/** The filled destructive button carries white text in both themes. */
const DANGER_FILL: Lch = [0.52, 0.17, 25];
/** Higher contrast (one switch): hairlines move 0.08 in lightness towards the text, tertiary text becomes secondary. */
const CONTRAST_SHIFT = 0.08;
/** The danger tint is danger mixed into the pane colour (CSS: color-mix(in oklch, danger 14%, surface)); the other two tints are the hover grey. */
const TINT = 0.14;

function toSrgb(l: number, c: number, h: number): [number, number, number] {
  const a = c * Math.cos((h * Math.PI) / 180);
  const b = c * Math.sin((h * Math.PI) / 180);
  const l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s_ = (l - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [
    4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
    -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
    -0.0041960863 * l_ - 0.7034186147 * m_ + 1.707614701 * s_,
  ];
}
/** OKLCH to an sRGB hex colour (clipped to the gamut). */
export function oklch(l: number, c: number, h: number = INPUTS.hue): string {
  const enc = (x: number) => {
    const v = Math.min(1, Math.max(0, x));
    return v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055;
  };
  return `#${toSrgb(l, c, h).map((x) => Math.round(enc(x) * 255).toString(16).padStart(2, '0')).join('')}`;
}
/** Mix two OKLCH colours as CSS color-mix(in oklch) does; a near-neutral colour has no hue of its own. */
export function mix(a: Lch, b: Lch, amount: number): Lch {
  const ha = a[1] < 0.01 ? (b[2] ?? INPUTS.hue) : (a[2] ?? INPUTS.hue);
  const hb = b[1] < 0.01 ? ha : (b[2] ?? INPUTS.hue);
  const dh = ((hb - ha + 540) % 360) - 180;
  return [a[0] + (b[0] - a[0]) * amount, a[1] + (b[1] - a[1]) * amount, (ha + dh * amount + 360) % 360];
}

export function palette(mode: Mode, contrast: Contrast = 'normal'): Palette {
  const n = { ...NEUTRAL[mode] };
  if (contrast === 'more') {
    n.line = [n.line[0] + (mode === 'dark' ? CONTRAST_SHIFT : -CONTRAST_SHIFT), n.line[1]];
    n.faint = n.muted;
  }
  const you = mode === 'dark' ? YOU : YOU_ON_LIGHT;
  const bg = mode === 'dark' ? '#0b0b0c' : oklch(...n.bg);
  const text = mode === 'dark' ? '#ededef' : oklch(...n.text);
  const hex = (x: Lch) => oklch(x[0], x[1], x[2]);
  const tint = (x: Lch) => hex(mix(n.surface, x, TINT));
  return {
    bg, surface: hex(n.surface), raised: hex(n.raised), hover: hex(n.hover), line: hex(n.line), lineStrong: hex(n.lineStrong),
    faint: hex(n.faint), muted: hex(n.muted), text,
    accent: text, accentText: mode === 'dark' ? bg : hex(n.surface), accentSoft: hex(n.hover),
    here: mode === 'dark' ? HERE : HERE_ON_LIGHT, you, youText: you,
    success: text, warning: text, danger: hex(DANGER[mode]), dangerFill: hex(DANGER_FILL),
    successTint: hex(n.hover), warningTint: hex(n.hover), dangerTint: tint(DANGER[mode]),
  };
}

export const dark = palette('dark');
export const light = palette('light');
export const THEMES: Record<Mode, Palette> = { dark, light };
export const MODES: Mode[] = ['dark', 'light'];
export const CONTRASTS: Contrast[] = ['normal', 'more'];

/** Size / line height / weight. `micro` is the only 11 px text and is always uppercase; Display sizes use Inter's opsz. */
export const TYPE = {
  micro: { size: 11, line: 14, weight: 600 },
  sm: { size: 12, line: 16, weight: 450 },
  md: { size: 13, line: 18, weight: 450 },
  lg: { size: 15, line: 20, weight: 550 },
  xl: { size: 18, line: 24, weight: 600 },
  '2xl': { size: 22, line: 28, weight: 650 },
  '3xl': { size: 28, line: 34, weight: 650 },
} as const;
/** "Comfortable" density adds 1 px to the three sizes that carry running text. */
export const COMFORTABLE: (keyof typeof TYPE)[] = ['sm', 'md', 'lg'];

export const scale = {
  /** One 4-pt spacing scale: --s-1 .. --s-12. */
  space: [2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64],
  /** Exactly four control heights (the last is the coarse-pointer target). */
  height: { xs: 24, sm: 28, md: 32, touch: 44 },
  /** Exactly four radii; panes that touch the window edge or each other have none, dots are 50%. */
  radius: { xs: 3, sm: 5, md: 8, lg: 12 },
  motion: { instant: '0ms', fast: '120ms', base: '180ms', exit: '120ms', panel: '240ms', layout: '200ms', progress: '400ms' },
  ease: { std: 'cubic-bezier(.2,0,0,1)', exit: 'cubic-bezier(.4,0,1,1)', panel: 'cubic-bezier(.32,.72,0,1)' },
  /** The shell's fixed measures (SPEC 2): sidebar, its rail, toolbar, status bar, inspector. */
  layout: { sidebar: 232, rail: 52, toolbar: 44, statusbar: 28, inspector: 320 },
};

const SHADOW: Record<Mode, { pop: number; smoke: number }> = { dark: { pop: 0.32, smoke: 0.45 }, light: { pop: 0.12, smoke: 0.25 } };

const kebab = (s: string) => s.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);

/** The variables that differ between the themes. */
export function colourVars(mode: Mode, contrast: Contrast = 'normal'): Record<string, string> {
  const v: Record<string, string> = {};
  for (const [k, val] of Object.entries(palette(mode, contrast))) v[`--c-${kebab(k)}`] = val;
  v['--c-playhead'] = 'var(--c-here)';
  v['--c-focus'] = 'var(--c-you)';
  v['--c-install-warning'] = mode === 'dark' ? '#ffaa00' : HERE_ON_LIGHT;
  v['--c-smoke'] = `rgb(0 0 0 / ${SHADOW[mode].smoke})`;
  // labels drawn over the picture: the picture does not change with the theme, so neither do these
  // the ground around a video: dark in both themes, so the picture is judged against the same surround
  v['--c-media-bg'] = '#0b0b0c';
  v['--c-media-scrim'] = 'rgb(0 0 0 / 0.72)';
  v['--c-on-media'] = 'oklch(0.97 0 0)';
  // the close button of a Windows title bar the page draws: the system's own red, the same in both themes
  v['--c-caption-close'] = '#c42b1c';
  v['--c-on-caption-close'] = '#ffffff';
  v['--e-pop'] = `0 8px 24px rgb(0 0 0 / ${SHADOW[mode].pop}), 0 0 0 1px var(--c-line)`;
  v['--e-dialog'] = `0 24px 64px rgb(0 0 0 / ${SHADOW[mode].pop}), 0 0 0 1px var(--c-line)`;
  return v;
}
/** The variables that are the same in both themes. */
export function scaleVars(): Record<string, string> {
  const v: Record<string, string> = {};
  for (const [k, t] of Object.entries(TYPE)) {
    v[`--fs-${k}`] = `${t.size}px`;
    v[`--lh-${k}`] = `${t.line}px`;
    v[`--fw-${k}`] = String(t.weight);
  }
  scale.space.forEach((px, i) => (v[`--s-${i + 1}`] = `${px}px`));
  for (const [k, px] of Object.entries(scale.height)) v[`--h-${k}`] = `${px}px`;
  for (const [k, px] of Object.entries(scale.radius)) v[`--r-${k}`] = `${px}px`;
  for (const [k, val] of Object.entries(scale.motion)) v[`--m-${k}`] = val;
  v['--ease'] = scale.ease.std;
  v['--ease-exit'] = scale.ease.exit;
  v['--ease-panel'] = scale.ease.panel;
  for (const [k, px] of Object.entries(scale.layout)) v[`--w-${k}`] = `${px}px`;
  return v;
}
export function cssVars(mode: Mode, contrast: Contrast = 'normal'): Record<string, string> {
  return { ...scaleVars(), ...colourVars(mode, contrast) };
}

const block = (selector: string, vars: Record<string, string>, extra = '') => `${selector} { ${extra}${Object.entries(vars).map(([k, v]) => `${k}: ${v};`).join(' ')} }`;
const only = (vars: Record<string, string>, base: Record<string, string>) => Object.fromEntries(Object.entries(vars).filter(([k, v]) => base[k] !== v));

// Only the dark palette uses these inks. Explicit light and higher contrast keep their original values.
function wideAccents(gamut: string, here: string, you: string): string {
  const vars = { '--c-here': here, '--c-you': you, '--c-you-text': 'var(--c-you)' };
  const normal = ":not([data-contrast='more'])";
  return `@supports (color: ${here}) {
    @media (color-gamut: ${gamut}) and (dynamic-range: high) and (prefers-contrast: no-preference) and (forced-colors: none) {
      ${block(":root[data-theme='dark']" + normal, vars)}
      @media (prefers-color-scheme: dark) { ${block(':root:not([data-theme])' + normal, vars)} }
    }
  }`;
}

/**
 * The token stylesheet. With no attribute on <html> the theme follows the system; `data-theme` picks one,
 * `data-contrast="more"` and `data-density="comfortable"` are the two other appearance settings.
 */
export function tokensCss(): string {
  const d = colourVars('dark');
  const l = colourVars('light');
  const dm = only(colourVars('dark', 'more'), d);
  const lm = only(colourVars('light', 'more'), l);
  const comfy = Object.fromEntries(COMFORTABLE.map((k) => [`--fs-${k}`, `${TYPE[k].size + 1}px`]));
  return [
    block(':root', { ...scaleVars(), ...d }, 'color-scheme: dark; '),
    block(":root[data-theme='light']", l, 'color-scheme: light; '),
    `@media (prefers-color-scheme: light) { ${block(':root:not([data-theme])', l, 'color-scheme: light; ')} }`,
    block(":root[data-contrast='more']", dm),
    block(":root[data-theme='light'][data-contrast='more']", lm),
    `@media (prefers-color-scheme: light) { ${block(":root[data-contrast='more']:not([data-theme])", lm)} }`,
    block(":root[data-density='comfortable']", comfy),
    // First-run pages stay dark without changing the studio preference behind them.
    block('.setup-dark', d, 'color-scheme: dark; '),
    block(":root[data-contrast='more'] .setup-dark", dm),
    wideAccents('p3', 'color(display-p3 1 .775 0)', 'color(display-p3 .42 .785 1)'),
    wideAccents('rec2020', 'color(rec2020 1 .81 0)', 'color(rec2020 .515 .8 1)'),
  ].join('\n');
}

const surfaces = ['bg', 'surface', 'raised'] as const;
const panesAndHover = [...surfaces, 'hover'] as const;
const statuses = ['success', 'warning', 'danger'] as const;
const tints = ['successTint', 'warningTint', 'dangerTint'] as const;

type Pair = [keyof Palette | '#ffffff', keyof Palette, number];
/** WCAG minimum contrast for text (4.5:1) and lines or icons (3:1), including on hovered rows. */
export const CONTRAST_PAIRS: Pair[] = [
  ...(['text', 'muted', 'faint', 'youText'] as const).flatMap((fg) => panesAndHover.map((bg) => [fg, bg, 4.5] as Pair)),
  ...(['you', 'here'] as const).flatMap((fg) => panesAndHover.map((bg) => [fg, bg, 3] as Pair)),
  ['accent', 'bg', 4.5],
  ['accent', 'surface', 4.5],
  ['accentText', 'accent', 4.5],
  ...statuses.flatMap((fg) => surfaces.map((bg) => [fg, bg, 4.5] as Pair)),
  ...statuses.map((fg, i) => [fg, tints[i], 3] as Pair),
  ...tints.map((bg) => ['text', bg, 7] as Pair),
  ['#ffffff', 'dangerFill', 4.5],
  ['lineStrong', 'surface', 3],
];

function channel(c: number): number {
  const s = c / 255;
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}
export function luminance(hex: string): number {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) throw new Error(`not an opaque hex colour: ${hex}`);
  const n = parseInt(m[1], 16);
  return 0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
}
export function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}
