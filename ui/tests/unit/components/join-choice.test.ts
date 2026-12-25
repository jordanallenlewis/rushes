import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import JoinChoice from '../../../src/components/JoinChoice.svelte';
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
});
