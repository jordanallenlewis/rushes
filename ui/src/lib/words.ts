// The words of a piece or a caption, one by one (#1061): which play, which are out and why, and the change that takes one
// out or puts it back. The review pack lists them per cut (`words`); a change goes into the cut's `change` decision as
// `words: {out, back}`, beside a dragged edge (`edges`) when there is one. Pure.
import type { Change } from './changes';
import type { ChangeFields, CutEntry, PackWord, ReviewPack } from './types';

export interface ShownWord {
  w: PackWord;
  cut: CutEntry;
  /** Where it is heard, or was: seconds of the edit. */
  t: number;
  /** Out of the video, with the changes that wait. */
  out: boolean;
  /** A change waits on it. */
  waits: boolean;
}

export const TAKE = 'Take out “';
export const BACK = 'Put back “';

export const placeOf = (w: PackWord, c: CutEntry) => c.out0 + Math.min(Math.max(w.src0, c.src0), c.src1) - c.src0;

function shown(w: PackWord, cut: CutEntry, changes: Change[]): ShownWord {
  const asked = changes.find((c) => c.id === cut.id)?.fb?.words;
  const [out, back] = [!!asked?.out?.includes(w.ref), !!asked?.back?.includes(w.ref)];
  return { w, cut, t: placeOf(w, cut), out: out || (!back && !!w.out), waits: out || back };
}

const plain = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
const middle = (x: ShownWord) => x.t + (x.w.src1 - x.w.src0) / 2;

/** The words of the selected piece, or the ones a caption stands for (with what was left out between them). */
export function wordsOf(pack: ReviewPack | null, d: { id: string; kind: string; t0: number; t1: number } | null, changes: Change[]): ShownWord[] {
  if (!pack || !d) return [];
  if (d.kind === 'cut') {
    const cut = pack.cuts.find((c) => c.id === d.id);
    return cut?.cold_open ? [] : (cut?.words ?? []).map((w) => shown(w, cut!, changes));
  }
  if (d.kind !== 'caption') return [];
  const all = pack.cuts.filter((c) => !c.cold_open).flatMap((c) => (c.words ?? []).map((w) => shown(w, c, changes)));
  // a caption can come up a little before or after its first word: the middle of a word counts, and the texts of two
  // captions say whose the word between them is
  const played = all.filter((x) => !x.w.out);
  const token = (c: Cue, i: 0 | -1) => plain(c.text.split(/\s+/).at(i) ?? '');
  const border = (c: Cue, next: Cue) => {
    const i = played.filter((x) => middle(x) < (c.t1 + next.t0) / 2).length;
    const fit = (n: number) => +(plain(played[n - 1]?.w.text.split(' ').at(-1) ?? '') === token(c, -1)) + +(plain(played[n]?.w.text.split(' ')[0] ?? '') === token(next, 0));
    return [0, -1, 1, -2, 2, -3, 3].map((n) => i + n).filter((n) => n >= 0 && n <= played.length).reduce((best, n) => (fit(n) > fit(best) ? n : best));
  };
  const k = pack.captions.findIndex((c) => c.id === d.id);
  if (k < 0) return [];
  const [own, before, after] = [pack.captions[k], pack.captions[k - 1], pack.captions[k + 1]];
  const mine = played.slice(before ? border(before, own) : 0, after ? border(own, after) : played.length).filter((x) => middle(x) > own.t0 - 0.5 && middle(x) < own.t1 + 0.5);
  return mine.length ? all.slice(all.indexOf(mine[0]), all.indexOf(mine[mine.length - 1]) + 1) : [];
}

/** The words as they are said; words apart from each other in quotes of their own. */
const quoted = (all: PackWord[], refs: string[]) =>
  all.map((w) => (refs.includes(w.ref) ? w.text : '\n')).join(' ').split('\n').map((run) => run.trim().replace(/[,;:.]+$/, '')).filter(Boolean).join('”, “');
const isWords = (part: string) => part.startsWith(TAKE) || part.startsWith(BACK);

export const removedSentences = (fb?: ChangeFields) => fb?.sids ?? (fb?.sid == null ? [] : [fb.sid]);

