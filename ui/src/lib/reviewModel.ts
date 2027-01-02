// The review pack (R2) as one decision list in output time, plus the feedback a person gives on it. Pure.
import type { Feedback, FeedbackDecision, FeedbackNote, NoteMark, ReviewPack, SignoffGroup } from './types';
import { applies, DECISION_ID, patchFields, PROPOSED, type Change } from './changes';
import { overlayName, plainOverlay, plainReasons, plainTrim } from './decisionText';
import { layerOrder } from './plugins';

export type DecisionKind = 'chapter' | 'cut' | 'removed' | 'trim' | 'graphic' | 'overlay' | 'move' | 'caption' | 'picture' | 'sound';

export interface Decision {
  id: string;
  rev: string;
  kind: DecisionKind;
  /** Output time span; a removed sentence is a point (t0 == t1) where it was cut out. */
  t0: number;
  t1: number;
  label: string;
  text: string;
  reason?: string;
  /** A piece or a removed stretch without words: its place in the recording (seconds), for its picture. */
  shot?: { t0: number; t1: number };
  stale: boolean;
  /** Whether feedback can approve / reject it (rushes.feedback/1 ids; a word trim is shown, not voted on). */
  votable: boolean;
}

const ORDER: Record<DecisionKind, number> = { chapter: 0, cut: 1, removed: 2, trim: 3, graphic: 4, overlay: 5, move: 6, caption: 7, picture: 5, sound: 8 };

const SOUND: Record<string, string> = { music: 'Music', ambience: 'Room sound', sfx: 'Sound effect' };

function trim(s: string | undefined, n = 140): string {
  const t = (s ?? '').replace(/\s+/g, ' ').trim();
  return t.length > n ? `${t.slice(0, n - 1)}…` : t;
}

const silent = (e: { src0: number; src1: number }, words?: unknown[]) => (words?.length ? {} : { shot: { t0: e.src0, t1: e.src1 } });

