import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { STEPS, stepDoing, stepInSentence, stepName } from '../../src/lib/stepNames';

const root = join(__dirname, '../../..');
const pipeline = readFileSync(join(root, 'src/rushes/pipeline.py'), 'utf8');
const stages = [...pipeline.match(/^STAGE_NAMES = \[([\s\S]*?)^\]/m)![1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);

describe('plain step names', () => {
  it('every step of the pipeline has a plain name and says what it does, and no other step is listed', () => {
    expect(stages.length).toBeGreaterThan(20);
    expect(Object.keys(STEPS)).toEqual(stages);
    for (const s of stages) {
      expect(STEPS[s].name, s).toMatch(/^[A-Z]/);
      expect(STEPS[s].doing, s).toMatch(/^[A-Z]/);
    }
    expect(new Set(stages.map(stepName)).size).toBe(stages.length);
  });

  it('the names are the ones in the glossary', () => {
    const glossary = readFileSync(join(root, 'docs/design/GLOSSARY.md'), 'utf8').split('### Step names on screen')[1].split('\n## ')[0];
    const rows = [...glossary.matchAll(/^\| ([^|]+?) \| `([a-z_]+)` \|/gm)].map((m) => [m[2], m[1]]);
    expect(rows).toEqual(stages.map((s) => [s, stepName(s)]));
  });

  it('reads inside a sentence', () => {
    expect(stepInSentence('matte')).toBe('the person cut-out');
    expect(stepInSentence('broll')).toBe('the B-roll');
    expect(stepDoing('render')).toBe('Rendering the video');
  });

  it('a step this studio does not know yet is still readable', () => {
    expect(stepName('eye_contact')).toBe('Eye contact');
    expect(stepName('Matting')).toBe('Matting');
    expect(stepName('constructor')).toBe('Constructor');
  });

  // A page that prints the server's own word would show `matte` again.
  it('no page prints a step as the server calls it', () => {
    const raw = /(?<![=\w])\{(?:notice\.stage|focus\.name|st\.name|r\.stage|unplaced\[0\]\.name|j\.what|baStage|rerunFrom|row\.stage|d\.stage)\}/;
    for (const dir of ['src/components', 'src/views'])
      for (const f of readdirSync(join(__dirname, '../..', dir)).filter((x) => x.endsWith('.svelte')))
        expect(readFileSync(join(__dirname, '../..', dir, f), 'utf8').match(raw)?.[0], f).toBeUndefined();
  });
});
