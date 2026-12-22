import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StagePick from '../../../src/components/StagePick.svelte';
import type { CompareStage } from '../../../src/lib/types';

const why = 'the stage pictures (work/mezz) are removed once the master passes QA';
const keep = { only: ['skin', 'bokeh'], force: true, set: ['render.keep_mezzanine=true'] };
const finished: CompareStage[] = [
  { stage: 'skin', ok: false, why, fix: 'rushes run take --force --only skin', run: keep },
  { stage: 'bokeh', ok: false, why, fix: 'rushes run take --force --only bokeh', run: keep },
  { stage: 'render', ok: true },
];

describe('StagePick (#455)', () => {
  afterEach(cleanup);
  it('disables the stages that have no pictures, with the reason, and falls back to one that has', async () => {
    const onstage = vi.fn();
    render(StagePick, { stages: finished, stage: 'skin', onstage, onrerun: () => {} });
    const sel = screen.getByLabelText('Stage to compare') as HTMLSelectElement;
    const opts = [...sel.options];
    expect(opts.map((o) => [o.value, o.disabled])).toEqual([['skin', true], ['bokeh', true], ['render', false]]);
    expect(opts[0].title).toBe(why);
    expect(opts[0].textContent).toContain('no pictures');
    expect(onstage).toHaveBeenCalledWith('render');
  });
  it('offers one click that re-runs the stage and keeps its pictures', async () => {
    const onrerun = vi.fn();
    render(StagePick, { stages: finished, stage: 'render', onstage: () => {}, onrerun });
    const b = screen.getByRole('button', { name: /Re-run to keep them/ });
    expect(b.title).toContain(why);
    await fireEvent.click(b);
    expect(onrerun).toHaveBeenCalledWith(keep);
  });
  it('offers every stage, and no re-run, when all have pictures or are not known yet', () => {
    const { unmount } = render(StagePick, { stages: finished.map((s) => ({ stage: s.stage, ok: true })), stage: 'skin', onstage: () => {}, onrerun: () => {} });
    expect([...(screen.getByLabelText('Stage to compare') as HTMLSelectElement).options].every((o) => !o.disabled)).toBe(true);
    expect(screen.queryByRole('button', { name: /Re-run/ })).toBeNull();
    unmount();
    render(StagePick, { stages: null, stage: 'skin', onstage: () => {}, onrerun: () => {} });
    expect([...(screen.getByLabelText('Stage to compare') as HTMLSelectElement).options].map((o) => o.value)).toEqual(['skin', 'bokeh', 'render']);
  });
});
