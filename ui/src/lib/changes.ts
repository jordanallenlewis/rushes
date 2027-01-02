// Proposed changes and how they reach the feedback file (rushes.feedback/1).
//
// The feedback file takes `change` only where `rushes feedback apply` can apply it: a caption's text, a chapter's
// title, a graphic's params / hold / place, an overlay owner's params (safe profile keys), a camera move's framing
// (params centre / scale), a kept piece's dragged edges (edges src0 / src1, take seconds; lib/cutEdges.ts) and single
// words (words out / back; lib/words.ts), a B-roll
// span's length and start (hold / time). A typed direction the parser understood (`rushes feedback parse`,
// fromDirection) can also propose a reject: it is written with a PROPOSED note, so a reload keeps it a pending change
// and not a vote. Per-take profile values (the captions band's `captions.position`) go in the file's own
// `profile` (reviewed keys only), which apply writes to edits.json. Every other edit the reviewer makes by hand (a
// caption shifted, a reply without a thread service) is still written down, so the agent
// driving Rushes sees it and can act on it or talk about it: as a note at its output time, or as a line of the free
// text when it has no time. Those lines start with PROPOSED, so a reload turns them back into changes instead of
// plain notes; `[set k=v ...]` on such a line names profile values a run would pass.
import { sayLabel, sayValue } from './styleWords';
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
  /** Keep the question reference in the existing free-text feedback across reloads. */
  answer?: boolean;
}

export function draftCorrection(f: DraftFinding): Change | null {
  const d = f.decision;
  if (f.kind !== 'caption' || d?.action !== 'change' || !d.id.startsWith('caption:') || !d.text || !d.rev) return null;
  return { id: d.id, rev: d.rev, fb: { text: d.text }, stage: 'captions', label: f.reason, t: f.time };
}

const r3 = (v: number) => Math.round(v * 1000) / 1000;
const SECTION_FIELDS: Record<string, (keyof ChangeFields)[]> = {
  caption: ['text'],
  chapter: ['title'],
  graphic: ['params', 'hold', 'place', 'time'],
  overlay: ['params'],
  move: ['params'],
  cut: ['edges', 'words', 'sid'],
  broll: ['hold', 'time'],
};
/** The stage a change of a decision re-runs from, for one read back from the file (which does not say it). An overlay's
 * is its owner, which its id does not name. */
const SECTION_STAGE: Record<string, string> = { caption: 'captions', chapter: 'plan', graphic: 'graphics', move: 'moves', cut: 'cut', broll: 'broll' };
/** The stage a profile key belongs to (what re-runs when it changes). */
export const stageOfKey = (k: string) => ['captions.mode', 'captions.burn'].includes(k) ? 'broll' : k.split('.', 1)[0];

export function subtitleChange(profile: Record<string, unknown>): Change {
  const label = profile['captions.mode'] === 'off' ? 'Turn subtitles off'
    : profile['captions.burn'] ? 'Turn subtitles on' : 'Show subtitles only in Shorts';
  return { id: 'profile:captions.burn', profile, stage: stageOfKey('captions.burn'), label };
}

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

/** A drag back to the original value clears just that field. Omitted fields keep their edits. */
export function patchFields(old: ChangeFields | undefined, patch: ChangeFields): ChangeFields {
  const defined = (values: Record<string, unknown>) => Object.fromEntries(Object.entries(values).filter(([, v]) => v !== undefined));
  const fields: ChangeFields = defined({ ...old, ...patch });
  if (patch.params) {
    fields.params = defined({ ...old?.params, ...patch.params });
    if (!Object.keys(fields.params).length) delete fields.params;
  }
  if (old?.edges && patch.edges) {
    const edges = { ...old.edges, ...patch.edges };
    // A typed direction can put the end before a pending start. Keep the latest edge in that case.
    if (edges.src0 === undefined || edges.src1 === undefined || edges.src0 < edges.src1) fields.edges = edges;
  }
  if (old?.words && patch.words) {
    const out = new Set(old.words.out), back = new Set(old.words.back);
    for (const ref of patch.words.out ?? []) { back.delete(ref); out.add(ref); }
    for (const ref of patch.words.back ?? []) { out.delete(ref); back.add(ref); }
    fields.words = { ...(out.size ? { out: [...out] } : {}), ...(back.size ? { back: [...back] } : {}) };
  }
  return fields;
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
    for (const k of ['text', 'title', 'params', 'hold', 'place', 'edges', 'words', 'time', 'sid'] as const) if (d[k] !== undefined) (fb as Record<string, unknown>)[k] = d[k];
    const stage = SECTION_STAGE[d.id.split(':', 1)[0]];
    out.push({ id: d.id, ...(d.rev ? { rev: d.rev } : {}), label: d.note ?? 'change', fb, ...(stage ? { stage } : {}) });
  }
  const subtitles: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(f.profile ?? {})) {
    if (k === 'captions.burn' || (k === 'captions.mode' && (v === 'off' || f.profile?.['captions.burn'] !== undefined))) subtitles[k] = v;
    else out.push({ id: `profile:${k}`, label: `${sayLabel(k, k.replace(/[._]/g, ' '))} ${sayValue(k, v)}`, profile: { [k]: v }, stage: stageOfKey(k) });
  }
  if (Object.keys(subtitles).length) out.push(subtitleChange(subtitles));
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

/** What `rushes feedback parse` proposed for a typed direction, as pending changes in its plain words. */
export function fromDirection(a: DirectionAnswer): Change[] {
  return a.changes.map((c) => {
    const base = { label: c.say, ...(c.stage ? { stage: c.stage } : {}), ...(typeof c.t === 'number' ? { t: c.t } : {}) };
    if (c.profile) {
      const k = Object.keys(c.profile)[0];
      return { id: `profile:${k}`, profile: c.profile, ...base };
    }
    const d = c.decision!;
    const rev = d.rev ? { rev: d.rev } : {};
    if (d.action === 'reject') return { id: d.id, ...rev, action: 'reject' as const, ...base };
    const fb: ChangeFields = {};
    for (const k of ['text', 'title', 'params', 'hold', 'place', 'edges', 'words', 'time', 'sid'] as const) if (d[k] !== undefined) (fb as Record<string, unknown>)[k] = d[k];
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
