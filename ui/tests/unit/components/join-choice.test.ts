import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import DecisionItem from '../../../src/components/DecisionItem.svelte';
import JoinChoice from '../../../src/components/JoinChoice.svelte';
import { decisions } from '../../../src/lib/reviewModel';
import type { Change } from '../../../src/lib/changes';
import type { TransitionEntry } from '../../../src/lib/types';

const join = { id: 'transition:0123456789', rev: 'r', n: 1, anchor: 'take', key: ['x'], stale: false, src: 1, join: 'cut', style: 'none', duration_s: 0, out: 3, reason: '', ref: '' } as unknown as TransitionEntry;
function session() {
  const s = { changes: [] as Change[], edit(fn: (fb: never, changes: Change[]) => { changes: Change[] }) { s.changes = fn({} as never, s.changes).changes; } };
  return s;
}

describe('JoinChoice', () => {
  afterEach(cleanup);

  it('turns a straight cut into a dissolve as a pending change, and back again', async () => {
    const s = session();
    const { rerender } = render(JoinChoice, { s: s as never, join, title: 'How this piece starts' });
    const look = screen.getByRole('combobox', { name: 'How this piece starts' });
    expect([...look.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Straight cut', 'Dissolve']);
    await fireEvent.change(look, { target: { value: 'dissolve' } });
    expect(s.changes).toEqual([{ id: join.id, rev: 'r', fb: { style: 'dissolve', duration_s: 0.25 }, t: 3, stage: 'moves', label: 'transition: Dissolve, 0.25 s, between two pieces' }]);
    await rerender({ s: { ...s } as never, join });
    await fireEvent.change(screen.getByRole('spinbutton', { name: 'Seconds' }), { target: { value: '9' } });
    expect(s.changes[0].fb).toEqual({ style: 'dissolve', duration_s: 1 }); // the longest a cut can blend
    await fireEvent.change(screen.getByRole('combobox'), { target: { value: 'none' } });
    expect(s.changes).toEqual([]); // what it was: no change
  });

  it('shows what was applied before it is drawn, and choosing the old look again is a change (#394)', async () => {
    const s = session();
    const drawn = { ...join, style: 'dissolve', duration_s: 0.4 } as TransitionEntry;
    const { rerender } = render(JoinChoice, { s: s as never, join: { ...drawn, asked: { style: 'none' } } });
    const look = screen.getByRole('combobox') as HTMLSelectElement;
    expect(look.value).toBe('none');
    expect(decisions({ cuts: [], removed: [], chapters: [], graphics: [], overlays: [], captions: [], transitions: [{ ...drawn, asked: { style: 'none' } }] } as never)[0].rev).toBe('');
    await fireEvent.change(look, { target: { value: 'dissolve' } });
    expect(s.changes[0].fb).toEqual({ style: 'dissolve', duration_s: 0.4 });
    expect(s.changes[0]).not.toHaveProperty('rev'); // the picture on its way must not refuse it
    s.changes = [];
    await rerender({ s: { ...s } as never, join: { ...drawn, asked: { style: 'dissolve', duration_s: 0.6 } } });
    const long = screen.getByRole('spinbutton', { name: 'Seconds' }) as HTMLInputElement;
    expect(long.value).toBe('0.6');
    await fireEvent.change(long, { target: { value: '0.4' } });
    expect(s.changes[0].fb).toEqual({ style: 'dissolve', duration_s: 0.4 });
    await fireEvent.change(long, { target: { value: '0.6' } });
    expect(s.changes).toEqual([]); // what the edit says already
  });

  it.each(['broll_in', 'broll_out'] as const)('restores the matched blend at %s before redraw', async (side) => {
    const s = session();
    const drawn = { ...join, join: side, style: 'material' as const, duration_s: 0.3 };
    const { rerender } = render(JoinChoice, { s: s as never, join: drawn });
    for (const style of ['none', 'dissolve', 'dip', 'whip', 'zoom', 'slide'] as const) {
      await rerender({ join: { ...drawn, asked: { style, duration_s: 0.2 } } });
      await fireEvent.change(screen.getByRole('combobox'), { target: { value: 'material' } });
      expect(s.changes[0].fb).toEqual({ style: 'material' });
      expect(s.changes[0].label).toContain('Matched blend, 0.3 s');
      s.changes = [];
    }
  });

  it('takes the place of a reject that was given before it', async () => {
    let fb = { votes: { [join.id]: { action: 'reject', rev: 'r' } } as Record<string, unknown> };
    const s = { changes: [] as Change[], edit(fn: (f: never, c: Change[]) => { fb: never; changes: Change[] }) { ({ fb, changes: s.changes } = fn(fb as never, s.changes)); } };
    render(JoinChoice, { s: s as never, join: { ...join, style: 'dissolve', duration_s: 0.4 } });
    await fireEvent.change(screen.getByRole('spinbutton', { name: 'Seconds' }), { target: { value: '0.4' } });
    expect([fb.votes, s.changes]).toEqual([{}, []]); // back to how it looks now: nothing is asked for any more
  });
});

describe('the inspector of a decision in Review', () => {
  afterEach(cleanup);
  const pack = { cuts: [], captions: [], transitions: [join, { ...join, id: 'transition:clip', n: 2, join: 'broll_in', style: 'dissolve', duration_s: 0.2, out: 5 }] };
  const show = (kind: string, id: string, t0: number) =>
    render(DecisionItem, { s: { ...session(), fb: { votes: {} } } as never, d: { id, rev: 'r', kind, t0, t1: t0, label: 'x', votable: true } as never, pack: pack as never, onvote: () => {} });

  it('offers the look of the cut a piece starts with, and none at a piece without one', () => {
    show('cut', 'cut:1', 3.01);
    expect((screen.getByRole('combobox', { name: 'How this piece starts' }) as HTMLSelectElement).value).toBe('none');
    cleanup();
    show('cut', 'cut:0', 0);
    expect(screen.queryByTestId('join-choice')).toBeNull();
  });
  it('offers the look and the length of a transition itself', () => {
    show('transition', 'transition:clip', 5);
    expect((screen.getByRole('combobox', { name: 'How it looks' }) as HTMLSelectElement).value).toBe('dissolve');
    expect((screen.getByRole('spinbutton', { name: 'Seconds' }) as HTMLInputElement).value).toBe('0.2');
  });
});