export function decisions(pack: ReviewPack): Decision[] {
  const out: Decision[] = [];
  const cuts = [...pack.cuts].sort((a, b) => a.out0 - b.out0);
  for (const c of cuts)
    out.push({ id: c.id, rev: c.rev, kind: 'cut', t0: c.out0, t1: c.out1, label: `Piece ${c.n}`, text: trim(c.text) || trim(c.reason) || 'A piece without words', ...silent(c, c.sids), stale: c.stale, votable: true });
  for (const r of pack.removed) {
    // Where it was cut out: the output start of the first kept piece after it (the end of the video otherwise).
    const after = cuts.find((c) => c.src0 >= r.src1 - 1e-6);
    const t = after ? after.out0 : pack.runtime;
    out.push({ id: r.id, rev: r.rev, kind: 'removed', t0: t, t1: t, label: 'Removed', text: [trim(r.text) || 'A part without words', r.reasons.length ? plainReasons(r.reasons) : ''].filter(Boolean).join(' · '), ...silent(r, r.text ? [1] : []), stale: r.stale, votable: true });
  }
  // Trims are in take time: placed where that source time plays in the output (a cut trim, at its junction).
  const outAt = (src: number): number => {
    const c = cuts.find((x) => x.src0 - 1e-6 <= src && src <= x.src1 + 1e-6) ?? cuts.find((x) => x.src0 >= src - 1e-6);
    return c ? Math.max(c.out0, Math.min(c.out1, c.out0 + (src - c.src0))) : pack.runtime;
  };
  for (const tr of Array.isArray(pack.trims) ? pack.trims : []) {
    if (typeof tr?.src0 !== 'number') continue;
    const t = outAt(tr.src0);
    out.push({ id: tr.id, rev: tr.rev, kind: 'trim', t0: t, t1: t, label: 'Trim', text: trim(plainTrim(tr)), stale: !!tr.stale, votable: false });
  }
  for (const m of Array.isArray(pack.moves) ? pack.moves : []) {
    if (typeof m?.out0 !== 'number') continue;
    const zoom = typeof m.scale0 === 'number' && typeof m.scale1 === 'number' ? `Zoom ${Math.round(m.scale0 * 100)}% to ${Math.round(m.scale1 * 100)}%` : '';
    out.push({ id: m.id, rev: m.rev, kind: 'move', t0: m.out0, t1: typeof m.out1 === 'number' ? m.out1 : m.out0, label: /^(punch-in|region-punch-in|reaction-punch-in|push-in|pull-out|screen-zoom|ken-burns)$/.test(m.kind) ? 'Camera zoom' : 'Camera movement', text: zoom, reason: m.reason, stale: !!m.stale, votable: true });
  }
  for (const c of pack.chapters)
    out.push({ id: c.id, rev: c.rev, kind: 'chapter', t0: c.t, t1: c.t, label: 'Chapter', text: c.title, stale: c.stale, votable: true });
  for (const g of pack.graphics) {
    // The phrase card also carries word timings, colours and animation settings.
    const words = g.kind === 'phrase-card' || g.kind === 'title-card'
      ? [g.params?.title, g.params?.subtitle] : Object.values(g.params ?? {});
    const p = g.template === 'orbit/clean' ? '3D orbit'
      : g.template === 'three-layers/clean' ? layerOrder(g.params?.order)
      : words.filter((v) => typeof v === 'string' && v.trim()).join(' · ');
    out.push({ id: g.id, rev: g.rev, kind: 'graphic', t0: g.out0, t1: g.out1, label: titleCase(g.kind), text: trim(p || g.template), stale: g.stale, votable: true });
  }
  for (const o of pack.overlays)
    out.push({ id: o.id, rev: o.rev, kind: 'overlay', t0: o.out0, t1: o.out1, label: overlayName(String(o.kind)), text: plainOverlay(String(o.owner)), stale: o.stale, votable: true });
  for (const [list, label] of [[pack.broll, 'Extra footage'], [pack.cards, 'Source card'], [pack.layout, 'Full-screen camera']] as const)
    for (const b of list ?? []) out.push({ id: b.id, rev: b.rev, kind: 'picture', t0: b.out0, t1: b.out1, label, text: trim(b.phrase || b.text || b.kind), reason: b.reason, stale: b.stale, votable: true });
  for (const x of pack.sound ?? [])
    if (x.out0 != null && x.out1 != null && x.choice !== 'none') out.push({ id: x.id, rev: x.rev, kind: 'sound', t0: x.out0, t1: x.out1, label: SOUND[x.kind] ?? 'Sound', text: trim(x.choice), reason: x.reason, stale: x.stale, votable: true });
  for (const c of pack.captions)
    out.push({ id: c.id, rev: c.rev, kind: 'caption', t0: c.t0, t1: c.t1, label: 'Caption', text: trim(c.text), stale: c.stale, votable: true });
  for (const d of out) if (d.votable) d.votable = DECISION_ID.test(d.id);
  return out.sort((a, b) => a.t0 - b.t0 || ORDER[a.kind] - ORDER[b.kind] || a.id.localeCompare(b.id));
}

