// Proposed changes and how they reach the feedback file (rushes.feedback/1).
//
// The feedback file takes `change` only where `rushes feedback apply` can apply it: a caption's text, a chapter's
// title, a graphic's params / hold / place, an overlay owner's params (safe profile keys), a camera move's framing
// (params centre / scale), the start and length (time / hold) of a graphic, a caption or a camera move, a kept piece's dragged edges (edges src0 / src1, take seconds; lib/cutEdges.ts) and single
// words (words out / back; lib/words.ts), a B-roll
// span's length and start (hold / time). A typed direction the parser understood (`rushes feedback parse`,
// fromDirection) can also propose a reject: it is written with a PROPOSED note, so a reload keeps it a pending change
// and not a vote. Per-take profile values (the captions band's `captions.position`) go in the file's own
// `profile` (reviewed keys only), which apply writes to edits.json. Every other edit the reviewer makes by hand (a
// caption shifted, a reply without a thread service) is still written down, so the agent
// driving Rushes sees it and can act on it or talk about it: as a note at its output time, or as a line of the free
// text when it has no time. Those lines start with PROPOSED, so a reload turns them back into changes instead of
// plain notes; `[set k=v ...]` on such a line names profile values a run would pass.
import type { ChangeFields, DirectionAnswer, DraftFinding, Feedback, FeedbackDecision, FeedbackNote } from './types';

export const PROPOSED = '[proposed] ';
export const DECISION_ID = /^(cut|removed|chapter|caption|move|cover|broll|card|layout|intro|cold_open|split|sfx|music|ambience|graphic:[a-z0-9-]+|overlay:[a-z0-9-]+):[0-9a-f]{7,}(-[0-9]+)?$/;

export interface Change {
  id: string;
  rev?: string;
  /** What the reviewer did, in plain words (shown in the pending list, and the note text for the agent). */
  label: string;
  /** Output time it belongs to, when it has one: it becomes a note at that time. */
  t?: number;
  /** Fields a `change` decision carries; only for decision ids whose section takes them. */
  fb?: ChangeFields;
  /** A proposed reject (a typed direction: remove this, put this back) instead of a change. */
  action?: 'reject';
  /** Profile values (SAFE_SET_KEYS) the change needs on the re-run, as `key=value`. */
  set?: string[];
  /** Per-take profile values (SAFE_SET_KEYS) the change writes: the feedback file's `profile`. */
  profile?: Record<string, unknown>;
  /** The earliest stage the change affects (what a re-run starts from). */
  stage?: string;
  /** Anything else the view keeps for itself (undo labels, the dragged value). */
  value?: unknown;
  /** When it was asked for, ms on this page's clock; none for one that was there before the page was opened. */
  asked?: number;
  /** When fields kept from an earlier edit were last changed. */
  earlier?: Record<string, number>;
  /** Keep the question reference in the existing free-text feedback across reloads. */
  answer?: boolean;
}

/** The choices Python orders separately (feedback._parts). A start and its anchor always travel together. */
export function parts(fb: ChangeFields): [string, ChangeFields][] {
  return Object.entries(fb).flatMap(([key, value]): [string, ChangeFields][] => {
    if (key === 'on' || value === undefined) return [];
    if (key === 'time') return [[key, { time: fb.time, ...(fb.on ? { on: fb.on } : {}) }]];
    if (key === 'params' || key === 'edges') return Object.entries(value).map(([k, v]) => [`${key}.${k}`, { [key]: { [k]: v } }]);
    if (key === 'words') return Object.entries(fb.words!).flatMap(([way, refs]) => refs.map((ref): [string, ChangeFields] => [`words.${ref}`, { words: { [way]: [ref] } }]));
    return [[key, { [key]: value }]];
  });
}

export function askedAt(c: Change, old: Change | undefined, now: number): Change {
  if (c === old) return c;
  const { earlier: _, ...next } = c;
  if (!old) return { ...next, asked: now };
  const asks = (x: Change) => JSON.stringify([x.fb, x.action, x.profile]);
  if (asks(old) === asks(c)) return { ...next, asked: old.asked, earlier: old.earlier };
  const before = new Map(parts(old.fb ?? {}));
  const earlier = Object.fromEntries(parts(c.fb ?? {}).filter(([k, v]) => JSON.stringify(before.get(k)) === JSON.stringify(v))
    .map(([k]) => [k, old.earlier?.[k] ?? old.asked ?? 0]));
  return { ...next, asked: now, ...(Object.keys(earlier).length ? { earlier } : {}) };
}

