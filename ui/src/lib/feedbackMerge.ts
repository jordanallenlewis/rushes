// Two versions of a project's choices that were made from the same one, joined: from another tab, another device, or a
// page that closed before it heard its answer. Each decision, note and value is looked at alone; only one that both sides
// changed in different ways is a clash, and then a person is asked. Pure.
import type { Feedback } from './types';

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** `mine`, with what `theirs` changed since `base`. `clash`: both changed the same thing, and mine is in the file. */
export function mergeFeedback(base: Feedback, mine: Feedback, theirs: Feedback): { file: Feedback; clash: boolean } {
  let clash = false;
  const one = <T>(b: T | undefined, m: T | undefined, t: T | undefined): T | undefined => {
    if (same(m, b) || same(m, t)) return t;
    if (!same(t, b)) clash = true;
    return m;
  };
  const by = (f: Feedback) => new Map((f.decisions ?? []).map((d) => [d.id, d]));
  const [bd, md, td] = [by(base), by(mine), by(theirs)];
  const decisions = [...new Set([...td.keys(), ...md.keys()])].flatMap((id) => one(bd.get(id), md.get(id), td.get(id)) ?? []);

  // a note has no name of its own: what both had and one side has no more was taken away there
  const words = (f: Feedback) => (f.notes ?? []).map((n) => JSON.stringify(n));
  const [bn, mn, tn] = [words(base), words(mine), words(theirs)];
  const notes = [...tn.filter((n) => mn.includes(n) || !bn.includes(n)), ...mn.filter((n) => !tn.includes(n) && !bn.includes(n))]
    .map((n) => JSON.parse(n) as NonNullable<Feedback['notes']>[number]).sort((a, b) => a.t - b.t);

  const [bp, mp, tp] = [base.profile ?? {}, mine.profile ?? {}, theirs.profile ?? {}];
  const profile = Object.fromEntries([...new Set([...Object.keys(tp), ...Object.keys(mp)])].flatMap((k) => {
    const v = one(bp[k], mp[k], tp[k]);
    return v === undefined ? [] : [[k, v]];
  }));
  const text = one(base.text, mine.text, theirs.text);
  const { decisions: _d, notes: _n, profile: _p, text: _t, ...rest } = theirs;
  return {
    file: { ...rest, decisions, notes, ...(text === undefined ? {} : { text }), ...(Object.keys(profile).length ? { profile } : {}) },
    clash,
  };
}
