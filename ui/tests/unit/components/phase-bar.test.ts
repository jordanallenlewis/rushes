import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import PhaseBar from '../../../src/components/PhaseBar.svelte';
import type { PhaseView } from '../../../src/lib/runState';

const phase = (over: Partial<PhaseView> = {}): PhaseView => ({
  id: 'look', name: 'Look & sound', total: 2, done: 1, state: 'running',
  segments: [{ stage: 'skin', status: 'done', fraction: 1 }, { stage: 'bokeh', status: 'running', fraction: .4 }], ...over,
});

describe('PhaseBar', () => {
  afterEach(cleanup);
  it('labels counts and current state for assistive technology', () => {
    render(PhaseBar, { phases: [phase()] });
    expect(screen.getByRole('list', { name: 'Phases' })).toBeInTheDocument();
    expect(screen.getByRole('listitem', { name: 'Look and sound, 1 of 2 done, running' })).toHaveAttribute('aria-current', 'step');
    expect(screen.getByText('1 of 2')).toBeInTheDocument();
  });
  it('sizes each column by its expected time and lists the steps of a phase on focus', async () => {
    const { container } = render(PhaseBar, { phases: [phase({ id: 'cut', name: 'Cut', expected: 10 }), phase({ expected: 30, progress: 0.7 })] });
    expect(container.querySelector<HTMLElement>('.phases')!.style.gridTemplateColumns).toBe('minmax(0px, 25fr) minmax(0px, 75fr)');
    expect(container.querySelector<HTMLElement>('[data-phase="look"] .bar i')!.style.width).toBe('70%');
    expect(screen.queryByRole('group', { name: 'Look and sound: steps' })).toBeNull();
    await fireEvent.focusIn(screen.getAllByRole('button')[1]);
    const steps = screen.getByRole('group', { name: 'Look and sound: steps' });
    expect(steps).toHaveTextContent('Evening the skin');
    expect(steps).toHaveTextContent('Softening the background40%');
    expect(screen.getAllByRole('listitem')).toHaveLength(2); // the steps are not more phases
  });
  it('names the stage where a failed phase stopped', () => {
    render(PhaseBar, { phases: [phase({ state: 'failed', segments: [{ stage: 'qa', status: 'failed', fraction: null }] })] });
    expect(screen.getByText('stopped at the final check')).toBeInTheDocument();
  });
});