/** The parts of a layer's change that say something of their own: where it was put, and what else was done to it. */
export type Part = 'time' | 'rest';
const PART = ' · ';
const isTime = (part: string) => / (starts at|lasts) \d/.test(part);
/** The changes with one part of a layer's change set anew, or taken off (`fields` null); the other part stays. */
export function withPart(changes: Change[], d: { id: string; rev?: string; t: number; stage: string }, part: Part, fields: ChangeFields | null, says: string): Change[] {
  const [old, others] = [changes.find((c) => c.id === d.id && !c.action), changes.filter((c) => c.id !== d.id)];
  const { time, on, hold, ...rest } = old?.fb ?? {};
  const timing = { ...(time !== undefined ? { time, ...(on ? { on } : {}) } : {}), ...(hold !== undefined ? { hold } : {}) };
  const fb: ChangeFields = part === 'time' ? { ...rest, ...fields } : { ...timing, ...fields };
  if (!Object.keys(fb).length) return others;
  const said = (old?.label ?? '').split(PART);
  const label = (part === 'time' ? [...said.filter((x) => x && !isTime(x)), fields ? says : ''] : [fields ? says : '', ...said.filter(isTime)]).filter(Boolean).join(PART);
  return [...others, { id: d.id, ...(d.rev ? { rev: d.rev } : {}), fb, t: d.t, stage: d.stage, label }];
}

export function draftCorrection(f: DraftFinding): Change | null {
  const d = f.decision;
  if (f.kind !== 'caption' || d?.action !== 'change' || !d.id.startsWith('caption:') || !d.text || !d.rev) return null;
  return { id: d.id, rev: d.rev, fb: { text: d.text }, stage: 'captions', label: f.reason, t: f.time };
}

const FIELDS = ['text', 'title', 'params', 'hold', 'place', 'edges', 'words', 'time', 'on'] as const;
const r3 = (v: number) => Math.round(v * 1000) / 1000;
const SECTION_FIELDS: Record<string, (keyof ChangeFields)[]> = {
  caption: ['text', 'time', 'on', 'hold'],
  chapter: ['title'],
  graphic: ['params', 'hold', 'place', 'time'],
  overlay: ['params'],
  move: ['params', 'time', 'on', 'hold'],
  cut: ['edges', 'words'],
  broll: ['hold', 'time', 'on'],
};
/** The stage a change of a decision re-runs from, for one read back from the file (which does not say it). An overlay's
 * is its owner, which its id does not name. */
const SECTION_STAGE: Record<string, string> = { caption: 'captions', chapter: 'plan', graphic: 'graphics', move: 'moves', cut: 'cut', broll: 'broll' };
/** The stage a profile key belongs to (what re-runs when it changes). */
export const stageOfKey = (k: string) => k.split('.', 1)[0];

/** True when the change can be a `change` decision the apply step understands. */
export function isDecisionChange(c: Change): boolean {
  if (!c.fb || !DECISION_ID.test(c.id)) return false;
  const allowed = SECTION_FIELDS[c.id.split(':', 1)[0]] ?? [];
  const given = Object.keys(c.fb) as (keyof ChangeFields)[];
  return given.length > 0 && given.every((f) => allowed.includes(f));
}

/** Apply can do it. Anything else (a direction nothing understood, a hand note) is only kept as a note. */
export function applies(c: Change): boolean {
  return Object.keys(c.profile ?? {}).length > 0 || (c.action === 'reject' && DECISION_ID.test(c.id)) || isDecisionChange(c);
}

function line(c: Change): string {
  if (c.answer) return PROPOSED + '[answer ' + encodeURIComponent(c.id) + '] ' + c.label.replace(/\s+/g, ' ');
  return PROPOSED + c.label + (c.set?.length ? ` [set ${c.set.join(' ')}]` : '');
}

/** The feedback file with the changes folded in: decision changes replace a vote on the same id. */
export function withChanges(f: Feedback, changes: Change[]): Feedback {
  const decisions: FeedbackDecision[] = [...(f.decisions ?? [])];
  const notes: FeedbackNote[] = [...(f.notes ?? [])];
  const text: string[] = f.text ? [f.text] : [];
  const profile: Record<string, unknown> = { ...(f.profile ?? {}) };
  for (const c of changes) {
    if (c.profile && Object.keys(c.profile).length) Object.assign(profile, c.profile);
    else if (c.action === 'reject' && DECISION_ID.test(c.id)) {
      const d: FeedbackDecision = { id: c.id, ...(c.rev ? { rev: c.rev } : {}), action: 'reject', note: PROPOSED + c.label };
      const i = decisions.findIndex((x) => x.id === c.id);
      if (i >= 0) decisions[i] = d;
      else decisions.push(d);
    } else if (isDecisionChange(c)) {
      const i = decisions.findIndex((d) => d.id === c.id);
      const d: FeedbackDecision = { id: c.id, ...(c.rev ? { rev: c.rev } : {}), action: 'change', ...c.fb, note: c.label };
      if (i >= 0) decisions[i] = d;
      else decisions.push(d);
    } else if (typeof c.t === 'number') notes.push({ t: r3(Math.max(0, c.t)), text: line(c) });
    else text.push(line(c));
  }
  notes.sort((a, b) => a.t - b.t);
  return { schema: 'rushes.feedback/1', decisions, notes, ...(text.length ? { text: text.join('\n') } : {}), ...(Object.keys(profile).length ? { profile } : {}) };
}

