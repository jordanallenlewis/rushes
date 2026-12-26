// The runs that are going, in any project: their events, how far each one is and how long it has left (lib/pace.ts), for
// the tasks, the project list and the project's own page; and the runs that ended in the last day.
//
// Invariants
// - A run's events are followed only while something that shows them is on screen and this tab is in front; one socket
//   per run however many places show it, and none for a run whose events a project page already has (`lend`).
// - The server allows a few sockets only: at most MAX_FOLLOWED here, and a refused one is asked for again slowly. A run
//   without events goes by the last one the server tells (pace.ts, roughView).
// - Nothing here asks the server on a clock. Only the expectation of a run that an older server started is asked, once.
import { serverNow } from './serverClock';
import { app } from './app.svelte';
import { endKind } from './happenings';
import { projectName } from './projects';
import { pacer, roughView, type Pace } from './pace';
import { emptyRun, headline, leadStage, reduce, type RunView } from './runModel';
import { PHASES, currentPhase, phaseOf, phases } from './runState';
import { runStatusText, waitText, type RunRow } from './runs';
import { shell } from './shell.svelte';
import { WORDS } from './standing';
import type { Run, RushesEvent, Take } from './types';

/** A finished run stays in the list this long. */
export const KEEP_FINISHED_S = 24 * 3600;
const MAX_FINISHED = 6;

export interface TaskRow {
  id: string;
  take: string;
  profile: string;
  name: string;
  state: Run['state'];
  /** "Cut · Finding retakes", or how it ended. */
  phase: string;
  /** 0 to 1 by time, or null while nothing is known yet. */
  progress: number | null;
  elapsed: number | null;
  /** "about 3 min left", or nothing. */
  time: string;
  ended: number | null;
  /** It ended because a person has to look first: at what. */
  waits?: 'storyboard' | 'signoff' | null;
}

export const taskKey = (r: { take: string; profile: string }) => `${r.take}/${r.profile}`;
const isDraft = (r: Run) => !!r.argv?.includes('draft');
const going = (r: Run) => r.state === 'running' || r.state === 'paused';

function phaseText(r: Run, view: RunView | undefined, lastSecs: Record<string, number>): string {
  if (isDraft(r)) return 'Draft preview';
  const lead = view ? leadStage(view, lastSecs) : null;
  const stage = lead?.name ?? r.last_event?.stage ?? null; // between two steps the last one is still the news
  const phase = view?.order.length ? currentPhase(phases(view))?.name : stage ? PHASES.find((p) => p.id === phaseOf(stage, []))?.name : null;
  const doing = stage ? headline(stage, view?.cutMode) : r.state === 'paused' ? 'Paused' : 'Starting';
  return `${phase ? `${phase} · ` : ''}${doing}${r.state === 'paused' && stage ? ' (paused)' : ''}`;
}

const ENDED: Record<string, string> = { done: WORDS.ready, failed: WORDS.failed, cancelled: WORDS.stopped };
/** How it ended, and what it still waits for: once the project went on, it says how that stands. */
function ending(r: Run, row: RunRow | undefined): Pick<TaskRow, 'phase' | 'waits'> {
  const news = endKind(r);
  if (news.waits && row && !row.running && row.status !== 'waiting') return { phase: runStatusText(row), waits: null };
  if (news.waits && row?.status === 'waiting' && row.waits_for) news.waits = row.waits_for; // a later run waits for something else
  return { phase: news.waits ? waitText(news.waits) : news.checks?.short ?? ENDED[r.state] ?? 'Ended', waits: news.waits };
}

/** The events of this run itself: the stream of the folder can still hold those of the run before it. */
export function ownView(r: Run, seen: RunView | undefined): RunView | undefined {
  if (!seen?.run) return undefined;
  if (r.events_run) return seen.run === r.events_run ? seen : undefined;
  return !seen.ended && (seen.started ?? 0) >= (r.started ?? 0) - 1 ? seen : undefined;
}