type Said = Partial<Record<'in' | 'out' | 'words' | 'sentences', string>>;
/** What a cut's change says of each of its parts; read from its label when the page was loaded again. */
export function saidOf(c: Change | undefined): Said {
  if (!c) return {};
  if (c.value) return { ...(c.value as Said) };
  const labels = c.label.split('; ');
  const sentences = labels.filter(p => p.startsWith('Remove “')).join('; ');
  const parts = labels.filter(p => !p.startsWith('Remove “'));
  const [words, rest] = [parts.filter(isWords).join('; '), parts.filter((p) => !isWords(p)).join('; ')];
  const { src0, src1 } = c.fb?.edges ?? {};
  const two = rest.split('; ');
  const edges = src0 !== undefined && src1 !== undefined && two.length === 2 ? { in: two[0], out: two[1] } : { [src1 === undefined ? 'in' : 'out']: rest };
  return { ...(rest ? edges : {}), ...(words ? { words } : {}), ...(sentences ? { sentences } : {}) };
}

/** The changes with this cut's change set anew: its dragged edges and its words stand side by side. */
export function withCut(changes: Change[], cut: Pick<CutEntry, 'id' | 'rev'>, fb: ChangeFields, said: Said, t?: number): Change[] {
  const others = changes.filter((c) => c.id !== cut.id);
  const given = Object.fromEntries(Object.entries(fb).filter(([, v]) => v !== undefined)) as ChangeFields;
  if (!Object.keys(given).length) return others;
  const label = [said.in, said.out, said.sentences, said.words].filter(Boolean).join('; ');
  return [...others, { id: cut.id, rev: cut.rev, fb: given, t, stage: 'cut', label, value: said }];
}

/** Take these words out, or put them back; `closer`: also one that is out already, whose rest is still heard. */
export function setWords(changes: Change[], words: ShownWord[], out: boolean, closer = false): Change[] {
  let now = changes;
  for (const cut of new Set(words.map((x) => x.cut))) {
    const prev = now.find((c) => c.id === cut.id);
    const [gone, back] = [new Set(prev?.fb?.words?.out), new Set(prev?.fb?.words?.back)];
    for (const { w } of words.filter((x) => x.cut === cut)) {
      gone.delete(w.ref);
      back.delete(w.ref);
      if (out && (!w.out || closer)) gone.add(w.ref);
      if (!out && w.out) back.add(w.ref);
    }
    const all = cut.words ?? [];
    const label = [gone.size ? `${TAKE}${quoted(all, [...gone])}”` : '', back.size ? `${BACK}${quoted(all, [...back])}”` : ''].filter(Boolean).join('; ');
    const asked = { ...(gone.size ? { out: [...gone] } : {}), ...(back.size ? { back: [...back] } : {}) };
    const fields = { ...prev?.fb, words: gone.size || back.size ? asked : undefined };
    now = withCut(now, cut, fields, { ...saidOf(prev), words: label || undefined }, prev?.fb?.edges ? (prev.t ?? cut.out0) : words.find((x) => x.cut === cut)!.t);
  }
  return now;
}

/** Why a word is out, or what to know about its cut, in one sentence. */
export function about(x: ShownWord): string {
  const said = `“${x.w.text.replace(/[,;:.]+$/, '')}”`;
  if (x.waits && x.out && x.w.tight) return `${said} runs into the word beside it, so you may hear the cut.`;
  if (x.waits) return x.out ? `${said} goes out when you apply the change.` : `${said} comes back when you apply the change.`;
  if (x.w.out === 'hand') {
    if (x.w.join === 'silent') return `You took ${said} out. It has no sound of its own, so only the captions changed.`;
    return `You took ${said} out.${x.w.join === 'close' ? ' It ran into the word beside it: listen to the cut.' : ''}`;
  }
  if (x.w.out) return `${x.w.out === 'trim' ? `The cut left ${said} out.` : `${said} is not in the approved edit.`}${x.w.rest ? ' A part of it may still be heard.' : ''}`;
  return `${said} is in the video.`;
}

/** The stretches of the recording that go out of a piece, and those that come in, up to the words beside them. */
export function stretches(cut: CutEntry, asked: NonNullable<ChangeFields['words']>): { out: [number, number][]; back: [number, number][] } {
  const all = cut.words ?? [];
  const of = (refs: string[] | undefined) =>
    all.flatMap((w, i): [number, number][] => {
      if (!refs?.includes(w.ref)) return [];
      const [prev, next] = [all[i - 1], all[i + 1]];
      return [[prev ? Math.max(prev.src1, w.src0 - 0.1) : w.src0 - 0.1, next ? Math.min(next.src0, w.src1 + 0.1) : w.src1 + 0.1]];
    });
  return { out: of(asked.out), back: of(asked.back) };
}

