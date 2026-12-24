// The take in source time (#459): the kept pieces where they lie in the recording, and every gap between them (a
// removed pause, retake, filler or aside) as a block with its reason. Each block also has its place in edit time,
// where a gap has no length (it closes at the join), so a strip can animate from one layout to the other.
import type { EdlPiece, RemovedEntry, TrimEntry } from './types';

export interface SourceBlock {
  kind: 'kept' | 'gone';
  src0: number;
  src1: number;
  /** Edit time: a gone block's out0 and out1 are the join it closes into. */
  out0: number;
  out1: number;
  /** Why a gone block is out (the strongest of its reasons); null for a kept one. */
  reason: string | null;
  label: string;
}
export interface SourceLayout {
  duration: number;
  runtime: number;
  blocks: SourceBlock[];
}

const MIN_GAP = 0.02; // s: pieces closer than this in the take are one stretch
// cut flags (stages/cut.py CUT_FLAGS, review pack `reasons`) in plain words, the strongest first
const REASONS: [string, string[]][] = [
  ['you cut it', ['edits.json']],
  ['retake', ['retake', 'other_take']],
  ['false start', ['false_start', 'fragment']],
  ['aside', ['editor', 'aside_to_editor']],
  ['tangent', ['tangent']],
  ['scan', ['scan']],
  ['filler', ['filler', 'repeat']],
  ['for length', ['length', 'not_chosen']],
  ['storyboard', ['storyboard']],
  ['too quiet', ['quiet', 'no_voice']],
];
const RANK = [...REASONS.map(([r]) => r), 'cut', 'pause'];
const plain = (flag: string) => REASONS.find(([, fs]) => fs.includes(flag))?.[0] ?? 'cut';
const WHY: Record<string, string> = {
  'you cut it': 'You left this out.',
  retake: 'Left out because you said it again in another take.',
  'false start': 'Left out as a false start.',
  aside: 'Left out as an aside that is not meant for the video.',
  tangent: 'Left out because it leads away from the topic.',
  filler: 'Left out as a filler or a repeat.',
  'for length': 'Left out to keep the video short.',
  storyboard: 'Left out because the storyboard does not use it.',
  'too quiet': 'Left out because it is too quiet to be meant for the video.',
  pause: 'A pause with nothing said, closed to keep the pace.',
};
/** Why a gone block is out, as a sentence. */
export const whyOut = (reason: string | null): string => WHY[reason ?? ''] ?? 'Left out by the cut.';
const quote = (s: string) => (s.length > 40 ? `${s.slice(0, 39)}…` : s);

/** The layout, or null when it cannot be drawn on one line: no pieces, several recordings, or pieces out of take
 * order (a cold open plays a line from later in the take first). */
export function sourceLayout(pieces: EdlPiece[], removed: RemovedEntry[], trims: TrimEntry[], sourceDuration: number): SourceLayout | null {
  if (!pieces.length || new Set(pieces.map((p) => p.rush)).size > 1) return null;
  if (pieces.some((p, i) => i > 0 && p.src0 < pieces[i - 1].src1 - 1e-6)) return null;
  const duration = Math.max(sourceDuration, pieces[pieces.length - 1].src1);
  const blocks: SourceBlock[] = [];
  const gap = (src0: number, src1: number, at: number) => {
    if (src1 - src0 < MIN_GAP) return;
    const inside = (a: number, b: number) => (a + b) / 2 >= src0 - 1e-6 && (a + b) / 2 <= src1 + 1e-6;
    const sentences = removed.filter((r) => inside(r.src0, r.src1));
    const cut = trims.filter((t) => t.action === 'cut' && inside(t.cut0 ?? t.src0, t.cut1 ?? t.src1));
    const why = [...sentences.flatMap((r) => (r.reasons.length ? r.reasons.map(plain) : ['cut'])), ...cut.map((t) => plain(t.reason))];
    const reason = why.length ? why.sort((a, b) => RANK.indexOf(a) - RANK.indexOf(b))[0] : 'pause';
    const said = sentences.find((r) => r.reasons.map(plain).includes(reason))?.text.trim();
    const label = `${reason}, ${(src1 - src0).toFixed(1)} s${said ? `: “${quote(said)}”` : ''}`;
    blocks.push({ kind: 'gone', src0, src1, out0: at, out1: at, reason, label });
  };
  let src = 0;
  let out = 0;
  for (const p of pieces) {
    gap(src, p.src0, out);
    blocks.push({ kind: 'kept', src0: p.src0, src1: p.src1, out0: p.out0, out1: p.out1, reason: null, label: `kept, ${(p.src1 - p.src0).toFixed(1)} s` });
    src = p.src1;
    out = p.out1;
  }
  gap(src, duration, out);
  return { duration, runtime: out, blocks };
}

/** Edit time of a take time; a time in a removed span is its join. */
export function sourceToEdit(L: SourceLayout, s: number): number {
  const b = L.blocks.find((x) => s >= x.src0 && s <= x.src1) ?? L.blocks[L.blocks.length - 1];
  return b.kind === 'kept' ? b.out0 + Math.min(s, b.src1) - b.src0 : b.out0;
}

/** Take time of an edit time. */
export function editToSource(L: SourceLayout, t: number): number {
  const kept = L.blocks.filter((b) => b.kind === 'kept');
  const b = kept.find((x) => t >= x.out0 && t < x.out1) ?? kept[kept.length - 1];
  return b.src0 + Math.min(Math.max(t, b.out0), b.out1) - b.out0;
}