/** The popover's rows: the runs that are going (oldest first, so a row keeps its place), then the day's finished ones. */
export function taskRows(
  runs: Run[], takes: Take[], now: number,
  see: { view: (r: Run) => RunView | undefined; pace: (r: Run) => Pace; expected: (r: Run) => Record<string, number> | null },
): { active: TaskRow[]; finished: TaskRow[] } {
  const row = (r: Run) => takes.find((t) => t.take === r.take)?.runs.find((x) => x.profile === r.profile) as RunRow | undefined;
  const name = (r: Run) => projectName(r.take, row(r)).name;
  const active = runs.filter(going).map((r): TaskRow => {
    const pace = see.pace(r);
    return {
      id: r.run_id, take: r.take, profile: r.profile, name: name(r), state: r.state, phase: phaseText(r, see.view(r), see.expected(r) ?? {}),
      progress: pace.progress, elapsed: typeof r.started === 'number' ? worked(r, now) : null, time: pace.text, ended: null,
    };
  }).sort((a, b) => (b.elapsed ?? 0) - (a.elapsed ?? 0) || a.id.localeCompare(b.id));
  const busy = new Set(active.map(taskKey));
  const newest = new Map<string, Run>();
  for (const r of runs) {
    if (going(r) || isDraft(r) || typeof r.ended !== 'number' || now - r.ended > KEEP_FINISHED_S || busy.has(taskKey(r))) continue;
    const had = newest.get(taskKey(r));
    if (!had || (had.ended ?? 0) < r.ended) newest.set(taskKey(r), r);
  }
  const finished = [...newest.values()].sort((a, b) => (b.ended ?? 0) - (a.ended ?? 0)).slice(0, MAX_FINISHED).map((r): TaskRow => ({
    id: r.run_id, take: r.take, profile: r.profile, name: name(r), state: r.state, ...ending(r, row(r)),
    progress: null, elapsed: typeof r.started === 'number' && typeof r.ended === 'number' ? worked(r, r.ended) : null, time: '', ended: r.ended ?? null,
  }));
  return { active, finished };
}

/** "2:14 · about 3 min left": the time a row shows. */
/** How long a run has worked: the time it was paused is not counted. */
export const worked = (r: Run, until: number): number => Math.max(0, until - (r.started ?? until) - (r.pauses ?? []).reduce((n, [from, to]) => n + Math.max(0, (to ?? until) - from), 0));

export function taskTime(elapsed: number | null, time: string): string {
  const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  return [elapsed != null ? clock(elapsed) : '', time].filter(Boolean).join(' · ');
}

const usable = (ev: unknown): ev is RushesEvent => !!ev && typeof ev === 'object' && typeof (ev as { type?: unknown }).type === 'string' && typeof (ev as { t?: unknown }).t === 'number';

export const MAX_FOLLOWED = 6;
/** Events are taken in at most this often. */
const FLUSH_MS = 200;
/** A run whose events have not come by then is shown from the last one the server tells. */
const ROUGH_AFTER_S = 4;
const clockNow = serverNow;

interface Followed { sock: WebSocket | null; tries: number; timer?: ReturnType<typeof setTimeout> }

export class Tasks {
  /** What was read of each run here, by project and profile. */
  views = $state.raw<Record<string, RunView>>({});
  now = $state(clockNow());
  /** The events a project page follows itself. */
  private lent = $state.raw<Record<string, () => RunView>>({});
  /** The step times of runs that a server without `expected` started, as they were when the run was first seen here. */
  private secs = $state.raw<Record<string, Record<string, number>>>({});
  private asked = new Set<string>();
  private firstSeen = new Map<string, number>();
  private followed = new Map<string, Followed>();
  private pending = new Map<string, RushesEvent[]>();
  private flushing: ReturnType<typeof setTimeout> | null = null;
  private wanted: Run[] = [];
  private shown = 0;
  private clock: ReturnType<typeof setTimeout> | null = null;

  /** Something on screen shows runs that are going: their events are followed and the clock goes, until it is closed. */
  show(): () => void {
    if (!this.shown++) {
      document.addEventListener('visibilitychange', this.settle);
      this.settle();
    }
    return () => {
      if (--this.shown) return;
      document.removeEventListener('visibilitychange', this.settle);
      this.settle();
    };
  }

  /** While the popover is open: also the list of runs, asked for every second. */
  watch(): () => void {
    const stop = this.show();
    void shell.refresh();
    const timer = setInterval(() => { if (!document.hidden) void shell.refresh(); }, 1000);
    return () => {
      clearInterval(timer);
      stop();
    };
  }

  /** The runs that are going, from whoever shows them. */
  sync(running: Run[]): void {
    this.wanted = running;
    this.settle();
  }

  /** A project page has the events of its run already: they are used, and no second socket is opened. Shows as well. */
  lend(take: string, profile: string, view: () => RunView): () => void {
    const key = taskKey({ take, profile });
    this.lent = { ...this.lent, [key]: view };
    const stop = this.show();
    this.settle();
    return () => {
      if (this.lent[key] === view) {
        const { [key]: _, ...rest } = this.lent;
        this.lent = rest;
      }
      stop();
      this.settle();
    };
  }

  /** The events of a run that is going, once they are here. */
  view(r: Run): RunView | undefined {
    const key = taskKey(r);
    return ownView(r, this.lent[key]?.()) ?? ownView(r, this.views[key]);
  }

