// Which run of a take to lead with (#16), and how a run that stopped half-way is described (#18).
// A take folder holds one run folder per profile (`_rushes/<profile>`); several can exist side by side.
import { altered } from './altered.svelte';
import { ALL_SIGNED, BOARD_WAITS } from './runState';
import type { Status, TakeRun } from './types';
import { checkVerdict } from './verdict';
import { WORDS, type StandingId } from './standing';

/** A take's run row as listed by GET /api/takes, with `updated` (serve sends it since GUI3; older servers do not). */
export type RunRow = TakeRun & { updated?: number | null };

/** Newest time a run folder records: serve's `updated` when present, else the latest stage time in its status. */
export function runTime(row: RunRow, status?: Status | null): number | null {
  if (typeof row.updated === 'number') return row.updated;
  let best: number | null = null;
  for (const st of Object.values(status?.stages ?? {})) {
    const t = st.at ? Date.parse(st.at) / 1000 : NaN;
    if (!Number.isNaN(t) && (best === null || t > best)) best = t;
  }
  return best;
}

/** Runs in the order to show them: the running one first, then newest first; unknown times keep serve's order. */
export function orderRuns(rows: RunRow[], times: Record<string, number | null | undefined> = {}): RunRow[] {
  return rows
    .map((r, i) => ({ r, i, t: times[r.profile] ?? runTime(r) }))
    .sort((a, b) => Number(!!b.r.running) - Number(!!a.r.running) || (b.t ?? -Infinity) - (a.t ?? -Infinity) || a.i - b.i)
    .map((x) => x.r);
}

/** The run a take view should open on: the running run, else the newest. */
/** The view that shows a run best when its project is opened. */
export function viewOf(run: RunRow): 'storyboard' | 'run' | 'review' {
  if (!run.running && run.status === 'none' && run.storyboard) return 'storyboard';
  if (!run.running && run.status === 'waiting') return run.waits_for === 'signoff' ? 'review' : 'storyboard';
  return !run.running && run.status === 'done' && !run.ready ? 'review' : 'run';
}

export function leadRun(rows: RunRow[], times: Record<string, number | null | undefined> = {}): RunRow | undefined {
  const [first, ...rest] = orderRuns(rows, times);
  // nothing was run yet: the profile that has a storyboard says more than one that has nothing
  return first?.status === 'none' && !first.running && !first.storyboard ? (rest.find((r) => r.status === 'none' && r.storyboard) ?? first) : first;
}

export interface Interrupted {
  stage: string;
  at: number | null;
  /** Stages that finished before it stopped (kept: a resumed run takes them from the cache). */
  done: number;
}

/**
 * A run that stopped before it finished without a stage failing on its own: the stage it was on is recorded as
 * failed with kind "interrupted" (Ctrl-C, a cancel, or `rushes serve` stopping, which cancels its runs).
 */
export function interrupted(status: Status | null | undefined): Interrupted | null {
  const stages = Object.entries(status?.stages ?? {}).filter(([name]) => !status?.unneeded?.[name]);
  const hit = stages.find(([, s]) => s.status === 'failed' && (s.kind === 'interrupted' || s.error === 'interrupted'));
  if (!hit) return null;
  const at = hit[1].at ? Date.parse(hit[1].at) / 1000 : NaN;
  return { stage: hit[0], at: Number.isNaN(at) ? null : at, done: stages.filter(([, s]) => s.status === 'done').length };
}

const STATUS_TEXT: Record<string, string> = { done: WORDS.ready, failed: WORDS.stopped, partial: WORDS.stopped, none: WORDS.new };
/** What a run waits for from a person, in the words of the Run page. */
export const waitText = (what: 'storyboard' | 'signoff' | null | undefined): string => (what === 'storyboard' ? BOARD_WAITS : 'Waiting for you');
/** What it waited for is done: the video can be made. */
const READY_TEXT = { storyboard: 'Storyboard approved', signoff: ALL_SIGNED } as const;
/** How a run that is over stands, in a few words: the same ones in the project list, the sidebar and the run switcher. */
export function runStatusText(row: RunRow, paused = false): string {
  if (row.running) return paused ? WORDS.paused : WORDS.building;
  if (row.status === 'waiting') return waitText(row.waits_for);
  if (row.ready) return READY_TEXT[row.ready];
  if (altered.has(row)) return WORDS.changed;
  if (row.status === 'failed' && row.checks_failed) return checkVerdict({ failed: row.checks_failed, made: row.master }).short;
  if (row.status === 'failed' && row.interrupted === false) return WORDS.failed;
  return STATUS_TEXT[row.status] ?? row.status;
}
/** The dot beside it: moving, fine, a problem, a question for the person, or nothing to say. */
export function runDot(row: RunRow | undefined): 'live' | 'done' | 'warning' | 'ask' | 'partial' | 'none' {
  if (row?.running) return 'live';
  if (row?.ready && row.status !== 'waiting') return 'ask';
  return ({ done: 'done', failed: 'warning', waiting: 'ask', partial: 'partial' } as const)[row?.status ?? ''] ?? 'none';
}

/** The state of a run folder, for its mark. */
export const runStanding = (row: RunRow | undefined, paused = false): StandingId => paused ? 'paused' : altered.has(row) && !row?.ready ? 'changed' : ({ live: 'building', done: 'ready', warning: row?.checks_failed ? 'checks' : 'stopped', ask: 'waiting', partial: 'stopped', none: 'new' } as const)[runDot(row)];

/** "just now", "5 min ago", "3 h ago", "2 days ago", or a date. */
export function ago(t: number | null | undefined, now = Date.now() / 1000): string {
  if (t == null) return '';
  const d = Math.max(0, now - t);
  if (d < 60) return 'just now';
  if (d < 3600) return `${Math.round(d / 60)} min ago`;
  if (d < 86400) return `${Math.round(d / 3600)} h ago`;
  if (d < 7 * 86400) return `${Math.round(d / 86400)} day${Math.round(d / 86400) === 1 ? '' : 's'} ago`;
  return new Date(t * 1000).toISOString().slice(0, 10);
}
