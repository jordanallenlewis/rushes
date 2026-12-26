// Why something is cut comes from the review pack, whole (src/rushes/why_cut.py, #1107). The page adds no words of its own and
// never shows the program's word for a kind.
import { render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import DecisionItem from '../../src/components/DecisionItem.svelte';
import DecisionList from '../../src/components/DecisionList.svelte';
import { spoken } from '../../src/lib/conversation';
import { groupDecisions } from '../../src/lib/decisionGroups';
import { decisions, emptyFeedback } from '../../src/lib/reviewModel';
import type { Session } from '../../src/lib/session.svelte';
import { sourceLayout } from '../../src/lib/sourceTime';
import type { EdlPiece, ReviewPack } from '../../src/lib/types';

const CODES = ['false_start', 'aside_to_editor', 'other_take', 'no_clean_cut', 'edits.json', 'a_kind_nobody_knows', 'min_piece'];
const stays = { text: 'and we are seeing', src0: 9, src1: 10, out0: 4.2 };
const base = { rev: 'aaaaaaaa', anchor: 'take', key: [], stale: false };
const pack = {
  out_fps: 30, runtime: 20, source_duration: 40, counts: {}, chapters: [], captions: [], graphics: [], overlays: [], warnings: [],
  cuts: [{ ...base, id: 'cut:0000000001', n: 1, rush: 'main', src0: 0, src1: 20, out0: 0, out1: 20, sids: [1], text: 'Kept.' }],
  removed: CODES.map((code, n) => ({ ...base, id: `removed:000000000${n}`, n, sid: n + 2, src0: 21 + n, src1: 21.5 + n, text: `Sentence ${n}.`, reasons: [code], says: 'Cut: starts the sentence again', stays })),
  trims: CODES.map((code, n) => ({ ...base, id: `trim:000000000${n}`, n, reason: code, why: code, action: n % 2 ? 'keep' : 'cut', text: 'and we are', says: n % 2 ? 'Kept: you asked to keep it' : 'Cut: starts the sentence again', src0: n, src1: n + 0.5 })),
} as unknown as ReviewPack;
const program = /[a-z]_[a-z]|edits\.json|undefined|null/;

describe('why something is cut (#1107)', () => {
  const list = decisions(pack);
  const session = (seek = vi.fn()) => ({ fb: emptyFeedback(), changes: [], review: { seek } }) as unknown as Session;

  it('shows the sentence of the pack in the list, and no program word for any kind', () => {
    const { container } = render(DecisionList, { props: { list, current: 0, fb: emptyFeedback(), onseek: () => {}, onvote: () => {} } });
    expect(screen.getAllByText('Cut: starts the sentence again')).toHaveLength(CODES.length + 4);
    expect(container.innerHTML.replace(/class="[^"]*"/g, '')).not.toMatch(program);
  });
  it('shows the sentence on the selected cut, and goes to the words that stayed', () => {
    const seek = vi.fn();
    const d = list.find((x) => x.id === 'removed:0000000000')!;
    const { container } = render(DecisionItem, { props: { s: session(seek), d, pack, onvote: () => {} } });
    expect(screen.getByText('Cut: starts the sentence again.')).toBeInTheDocument();
    screen.getByRole('button', { name: /What stays: “and we are seeing”\s*0:04/ }).click();
    expect(seek).toHaveBeenCalledWith(4.2);
    expect(container.textContent).not.toMatch(program);
  });
  it('an older server without the sentence shows none, never the word of the program', () => {
    const old = decisions({ ...pack, removed: pack.removed.map(({ says: _, stays: __, ...r }) => r), trims: pack.trims!.map(({ says: _, ...t }) => t) } as unknown as ReviewPack);
    const { container } = render(DecisionList, { props: { list: old, current: 0, fb: emptyFeedback(), onseek: () => {}, onvote: () => {} } });
    expect(container.innerHTML.replace(/class="[^"]*"/g, '')).not.toMatch(program);
  });
  it('the agent panel says the same sentence for a cut', () => {
    const d = { choice: 'cut at 4.20 s: and we are seeing the', why: 'Cut: starts the sentence again', rejected: [], decision: 'trim:0000000000', stage: 'cut', id: 'd1', confidence: null, t: 1, video_t: 4.2 };
    expect(spoken(d)).toEqual({ did: 'I took out “and we are seeing the” at 0:04.', why: 'Cut: starts the sentence again.' });
    expect(groupDecisions([d])[0]).toMatchObject({ id: 'cuts', name: 'Cuts', count: 1 });
  });
  it.each(['a sentence', 'some words', 'a part without words'])('does not quote the description of a cut as speech: %s', (part) => {
    const d = { choice: `cut at 4.20 s: ${part}`, why: 'Cut: you took it out', rejected: [], decision: 'removed:0000000000' };
    expect(spoken(d)).toEqual({ did: `I took out ${part} at 0:04.`, why: 'Cut: you took it out.' });
  });
  it('the agent panel lists the cuts in the order of the video, not in the order they came in', () => {
    const d = (id: string, video_t: number) => ({ choice: `cut at ${video_t} s: x`, why: 'Cut: filler word', rejected: [], decision: `trim:${id}`, stage: 'cut', id, confidence: null, t: 1, video_t });
    expect(groupDecisions([d('c', 9), d('b', 5), d('a', 2)])[0].items.map((x) => x.id)).toEqual(['a', 'b', 'c']);
  });
  it('the timeline says it for every stretch that is not in the video', () => {
    const piece = (src0: number, src1: number, out0: number): EdlPiece => ({ src0, src1, out0, out1: out0 + src1 - src0, f0: 0, f1: 0, rush: 'main' });
    const L = sourceLayout([piece(0, 1, 0), piece(2, 3, 1)], [{ rush: 'main', src0: 1, src1: 2, out0: 1, says: 'Cut: starts the sentence again', stays, of: [] }], 3)!;
    expect(L.blocks[1]).toMatchObject({ says: 'Cut: starts the sentence again', stays });
  });
});
