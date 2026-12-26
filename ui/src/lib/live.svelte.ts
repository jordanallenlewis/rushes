// The planned edit of one project as it plays now (#1050): the plan, asked for again while something is being made, and
// the changes a run has not picked up yet. One per open project (Session).
//
// Invariant: a change stays on the picture from the moment it is made until the plan itself has it. While it waits in
// the list it is drawn from there; once applied it is `kept` until the step that draws it has run again. One asked for in
// the chat is drawn from the moment the server has read it. Whoever asked last, by hand or in the chat, is what shows, and
// what both asked of one thing adds up as it does in the edit (`added`).
import { askedAt, fromDirection, parts, type Change } from './changes';
import type { LiveAnswer, LivePlan, Waiting } from './livePlan';
import type { ChangeFields, DirectionAnswer, FeedbackApplied } from './types';

const STEP: [RegExp, string][] = [
  [/^(cut|removed|cold_open|split|intro):/, 'cut'], [/^(caption:|profile:captions)/, 'captions'], [/^graphic:/, 'graphics'], [/^(move:|cover:|profile:moves)/, 'moves'],
  [/^broll:/, 'broll'], [/^card:/, 'cards'], [/^layout:/, 'layout'], [/^overlay:/, 'camoverlay'],
];
/** The step whose file shows a change, as the plan names it. */
export const stepOf = (id: string) => STEP.find(([re]) => re.test(id))?.[1] ?? 'audio';

/** A change that names no part of the review goes by the step it starts at. */
const stampOf = (c: Change, stamps: Record<string, string>) => (!STEP.some(([re]) => re.test(c.id)) && c.stage && c.stage in stamps ? c.stage : stepOf(c.id));

interface Kept { change: Change; stamp: string; from?: string }
const read = (changes?: DirectionAnswer['changes']) => (changes?.length ? fromDirection({ changes } as DirectionAnswer) : []);

/** What a later change of the same thing asks on top of an earlier one, key by key as the feedback writes it: words go out
 * and come back one by one, an edge and a framing keep the parts that were not asked for again. */
function added(old: ChangeFields, now: ChangeFields): ChangeFields {
  const out: ChangeFields = { ...old, ...now };
  if (now.time !== undefined && !now.on) delete out.on;
  if (old.edges && now.edges) out.edges = { ...old.edges, ...now.edges };
  if (old.params && now.params) out.params = { ...old.params, ...now.params };
  if (old.words && now.words) {
    const less = (a: string[] = [], b: string[] = [], not: string[] = []) => [...new Set([...a, ...b])].filter((w) => !not.includes(w));
    const [gone, back] = [less(old.words.out, now.words.out, now.words.back), less(old.words.back, now.words.back, now.words.out)];
    out.words = { ...(gone.length ? { out: gone } : {}), ...(back.length ? { back } : {}) };
  }
  return out;
}
/** The camera picture has one corner and one size, dragged (a decision about it) or asked for in the chat (a value for the
 * whole video): what `c` sets leaves the ones before it, as `one_name` of src/rushes/feedback.py does. */
export function withoutCamera(list: Change[], c: Change): Change[] {
  const dragged = c.id.startsWith('overlay:camera:');
  const set = Object.keys(dragged ? (c.fb?.params ?? {}) : (c.profile ?? {})).map((k) => (dragged ? `camoverlay.${k}` : k)).filter((k) => k.startsWith('camoverlay.'));
  if (!set.length) return list;
  return list.flatMap((x): Change[] => {
    if (dragged ? !x.profile : !x.id.startsWith('overlay:camera:') || !x.fb?.params) return [x];
    const left = (o: Record<string, unknown>, name: (k: string) => string) => Object.fromEntries(Object.entries(o).filter(([k]) => !set.includes(name(k))));
    if (dragged) {
      const profile = left(x.profile!, (k) => k);
      return Object.keys(profile).length === Object.keys(x.profile!).length ? [x] : Object.keys(profile).length ? [{ ...x, profile }] : [];
    }
    const params = left(x.fb!.params!, (k) => `camoverlay.${k}`);
    if (Object.keys(params).length === Object.keys(x.fb!.params!).length) return [x];
    const { params: _p, ...rest } = x.fb!;
    const fb = { ...rest, ...(Object.keys(params).length ? { params } : {}) };
    return Object.keys(fb).length ? [{ ...x, fb }] : [];
  });
}
/** Changes over changes: a later one of the same thing adds to it, or takes its place when one of them is a "no". */
export function layered(under: Change[], over: Change[]): Change[] {
  let out = new Map(under.map((c) => [c.id, c]));
  for (const c of over) {
    out = new Map(withoutCamera([...out.values()], c).map((x) => [x.id, x]));
    const old = out.get(c.id);
    out.delete(c.id);
    const next = old?.fb && c.fb && !old.action && !c.action ? { ...c, fb: added(old.fb, c.fb) } : c;
    out.set(c.id, next !== c && c.asked !== undefined ? askedAt(next, old, c.asked) : next);
  }
  return [...out.values()];
}
/** Whether something else was asked for this part, and the review does not show it yet: a change back to what the review
 * shows is a choice too then, not "no change". `fields` of a decision or its `params`, or values for the whole video. */
