// What changed between two looks at the runs and the paired devices, as notices. Pure.
import type { NoticeInput } from './noticeModel';
import type { PairedWorker, Run, Sharing, WaitsFor } from './types';

export interface RunNews { run: Run; kind: 'done' | 'failed' | 'answer' }

const BOARD_FIRST = 'The storyboard comes first';
/** The run stopped because it waits for a sign-off or for the storyboard (the same rule as runState.ts). */
export function needsAnswer(run: Run): 'signoff' | 'storyboard' | null {
  const data = run.envelope?.data as Partial<WaitsFor> | undefined;
  if (run.state === 'waiting') {
    return data?.waits_for === 'storyboard' ? 'storyboard' : 'signoff';
  }
  if (data?.storyboard_missing || (data && 'failed_checks' in data) || run.envelope?.error?.stage === 'qa') return null;
  const e = run.envelope?.error ?? null;
  if (!e) return null;
  if (e.kind === 'signoff' || (e.kind === 'gate_failed' && /review\.signoff|sign[- ]off/i.test(e.message))) return 'signoff';
  if (e.kind === 'gate_failed' && ((e as { title?: string }).title === BOARD_FIRST || /storyboard/i.test(e.message))) return 'storyboard';
  return null;
}

/** Runs that were going at the last look and ended since. A cancelled one is no news: somebody did that. */
export function endedSince(before: Run[], now: Run[]): RunNews[] {
  const going = new Set(before.filter((r) => ['running', 'paused', 'checking'].includes(r.state)).map((r) => r.run_id));
  return now.filter((r) => going.has(r.run_id) && ['done', 'failed', 'waiting'].includes(r.state) && !r.argv?.includes('draft'))
    .map((run) => ({ run, kind: run.state === 'done' ? 'done' : needsAnswer(run) ? 'answer' : 'failed' }));
}

export function runNotice(n: RunNews, name: string, open: (view: 'review' | 'run' | 'outputs' | 'storyboard') => void): NoticeInput {
  const base = { key: `run:${n.run.run_id}`, topic: 'runs' as const };
  const later = { label: 'Later', run: () => undefined };
  if (n.kind === 'done') return { ...base, tone: 'info', text: `The run for ${name} finished.`, main: { label: 'Open run', run: () => open('run') } };
  const { data, error } = n.run.envelope ?? {};
  if ((data as Partial<WaitsFor> | undefined)?.storyboard_missing && error) {
    return { ...base, weight: 'card', title: 'The edit differs from the storyboard', text: error.message, fix: error.fix, main: { label: 'Open run', run: () => open('run') }, later };
  }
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

/** What waits for this device's owner, or keeps a paired device out. A question ends after minutes, and the page that asks it
 * may not be open. The keys name each one, so none is said twice. */
export function ownerNotices(s: Sharing, openHardware: () => void): (NoticeInput & { key: string })[] {
  const out: (NoticeInput & { key: string })[] = [];
  const card = { weight: 'card' as const, topic: 'devices' as const, main: { label: 'Open Hardware', run: openHardware }, later: { label: 'Later', run: () => undefined } };
  const p = s.preparation;
  if (p?.state === 'waiting') {
    const who = s.pairs?.find((x) => x.id === p.pair)?.name || 'A paired device';
    out.push({ ...card, key: `parts:${p.key}`, title: `${who} asks for missing parts`, text: `${p.parts.map((x) => x.name).join(', ')}, ${(p.total / 1e6).toFixed(0)} MB, to help with its edits. You decide under Hardware.` });
  }
  for (const a of s.asks ?? []) out.push({ ...card, key: `ask:${a.id}:${a.number}`, title: `${a.name} asks that you may use each other`, text: 'You decide under Hardware.' });
  const names = s.on ? s.firewall?.kept_out ?? [] : [];
  if (names.length) out.push({ ...card, patient: true, key: `out:${names.join()}`, title: `${names.join(' and ')} ${names.length > 1 ? 'get' : 'gets'} no answer from this device`, text: 'Something here keeps it out, perhaps the firewall. Hardware says what to do.' });
  return out;
}
