import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import HealthLine from '../../../src/components/HealthLine.svelte';

describe('HealthLine', () => {
  it('says nothing without notes, says the newest as a message and opens the rest with technical detail', async () => {
    const { rerender } = render(HealthLine, { notices: [] });
    expect(screen.queryByTestId('agent-notes')).toBeNull();
    await rerender({ notices: [
      { stage: 'speech_to_text', kind: 'warning', message: 'ran_on_cpu', fix: 'use_worker=true', t: 1 },
      { stage: 'moves', kind: 'warning', message: 'no face track on piece 4', fix: null, t: 2 },
    ] });
    expect(screen.getByText(/I couldn’t follow your face in part 4, so I kept the framing still\./)).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Details about 2 notes' }));
    expect(screen.getByText(/speech to text/)).toBeInTheDocument();
    expect(screen.getByText('Technical details')).toBeInTheDocument();
  });
});
