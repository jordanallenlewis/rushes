// How far a run is and what to say about the time: one answer for the project list, the tasks and the run page. Pure: no
// DOM, no I/O, the clock comes in.
//
// Invariants
// - Every place asks the shared `pacer` (through `tasks.pace`), never `runEta` or `overallProgress`: two places that show
//   the same run show the same numbers.
// - Progress is worked out again from the run's events, the expectation and the clock alone, so a page that is opened in
//   the middle of a run gets what the others have. On top of that a Pacer never lets it go back within a run.
// - Time in which the run was paused counts for nothing.
// - The time left never rises within a run. Only a pause is silent.
import { emptyRun, pathSecs, reduceAll, type RunView, type StageView } from './runModel';
import stepNames from './step-names.json';
import type { Run, RushesEvent } from './types';

export interface Pace {
  /** 0 to 1; below 1 until the run has ended. Null while nothing is known of the run. */
  progress: number | null;
  /** Seconds until it ends; null while nobody can tell, and while it is paused. */
  left: number | null;
  /** What to say about the time, "about 3 min left"; empty while paused, before the first event and after the end. */
  text: string;
}
export interface PaceInput {
  /** The project and profile, `take/profile`. A new run id in the events starts over by itself. */
  key: string;
  run: RunView;
  /** Seconds each step took in the last whole run; {} on a first run, null while that is still being asked. */
  expected: Record<string, number> | null;
  /** Seconds, as the events have them. */
  now: number;
  paused: boolean;
  /** When it was paused, as the server says; without it the pauses seen here count. */
  pauses?: [number, number | null][];
  /** A run was asked for and has said nothing yet: the events are still those of the one before. */
  starting?: boolean;
}

export const FIRST_RUN = 'First run: time shows after a few steps';
export const LATE = 'taking longer than usual';
const NOTHING: Pace = { progress: null, left: null, text: '' };

// How much the steps differ from each other, roughly. Used only for a step that was never timed here, scaled by the
// steps that were; the first real run replaces it.
const SHARE: Record<string, number> = {
  ingest: 2, analyze: 6, transcribe: 15, retakes: 1, plan: 2, cut: 1, scan: 4, picture: 2, audio: 8, matte: 30, skin: 12,
  bokeh: 12, graphics: 6, captions: 4, scenes: 10, render: 30, qa: 8, package: 2, thumbnails: 10, shorts: 15,
};
const share = (name: string) => SHARE[name] ?? 3;

/** Seconds between two moments in which the run worked. */
function worked(from: number, to: number, pauses: [number, number | null][]): number {
  let secs = to - from;
  for (const [a, b] of pauses) secs -= Math.max(0, Math.min(to, b ?? Infinity) - Math.max(from, a));
  return Math.max(0, secs);
}

interface Estimate {
  progress: number;
  /** The same by the usual shares of the steps alone, for a run of which no times are known: a guess that is too high
   *  could never be taken back. */
  careful: number;
  left: number;
  /** Enough is known to say a time. */
  known: boolean;
  /** What was expected is over, and it still works. */
  late: boolean;
}

