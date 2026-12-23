// The live progress checklist (#41): one row per stage, in the run's order, pending, running, done or failed, and a
// running stage that stopped moving marked as stalled. Every figure is read from a pipeline event (rushes.event/1):
// a fraction, piece count, frame count or fps from `progress`, seconds from `done` / `run_end`, elapsed time from the
// `start` event's time. No estimate (no ETA, no expected time from an earlier run) is shown here. Pure.
import { fmtSecs, headline } from './runModel';
import type { RunView, StageView } from './runModel';

/** The runner repeats a silent stage's last progress every 30 s (RUSHES_HEARTBEAT_S): three missed means no word. */
export const SILENT_S = 95;
/** Heartbeats only, no new progress, for this long: the stage is alive but not moving. */
export const STILL_S = 300;

export type RowState = 'pending' | 'running' | 'stalled' | 'done' | 'failed';

export interface ChecklistRow {
  stage: string;
  label: string;
  state: RowState;
  /** Measured figures, each from an event: "42%", "piece 3 of 8", "1,200 frames", "24 fps", "1:05". */
  figures: string[];
  /** Why a stalled row is stalled, with the measured time since it last moved or was heard from. */
  stall: string | null;
}

function stalled(st: StageView, now: number): string | null {
  if (st.status !== 'running') return null;
  if (st.heard != null && now - st.heard >= SILENT_S) return `no word from it for ${fmtSecs(now - st.heard)}`;
  if (st.moved != null && now - st.moved >= STILL_S) return `no new progress for ${fmtSecs(now - st.moved)}`;
  return null;
}

function figures(st: StageView, now: number): string[] {
  if (st.status === 'done') return [st.cache === 'hit' ? 'cached' : st.cache === 'skip' ? 'skipped' : fmtSecs(st.secs)].filter(Boolean);
  if (st.status === 'failed') return st.secs != null ? [fmtSecs(st.secs)] : [];
  if (st.status !== 'running') return [];
  const out: string[] = [];
  if (st.fraction != null && st.fraction > 0) out.push(`${Math.floor(st.fraction * 100)}%`);
  if (st.piece != null && st.pieces) out.push(`piece ${st.piece + 1} of ${st.pieces}`);
  if (st.frames != null) out.push(`${st.frames.toLocaleString('en')} frames`);
  if (st.fps != null) out.push(`${Math.round(st.fps)} fps`);
  if (st.started != null) out.push(fmtSecs(Math.max(0, now - st.started)));
  return out;
}

/** The rows for `r` at `now` (seconds, the clock of the events' `t`); a run that ended is judged at its last event. */
export function checklist(r: RunView, now: number): ChecklistRow[] {
  const at = r.ended ? (r.lastT ?? now) : now;
  return r.order.map((name) => {
    const st = r.stages[name];
    const stall = st ? stalled(st, at) : null;
    const state: RowState = !st || st.status === 'waiting' ? 'pending' : stall ? 'stalled' : st.status === 'running' ? 'running' : st.status;
    return { stage: name, label: headline(name, r.cutMode), state, figures: st ? figures(st, at) : [], stall };
  });
}

/** One line once the run ended: how it ended, the run's own seconds (run_end) and the step counts. Null while live. */
export function summaryLine(r: RunView): string | null {
  if (!r.run || !r.ended) return null;
  const secs = r.secs ?? (r.lastT != null && r.started != null ? r.lastT - r.started : null);
  const took = secs != null ? ` in ${fmtSecs(secs)}` : '';
  const rows = r.order.map((n) => r.stages[n]);
  const done = rows.filter((st) => st?.status === 'done').length;
  const cached = rows.filter((st) => st?.status === 'done' && st.cache === 'hit').length;
  const steps = `${done} of ${r.order.length} steps done${cached ? `, ${cached} cached` : ''}`;
  if (r.ok) return `Finished${took} · ${steps}`;
  return `Stopped${r.failed ? ` at ${headline(r.failed).toLowerCase()}` : ''}${secs != null ? ` after ${fmtSecs(secs)}` : ''} · ${steps}`;
}