export function askedElse(held: Change[], id: string, fields: string[]): boolean {
  return held.some((c) => (c.id === id && (c.action === 'reject' || fields.some((f) => f in (c.fb ?? {}) || f in (c.fb?.params ?? {})))) || fields.some((f) => f in (c.profile ?? {})));
}
/** All that is on the picture, in the order it was asked for: what the run or the edit has, what waits in the list, and the
 * "no" of the list of decisions. */
export function editOrder(held: Change[], hand: Change[], votes: Record<string, { action: string } | undefined>, voted: Record<string, number>) {
  const no = Object.entries(votes).flatMap(([id, v]): Change[] => (v?.action === 'reject' ? [{ id, action: 'reject', label: '', asked: voted[id] }] : []));
  const pending = new Set(hand);
  const ordered = [...held, ...hand, ...no].flatMap((c) => {
    const edits = c.earlier && c.fb
      ? parts(c.fb).map(([k, fb]) => ({ ...c, fb, asked: c.earlier![k] ?? c.asked, earlier: undefined }))
      : [c];
    return edits.map((part) => ({ part, original: c }));
  }).sort((a, b) => (a.part.asked ?? 0) - (b.part.asked ?? 0));
  // The server already has chat and applied edits. Send each pending decision once, at its last edit.
  const send = new Set<Change>();
  for (const { original } of ordered) if (pending.has(original)) {
    send.delete(original);
    send.add(original);
  }
  return { live: layered([], ordered.map((x) => x.part)), pending: [...send] };
}

export function inOrder(...args: Parameters<typeof editOrder>): Change[] {
  return editOrder(...args).live;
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
  /** When each message reached this page: the server's clock can be another one. */
  private came = new Map<string, number>();

  constructor(private readonly ask: (rev?: string) => Promise<LiveAnswer>, private readonly settled: (w: Waiting) => void) {}

  /** Keep messages separate until they have been ordered with the edits by hand. */
  get requests(): Change[] {
    const said = this.waiting.filter((w) => w.state === 'waiting').flatMap((w) => read(w.changes).map((c) => ({ ...c, asked: this.came.get(w.id) })));
    return [...this.kept.map((k) => k.change), ...said];
  }
  get held(): Change[] { return inOrder(this.requests, [], {}, {}); }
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
      this.kept = this.kept.filter((k) => next.stamps[stampOf(k.change, next.stamps)] === k.stamp);
    }
    for (const w of got.waiting) if (!this.came.has(w.id)) this.came.set(w.id, this.known ? Date.now() : (w.at ?? 0) * 1000);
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
    // each on its own: when a message is undone, what was asked before it stays
    this.kept = [...this.kept, ...changes.map((c) => ({ change: { ...c, asked: c.asked ?? Date.now() }, stamp: stamps[stampOf(c, stamps)], from }))];
  }
  /** What a message changed, written now (`from`: its answer). */
  keepSaid(changes: DirectionAnswer['changes'] | undefined, from: string, sent?: number | string): void {
    const asked = typeof sent === 'string' ? this.came.get(sent) : sent;
    this.keep(read(changes).map((c) => ({ ...c, asked })), from);
  }
  /** A message the run will pick up: on the picture before the next look. */
  heard(w: Waiting, asked = Date.now()): void {
    this.came.set(w.id, asked);
    if (!this.waiting.some((x) => x.id === w.id)) this.waiting = [...this.waiting, w];
  }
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
