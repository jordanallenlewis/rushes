import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { changed, moveAt, type LiveMove, type LivePlan } from '../../src/lib/livePlan';
import { frameMs, onFrame, type Letters } from '../../src/lib/letters';
import type { Change } from '../../src/lib/changes';
import type { ReviewPack } from '../../src/lib/types';
import { litSteps, pairWords, textLeft, wordSteps } from '../../src/lib/captionRules';

// Edits a person changed round after round, as the steps made them (tests/player_cases.py): the player lays the change on
// what it has and must show, frame for frame, what the step then makes; or say that the update still changes it.
const file = process.env.RUSHES_PLAYER_CASES ?? join(process.cwd(), '../tests/fixtures/player_rules.json');
const all = JSON.parse(readFileSync(file, 'utf8'));
const kept = !process.env.RUSHES_PLAYER_CASES;
const FPS = 30;

type Asked = { id: string; rev: string; action: 'change' | 'reject' } & Record<string, unknown>;
const asChange = ({ id, rev, action, ...fb }: Asked): Change => (action === 'reject' ? { id, rev, action, label: id } : { id, rev, fb, label: id });
const base = {
  state: 'ready', rev: 'r', width: 1920, height: 1080, fps: [FPS, 1], fit: 'pad', source_size: [1920, 1080], sources: {}, colour: {}, shades: [], moves: [], dissolves: [], layers: [], captions: null,
  sound: { mix: null, voice: null, offset: 0, stamp: '' }, fade_in: 0, fade_out: 0, intro: null, pip: null, stamps: {}, ready: {}, stand_ins: [], making: 0,
};
const none = { captions: [], cuts: [], removed: [], graphics: [], overlays: [], broll: [], cards: [], layout: [], moves: [], sound: [] };

interface CaptionRound { before: { runtime: number; captions: object[]; cuts: { f0: number; f1: number; src0: number; src1: number }[]; removed: object[]; letters: Letters }; asked: Asked[]; frames: number; after: unknown[][] }
type Seen = [number, number, string, number, number, number, number];
export function onScreen(letters: Letters, frames: number): Seen[] {
  const out: Seen[] = [];
  const lit = letters.lay!.look.lit?.toLowerCase();
  for (let f = 0; f < frames; f++) {
    const e = letters.events.filter((x) => x.layer === 1 && onFrame(x, frameMs(f, FPS))).at(-1);
    if (!e) continue;
    const head = e.spans[0].tags!;
    const words = e.spans.filter((s) => s.text.trim() && s.text !== '\\N');
    const [x, y] = head.move ? [head.move[2], head.move[3]] : head.pos!;
    const now = [e.spans.map((s) => s.text).join('').replace(/\\N/g, ' / '), lit ? words.findIndex((s) => s.tags?.fill?.toLowerCase() === lit) : -1, x, y, head.t ? 100 : (head.fscx ?? 100)] as const;
    const last = out.at(-1);
    if (last && last[1] === f && now.every((v, i) => v === last[i + 2])) last[1] = f + 1;
    else out.push([f, f + 1, ...now]);
  }
  return out;
}
function captionPlan(b: CaptionRound['before']): [LivePlan, ReviewPack] {
  const pieces = b.cuts.map((c) => ({ at: c.f0, frames: c.f1 - c.f0, start: Math.round(c.src0 * FPS), src0: c.src0, src1: c.src1, runs: [[0, Math.round(c.src0 * FPS), c.f1 - c.f0, false]] }));
  return [
    { ...base, pieces, frames: pieces.at(-1)!.at + pieces.at(-1)!.frames, captions: b.letters } as unknown as LivePlan,
    { ...none, runtime: b.runtime, out_fps: FPS, captions: b.captions, cuts: b.cuts, removed: b.removed } as unknown as ReviewPack,
  ];
}
/** Stretches that differ by more than nothing: [frame, what the player shows, what the video has]. */
function differs(a: Seen[], b: Seen[], frames: number): string[] {
  const at = (list: Seen[]) => { const row: string[] = new Array(frames).fill(''); for (const [f, t, ...x] of list) row.fill(JSON.stringify(x), f, Math.min(t, frames)); return row; };
  const [p, q] = [at(a), at(b)];
  // the letters are measured one by one here, and as one line there: a percent or two apart
  const alike = (x: string, y: string) => { if (x === y) return true; if (!x || !y) return false; const [u, v] = [JSON.parse(x), JSON.parse(y)]; return JSON.stringify(u.slice(0, -1)) === JSON.stringify(v.slice(0, -1)) && Math.abs(u.at(-1) - v.at(-1)) <= 2; };
  const out: string[] = [];
  for (let f = 0; f < frames; f++) if (!alike(p[f], q[f]) && (!f || p[f - 1] !== p[f] || q[f - 1] !== q[f])) out.push(`${f}: ${p[f]} | ${q[f]}`);
  return out;
}

