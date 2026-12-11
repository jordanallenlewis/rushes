// Design tokens are the single source of colour, type, spacing, radii, elevation and motion.

export interface Palette {
  bg: string;
  surface: string;
  raised: string;
  hover: string;
  line: string;
  lineStrong: string;
  text: string;
  muted: string;
  faint: string;
  accent: string;
  accentText: string;
  accentSoft: string;
  running: string;
  success: string;
  warning: string;
  danger: string;
  dangerFill: string;
  info: string;
  runningTint: string;
  successTint: string;
  warningTint: string;
  dangerTint: string;
  infoTint: string;
}

export const studio: Palette = {
  bg: '#0b0b0c',
  surface: '#141416',
  raised: '#1c1c1f',
  hover: '#26262a',
  line: '#2e2e33',
  lineStrong: '#6b6b75',
  text: '#ededef',
  muted: '#a9a9b2',
  faint: '#8b8b95',
  accent: '#f4f4f5',
  accentText: '#0b0b0c',
  accentSoft: '#26262a',
  running: '#6aa8ff',
  success: '#4cc38a',
  warning: '#e8b04b',
  danger: '#ff6b6b',
  dangerFill: '#c9363b',
  info: '#b49cff',
  runningTint: '#202937',
  successTint: '#1c2c26',
  warningTint: '#322a1d',
  dangerTint: '#352022',
  infoTint: '#2a2737',
};

export const studioLight: Palette = {
  bg: '#fafafa',
  surface: '#ffffff',
  raised: '#fafafa',
  hover: '#e4e4e7',
  line: '#e4e4e7',
  lineStrong: '#71717a',
  text: '#18181b',
  muted: '#52525b',
  faint: '#5f5f68',
  accent: '#18181b',
  accentText: '#ffffff',
  accentSoft: '#e4e4e7',
  running: '#1d6fe0',
  success: '#1a7f4b',
  warning: '#9a6300',
  danger: '#c62828',
  dangerFill: '#c9363b',
  info: '#6b4fd8',
  runningTint: '#f9fbff',
  successTint: '#f8fbf9',
  warningTint: '#fffaf0',
  dangerTint: '#faeaea',
  infoTint: '#efecfb',
};

export const THEMES = { studio, light: studioLight } as const;
export type ThemeName = keyof typeof THEMES;

export const scale = {
  font: { xs: '12px', sm: '12px', md: '14px', lg: '16px', xl: '20px', '2xl': '24px', '3xl': '32px' },
  lineHeight: { xs: '16px', sm: '16px', md: '20px', lg: '24px', xl: '28px', '2xl': '32px', '3xl': '40px' },
  // Existing component spacing remains stable; the additive s-* scale below is the new 8-point system.
  space: { 1: '4px', 2: '8px', 3: '12px', 4: '16px', 5: '20px', 6: '24px', 8: '32px' },
  spacing: { 4: '4px', 8: '8px', 16: '16px', 24: '24px', 32: '32px', 48: '48px', 64: '64px' },
  radius: { sm: '6px', md: '10px', lg: '14px', xl: '18px', pill: '999px' },
  elevation: {
    1: '0 1px 2px rgba(0,0,0,.35)',
    2: '0 4px 14px rgba(0,0,0,.35), 0 1px 3px rgba(0,0,0,.3)',
    3: '0 18px 48px rgba(0,0,0,.5), 0 2px 6px rgba(0,0,0,.35)',
  },
  motion: { fast: '150ms', base: '200ms', slow: '250ms', ease: 'cubic-bezier(.2,.8,.2,1)', exit: 'cubic-bezier(.4,0,1,1)' },
};

const surfaces = ['bg', 'surface', 'raised'] as const;
const statuses = ['running', 'success', 'warning', 'danger', 'info'] as const;
const tints = ['runningTint', 'successTint', 'warningTint', 'dangerTint', 'infoTint'] as const;

export type ContrastColour = keyof Palette | '#ffffff';
export const CONTRAST_PAIRS: [ContrastColour, keyof Palette, number][] = [
  ...(['text', 'muted', 'faint'] as const).flatMap((fg) => surfaces.map((bg) => [fg, bg, 4.5] as [keyof Palette, keyof Palette, number])),
  ['accent', 'bg', 4.5],
  ['accent', 'surface', 4.5],
  ['accentText', 'accent', 4.5],
  ...statuses.flatMap((fg) => surfaces.map((bg) => [fg, bg, 4.5] as [keyof Palette, keyof Palette, number])),
  ...statuses.map((fg, i) => [fg, tints[i], 4.5] as [keyof Palette, keyof Palette, number]),
  ...tints.map((bg) => ['text', bg, 7] as [keyof Palette, keyof Palette, number]),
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

const kebab = (s: string) => s.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);

export function cssVars(p: Palette): Record<string, string> {
  const v: Record<string, string> = {};
  for (const [k, val] of Object.entries(p)) v[`--c-${kebab(k)}`] = val;
  for (const [k, val] of Object.entries(scale.font)) v[`--fs-${k}`] = val;
  for (const [k, val] of Object.entries(scale.lineHeight)) v[`--lh-${k}`] = val;
  for (const [k, val] of Object.entries(scale.space)) v[`--sp-${k}`] = val;
  for (const [k, val] of Object.entries(scale.spacing)) v[`--s-${k}`] = val;
  for (const [k, val] of Object.entries(scale.radius)) v[`--r-${k}`] = val;
  for (const [k, val] of Object.entries(scale.elevation)) v[`--e-${k}`] = val;
  for (const [k, val] of Object.entries(scale.motion)) v[`--m-${k}`] = val;
  return v;
}

export function applyTheme(name: ThemeName, el: HTMLElement = document.documentElement): void {
  for (const [k, v] of Object.entries(cssVars(THEMES[name]))) el.style.setProperty(k, v);
  el.dataset.theme = name;
}
