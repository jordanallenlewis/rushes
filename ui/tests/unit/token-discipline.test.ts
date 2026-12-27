import { readFileSync, readdirSync } from 'node:fs';
import { extname, join, relative, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

// Token discipline: a component's style never carries a raw corner radius, a raw font size or a raw colour. They come
// from the tokens (src/lib/tokens.ts), so a screen cannot drift to a fifth radius or an eighth type size. Raw
// colours are checked, with their few exceptions, by token-meaning.test.ts.

/** The exceptions, each with its reason. `file` is relative to src/, `value` is the declaration's value. */
const ALLOWED: { file: string; property: 'font-size' | 'border-radius'; value: string; why: string }[] = [
];

const RADIUS_OK = /^(?:0|50%|inherit|var\(--r-(?:xs|sm|md|lg)\))$/;
const SIZE_OK = /^(?:inherit|var\(--fs-(?:micro|sm|md|lg|xl|2xl|3xl)\))$/;

export function disciplineFindings(source: string, extension = '.svelte'): { property: string; value: string }[] {
  const css = extension === '.css' ? [source] : [...source.matchAll(/<style(?:\s[^>]*)?>([\s\S]*?)<\/style>/g)].map((m) => m[1]);
  const inline = extension === '.css' ? [] : [...source.matchAll(/style="([^"]*)"/g)].map((m) => m[1]);
  const out: { property: string; value: string }[] = [];
  for (const text of [...css, ...inline]) {
    const clean = text.replace(/\/\*[\s\S]*?\*\//g, '');
    for (const m of clean.matchAll(/(?:^|[;{\s])(border(?:-(?:top|bottom)-(?:left|right))?-radius|font-size)\s*:\s*([^;}]+)/g)) {
      const property = m[1].startsWith('border') ? 'border-radius' : 'font-size';
      const value = m[2].trim().replace(/\s*!important$/, '');
      const parts = property === 'border-radius' ? value.split(/[\s/]+/) : [value];
      if (!parts.every((p) => (property === 'border-radius' ? RADIUS_OK : SIZE_OK).test(p))) out.push({ property, value });
    }
    // the `font` shorthand carries a size too
    for (const m of clean.matchAll(/(?:^|[;{\s])font\s*:\s*([^;}]+)/g)) {
      const value = m[1].trim();
      if (value !== 'inherit' && !/var\(--fs-(?:micro|sm|md|lg|xl|2xl|3xl)\)/.test(value)) out.push({ property: 'font-size', value });
    }
  }
  return out;
}

function sourceFiles(root: string): string[] {
  return readdirSync(root, { withFileTypes: true }).flatMap((entry) => {
    const path = join(root, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return ['.svelte', '.css'].includes(extname(path)) ? [path] : [];
  });
}

describe('token discipline', () => {
  const root = join(process.cwd(), 'src');
  const found = sourceFiles(root).flatMap((path) =>
    disciplineFindings(readFileSync(path, 'utf8'), extname(path)).map((f) => ({ file: relative(root, path).split(sep).join('/'), ...f })),
  );
  const allowed = (f: (typeof found)[number]) => ALLOWED.some((a) => a.file === f.file && a.property === f.property && a.value === f.value);

  it('uses the shared player controls, range appearance and disclosure arrow', () => {
    for (const file of sourceFiles(root).filter(path => path.endsWith('.svelte'))) {
      const source = readFileSync(file, 'utf8');
      expect(source, relative(root, file)).not.toMatch(/<video\b[^>]*\scontrols\b|::-(?:webkit-slider|moz-range)-(?:thumb|track)|[▾▸]/);
    }
  });

  it('no raw radius or font size in any component or stylesheet', () => {
    expect(found.filter((f) => !allowed(f)).map((f) => `${f.file}: ${f.property}: ${f.value}`)).toEqual([]);
  });

  it('every listed exception is still in use, and says why', () => {
    for (const a of ALLOWED) {
      expect(a.why.length).toBeGreaterThan(20);
      expect(found.some((f) => f.file === a.file && f.property === a.property && f.value === a.value), `${a.file}: ${a.property}: ${a.value}`).toBe(true);
    }
  });

  it('reports a raw radius, a raw size and a font shorthand with a size; accepts tokens, 0 and 50%', () => {
    expect(disciplineFindings('<style>.a { border-radius: 6px } .b { font-size: 14px } .c { font: 600 12px/1 x }</style>')).toHaveLength(3);
    expect(disciplineFindings('<style>.a { border-radius: var(--r-sm) 0 0 var(--r-sm) } .b { font-size: var(--fs-md); border-radius: 50% } .c { font: 500 var(--fs-sm) / 1 x }</style>')).toEqual([]);
    expect(disciplineFindings('<p style="font-size: 13px"></p>')).toHaveLength(1);
  });
});