interface CameraRound { before: { frames: number; pieces: [number, number, number, number, number, number][]; moves: LiveMove[]; camera: LivePlan['camera']; review: object[] }; asked: Asked[]; after: LiveMove[] }
function cameraPlan(b: CameraRound['before']): [LivePlan, ReviewPack] {
  const pieces = b.pieces.map(([a, z, src0, src1]) => ({ at: a, frames: z - a, start: Math.round(src0 * FPS), src0, src1, runs: [[0, Math.round(src0 * FPS), z - a, false]] }));
  const cuts = b.pieces.map(([a, z, src0, src1, out0, out1], k) => ({ id: `cut:${k}`, f0: a, f1: z, src0, src1, out0, out1 }));
  return [
    { ...base, pieces, frames: b.frames, moves: b.moves, camera: b.camera } as unknown as LivePlan,
    { ...none, runtime: b.frames / FPS, out_fps: FPS, cuts, moves: b.review } as unknown as ReviewPack,
  ];
}

const tally: Record<string, { rounds: number[]; said: number[]; wrong: string[] }> = {};
const note = (kind: string, n: number, said: boolean, wrong: string | null) => {
  const t = (tally[kind] ??= { rounds: [], said: [], wrong: [] });
  t.rounds[n] = (t.rounds[n] ?? 0) + 1;
  if (said) t.said[n] = (t.said[n] ?? 0) + 1;
  if (wrong) t.wrong.push(wrong);
};
const report = (kind: string) => {
  const t = tally[kind] ?? { rounds: [], said: [], wrong: [] };
  if (process.env.RUSHES_PLAYER_CASES) console.log(kind, 'rounds', t.rounds, 'said so', t.said, 'silent mismatches', t.wrong.length);
  expect(t.wrong.slice(0, 6).join('\n\n')).toBe('');
};