function titleCase(s: string): string {
  const t = s.replace(/[-_]+/g, ' ');
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/**
 * The decision the playhead is in: among the spans that contain t, the one that started last (ties: the later in
 * list order, so a caption inside a piece wins over the piece). Points (removed, chapters) count for 0.25 s.
 */
export function currentIndex(list: Decision[], t: number, kinds?: Set<DecisionKind>, picked?: string | null): number {
  let best = -1;
  for (let i = 0; i < list.length; i++) {
    const d = list[i];
    if (kinds && !kinds.has(d.kind)) continue;
    const end = d.t1 > d.t0 ? d.t1 : d.t0 + 0.25;
    if (d.t0 <= t + 1e-6 && t < end) {
      if (picked && d.id === picked) return i;
      if (best < 0 || d.t0 >= list[best].t0) best = i;
    }
  }
  return best;
}

// ---- feedback

export interface Vote {
  action: 'approve' | 'reject';
  rev: string;
  note?: string;
}

export interface FeedbackState {
  votes: Record<string, Vote>;
  notes: FeedbackNote[];
  dirty: boolean;
}

export function emptyFeedback(): FeedbackState {
  return { votes: {}, notes: [], dirty: false };
}

/** Toggle: the same action twice clears the vote. */
export function vote(s: FeedbackState, d: Pick<Decision, 'id' | 'rev'>, action: 'approve' | 'reject'): FeedbackState {
  const votes = { ...s.votes };
  if (votes[d.id]?.action === action) delete votes[d.id];
  else votes[d.id] = { action, rev: d.rev, note: votes[d.id]?.note };
  return { ...s, votes, dirty: true };
}

/** Each decision has one pending choice. A new vote replaces its edit. An edit replaces an earlier
 * vote. Consecutive edits on the same revision can change different fields of that one choice. */
export function resolveChoices(fb: FeedbackState, changes: Change[], previous: FeedbackState['votes']) {
  const votes = { ...fb.votes };
  const pending: Change[] = [];
  const byId = new Map<string, number>();
  for (const c of changes) {
    if (!applies(c)) {
      pending.push(c);
      continue;
    }
    if (votes[c.id] && votes[c.id].action !== previous[c.id]?.action) continue;
    delete votes[c.id];
    const i = byId.get(c.id);
    if (i === undefined) {
      byId.set(c.id, pending.length);
      pending.push(c);
      continue;
    }
    const old = pending[i];
    pending[i] = old.fb && c.fb && old.rev === c.rev ? { ...c, fb: patchFields(old.fb, c.fb) } : c;
  }
  return { fb: { ...fb, votes }, changes: pending };
}

export function addNote(s: FeedbackState, t: number, text: string, mark?: NoteMark | null): FeedbackState {
  const clean = text.trim();
  if (!clean) return s;
  const notes = [...s.notes, { t: Math.round(t * 1000) / 1000, text: clean, ...(mark ? { mark } : {}) }].sort((a, b) => a.t - b.t);
  return { ...s, notes, dirty: true };
}

export function removeNote(s: FeedbackState, index: number): FeedbackState {
  return { ...s, notes: s.notes.filter((_, i) => i !== index), dirty: true };
}

export function toFeedback(s: FeedbackState): Feedback {
  const decisions: FeedbackDecision[] = Object.entries(s.votes)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([id, v]) => ({ id, ...(v.rev ? { rev: v.rev } : {}), action: v.action, ...(v.note ? { note: v.note } : {}) }));
  return { schema: 'rushes.feedback/1', decisions, notes: s.notes };
}

export function fromFeedback(fb: Feedback | null | undefined): FeedbackState {
  const s = emptyFeedback();
  if (!fb) return s;
  for (const e of fb.decisions ?? []) {
    if (e.note?.startsWith(PROPOSED)) continue; // a proposed reject (a typed direction) is a pending change, not a vote
    if (e.action === 'approve' || e.action === 'reject') s.votes[e.id] = { action: e.action, rev: e.rev ?? '', note: e.note };
  }
  s.notes = (fb.notes ?? []).filter((n) => !n.text.startsWith(PROPOSED));
  return s;
}

/** How many rejects Apply would act on. One for a decision the edit no longer has was applied already, from the command
 *  line or by an agent, which leave feedback.json as it was. */
export function openRejects(s: FeedbackState, list: Decision[]): number {
  return list.filter((d) => s.votes[d.id]?.action === 'reject').length;
}

/** A vote given on an earlier rev of the decision: the decision changed since. */
export function outdated(s: FeedbackState, d: Decision): boolean {
  const v = s.votes[d.id];
  return !!v && !!v.rev && v.rev !== d.rev;
}

export function tally(s: FeedbackState, list: Decision[]): { approved: number; rejected: number; open: number } {
  let approved = 0;
  let rejected = 0;
  list = list.filter((d) => d.votable);
  for (const d of list) {
    const v = s.votes[d.id];
    if (v?.action === 'approve') approved++;
    else if (v?.action === 'reject') rejected++;
  }
  return { approved, rejected, open: list.length - approved - rejected };
}

// ---- sign-off (R5): unsigned is shown as "missing"
export type SignoffView = 'signed' | 'stale' | 'missing';

export function signoffView(g: SignoffGroup): SignoffView {
  return g.state === 'signed' ? 'signed' : g.state === 'stale' ? 'stale' : 'missing';
}

/** The next group to sign: the first that is not signed, if it can be signed now. */
export function nextToSign(groups: SignoffGroup[]): SignoffGroup | null {
  const g = groups.find((x) => x.state !== 'signed');
  return g && g.can_sign ? g : null;
}
