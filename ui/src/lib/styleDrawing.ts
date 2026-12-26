// A style that has no sample yet, drawn from its own settings: the letters of its captions as they would stand in the
// picture, the shape of that picture, and how often it cuts. Two styles that differ in these look different here too.
import type { StyleFacts } from './types';

export interface Drawing {
  box: { x: number; y: number; w: number; h: number };
  /** Null when the style shows no captions. `words`: `lit` is the one that stands out. */
  captions: { size: number; font: string; weight: number; fill: string; accent: string; edge: string; edgeWidth: number; back: number; lines: { y: number; w: number; words: { text: string; lit: boolean }[] }[] } | null;
  /** Pieces of the edited video, one after the other: from where, and how long. */
  cuts: { x: number; w: number }[];
  /** How much closer the camera goes in, 1 for a picture that stays still. */
  close: number;
  /** The colours of the picture, all leaning to the style's own. It is a picture, not a part of the page: the same in both themes. */
  paint: { light: string; dark: string; near: string; far: string; soft: string; back: string };
  soft: boolean;
}

export const WIDE = 160, HIGH = 90;
const SAY = ['Start', 'with', 'the', 'one', 'thing', 'you', 'want', 'to', 'show,', 'then', 'leave', 'out', 'the', 'rest', 'and', 'let', 'it', 'breathe'];
const num = (v: unknown, or: number, low: number, high: number) => (typeof v === 'number' && Number.isFinite(v) ? Math.min(high, Math.max(low, v)) : or);
const colour = (v: unknown, or: string) => (typeof v === 'string' && /^#[0-9a-f]{6}$/i.test(v) ? v : or);
/** `share` of `a` in `b`. */
const mix = (a: string, b: string, share: number) => `#${[1, 3, 5].map((i) => Math.round(parseInt(a.slice(i, i + 2), 16) * share + parseInt(b.slice(i, i + 2), 16) * (1 - share)).toString(16).padStart(2, '0')).join('')}`;
/** A family name and nothing else: it goes into a style of the page. */
const family = (v: unknown) => (typeof v === 'string' && /^[\p{L}\p{N}][\p{L}\p{N} +-]{0,59}$/u.test(v) ? v : 'Inter');
/** How wide text is, in shares of its size: enough to keep it inside the picture. */
const wide = (text: string, bold: boolean) => [...text].reduce((n, c) => n + (/[A-Z]/.test(c) ? 0.68 : /[ilt.,' ]/.test(c) ? 0.3 : 0.56), 0) * (bold ? 1.06 : 1);

function captionLines(f: StyleFacts): string[][] {
  if (f['captions.show'] === 'word') return [['thing']];
  const most = num(f['captions.max_chars'], 32, 8, 80); const rows = num(f['captions.lines'], 1, 1, 2);
  const out: string[][] = []; let at = 0;
  for (let n = 0; n < rows && at < SAY.length; n++) {
    const row = [SAY[at++]];
    while (at < SAY.length && [...row, SAY[at]].join(' ').length <= most) row.push(SAY[at++]);
    out.push(row);
  }
  return out;
}

export function drawing(f: StyleFacts): Drawing {
  const w = num(f['render.width'], 1920, 0, 1e5), h = num(f['render.height'], 1080, 0, 1e5);
  const ratio = w > 0 && h > 0 ? Math.min(2.6, Math.max(0.5, w / h)) : 16 / 9;
  const high = Math.min(72, 148 / ratio);
  const box = { w: high * ratio, h: high, x: (WIDE - high * ratio) / 2, y: 4 + (72 - high) / 2 };

  let captions: Drawing['captions'] = null;
  if (f['captions.burn'] !== false && f['captions.mode'] !== 'off') {
    const bold = f['captions.bold'] !== false; const cased = f['captions.case'];
    const rows = captionLines(f).map((r) => r.map((t) => (cased === 'upper' ? t.toUpperCase() : cased === 'lower' ? t.toLowerCase() : t)));
    const widest = Math.max(...rows.map((r) => wide(r.join(' '), bold)));
    const size = Math.min(num(f['captions.size'], 0.078, 0.02, 0.2) * box.h, (box.w * 0.92) / widest); // a long line is made to fit, as in the video
    const how = f['captions.highlight'] === undefined || f['captions.highlight'] === 'auto' ? (f['captions.style'] === 'highlight' ? 'spoken' : 'none') : f['captions.highlight'];
    const foot = box.y + num(f['captions.position'], 0.879, 0.1, 0.98) * box.h;
    captions = {
      size, font: family(f['brand_values.font']), weight: bold ? 700 : 400, fill: colour(f['brand_values.text_color'], '#ffffff'), accent: colour(f['brand_values.accent_color'], '#ffd34d'),
      edge: colour(f['brand_values.outline_color'], '#101010'), edgeWidth: num(f['captions.outline'], 0.05, 0, 0.3) * size * 2, back: num(f['captions.box'], 0, 0, 1),
      lines: rows.map((r, i) => {
        const long = r.reduce((best, t, n) => (t.length > r[best].length ? n : best), 0);
        return { y: foot - (rows.length - 1 - i) * size * 1.2, w: wide(r.join(' '), bold) * size, words: r.map((text, n) => ({ text, lit: how !== 'none' && i === 0 && n === long })) };
      }),
    };
  }

  // a pause that is cut short makes many small pieces, one that stays few long ones; a longest shot ends them too
  const cuts: Drawing['cuts'] = []; const from = 6, to = WIDE - 6;
  if (f['cut.engine'] === 'none') cuts.push({ x: from, w: to - from });
  else {
    const every = Math.min(3.5 + num(f['cut.max_pause'], 0.9, 0.1, 1.9) * 20, 2 + num(f['cut.shot_max_s'], 60, 0.4, 120) * 4);
    for (let x = from, n = 0; x < to - 1; n++) { const long = Math.min(to - x, every * (0.7 + 0.6 * Math.abs(Math.sin(n * 2.3 + 1)))); cuts.push({ x, w: Math.max(0.8, long - 1.2) }); x += long; }
  }
  const tone = colour(f['brand_values.accent_color'], '#8a93a6');
  const paint = { light: mix(tone, '#4b5059', 0.24), dark: mix(tone, '#1d2025', 0.12), near: mix(tone, '#777d88', 0.26), far: mix(tone, '#3a3e46', 0.2), soft: mix(tone, '#7d838d', 0.4), back: '#101010' };
  return { box, captions, cuts, close: f['moves.style'] === 'energetic' ? 1.28 : f['moves.style'] === 'off' ? 1 : 1.1, paint, soft: f['bokeh.enabled'] === true };
}