describe('the player shows what the step then makes, over several rounds of changes', () => {
  for (const kind of ['captions', 'cuts', 'back'] as const)
    it(`for ${{ captions: 'captions', cuts: 'captions on a cut that changes too', back: 'a sentence that is brought back' }[kind]}`, () => {
      for (const c of (all[kind] ?? []) as { name: string; rounds: CaptionRound[] }[])
        c.rounds.forEach((r, n) => {
          const [plan, pack] = captionPlan(r.before);
          const now = changed(plan, pack, r.asked.map(asChange), {});
          const bad = differs(onScreen(now.captions!, now.frames), r.after as Seen[], Math.max(now.frames, r.frames));
          const said = !!now.later?.length;
          if (kind === 'back') expect(now.later, c.name).toBeUndefined(); // a whole sentence: nothing is left to the update
          // the kept cases have to be right to the frame, but where the update breaks a sentence into captions anew
          const free = said && (!kept || now.later!.some((x) => x.startsWith('The captions around this change')));
          note(kind, n, said, bad.length && !free ? `${c.name} round ${n + 1} ${JSON.stringify(r.asked)}\n${bad.slice(0, 4).join('\n')}` : null);
        });
      report(kind);
    });
  it('and with nothing asked it is the plan itself', () => {
    for (const c of [...(all.captions ?? []), ...(all.cuts ?? [])] as { name: string; rounds: CaptionRound[] }[])
      for (const r of c.rounds) {
        const [plan, pack] = captionPlan(r.before);
        expect(changed(plan, pack, [], {}).captions).toBe(plan.captions);
      }
  });
  it('for the camera', () => {
    for (const c of (all.camera ?? []) as { name: string; rounds: CameraRound[] }[])
      c.rounds.forEach((r, n) => {
        const [plan, pack] = cameraPlan(r.before);
        const now = changed(plan, pack, r.asked.map(asChange), {});
        const bad: string[] = [];
        for (let f = 0; f < plan.frames && bad.length < 3; f++) {
          const [a, b] = [moveAt(now.moves, f), moveAt(r.after, f)];
          if (a.some((v, i) => Math.abs(v - b[i]) > 2e-4)) bad.push(`${f}: ${a.map((v) => v.toFixed(4))} | ${b.map((v) => v.toFixed(4))}`);
        }
        const said = !!now.later?.length;
        // the kept cases have to be right to the frame, also where a sentence says that more can come
        note('camera', n, said, bad.length && (!said || kept) ? `${c.name} round ${n + 1} ${JSON.stringify(r.asked)}\n${bad.join('\n')}` : null);
      });
    report('camera');
  });
  it('and holds the view of the join through a part that came back there', () => {
    for (const v of (all.views ?? []) as { before: CameraRound['before']; removed: { id: string; src0: number; src1: number }; at: number; frames: number; view: number[] }[]) {
      const [plan, pack] = cameraPlan(v.before);
      const now = changed(plan, { ...pack, removed: [v.removed] } as unknown as ReviewPack, [], { [v.removed.id]: { action: 'reject' } });
      expect(now.frames - plan.frames).toBe(v.frames);
      for (let f = v.at; f < v.at + v.frames; f++) moveAt(now.moves, f).forEach((x, i) => expect(x).toBeCloseTo(v.view[i], 4));
    }
  });
  it('and gives a part that came back the colours of its own scene', () => {
    type Span = [number, number, number[]];
    const frames = (spans: Span[], n: number) => { const row: string[] = new Array(n).fill(''); for (const [a, b, c] of spans) row.fill(JSON.stringify(c), a, b); return row; };
    for (const v of (all.shades ?? []) as { offset: number; pieces: number[][]; removed: [number, number]; shades: Span[]; scenes: { colours: number[][]; spans: [number, number, number][] }; after: Span[] }[]) {
      const [plan, pack] = cameraPlan({ frames: v.pieces.at(-1)![1], pieces: v.pieces.map((p) => [...p, p[0] / FPS, p[1] / FPS]) as never, moves: [], camera: null, review: [] });
      for (const p of plan.pieces) p.start = Math.round((p.src0 + v.offset) * FPS);
      const removed = { id: 'removed:aaaaaaaaaa', rev: '1', src0: v.removed[0], src1: v.removed[1] };
      const now = changed({ ...plan, shades: v.shades, scenes: v.scenes } as never, { ...pack, removed: [removed] } as unknown as ReviewPack, [], { [removed.id]: { action: 'reject' } });
      expect(frames(now.shades as unknown as Span[], now.frames), `${v.removed} at ${v.offset}`).toEqual(frames(v.after, now.frames));
    }
  });
  it('and pairs the words of a text, and lights them, as the step does', () => {
    for (const w of (all.words ?? []) as { text: string; old: string[]; gone: number[]; pairs: (number | null)[]; left: string }[]) {
      expect(pairWords(w.text.split(/\s+/).filter(Boolean), w.old), w.text).toEqual(w.pairs);
      expect(textLeft(w.text, w.old, new Set(w.gone)), w.text).toBe(w.left);
    }
    for (const l of (all.lit ?? []) as { said: [number, number][]; on: [number, number]; moved: boolean; steps: number[][]; tied: [number, number][]; words: number[][] }[]) {
      const got = litSteps(l.said, ...l.on, l.moved);
      expect([got.steps, [...got.tied].sort((a, b) => a[0] - b[0])]).toEqual([l.steps, l.tied]);
      expect(wordSteps(l.said, ...l.on)).toEqual(l.words);
    }
  });
});
