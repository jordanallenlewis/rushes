import { readFileSync, readdirSync } from 'node:fs';
import { extname, join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

type Rule = { selector: string; declarations: string };

const statusClasses = {
  success: new Set(['ok', 'done', 'pass', 'success', 'signed']),
  danger: new Set(['bad', 'fail', 'failed', 'err', 'error', 'danger']),
  warning: new Set(['warn', 'warning', 'stale', 'unsure']),
} as const;
// Running and "needs you" are neutral: there is no blue and no purple. Their selectors may use no status colour.
const neutralClasses = new Set(['running', 'live', 'active', 'needs', 'waiting']);
const statusNames = Object.keys(statusClasses) as (keyof typeof statusClasses)[];
const retired = /--c-(?:ok|warn|bad|source|words|safety|picture|gate|derived|running|info)(?:-tint)?\b/g;
const dynamicLayer = /var\(\s*--c-\{[^}]+\}\s*\)/g;
const colourLiteral = /#[\da-fA-F]{3,8}\b|(?:rgb|hsl)a?\([^)]*\)/g;

function rulesFrom(css: string): Rule[] {
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const rules: Rule[] = [];
  let start = 0;
  while (start < clean.length) {
    const open = clean.indexOf('{', start);
    if (open < 0) break;
    let depth = 1;
    let close = open + 1;
    while (close < clean.length && depth) {
      if (clean[close] === '{') depth++;
      else if (clean[close] === '}') depth--;
      close++;
    }
    const selector = clean.slice(start, open).trim();
    const body = clean.slice(open + 1, close - 1);
    if (selector.startsWith('@')) rules.push(...rulesFrom(body));
    else if (selector && !body.includes('{')) rules.push({ selector, declarations: body });
    start = close;
  }
  return rules;
}

function styleText(source: string, extension: string): string[] {
  if (extension === '.css') return [source];
  return [...source.matchAll(/<style(?:\s[^>]*)?>([\s\S]*?)<\/style>/g)].map((match) => match[1]);
}

function literalAllowed(selector: string, declarations: string, literal: string): boolean {
  // Alpha black/white is reserved for scrims and shadows.
  const functional = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,[^)]*)?\)/i.exec(literal);
  if (functional) {
    const channels = functional.slice(1, 4).map(Number);
    const black = channels.every((value) => value === 0);
    const white = channels.every((value) => value === 255);
    const shadow = /(?:box|text)-shadow\s*:/.test(declarations);
    const scrim = black && /\.(?:scrim|tag|[\w-]*chip)|\.zoomer\s+\.btn/.test(selector);
    const overlayText = white && selector.includes('.cap ');
    return shadow || scrim || overlayText;
  }
  // Opaque white is limited to destructive-button text and text drawn over video.
  if (/^#(?:fff|ffffff)$/i.test(literal)) {
    return (
      (selector.includes('.btn.danger') && declarations.includes('var(--c-danger-fill)')) ||
      selector.includes('.cap ') ||
      selector.includes('.tag')
    );
  }
  return false;
}

export function tokenMeaningFindings(source: string, extension = '.svelte'): string[] {
  const findings: string[] = [];
  for (const match of source.matchAll(retired)) findings.push(`retired token ${match[0]}`);
  for (const match of source.matchAll(dynamicLayer)) findings.push(`dynamic colour ${match[0]}`);

  for (const css of styleText(source, extension)) {
    for (const { selector, declarations } of rulesFrom(css)) {
      for (const literal of declarations.match(colourLiteral) ?? []) {
        if (!literalAllowed(selector, declarations, literal)) findings.push(`${selector}: hard-coded colour ${literal}`);
      }

      const classes = new Set([...selector.matchAll(/\.([\w-]+)/g)].map((match) => match[1].toLowerCase()));
      const meanings = statusNames.filter((name) => [...statusClasses[name]].some((word) => classes.has(word)));
      if (/--c-danger-fill\b/.test(declarations) && !selector.includes('.confirm') && !selector.includes('.btn.danger')) {
        findings.push(`${selector}: danger fill outside a confirmation action`);
      }
      const used = [...declarations.matchAll(/--c-(success|warning|danger)(?:-tint)?\b/g)].map(
        (match) => match[1] as keyof typeof statusClasses,
      );
      // `.x.running.failed` is a failure that happened while running: only a selector that is neutral alone is checked
      if (!meanings.length && [...neutralClasses].some((word) => classes.has(word))) {
        for (const token of used) findings.push(`${selector}: neutral state uses --c-${token}`);
      }
      if (!meanings.length) continue;

      for (const meaning of meanings) {
        for (const token of used) {
          if (token !== meaning) findings.push(`${selector}: ${meaning} selector uses --c-${token}`);
        }
      }
      if (/--c-accent(?:-text)?\b/.test(declarations)) findings.push(`${selector}: status selector uses accent`);
    }
  }
  return findings;
}

function sourceFiles(root: string): string[] {
  return readdirSync(root, { withFileTypes: true }).flatMap((entry) => {
    const path = join(root, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return ['.svelte', '.css'].includes(extname(path)) ? [path] : [];
  });
}

describe('semantic colour usage', () => {
  it('keeps component colour meanings consistent', () => {
    const root = join(process.cwd(), 'src');
    const findings = sourceFiles(root).flatMap((path) =>
      tokenMeaningFindings(readFileSync(path, 'utf8'), extname(path)).map((finding) => `${relative(root, path)}: ${finding}`),
    );
    expect(findings).toEqual([]);
  });

  it('accepts matching semantic tokens and neutral styling', () => {
    expect(tokenMeaningFindings('<style>.done { color: var(--c-success) } .device { color: var(--c-muted) }</style>')).toEqual([]);
  });

  it('reports retired, dynamic, literal and mismatched colours', () => {
    const findings = tokenMeaningFindings(`
      <div style="color:var(--c-{layer})"></div>
      <style>
        .done { color: var(--c-danger); background: #123456 }
        .signed { color: var(--c-accent) }
        .running { color: var(--c-warning) }
        .thing { color: var(--c-ok) }
        .old { color: var(--c-running); background: var(--c-info-tint) }
      </style>
    `);
    expect(findings).toEqual(expect.arrayContaining([
      expect.stringContaining('retired token'),
      expect.stringContaining('dynamic colour'),
      expect.stringContaining('hard-coded colour'),
      expect.stringContaining('success selector uses --c-danger'),
      expect.stringContaining('status selector uses accent'),
      expect.stringContaining('neutral state uses --c-warning'),
      expect.stringContaining('retired token --c-running'),
      expect.stringContaining('retired token --c-info-tint'),
    ]));
  });
});
