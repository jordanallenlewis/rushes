import type { Change } from './changes';
import { edgeEffect } from './cutEdges';
import type { Votes } from './livePlan';
import type { CutEntry, ReviewPack } from './types';

export interface Rejection {
  /** Source ranges to drop in each affected piece. An empty list drops the whole piece. */
  cuts: Map<string, [number, number][]>;
  back: ReviewPack['removed'];
  /** Words to take out of captions that cross the cut. */
  refs?: string[];
  /** The same removals on the original timeline, before rounding to frames. */
  skipped?: [number, number][];
  problem?: string;
  warning?: string;
}

/** Reject writes whole sentence ids to the edit. Show their other appearances too, including
 * the part of a neighbouring piece that shares a sentence with the selected piece. */
export function rejection(pack: ReviewPack, changes: Change[], votes: Votes): Rejection {
  const cuts: Rejection['cuts'] = new Map();
  const pending = new Map(changes.filter(c => c.action || c.fb).map(c => [c.id, c]));
  const rejected = (c: { id: string; rev: string }) => {
    const d = pending.get(c.id) ?? votes[c.id]; // a decision change replaces a vote in feedback.json
    return d?.action === 'reject' && (!d.rev || d.rev === c.rev);
  };
  const back = pack.removed.filter(rejected);
  const selected = pack.cuts.filter(rejected);
  if (!selected.length) return { cuts, back };
  if (selected.some(c => c.cold_open)) return { cuts, back, problem: 'This is a copy. Change the opening instead.' };
  if (selected.some(c => !c.sids?.length && pack.cuts.some(other => other.id !== c.id && !other.sids?.length &&
    other.rush === c.rush && other.src0 < c.src1 && c.src0 < other.src1)))
    return { cuts, back, problem: 'This footage plays more than once. Keep it or change the cut first.' };

  const ids = (c: CutEntry) => {
    const played = new Set(c.words?.filter(w => !w.out && w.sid != null).map(w => w.sid));
    if (played.size) return c.sids.filter(s => played.has(s));
    // Older packs have sentence times but no sentence id on the spoken words.
    if (c.sentences?.length)
      return c.sentences.filter(s => (!c.sids || c.sids.includes(s.sid)) && s.src0 < c.src1 && c.src0 < s.src1).map(s => s.sid);
    return c.sids ?? [];
  };
  const gone = new Set(selected.flatMap(ids));
  const omitted = new Set<string>();
  let restored = back.length > 0;
  for (const c of pack.cuts) {
    const change = pending.get(c.id);
    if (!change?.fb || c.cold_open || (change.rev && change.rev !== c.rev)) continue;
    const { sid, edges, words } = change.fb;
    for (const ref of words?.out ?? []) omitted.add(ref);
    if (sid != null) gone.add(sid);
    if (edges) {
      const effect = edgeEffect(pack, c, edges.src0 ?? c.src0, edges.src1 ?? c.src1);
      if (!effect.refuse) {
        restored ||= effect.back.length > 0;
        for (const id of effect.gone) gone.add(id);
      }
    }
  }
  const affected: number[] = [];
  const skipped: [number, number][] = [];
  let wider = false;
  const spoken: string[] = [], refs: string[] = [];
  for (const c of pack.cuts) {
    const own = ids(c);
    const shared = own.filter(id => gone.has(id));
    if (!rejected(c) && !shared.length) continue;
    const said = (c.sentences ?? []).filter(s => shared.includes(s.sid));
    // Reviews made by older versions have no sentence times. Like the server: one sentence in a piece is clear without
    // them, several are not.
    if ((own.length > 1 && said.length !== shared.length) || (!own.length && c.sids?.length))
      return { cuts: new Map(), back, problem: 'The sentence times are missing. Refresh the review before rejecting this piece.' };
    if (shared.length) {
      affected.push(c.n);
      wider ||= !rejected(c) || said.some(s => s.src0 < c.src0 || s.src1 > c.src1);
      for (const w of c.words ?? []) {
        const mid = (w.src0 + w.src1) / 2;
        if (!w.out && (w.sid != null ? gone.has(w.sid) : said.length ? said.some(s => s.src0 <= mid && mid < s.src1) : true)) {
          spoken.push(...w.text.split(/\s+/));
          refs.push(w.ref);
        }
      }
    }
    const parts: [number, number][] = [];
    if (shared.length !== own.length) {
      for (const s of said) {
        const first = s.sid === own[0], last = s.sid === own.at(-1);
        parts.push([first ? c.src0 : s.src0, last ? c.src1 : s.src1]);
      }
    }
    cuts.set(c.id, parts);
    if (!parts.length) skipped.push([c.out0, c.out1]);
    for (const [a, b] of parts) skipped.push([c.out0 + a - c.src0, c.out0 + b - c.src0]);
  }
  const empty = (c: CutEntry) => c.cold_open || cuts.get(c.id)?.length === 0 ||
    (omitted.size && c.sids?.length && c.words?.length &&
      c.words.every(w => w.out || omitted.has(w.ref) || (w.sid != null && gone.has(w.sid))));
  if (!restored && pack.cuts.every(empty))
    return { cuts, back, problem: 'This would leave the edit empty. Keep at least one piece.' };
  if (!wider) return { cuts, back, skipped, refs };
  const what = gone.size === 1 ? 'the whole sentence' : `${gone.size} whole sentences`;
  const where = affected.length === 1 ? `piece ${affected[0]}`
    : affected.length > 2 && affected.at(-1)! - affected[0] + 1 === affected.length ? `pieces ${affected[0]}–${affected.at(-1)}`
    : affected.length > 10 ? `${affected.length} pieces` : `pieces ${affected.join(', ')}`;
  const words = spoken.length ? ` (${spoken.length} ${spoken.length === 1 ? 'word' : 'words'})` : '';
  const quote = spoken.length > 10 ? [...spoken.slice(0, 4), '…', ...spoken.slice(-4)] : spoken;
  const sample = quote.length ? ` “${quote.join(' ')}”` : '';
  return { cuts, back, skipped, refs, warning: `This removes ${what}${words} from ${where}.${sample}` };
}