/** The state of a run at `now`, from its events and the expectation alone. */
export function estimate(run: RunView, expected: Record<string, number>, now: number, pauses: [number, number | null][] = []): Estimate {
  const steps = run.order.map((n) => run.stages[n]);
  const begun = run.started ?? now;

  // a step never timed: its share, at the speed of the steps that were
  let secs = 0;
  let shares = 0;
  let timed = 0;
  for (const st of steps) {
    const real = st.status === 'done' && st.cache !== 'hit' && st.started != null && st.finished != null;
    const says = st.status === 'running' && st.said ? st.said.t - st.started! + st.said.left : null;
    const took = real ? worked(st.started!, st.finished!, pauses) : (says ?? expected[st.name]);
    if (real) timed++;
    if (took == null) continue;
    secs += took;
    shares += share(st.name);
  }
  const speed = shares && secs ? secs / shares : 1;
  const before = (st: StageView) => expected[st.name] ?? share(st.name) * speed;

  // how long each step that was begun takes in all: what it says itself, else what it took last time
  const whole = new Map<string, { due: number; total: number; over: number }>();
  for (const st of steps) {
    if (st.started == null) continue;
    const spent = worked(st.started, st.finished ?? now, pauses);
    if (st.status !== 'running') {
      whole.set(st.name, { due: spent, total: spent, over: 0 });
      continue;
    }
    let due = before(st);
    if (st.said) {
      // the step measures itself by the clock on the wall: a pause made it look slower than it is
      const wall = st.said.t - st.started;
      const own = worked(st.started, st.said.t, pauses);
      due = own + st.said.left * (wall > 0 ? own / wall : 1);
    }
    // close to its end, and beyond it, a little is always left: less and less, so the bar moves on and never arrives
    const tail = 0.1 * due;
    const rest = due - spent > tail ? due - spent : due > 0 ? tail * Math.exp(-(spent - (due - tail)) / due) : 0;
    whole.set(st.name, { due, total: spent + rest, over: spent - due });
  }

  const path = (todo: Map<string, number>) => pathSecs(run, todo) ?? [...todo.values()].reduce((a, b) => a + b, 0);
  /** The seconds left at a moment, as it was believed then: steps that had not begun take what they were expected to. */
  const leftAt = (t: number, exact = false): number => {
    const todo = new Map<string, number>();
    for (const st of steps) {
      if (st.finished != null && st.finished <= t) continue;
      const w = whole.get(st.name);
      if (w && st.started! <= t) todo.set(st.name, Math.max(0, (exact ? w.due : w.total) - worked(st.started!, t, pauses)));
      else if (st.status !== 'failed') todo.set(st.name, Math.max(0, before(st)));
    }
    return path(todo);
  };

  // From one beginning or end of a step to the next, the bar goes on by the time that passed against the time that is
  // left. A step that ends early, or comes from the cache, is worth all it was expected to take.
  const times = new Set<number>();
  for (const st of steps) for (const t of [st.started, st.finished]) if (t != null && t > begun && t < now) times.add(t);
  let rest = 1;
  let at = begun;
  let left = path(new Map(steps.map((st) => [st.name, Math.max(0, before(st))])));
  for (const t of [...times].sort((a, b) => a - b).concat(now)) {
    const next = leftAt(t);
    const gone = Math.max(worked(at, t, pauses), left - next);
    if (gone > 0) rest *= next / (gone + next);
    at = t;
    left = next;
  }

  const running = steps.filter((st) => st.status === 'running');
  const exact = leftAt(now, true);
  const overs = running.map((st) => ({ over: whole.get(st.name)?.over ?? 0, due: whole.get(st.name)?.due ?? 0 }));
  const late = overs.some((x) => x.over > Math.max(60, x.due)) || (exact <= 0 && overs.length > 0 && overs.every((x) => x.over > Math.max(5, 0.1 * x.due)));
  const todo = steps.filter((st) => st.status !== 'done');
  const sure = todo.filter((st) => expected[st.name] != null || !!st.said);
  const weight = (list: StageView[]) => list.reduce((sum, st) => sum + share(st.name), 0);
  const known = weight(sure) * 2 >= weight(todo) || (timed >= 3 && running.length > 0 && running.every((st) => !!st.said || expected[st.name] != null));
  const part = (st: StageView) => (st.status === 'done' ? 1 : st.status === 'running' ? Math.min(0.9, whole.get(st.name)!.total ? worked(st.started!, now, pauses) / whole.get(st.name)!.total : 0) : 0);
  const careful = steps.reduce((sum, st) => sum + share(st.name) * part(st), 0) / (weight(steps) || 1);
  return { progress: 1 - rest, careful, left: exact, known, late };
}

