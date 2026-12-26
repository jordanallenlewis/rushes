// Which answer to a decision counts, when there are two: the last one a person gave here, and what the chat or another
// page wrote into the feedback file meanwhile. Pure; the session (lib/session.svelte.ts) holds the state.
import { changesFrom, withChanges, type Change } from './changes';
import { fromFeedback, toFeedback, type FeedbackState } from './reviewModel';
import type { Feedback, FeedbackDecision } from './types';

export interface Answers { fb: FeedbackState; changes: Change[] }

/** What a decision of the file asks for: its note says nothing else. */
export const asks = (d: FeedbackDecision): string => {
  const { note: _note, ...rest } = d;
  return JSON.stringify(Object.entries(rest).sort(([a], [b]) => (a < b ? -1 : 1)));
};

export const noteKey = (n: { t: number; text: string }): string => `note:${n.t}\n${n.text}`;

/** Everything a file asks for, one by one: the decisions, the values for this video and the notes, each with a name. */
export const asked = (f: Feedback): { id: string; as: string }[] => [
  ...(f.decisions ?? []).map((d) => ({ id: d.id, as: asks(d) })),
  ...Object.entries(f.profile ?? {}).map(([k, v]) => ({ id: `profile:${k}`, as: JSON.stringify([k, v]) })),
  ...(f.notes ?? []).map((n) => ({ id: noteKey(n), as: noteKey(n) })),
];
/** The file without some of what it asks for. */
export function leftOut(f: Feedback, ids: string[]): Feedback {
  const { profile, ...rest } = f;
  const values = Object.entries(profile ?? {}).filter(([k]) => !ids.includes(`profile:${k}`));
  return {
    ...rest, decisions: f.decisions?.filter((d) => !ids.includes(d.id)), notes: f.notes?.filter((n) => !ids.includes(noteKey(n))),
    ...(values.length ? { profile: Object.fromEntries(values) } : {}),
  };
}

/** The file as text to compare: the same decisions in another order are the same file. */
export const sameKey = (f: Feedback): string => JSON.stringify({ ...f, decisions: [...(f.decisions ?? [])].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)) });

/** The file holds one answer per decision, so the last one takes the place of the one before it: a reject of a change made
 * earlier, a change of a reject. Keep leaves a change alone (it is kept as changed), but not a reject that was proposed. */
export function lastCounts(was: Answers, next: Answers): Answers {
  const votes = { ...next.fb.votes };
  const voted = (action: string) => new Set(Object.keys(votes).filter((id) => votes[id].action === action && was.fb.votes?.[id]?.action !== action));
  const rejected = voted('reject');
  const kept = voted('approve');
  const changes = next.changes.filter((c) => !rejected.has(c.id) && !(kept.has(c.id) && (c.action === 'reject' || c.id.startsWith('transition:'))));
  let dropped = false;
  for (const c of changes) {
    if (was.changes.includes(c) || !votes[c.id] || (votes[c.id].action !== 'reject' && c.action !== 'reject')) continue;
    delete votes[c.id];
    dropped = true;
  }
  return { fb: dropped ? { ...next.fb, votes } : next.fb, changes: changes.length === next.changes.length ? next.changes : changes };
}

const byId = (f: Feedback) => new Map((f.decisions ?? []).map((d) => [d.id, asks(d)]));
/** A change that Apply cannot make stands in the file as a line of words: which one it is there. */
const lineOf = (c: Change): string | null => {
  const f = withChanges({ schema: 'rushes.feedback/1' }, [c]);
  return f.decisions?.length || f.profile ? null : JSON.stringify([f.notes, f.text]);
};
const linesOf = (changes: Change[]) => new Set(changes.map(lineOf).filter((x) => x !== null));

/** What is not saved here (`mine`, made on the file `base`), with what the file says now (`theirs`) wherever that is
 * something else than `base`: an answer the chat wrote is newer than mine, and one that it took back is gone, unless I
 * have made another one of it since. Everything else of mine stays. `said`: decisions it wrote just now, also when the
 * file held the same already. */
export function merged(mine: Answers, base: Feedback, theirs: Feedback, said: string[] = []): { answers: Answers; taken: string[] } {
  const [was, now, here] = [byId(base), byId(theirs), byId(withChanges(toFeedback(mine.fb), mine.changes))];
  const taken = [...new Set([...was.keys(), ...now.keys()])].filter((id) => (was.get(id) !== now.get(id) || said.includes(id)) && (now.has(id) || here.get(id) === was.get(id)));
  const gone = new Set(taken);
  const [saved, added] = [fromFeedback(theirs), changesFrom(theirs)];
  const votes = Object.fromEntries(Object.entries(mine.fb.votes).filter(([id]) => !gone.has(id)));
  for (const id of taken) if (saved.votes[id]) votes[id] = saved.votes[id];
  // the values for this video: each key on its own
  const [before, after] = [base.profile ?? {}, theirs.profile ?? {}];
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const theirKeys = new Set(Object.keys({ ...before, ...after }).filter((k) => !same(before[k], after[k])));
  const changes = mine.changes.flatMap((c) => {
    if (gone.has(c.id)) return [];
    const entries = Object.entries(c.profile ?? {});
    const left = entries.filter(([k, v]) => !theirKeys.has(k) || (!(k in after) && !same(v, before[k])));
    return left.length === entries.length ? [c] : left.length ? [{ ...c, profile: Object.fromEntries(left) }] : [];
  });
  // the lines of words: what they wrote since is there too, what they took out is gone
  const [linesWas, linesNow, linesHere] = [linesOf(changesFrom(base)), linesOf(added), linesOf(mine.changes)];
  const fresh = (c: Change) => { const line = lineOf(c); return line !== null && !linesWas.has(line) && !linesHere.has(line); };
  const old = (c: Change) => { const line = lineOf(c); return line !== null && linesWas.has(line) && !linesNow.has(line); };
  changes.splice(0, changes.length, ...changes.filter((c) => !old(c)));
  const ids = new Set(changes.map((c) => c.id));
  const apart = (c: Change): Change => { // a line has its place in the file as its id: here it can be taken already
    let id = c.id;
    for (let n = 2; ids.has(id); n++) id = `${c.id}:${n}`;
    ids.add(id);
    return id === c.id ? c : { ...c, id };
  };
  changes.push(...added.filter((c) => fresh(c) && !(c.answer && ids.has(c.id))).map(apart)); // one answer to a question: mine
  changes.push(...added.filter((c) => gone.has(c.id) || Object.keys(c.profile ?? {}).some((k) => theirKeys.has(k))));
  const known = new Set(fromFeedback(base).notes.map(noteKey));
  const held = new Set(saved.notes.map(noteKey));
  const own = mine.fb.notes.filter((n) => held.has(noteKey(n)) || !known.has(noteKey(n)));
  const has = new Set(mine.fb.notes.map(noteKey));
  const notes = [...own, ...saved.notes.filter((n) => !known.has(noteKey(n)) && !has.has(noteKey(n)))].sort((a, b) => a.t - b.t);
  return { answers: { fb: { ...mine.fb, votes, notes }, changes }, taken };
}