type Cue = { id: string; t0: number; t1: number; text: string };
/** What a caption reads without the words that go out of it (or without `refs`); null when it stays as it is. */
export function captionWithout(pack: ReviewPack, c: Cue, changes: Change[], refs?: string[], removed?: Set<number>): string | null {
  const said = c.text.split(/\s+/).filter(Boolean);
  const words = wordsOf(pack, { ...c, kind: 'caption' }, changes)
    .filter((x) => !x.w.out)
    .map(({ w, cut, out }) => {
      const mid = (w.src0 + w.src1) / 2;
      const gone = removed?.size && cut.sentences?.some(s => removed.has(s.sid) && s.src0 <= mid && mid < s.src1);
      return { w, gone, out: refs ? refs.includes(w.ref) : out || gone };
    });
  if (!words.some((x) => x.out)) return null;
  if (words.every(x => x.gone)) return '';
  let from = 0;
  const keep = said.map(() => true);
  // words with one time between them stand in one entry
  for (const x of words.flatMap((y) => y.w.text.split(/\s+/).map((text) => ({ text, out: y.out })))) {
    const i = said.findIndex((s, k) => k >= from && plain(s) === plain(x.text));
    if (i < 0) continue;
    keep[i] = !x.out;
    from = i + 1;
  }
  return keep.every(Boolean) ? null : said.filter((_, i) => keep[i]).join(' ');
}

const captionAt = (pack: ReviewPack, x: ShownWord) => pack.captions.find((c) => wordsOf(pack, { ...c, kind: 'caption' }, []).some((y) => y.w.ref === x.w.ref));
/** A caption shows the word, with the changes that wait. */
export function inCaptions(pack: ReviewPack, changes: Change[], x: ShownWord): boolean {
  const c = captionAt(pack, x);
  const own = c && changes.find((k) => k.id === c.id)?.fb?.text;
  return !!c && captionWithout(pack, own === undefined ? c : { ...c, text: own }, [], [x.w.ref]) !== null;
}
/** The word stays in the sound and only leaves the caption that shows it; null when no caption shows it with others. */
export function onlyCaptions(pack: ReviewPack, changes: Change[], x: ShownWord): Change[] | null {
  const c = captionAt(pack, x);
  const own = c && changes.find((k) => k.id === c.id)?.fb?.text;
  const text = c && captionWithout(pack, own === undefined ? c : { ...c, text: own }, [], [x.w.ref]);
  return c && text ? withText(setWords(changes, [x], false), c, text) : null;
}

export const oneLine = (s: string) => s.trim().replace(/\s+/g, ' ');
/** The changes with a caption's new words; what it says now is no change. */
export function withText(changes: Change[], c: Cue & { rev: string }, text: string): Change[] {
  const others = changes.filter((k) => k.id !== c.id);
  return oneLine(text) === oneLine(c.text) ? others : [...others, { id: c.id, rev: c.rev, fb: { text: oneLine(text) }, t: c.t0, stage: 'captions', label: `Caption “${oneLine(text)}”` }];
}

/** Offer the same correction at whole-word matches in other captions. Leave hand edits alone. */
export function similarCaptions(caption: Cue, replacement: string, captions: ReviewPack['captions'], changes: Change[]) {
  const before = oneLine(caption.text).split(' ');
  const after = oneLine(replacement).split(' ');
  while (before.length && before[0] === after[0]) { before.shift(); after.shift(); }
  while (before.length && before.at(-1) === after.at(-1)) { before.pop(); after.pop(); }
  if (!before.length) return [];
  const phrase = before.join(' ').replace(/[.*+?^\x24{}()|[\]\\]/g, '\\$&');
  const match = new RegExp('(?<![\\p{L}\\p{N}])' + phrase + '(?![\\p{L}\\p{N}])', 'gu');
  return captions.flatMap(c => {
    if (c.id === caption.id || c.stale || changes.some(x => x.id === c.id)) return [];
    const original = oneLine(c.text);
    const text = oneLine(original.replace(match, () => after.join(' ')));
    return text && text !== original && text.length <= 300 ? [{ c, text }] : [];
  });
}
