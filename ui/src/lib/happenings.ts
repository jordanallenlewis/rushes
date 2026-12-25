// What changed between two looks at the runs and the paired devices, as notices. Pure.
import type { NoticeInput } from './noticeModel';
import type { PairedWorker, Run } from './types';

export interface RunNews { run: Run; kind: 'done' | 'failed' | 'answer' }

const BOARD_FIRST = 'The storyboard comes first';
/** The run stopped because it waits for a sign-off or for the storyboard (the same rule as runState.ts). */
export function needsAnswer(run: Run): 'signoff' | 'storyboard' | null {
  const asks = (run.envelope?.data as { waits_for?: string } | null | undefined)?.waits_for;
  if (asks) return asks === 'storyboard' ? 'storyboard' : 'signoff';
  const e = run.envelope?.error ?? null; // a run of an older server
  if (!e) return null;
  if (e.kind === 'signoff' || (e.kind === 'gate_failed' && /review\.signoff|sign[- ]off/i.test(e.message))) return 'signoff';
  if (e.kind === 'gate_failed' && ((e as { title?: string }).title === BOARD_FIRST || /storyboard/i.test(e.message))) return 'storyboard';
  return null;
}

/** Runs that were going at the last look and ended since. A cancelled one is no news: somebody did that. */
export function endedSince(before: Run[], now: Run[]): RunNews[] {
  const going = new Set(before.filter((r) => r.state === 'running' || r.state === 'paused').map((r) => r.run_id));
  return now.filter((r) => going.has(r.run_id) && (r.state === 'done' || r.state === 'failed' || r.state === 'waiting') && !r.argv?.includes('draft'))
    .map((run) => ({ run, kind: run.state === 'done' ? 'done' : needsAnswer(run) ? 'answer' : 'failed' }));
}

export function runNotice(n: RunNews, name: string, open: (view: 'review' | 'run' | 'outputs' | 'storyboard') => void): NoticeInput {
  const base = { key: `run:${n.run.run_id}`, topic: 'runs' as const };
  const later = { label: 'Later', run: () => undefined };
  if (n.kind === 'done') return { ...base, tone: 'ok', text: `${name} is finished.`, main: { label: 'Watch', run: () => open('outputs') } };
  if (n.kind === 'answer') {
    const board = needsAnswer(n.run) === 'storyboard';
    return { ...base, weight: 'card', title: `${name} waits for you`, text: board ? 'Look at the storyboard and approve it, then the edit goes on.' : 'Look at the edit and sign it off, then it goes on.', main: { label: board ? 'Open the storyboard' : 'Review', run: () => open(board ? 'storyboard' : 'review') }, later };
  }
  return { ...base, weight: 'card', tone: 'error', title: `${name} stopped`, text: 'What was finished is kept. The project says what went wrong and how to go on.', main: { label: 'See why', run: () => open('run') }, later };
}

/** Whether a device answers, seen over several looks: one missed answer is no news. */
export type Seen = Record<string, { there: boolean; missed: number }>;
export function devicesSince(seen: Seen, rows: Pick<PairedWorker, 'id' | 'name' | 'state'>[]): { seen: Seen; came: string[]; went: string[] } {
  const next: Seen = {}; const came: string[] = []; const went: string[] = [];
  for (const w of rows) {
    const there = w.state === 'ok' || w.state === 'busy';
    const was = seen[w.id];
    if (!was) next[w.id] = { there, missed: 0 };
    else if (there) { next[w.id] = { there: true, missed: 0 }; if (!was.there) came.push(w.name); }
    else if (was.there && w.state === 'missing' && !was.missed) next[w.id] = { there: true, missed: 1 };
    else { next[w.id] = { there: false, missed: 0 }; if (was.there && w.state === 'missing') went.push(w.name); }
  }
  return { seen: next, came, went };
}
