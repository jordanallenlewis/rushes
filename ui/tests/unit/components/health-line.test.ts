import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import HealthLine from '../../../src/components/HealthLine.svelte';

describe('HealthLine', () => {
  it('stays hidden without notes and expands plain wording with technical detail', async () => {
    const { rerender } = render(HealthLine, { notices: [] });
    expect(screen.queryByRole('button')).toBeNull();
    await rerender({ notices: [{ stage: 'speech_to_text', kind: 'warning', message: 'ran_on_cpu', fix: 'use_worker=true', t: 1 }] });
    const button = screen.getByRole('button', { name: /1 note/ });
    expect(button).toHaveTextContent('ran on cpu');
    await fireEvent.click(button);
    expect(screen.getByText(/speech to text/)).toBeInTheDocument();
    expect(screen.getByText('Technical details')).toBeInTheDocument();
  });
});
