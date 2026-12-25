import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';

// A page that glides asks first: `behavior: 'smooth'` in a script goes past the stylesheet's rule for less motion.
it('every scroll that glides asks whether somebody wants less motion', () => {
  const files = readdirSync(join(process.cwd(), 'src'), { recursive: true, encoding: 'utf8' }).filter((f) => /\.(svelte|ts)$/.test(f));
  const lines = files.flatMap((f) => readFileSync(join(process.cwd(), 'src', f), 'utf8').split('\n').map((line) => ({ f, line })));
  const glides = lines.filter((x) => /behavior:.*['"]smooth['"]/.test(x.line));
  expect(glides.length).toBeGreaterThan(3);
  expect(glides.filter((x) => !x.line.includes("reducedMotion() ? 'auto' : 'smooth'")).map((x) => `${x.f}: ${x.line.trim()}`)).toEqual([]);
});
