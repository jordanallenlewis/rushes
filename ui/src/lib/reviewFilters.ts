// The review list's filters, a decision's state, and which of the agent's own accounts (its reasons, how sure it
// was, what it turned down) belongs to which decision of the review pack. Pure.
import type { Beat, Part } from './storyboard';
import type { CutEntry, ReviewPack } from './types';
import type { Decided } from './agentModel';
import { worthALook } from './decisionGroups';
import { outdated, type Decision, type DecisionKind, type FeedbackState } from './reviewModel';

export type FilterId = 'all' | 'worth' | 'unsure' | 'cuts' | 'captions' | 'graphics';
export type RowState = 'open' | 'kept' | 'rejected';

/** Under this confidence the agent counts as unsure (the same line the agent panel draws). */
export const UNSURE_BELOW = 0.7;
/** A point decision (a removed sentence, a chapter) is matched this far around its time. */
const NEAR = 0.75;

const KINDS: Partial<Record<FilterId, DecisionKind[]>> = {
  cuts: ['cut', 'removed', 'trim'],
  captions: ['caption'],
  graphics: ['graphic', 'overlay', 'chapter', 'move', 'picture'],
};

export const FILTERS: { id: FilterId; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'worth', label: 'Worth a look' },
  { id: 'unsure', label: 'Unsure' },
  { id: 'cuts', label: 'Cuts' },
  { id: 'captions', label: 'Captions' },
  { id: 'graphics', label: 'Graphics' },
];

const family = (id: string) => id.split(':')[0];

/**
 * The agent's account of each review decision, by decision id. The same id joins first. The agent names some
 * decisions before the stage has written them (its id is then not the pack's): those join the nearest decision of
 * the same family whose span holds the agent's video time. Each account is used once.
 */
export function joinAgent(list: Decision[], decided: Decided[]): Map<string, Decided> {
  const out = new Map<string, Decided>();
  const ids = new Set(list.map((d) => d.id));
  const loose: Decided[] = [];
  for (const a of decided) {
    if (!a.decision) continue;
    if (ids.has(a.decision)) { if (!out.has(a.decision)) out.set(a.decision, a); }
    else if (a.video_t != null) loose.push(a);
  }
  for (const a of loose) {
    const t = a.video_t as number;
    let best: Decision | null = null;
    let bestGap = Infinity;
    for (const d of list) {
      if (out.has(d.id) || family(d.id) !== family(a.decision as string)) continue;
      const end = Math.max(d.t1, d.t0);
      if (t < d.t0 - NEAR || t > end + NEAR) continue;
      const gap = t < d.t0 ? d.t0 - t : t > end ? t - end : 0;
      if (gap < bestGap) { best = d; bestGap = gap; }
    }
    if (best) out.set(best.id, a);
  }
  return out;
}

export const isUnsure = (a: Decided | undefined | null): boolean => a?.confidence != null && Number.isFinite(a.confidence) && a.confidence < UNSURE_BELOW;

/** The review decisions the agent's "worth a look" picks point at. */
export function worthIds(joined: Map<string, Decided>): Set<string> {
  const picks = new Set(worthALook([...joined.values()]).map((d) => d.id));
  const out = new Set<string>();
  for (const [id, a] of joined) if (picks.has(a.id)) out.add(id);
  return out;
}

export function filterDecisions(list: Decision[], filter: FilterId, joined: Map<string, Decided> = new Map(), worth: Set<string> = new Set()): Decision[] {
  if (filter === 'all') return list;
  if (filter === 'worth') return list.filter((d) => worth.has(d.id));
  if (filter === 'unsure') return list.filter((d) => isUnsure(joined.get(d.id)));
  const kinds = KINDS[filter] ?? [];
  return list.filter((d) => kinds.includes(d.kind));
}

export function rowState(fb: FeedbackState, d: Decision): RowState {
  const v = fb.votes[d.id]?.action;
  return v === 'approve' ? 'kept' : v === 'reject' ? 'rejected' : 'open';
}

/**
 * Where the selection goes once a row is resolved: the next row after it that is still open and can be voted on,
 * else the first open one before it, else it stays.
 */
export function nextOpen(shown: Decision[], fb: FeedbackState, from: string): Decision | null {
  const at = shown.findIndex((d) => d.id === from);
  const open = (d: Decision) => d.votable && d.id !== from && rowState(fb, d) === 'open';
  return shown.slice(at + 1).find(open) ?? shown.slice(0, Math.max(0, at)).find(open) ?? null;
}

/** A short word for the kind, as the list's first line says it. */
export const KIND_WORD: Record<DecisionKind, string> = {
  cut: 'Cut', removed: 'Cut', trim: 'Trim', caption: 'Caption', chapter: 'Chapter', graphic: 'Graphic', overlay: 'Overlay', move: 'Camera', picture: 'Picture', sound: 'Sound',
};

/** Keep the strip, the Parts list and timeline markers on the same revision of the cut. */
export function inVideo(d: Decision, fb: FeedbackState): boolean {
  const reversed = rowState(fb, d) === 'rejected' && !outdated(fb, d);
  return d.kind === 'cut' ? !reversed : d.kind === 'removed' && reversed;
}

export function checksFor(list: Decision[], joined: Map<string, Decided>, fb: FeedbackState, answered: Set<string>): Decision[] {
  const worth = worthIds(joined);
  return list.filter(d => d.votable && !answered.has(d.id) && (outdated(fb, d) ||
    (rowState(fb, d) === 'open' && (d.stale || isUnsure(joined.get(d.id)) || worth.has(d.id) || d.reason?.endsWith('?')))));
}

/** Cut boundaries can grow into a pause or split a part. Only join a cut to an unambiguous
 * recording and part, never by its position (a part may have moved since the render). */
export function partsOfCuts(cuts: CutEntry[], parts: Part[], beats: Map<string, Beat>, main?: string, approved?: ReviewPack['storyboard_parts']) {
  const result = new Map<string, Part>();
  for (const c of cuts) {
    if (c.cold_open) continue;
    if (approved && c.sids.length) {
      const matches = approved.filter(p => c.sids.some(sid => p.sids.includes(sid)));
      if (matches.length === 1 && c.sids.every(sid => matches[0].sids.includes(sid))) {
        const part = parts.find(p => p.id === matches[0].id);
        if (part) result.set(c.id, part);
      }
      continue;
    }
    const file = c.rush === 'main' ? main : c.rush;
    const middle = (c.src0 + c.src1) / 2;
    const matching = parts.filter(p => {
      const at = beats.get(p.id)?.at;
      return at && at.file === file && at.t0 <= middle && middle < at.t1;
    });
    if (matching.length === 1) result.set(c.id, matching[0]);
  }
  return result;
}
