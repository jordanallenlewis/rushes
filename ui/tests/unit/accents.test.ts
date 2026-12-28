import { readFileSync, readdirSync } from 'node:fs';
import { extname, join, relative, sep } from 'node:path';
import { describe, expect, it } from 'vitest';
import { HERE, HERE_ON_LIGHT, THEMES, YOU, YOU_ON_LIGHT } from '../../src/lib/tokens';

// Gold and blue live in tokens.ts. Check the desktop copies below and catch retired colours too.
const hexOf = (rgb: number[]) => rgb.map((v) => v.toString(16).padStart(2, '0')).join('');
const retired = ['#4dff4d', '#0a7a1f', '#ff3dcb', '#7b61ff', '#2ee6b6', '#0b8465', '#e3b341', '#a67c00', '#8e6400'];
const ACCENTS = [HERE, HERE_ON_LIGHT, YOU, YOU_ON_LIGHT, ...retired].map((c) => c.slice(1).toLowerCase());

export function accentFindings(source: string): string[] {
  const found: string[] = [];
  for (const m of source.matchAll(/(?:#|0x)([\da-f]{6})(?:[\da-f]{2})?\b/gi)) if (ACCENTS.includes(m[1].toLowerCase())) found.push(m[0]);
  for (const m of source.matchAll(/rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/gi)) if (ACCENTS.includes(hexOf(m.slice(1, 4).map(Number)))) found.push(`${m[0]})`);
  return found;
}

const SOURCE = ['.svelte', '.css', '.ts', '.js', '.mjs', '.html', '.rs', '.json', '.svg'];
function files(root: string): string[] {
  return readdirSync(root, { withFileTypes: true }).flatMap((entry) => {
    const path = join(root, entry.name);
    if (entry.isDirectory()) return ['node_modules', 'dist', 'target', 'gen', 'icons'].includes(entry.name) ? [] : files(path);
    return SOURCE.includes(extname(path)) ? [path] : [];
  });
}

const repo = join(process.cwd(), '..');
const page = 'desktop/shell/boot.css';
const setup = 'desktop/setup/src/canvas.rs';
const dmg = 'desktop/dmg/background.svg';
const read = (file: string) => readFileSync(join(repo, file), 'utf8');

describe('gold for position and blue for choices', () => {
  it('only the tokens and checked desktop copies name accent colours', () => {
    const paths = ['ui/src', 'ui/mock', 'ui/public', 'ui/tests/e2e', 'desktop'].flatMap((root) => files(join(repo, root)));
    const found = [...paths, join(repo, 'ui/index.html')].flatMap((path) => {
      const file = relative(repo, path).split(sep).join('/');
      if (['ui/src/lib/tokens.ts', page, setup, dmg].includes(file)) return [];
      return accentFindings(read(file)).map((colour) => `${file}: ${colour}`);
    });
    expect(found).toEqual([]);
    expect(accentFindings(read('ui/src/lib/tokens.ts')).sort()).toEqual([HERE, HERE_ON_LIGHT, YOU, YOU_ON_LIGHT].sort());
  });

  it('the desktop copies match the studio tokens and contain no other accents', () => {
    const css = read(page);
    expect([...css.matchAll(/--you: (#[\da-f]{6});/g)].map((m) => m[1])).toEqual([YOU, YOU_ON_LIGHT, YOU_ON_LIGHT]);
    expect(accentFindings(css)).toEqual([YOU, YOU_ON_LIGHT, YOU_ON_LIGHT]);
    const canvas = read(setup);
    const gold = HERE.replace('#', '0x');
    const blue = YOU.replace('#', '0x');
    expect(canvas).toContain(`here: ${gold},`);
    expect(canvas).toContain(`you: ${blue},`);
    expect(accentFindings(canvas).sort()).toEqual([gold, blue].sort());
    expect(accentFindings(read(dmg))).toEqual([HERE]);
  });

  it('finds current and retired accents in hex, Rust and RGB but allows greys and danger red', () => {
    expect(accentFindings(retired.join(' '))).toEqual(retired);
    expect(accentFindings('#6CC5FF #ffc30080 0x4dff4d rgb(10, 122, 31) rgba(46, 230, 182, 0.5) rgb(255 195 0 / 0.5)')).toHaveLength(6);
    expect(accentFindings(`.a { color: #ffffff; background: ${THEMES.dark.danger}; border-color: rgb(0 0 0 / 0.5) } .b { color: var(--c-you) }`)).toEqual([]);
  });
});
