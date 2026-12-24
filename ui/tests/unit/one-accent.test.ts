import { readFileSync, readdirSync } from 'node:fs';
import { extname, join, relative, sep } from 'node:path';
import { describe, expect, it } from 'vitest';
import { GOLD, THEMES } from '../../src/lib/tokens';

// One design language: black, white, grey and one gold (docs/design/DESIGN.md 8.10). The gold is named in
// src/lib/tokens.ts and nowhere else; the two places with no build (the desktop start page and the Windows setup
// window) carry a copy, which is compared here. A file that types an accent colour in, the gold or one of the three
// colours it replaced, fails: use var(--c-you), or var(--c-focus) for a focus ring.

const hexOf = (rgb: number[]) => rgb.map((v) => v.toString(16).padStart(2, '0')).join('');
const rgbOf = (hex: string) => [0, 2, 4].map((i) => parseInt(hex.replace('#', '').slice(i, i + 2), 16));
/** The gold of both themes, and pink, violet and mint, which meant cut, built and you until 0.4.5. */
const ACCENTS = [GOLD, THEMES.light.you, THEMES.light.youText, '#ff3dcb', '#7b61ff', '#2ee6b6', '#0b8465'].map((c) => c.replace('#', '').toLowerCase());

export function accentFindings(source: string): string[] {
  const found: string[] = [];
  for (const m of source.matchAll(/(?:#|0x)([\da-f]{6})\b/gi)) if (ACCENTS.includes(m[1].toLowerCase())) found.push(m[0]);
  for (const m of source.matchAll(/rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/gi)) if (ACCENTS.includes(hexOf(m.slice(1, 4).map(Number)))) found.push(`${m[0]})`);
  return found;
}

const SOURCE = ['.svelte', '.css', '.ts', '.js', '.mjs', '.html', '.rs', '.json'];
function files(root: string): string[] {
  return readdirSync(root, { withFileTypes: true }).flatMap((entry) => {
    const path = join(root, entry.name);
    if (entry.isDirectory()) return ['node_modules', 'dist', 'target', 'gen', 'icons'].includes(entry.name) ? [] : files(path);
    return SOURCE.includes(extname(path)) ? [path] : [];
  });
}

const repo = join(process.cwd(), '..');
/** The copies, each checked against the tokens below. */
const COPIES = ['desktop/shell/boot.css', 'desktop/setup/src/canvas.rs'];

describe('one accent', () => {
  it('no file but the token file names an accent colour', () => {
    const found = [join(repo, 'ui/src'), join(repo, 'ui/mock'), join(repo, 'desktop')].flatMap(files).flatMap((path) => {
      const file = relative(repo, path).split(sep).join('/');
      if (file === 'ui/src/lib/tokens.ts' || COPIES.includes(file)) return [];
      return accentFindings(readFileSync(path, 'utf8')).map((colour) => `${file}: ${colour}`);
    });
    expect(found).toEqual([]);
  });

  it('the start page and the setup window carry the same gold, and none of the old colours', () => {
    const page = readFileSync(join(repo, COPIES[0]), 'utf8');
    expect([...page.matchAll(/--you: (#[\da-f]{6});/g)].map((m) => m[1])).toEqual([GOLD, THEMES.light.you, THEMES.light.you]);
    expect(accentFindings(page).map((c) => c.toLowerCase()).sort()).toEqual([THEMES.light.you, THEMES.light.you, GOLD].sort());
    const setup = readFileSync(join(repo, COPIES[1]), 'utf8');
    expect(accentFindings(setup)).toEqual([`0x${GOLD.slice(1)}`]);
    expect(setup).toMatch(new RegExp(`you: 0x${GOLD.slice(1)},`));
  });

  it('finds a hex, a Rust number and an rgb() of an accent, and leaves greys and the danger red alone', () => {
    expect(accentFindings('.a { color: #E3B341 } const C = 0x7b61ff; .b { background: rgb(46, 230, 182) } .c { color: rgb(255 61 203 / 0.5) }')).toHaveLength(4);
    expect(accentFindings(`.a { color: #ffffff; background: ${THEMES.dark.danger}; border-color: rgb(0 0 0 / 0.5) } .b { color: var(--c-you) }`)).toEqual([]);
    expect(rgbOf(GOLD)).toEqual([227, 179, 65]);
  });
});
