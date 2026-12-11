import { render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import PhaseBar from '../../../src/components/PhaseBar.svelte';
import type { PhaseView } from '../../../src/lib/runState';

const phase = (over: Partial<PhaseView> = {}): PhaseView => ({
  id: 'look', name: 'Look & sound', total: 2, done: 1, state: 'running',
  segments: [{ stage: 'skin', status: 'done', fraction: 1 }, { stage: 'bokeh', status: 'running', fraction: .4 }], ...over,
});

describe('PhaseBar', () => {
  it('labels counts and current state for assistive technology', () => {
    render(PhaseBar, { phases: [phase()] });
    expect(screen.getByRole('list', { name: 'Phases' })).toBeInTheDocument();
    expect(screen.getByRole('listitem', { name: 'Look and sound, 1 of 2 done, running' })).toHaveAttribute('aria-current', 'step');
    expect(screen.getByText('1 of 2')).toBeInTheDocument();
  });
  it('names the stage where a failed phase stopped', () => {
    render(PhaseBar, { phases: [phase({ state: 'failed', segments: [{ stage: 'qa', status: 'failed', fraction: null }] })] });
    expect(screen.getByText('stopped at the final check')).toBeInTheDocument();
  });
});
