import { render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import StatusStrip from '../../../src/components/StatusStrip.svelte';
import { emptyRun } from '../../../src/lib/runModel';
import type { RunSummary } from '../../../src/lib/runState';

const callbacks = { ontoggle: vi.fn(), onremedy: vi.fn(), onsign: vi.fn(), onreview: vi.fn(), onoutputs: vi.fn(), onresume: vi.fn() };
const base: RunSummary = { kind: 'running', pill: { label: 'Running', tone: 'running' }, headline: 'Rendering the video', eta: { text: 'About 2 min left', finish: 'done around 12:30' }, warnings: 0, failure: null, finishing: false, needsYou: null, stoppedStage: null };

describe('StatusStrip', () => {
  it('shows running ETA without an action', () => {
    render(StatusStrip, { summary: base, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByText('About 2 min left')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Re-run/ })).toBeNull();
  });
  it('shows the sign-off control for needs-you', () => {
    const summary: RunSummary = { ...base, kind: 'needs-you', headline: 'Your turn: sign off the look', eta: { text: '', finish: null }, needsYou: { title: 'Your turn: sign off the look', covers: 'the picture', waits: 'The render waits for you.', group: 'look', steps: [] } };
    render(StatusStrip, { summary, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByRole('button', { name: 'Sign off the look' })).toHaveClass('primary');
  });
  it('shows both plain-language repair choices for failure', () => {
    const action = { label: 'Re-run with softer blur', from: 'bokeh', set: ['bokeh.strength=0.3'], costSecs: 10 };
    const summary: RunSummary = { ...base, kind: 'failed', headline: 'The final check failed', eta: { text: '', finish: null }, failure: { title: 'The final check failed', why: 'Nothing was published.', stoppedAt: '', ranSecs: 10, kept: { done: 2, total: 3 }, gates: [], passed: 2, technical: { stage: 'qa', kind: 'gate_failed', gates: [], fix: null, log: null }, remedy: { primary: action, fallback: { ...action, label: 'Turn blur off and re-run' } } } };
    render(StatusStrip, { summary, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByRole('alert')).toHaveTextContent('The final check failed');
    expect(screen.getByRole('button', { name: 'Re-run with softer blur' })).toHaveClass('primary');
    expect(screen.getByRole('button', { name: 'Turn blur off and re-run' })).toBeInTheDocument();
  });
});