/** Whole minutes for `left`, staying on `shown` while the difference is no more than a wobble. */
export function minutes(left: number, shown: number | null): number {
  const m = left / 60;
  const fresh = m < 1 ? 0 : m < 60 ? Math.round(m) : Math.round(m / 5) * 5;
  if (shown === null || fresh === shown) return fresh;
  if (shown === 0) return m > 1.25 ? fresh : 0;
  // up needs more than down: a time that grows and shrinks again is worse than one that is a little short
  const up = Math.max(1, 0.12 * shown);
  const down = shown === 1 ? 0.1 : Math.max(0.65, 0.06 * shown);
  return m > shown + up || m < shown - down ? fresh : shown;
}
export function timeText(mins: number): string {
  if (mins < 1) return 'under 1 min left';
  if (mins < 60) return `about ${mins} min left`;
  return `about ${Math.floor(mins / 60)} h${mins % 60 ? ` ${mins % 60} min` : ''} left`;
}

interface Kept {
  run: string | null;
  expected: Record<string, number>;
  progress: number;
  lastT: number;
  now: number;
  mins: number | null;
  /** The pauses seen from here, for a server that does not say them. */
  seen: [number, number | null][];
  last: Pace;
}

export class Pacer {
  private kept = new Map<string, Kept>();

  read(i: PaceInput): Pace {
    const { run } = i;
    if (i.starting || !run.order.length || !i.expected) return NOTHING;
    let k = this.kept.get(i.key);
    if (!k || k.run !== run.run) {
      k = { run: run.run, expected: i.expected, progress: 0, lastT: -Infinity, now: -Infinity, mins: null, seen: [], last: NOTHING };
      this.kept.set(i.key, k);
    }
    if (run.ended) return (k.last = { progress: run.ok ? 1 : k.progress, left: null, text: '' });
    // the clock of the server can be a little ahead of this one
    const now = Math.max(i.now, run.lastT ?? 0);
    const open = k.seen.at(-1);
    if (i.paused && open?.[1] !== null) k.seen.push([now, null]);
    else if (!i.paused && open && open[1] === null) open[1] = now;
    // a stream that is read again from its start, or another place that is a moment behind: what is known already stays
    const behind = (run.lastT ?? 0) < k.lastT;
    if (!behind) {
      k.lastT = run.lastT ?? 0;
      // places that ask one after the other with clocks a moment apart get the same answer
      k.now = now < k.now - 5 ? now : Math.max(now, k.now);
      const e = estimate(run, k.expected, k.now, i.pauses ?? k.seen);
      const known = e.known || k.mins !== null;
      k.progress = Math.min(0.99, Math.max(k.progress, known ? e.progress : Math.min(e.progress, e.careful)));
      const left = Math.min(e.left, k.last.left ?? Infinity);
      if (known && !e.late) k.mins = minutes(left, k.mins);
      k.last = { progress: k.progress, left: known ? left : null, text: e.late ? LATE : known ? timeText(k.mins ?? 0) : FIRST_RUN };
    }
    return i.paused ? { progress: k.progress, left: null, text: '' } : k.last;
  }
}

/** The one every page asks. */
export const pacer = new Pacer();

const ORDER = Object.keys(stepNames);
/** A run whose events cannot be had, from the last one the server tells and the steps of the run before: the steps in
 *  their order, those before the last one done. Null while that says nothing. */
export function roughView(r: Run, expected: Record<string, number>): RunView | null {
  const stages = Object.keys(expected).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
  const last = r.last_event;
  if (!stages.length || !r.events_run) return null;
  const t = r.started ?? last?.t ?? 0;
  const base = { schema: 'rushes.event/1', seq: 0, run: r.events_run, t };
  const events: unknown[] = [{ ...base, type: 'run_start', stage: null, stages, take: r.take, profile: r.profile, outdir: '' }];
  const at = last?.stage ? stages.indexOf(last.stage) : -1;
  for (const stage of stages.slice(0, Math.max(0, at))) events.push({ ...base, type: 'done', stage, secs: 0, cache: 'hit' });
  if (last && at >= 0) {
    if (last.type !== 'start') events.push({ ...base, t: last.t, type: 'start', stage: last.stage });
    events.push(last);
  }
  return reduceAll(events as RushesEvent[], emptyRun());
}
