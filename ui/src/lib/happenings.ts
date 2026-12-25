// What changed between two looks at the runs and the paired devices, as notices. Pure.
import type { NoticeInput } from './noticeModel';
import { shortPaths } from './traceback';
import { waitsForBoard, waitsForSignoff } from './runState';
import type { PairedWorker, Run } from './types';
import { checkVerdict, type Verdict } from './verdict';

export interface RunNews { run: Run; kind: 'done' | 'failed' | 'answer' }

interface Ended { failed_checks?: unknown[]; master?: string | null; stages?: Record<string, string> }
const dataOf = (run: Run): Ended | null => (run.envelope?.data as Ended | null | undefined) ?? null;

/** The run stopped because it waits for a sign-off or for the storyboard (the same rule as runState.ts). */
export function needsAnswer(run: Run): 'signoff' | 'storyboard' | null {
  const e = run.envelope?.error ?? null;
  if (!e) return run.exit_code === 6 ? 'storyboard' : null; // the exit code of its own, when nothing else came through
  if (waitsForBoard(e as { title?: string })) return 'storyboard';
  // a step that failed waits for nobody, whatever its message is about: a final check compares with the storyboard too
  const was = e.stage ? dataOf(run)?.stages?.[e.stage] : undefined;
  if (e.stage === 'qa' || (was && was !== 'held')) return null;
  if (waitsForSignoff(e)) return 'signoff';
  return e.kind === 'gate_failed' && /storyboard/i.test(e.message) ? 'storyboard' : null;
}

/** What the final check said, when that is why the run failed. Other steps check their work too: then no video was made. */
function failedChecks(run: Run): Verdict | null {
  const data = dataOf(run);
  return run.envelope?.error?.stage === 'qa' && data?.failed_checks?.length ? checkVerdict({ failed: data.failed_checks.length, made: !!data.master }) : null;
}

/** How a run ended, beyond its state: what it waits for from a person, or what the final check said. */
export function endKind(run: Run): { waits: 'signoff' | 'storyboard' | null; checks: Verdict | null } {
  if (run.state === 'done' || run.state === 'cancelled') return { waits: null, checks: null };
  const waits = needsAnswer(run) ?? (run.state === 'waiting' ? 'signoff' : null);
  return { waits, checks: waits ? null : failedChecks(run) };
}

/** Why a job that is over gave nothing, for a page beside the run's own: one plain sentence, never what a program said
 * to itself (an internal error's message is a whole traceback). */
export function whyEnded(run: Run): string {
  if (needsAnswer(run) === 'storyboard') return 'The project waits for its storyboard. Look at it and approve it, then try again.';
  if (needsAnswer(run) === 'signoff' || run.state === 'waiting') return 'The project waits for you. Look at it first, then try again.';
  if (run.state === 'cancelled') return 'It was stopped before the end.';
  const e = run.envelope?.error;
  if (!e || e.kind === 'internal' || !e.message || /Traceback \(most recent|^\s*File "/m.test(e.message)) return 'Something in Rushes went wrong. Try again; if it happens again, restart Rushes.';
  return shortPaths(e.message.split('\n')[0]);
}

/** Runs that were going at the last look and ended since. A cancelled one is no news: somebody did that. */
export function endedSince(before: Run[], now: Run[]): RunNews[] {
  const going = new Set(before.filter((r) => r.state === 'running' || r.state === 'paused').map((r) => r.run_id));
  return now.filter((r) => going.has(r.run_id) && ['done', 'waiting', 'failed'].includes(r.state) && !r.argv?.includes('draft'))
    .map((run) => ({ run, kind: run.state === 'done' ? 'done' : run.state === 'waiting' || needsAnswer(run) ? 'answer' : 'failed' }));
}

export function runNotice(n: RunNews, name: string, open: (view: 'review' | 'run' | 'outputs' | 'storyboard') => void): NoticeInput {
  const base = { key: `run:${n.run.run_id}`, topic: 'runs' as const };
  const later = { label: 'Later', run: () => undefined };
  if (n.kind === 'done') return { ...base, tone: 'ok', text: `${name} is finished.`, main: { label: 'Watch', run: () => open('outputs') } };
  if (n.kind === 'answer') {
    const board = needsAnswer(n.run) === 'storyboard';
    const none = /no storyboard yet/i.test(n.run.envelope?.error?.message ?? '');
    return { ...base, weight: 'card', title: `${name} waits for you`, text: none ? 'It has no storyboard yet. Make one and approve it, then the edit goes on.' : board ? 'Look at the storyboard and approve it, then the edit goes on.' : 'Look at the edit and sign it off, then it goes on.', main: { label: board ? 'Open the storyboard' : 'Review', run: () => open(board ? 'storyboard' : 'review') }, later };
  }
  const checks = failedChecks(n.run);
  if (checks) return { ...base, weight: 'card', tone: 'error', title: name, text: `${checks.text}. The project says what they found.`, main: { label: 'See the checks', run: () => open('run') }, later };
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