  /** Seconds each step took before this run; null while an older server is asked for them. */
  expected(r: Run): Record<string, number> | null {
    if (r.expected) return r.expected;
    const had = this.secs[r.run_id];
    if (had) return had;
    if (!this.asked.has(r.run_id)) {
      this.asked.add(r.run_id);
      const keep = (secs: Record<string, number>) => { this.secs = { ...this.secs, [r.run_id]: secs }; };
      void Promise.resolve().then(() => app.client.status(r.take, r.profile)).then(
        (status) => keep(Object.fromEntries(Object.entries(status.stages ?? {}).flatMap(([name, v]) => (typeof v.secs === 'number' && v.status !== 'failed' ? [[name, v.secs]] : [])))),
        () => keep({}),
      );
    }
    return null;
  }

  /** How far a run is and what to say about its time: the same answer wherever it is asked. */
  pace(r: Run, starting = false): Pace {
    const now = this.now;
    const none: Pace = { progress: null, left: null, text: '' };
    if (isDraft(r) || starting || !going(r)) return none;
    const expected = this.expected(r);
    let view = this.view(r);
    if (!view && expected) {
      const since = this.firstSeen.get(r.run_id) ?? now;
      this.firstSeen.set(r.run_id, since);
      if (now - since >= ROUGH_AFTER_S) view = roughView(r, expected) ?? undefined;
    }
    if (!view) return none;
    return pacer.read({ key: taskKey(r), run: view, expected, now, paused: r.state === 'paused', pauses: r.pauses });
  }

  /** Open the sockets that are wanted now, close the others, and let the clock go or rest. */
  private settle = (): void => {
    const on = this.shown > 0 && !document.hidden;
    const runs = this.wanted.filter((r) => going(r) && !isDraft(r) && !this.lent[taskKey(r)]);
    const want = new Map((on ? runs : []).sort((a, b) => (a.started ?? 0) - (b.started ?? 0)).slice(0, MAX_FOLLOWED).map((r) => [taskKey(r), r]));
    for (const [key, f] of this.followed) if (!want.has(key)) this.drop(key, f);
    for (const [key, r] of want) if (!this.followed.has(key)) this.follow(key, r, { sock: null, tries: 0 });
    if (on && !this.clock) this.tick();
    if (!on && this.clock) {
      clearTimeout(this.clock);
      this.clock = null;
    }
  };

  /** The clock moves the times and the bars: every second, four times as often while a run takes a minute or less. The
   *  steps lie on the clock of the computer, so two tabs move together. */
  private tick(): void {
    this.now = clockNow();
    const short = [...Object.values(this.views), ...Object.values(this.lent).map((view) => view())].some((v) => v.run && !v.ended && this.now - (v.started ?? 0) < 60);
    const every = short ? 250 : 1000;
    this.clock = setTimeout(() => this.tick(), every - (Date.now() % every));
  }

  private drop(key: string, f: Followed): void {
    this.followed.delete(key);
    clearTimeout(f.timer);
    this.pending.delete(key);
    if (f.sock) {
      f.sock.onmessage = f.sock.onclose = null;
      f.sock.close();
    }
  }

  private follow(key: string, r: Run, f: Followed): void {
    if (typeof WebSocket !== 'function') return;
    this.followed.set(key, f);
    let sock: WebSocket;
    try {
      sock = f.sock = new WebSocket(app.client.eventsUrl(r.take, r.profile));
    } catch {
      return; // the row goes by the last event of the run
    }
    sock.onmessage = (m) => {
      let ev: unknown;
      try { ev = JSON.parse(String(m.data)); } catch { return; }
      if (!usable(ev)) return;
      f.tries = 0;
      const queue = this.pending.get(key) ?? [];
      queue.push(ev);
      this.pending.set(key, queue);
      // a replay arrives as a burst, and a busy step says something many times a second: one change of state for all
      this.flushing ??= setTimeout(() => this.flush(), FLUSH_MS);
    };
    sock.onclose = (e) => {
      f.sock = null;
      // 1013: too many are open. Another one in the way of everybody helps nobody.
      const wait = e.code === 1013 ? 15_000 : Math.min(15_000, 1000 * 2 ** f.tries++);
      f.timer = setTimeout(() => this.follow(key, r, f), wait);
    };
  }

  private flush(): void {
    this.flushing = null;
    const next = { ...this.views };
    for (const [key, queue] of this.pending) {
      let view = next[key] ?? emptyRun();
      for (const ev of queue) {
        try { view = reduce(view, ev); } catch { /* one malformed event is skipped */ }
      }
      next[key] = view;
    }
    this.pending.clear();
    this.views = next;
  }
}

export const tasks = new Tasks();