/** Everything a change asks for is in this feedback file: each field, and each word, edge and value on its own. */
export function within(c: Change, sent: Feedback): boolean {
  const pieces = (d?: FeedbackDecision): string[] => {
    if (!d) return [];
    if (d.action !== 'change') return [d.action];
    return Object.entries(d).filter(([k]) => !['id', 'rev', 'note', 'action'].includes(k)).flatMap(([k, v]) => {
      if (k === 'words') return Object.entries(v as Record<string, string[]>).flatMap(([way, refs]) => refs.map((r) => `${way} ${r}`));
      if (k === 'edges' || k === 'params') return Object.entries(v as object).map(([p, x]) => JSON.stringify([k, p, x]));
      return [JSON.stringify([k, v])];
    });
  };
  const was = new Set(pieces((sent.decisions ?? []).find((d) => d.id === c.id)));
  return pieces(withChanges({ schema: 'rushes.feedback/1', decisions: [], notes: [] }, [c]).decisions?.[0]).every((p) => was.has(p));
}

function parse(raw: string): { label: string; set?: string[] } {
  const body = raw.slice(PROPOSED.length);
  const m = body.match(/^(.*) \[set ([^\]]+)\]$/);
  return m ? { label: m[1], set: m[2].split(' ') } : { label: body };
}

/** The changes a saved feedback file holds (the inverse of withChanges for what it wrote). */
export function changesFrom(f: Feedback | null | undefined): Change[] {
  if (!f) return [];
  const out: Change[] = [];
  for (const d of f.decisions ?? []) {
    if (d.action === 'reject' && d.note?.startsWith(PROPOSED)) out.push({ id: d.id, ...(d.rev ? { rev: d.rev } : {}), action: 'reject', label: d.note.slice(PROPOSED.length) });
    if (d.action !== 'change') continue;
    const fb: ChangeFields = {};
    for (const k of FIELDS) if (d[k] !== undefined) (fb as Record<string, unknown>)[k] = d[k];
    const stage = SECTION_STAGE[d.id.split(':', 1)[0]];
    out.push({ id: d.id, ...(d.rev ? { rev: d.rev } : {}), label: d.note ?? 'change', fb, ...(stage ? { stage } : {}) });
  }
  for (const [k, v] of Object.entries(f.profile ?? {})) out.push({ id: `profile:${k}`, label: `${k} ${String(v)}`, profile: { [k]: v }, stage: stageOfKey(k) });
  (f.notes ?? []).forEach((n, i) => {
    if (n.text.startsWith(PROPOSED)) out.push({ id: `note:${n.t}:${i}`, t: n.t, ...parse(n.text) });
  });
  (f.text ?? '').split('\n').forEach((l, i) => {
    if (!l.startsWith(PROPOSED)) return;
    const answer = l.slice(PROPOSED.length).match(/^\[answer ([^\]]+)\] (.+)$/);
    if (answer) {
      try {
        out.push({ id: decodeURIComponent(answer[1]), label: answer[2], answer: true });
        return;
      } catch { /* preserve malformed feedback as text */ }
    }
    out.push({ id: `text:${i}`, ...parse(l) });
  });
  return out;
}

/** The id of an applied change the review has no part for, such as another take of a line: only the update shows it. */
export const UNPLACED = 'chat:';
/** What `rushes feedback parse` proposed for a typed direction, as pending changes in its plain words. */
export function fromDirection(a: DirectionAnswer): Change[] {
  return a.changes.map((c) => {
    const base = { label: c.say, ...(c.stage ? { stage: c.stage } : {}), ...(typeof c.t === 'number' ? { t: c.t } : {}) };
    if (c.profile) {
      const k = Object.keys(c.profile)[0];
      return { id: `profile:${k}`, profile: c.profile, ...base };
    }
    const d = c.decision;
    if (!d) return { id: `${UNPLACED}${c.say}`, ...base };
    const rev = d.rev ? { rev: d.rev } : {};
    if (d.action === 'reject') return { id: d.id, ...rev, action: 'reject' as const, ...base };
    const fb: ChangeFields = {};
    for (const k of FIELDS) if (d[k] !== undefined) (fb as Record<string, unknown>)[k] = d[k];
    return { id: d.id, ...rev, fb, ...base };
  });
}

/** Free text the reviewer wrote that is not a proposed change (kept as it was). */
export function plainText(f: Feedback | null | undefined): string {
  return (f?.text ?? '')
    .split('\n')
    .filter((l) => l && !l.startsWith(PROPOSED))
    .join('\n');
}
