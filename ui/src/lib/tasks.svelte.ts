// Background tasks: every run that is going, in any project, with its phase, how far it is and how long it has left,
// and the runs that ended in the last day. While the popover is open each run that is going is followed on its own
// event stream, so the rows move as the runs do; closed, nothing is followed.
import { app } from './app.svelte';
import { endKind } from './happenings';
import { projectName } from './projects';
import { emptyRun, headline, leadStage, overallProgress, reduce, runEta, type RunView } from './runModel';
import { PHASES, currentPhase, phaseOf, phases } from './runState';
import { isWorking, runStatusText, waitText, type RunRow } from './runs';
import { shell } from './shell.svelte';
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
  left: number | null;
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
  const stage = view?.order.length ? lead?.name : r.last_event?.stage ?? null;
  const phase = view?.order.length ? currentPhase(phases(view))?.name : stage ? PHASES.find((p) => p.id === phaseOf(stage, []))?.name : null;
  const doing = stage ? headline(stage, view?.cutMode) : r.state === 'paused' ? 'Paused' : 'Starting';
  return `${phase ? `${phase} · ` : ''}${doing}${r.state === 'paused' && stage ? ' (paused)' : ''}`;
}

const ENDED: Record<string, string> = { done: 'Finished', failed: 'Stopped', cancelled: 'Cancelled' };
/** How it ended, and what it still waits for: once the project went on, it says how that stands. */
function ending(r: Run, row: RunRow | undefined): Pick<TaskRow, 'phase' | 'waits'> {
  const news = endKind(r);
  if (news.waits && row && !isWorking(row) && row.status !== 'waiting') return { phase: runStatusText(row), waits: null };
  if (news.waits && row?.status === 'waiting' && row.waits_for) news.waits = row.waits_for; // a later run waits for something else
  return { phase: news.waits ? waitText(news.waits) : news.checks?.short ?? ENDED[r.state] ?? 'Ended', waits: news.waits };
}

/** The popover's rows: the runs that are going (oldest first, so a row keeps its place), then the day's finished ones. */
export function taskRows(
  runs: Run[], takes: Take[], views: Record<string, RunView>, secs: Record<string, Record<string, number>>, now: number,
): { active: TaskRow[]; finished: TaskRow[] } {
  const row = (r: Run) => takes.find((t) => t.take === r.take)?.runs.find((x) => x.profile === r.profile) as RunRow | undefined;
  const name = (r: Run) => projectName(r.take, row(r)).name;
  const active = runs.filter(going).map((r): TaskRow => {
    const seen = views[taskKey(r)];
    // Only this run's own stream counts: the one before it in the same folder is over.
    const view = seen && !seen.ended && (!r.events_run || !seen.run || seen.run === r.events_run) ? seen : undefined;
    const lastSecs = secs[taskKey(r)] ?? {};
    return {
      id: r.run_id, take: r.take, profile: r.profile, name: name(r), state: r.state, phase: phaseText(r, view, lastSecs),
      progress: view?.order.length ? overallProgress(view, lastSecs) : null,
      elapsed: typeof r.started === 'number' ? Math.max(0, now - r.started) : null,
      left: view && r.state === 'running' ? runEta({ ...view, lastT: now }, lastSecs) : null,
      ended: null,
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
    progress: null, elapsed: typeof r.started === 'number' && typeof r.ended === 'number' ? Math.max(0, r.ended - r.started) : null, left: null, ended: r.ended ?? null,
  }));
  return { active, finished };
}

/** "2:14 · ~3 min left": the time a row shows; the estimate only once there is one. */
export function taskTime(elapsed: number | null, left: number | null): string {
  const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  const parts: string[] = [];
  if (elapsed != null) parts.push(clock(elapsed));
  if (left != null) parts.push(left < 60 ? 'under 1 min left' : `~${Math.round(left / 60)} min left`);
  return parts.join(' · ');
}

const usable = (ev: unknown): ev is RushesEvent => !!ev && typeof ev === 'object' && typeof (ev as { type?: unknown }).type === 'string' && typeof (ev as { t?: unknown }).t === 'number';

class Tasks {
  views = $state.raw<Record<string, RunView>>({});
  secs = $state.raw<Record<string, Record<string, number>>>({});
  now = $state(Date.now() / 1000);
  private socks = new Map<string, WebSocket>();
  private pending = new Map<string, RushesEvent[]>();
  private raf = 0;

  /** While the popover is open: a clock for the elapsed times, and the list of runs asked for every second. */
  watch(): () => void {
    void shell.refresh();
    const timer = setInterval(() => {
      this.now = Date.now() / 1000;
      void shell.refresh();
    }, 1000);
    return () => {
      clearInterval(timer);
      this.sync([]);
    };
  }

  /** Follow the stream of each run that is going, and let go of the ones that are over. */
  sync(running: Run[]): void {
    const want = new Map(running.filter((r) => !isDraft(r)).map((r) => [taskKey(r), r]));
    for (const [key, sock] of this.socks) {
      if (want.has(key)) continue;
      this.socks.delete(key);
      sock.onmessage = null;
      sock.close();
    }
    for (const [key, r] of want) if (!this.socks.has(key)) this.follow(key, r);
  }

  private follow(key: string, r: Run): void {
    if (typeof WebSocket !== 'function') return;
    let sock: WebSocket;
    try {
      sock = new WebSocket(app.client.eventsUrl(r.take, r.profile));
    } catch {
      return; // the row still shows its name, its time and the step of the last event
    }
    this.socks.set(key, sock);
    sock.onmessage = (m) => {
      let ev: unknown;
      try { ev = JSON.parse(String(m.data)); } catch { return; }
      if (!usable(ev)) return;
      const queue = this.pending.get(key) ?? [];
      queue.push(ev);
      this.pending.set(key, queue);
      // a replay arrives as a burst: one change of state per frame
      if (!this.raf) this.raf = requestAnimationFrame(() => this.flush());
    };
    // A stream the server closes (it is busy, or the run is over) is not asked for again until the popover reopens.
    if (!this.secs[key]) {
      void app.client.status(r.take, r.profile).then((status) => {
        const secs: Record<string, number> = {};
        for (const [stage, v] of Object.entries(status.stages ?? {})) if (typeof v.secs === 'number') secs[stage] = v.secs;
        this.secs = { ...this.secs, [key]: secs };
      }, () => undefined);
    }
  }

  private flush(): void {
    this.raf = 0;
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
