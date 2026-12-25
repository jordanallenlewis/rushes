// The planned edit of one project as it plays now (#1050): the plan, asked for again while something is being made, and
// the changes a run has not picked up yet. One per open project (Session).
//
// Invariant: a change stays on the picture from the moment it is made until the plan itself has it. While it waits in
// the list it is drawn from there; once applied it is `kept` until the step that draws it has run again. One asked for in
// the chat is drawn from the moment the server has read it.
import { fromDirection, type Change } from './changes';
import type { LiveAnswer, LivePlan, Waiting } from './livePlan';
import type { DirectionAnswer, FeedbackApplied } from './types';

const STEP: [RegExp, string][] = [
  [/^(cut|removed|cold_open|intro):/, 'cut'], [/^(caption:|profile:captions)/, 'captions'], [/^graphic:/, 'graphics'], [/^(move:|cover:|profile:moves)/, 'moves'],
  [/^broll:/, 'broll'], [/^card:/, 'cards'], [/^layout:/, 'layout'], [/^overlay:/, 'camoverlay'],
];
/** The step whose file shows a change, as the plan names it. */
export const stepOf = (id: string) => STEP.find(([re]) => re.test(id))?.[1] ?? 'audio';

interface Kept { change: Change; stamp: string; from?: string }
const read = (changes?: DirectionAnswer['changes']) => (changes?.length ? fromDirection({ changes } as DirectionAnswer) : []);

/** Changes over changes: a later one of the same thing adds to it, or takes its place when it is a "no". */
export function layered(under: Change[], over: Change[]): Change[] {
  const out = new Map(under.map((c) => [c.id, c]));
  for (const c of over) {
    const old = out.get(c.id);
    out.delete(c.id);
    out.set(c.id, old?.fb && c.fb && !old.action && !c.action ? { ...c, fb: { ...old.fb, ...c.fb } } : c);
  }
  return [...out.values()];
}

export class LiveEdit {
  plan = $state.raw<LivePlan | null>(null);
  /** Asked at least once: before that nobody knows whether there is an edit to play. */
  known = $state(false);
  waiting = $state.raw<Waiting[]>([]);
  kept = $state.raw<Kept[]>([]);
  private seen: Set<string> | null = null;
  private asking: Promise<void> | null = null;
  private again = false;

  constructor(private readonly ask: (rev?: string) => Promise<LiveAnswer>, private readonly settled: (w: Waiting) => void) {}

  /** The changes the run has and the plan has not. */
  get held(): Change[] {
    const said = this.waiting.filter((w) => w.state === 'waiting').map((w) => read(w.changes));
    return said.reduce(layered, this.kept.map((k) => k.change));
  }
  get waits(): boolean { return this.waiting.some((w) => w.state === 'waiting'); }
  /** Something is still being made that the picture needs. */
  get busy(): boolean { return this.waits || !!this.plan?.making; }

  /** One question at a time; one more after it when somebody asked meanwhile. */
  refresh(): Promise<void> {
    if (this.asking) {
      this.again = true;
      return this.asking;
    }
    this.asking = this.load().finally(() => {
      this.asking = null;
      if (this.again) {
        this.again = false;
        void this.refresh();
      }
    });
    return this.asking;
  }

  private async load(): Promise<void> {
    let got: LiveAnswer;
    try {
      got = await this.ask(this.plan?.rev);
    } catch {
      return; // the next look asks again
    }
    if (got.state === 'none') this.plan = null;
    else if (got.same) {
      if (this.plan && this.plan.making !== got.making) this.plan = { ...this.plan, making: got.making };
    } else {
      const next = got;
      this.plan = next;
      this.kept = this.kept.filter((k) => next.stamps[stepOf(k.change.id)] === k.stamp);
    }
    this.known = true;
    const before = this.seen;
    this.seen = new Set(got.waiting.filter((w) => w.state !== 'waiting').map((w) => w.id));
    this.waiting = got.waiting;
    if (before) for (const w of got.waiting) if (w.state !== 'waiting' && !before.has(w.id)) this.settled(w);
  }

  /** Changes that were written to the edit: they stay on the picture until their step has run. */
  keep(changes: Change[], from?: string): void {
    const stamps = this.plan?.stamps;
    if (!stamps || !changes.length) return;
    const ids = new Set(changes.map((c) => c.id));
    const now = layered(this.held, changes).filter((c) => ids.has(c.id));
    this.kept = [...this.kept.filter((k) => !ids.has(k.change.id)), ...now.map((change) => ({ change, stamp: stamps[stepOf(change.id)], from }))];
  }
  /** What a message changed, written now (`from`: its answer). */
  keepSaid(changes: DirectionAnswer['changes'] | undefined, from: string): void { this.keep(read(changes), from); }
  /** A message the run will pick up: on the picture before the next look. */
  heard(w: Waiting): void { if (!this.waiting.some((x) => x.id === w.id)) this.waiting = [...this.waiting, w]; }
  /** That message was undone. */
  drop(from: string): void { this.kept = this.kept.filter((k) => k.from !== from); }
  /** The edit went another way (undo, a run that ended): the plan is what counts. */
  forget(): void { if (this.kept.length) this.kept = []; }
}

/** What an apply did not do, in words. */
export function notApplied(r: Pick<FeedbackApplied, 'conflicts' | 'for_agent'> | null): string | null {
  const why = [...(r?.conflicts ?? []).map((c) => c.message), ...(r?.for_agent?.unmapped ?? []).map((u) => u.reason)];
  return why.length ? why.join('; ') : null;
}
