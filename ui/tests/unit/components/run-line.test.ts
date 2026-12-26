import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, expect, it, vi } from 'vitest';
import RunLine from '../../../src/components/RunLine.svelte';
import type { Act, Line } from '../../../src/lib/runLine';

afterEach(cleanup);
const line = (more: Partial<Line> = {}): Line => ({ id: 'running', tone: 'going', text: 'Rendering the video', more: 'about 1 min left', acts: [{ id: 'pause', label: 'Pause' }], bar: 0.4, ...more });

it('keeps the keyboard on the button that changes its word, and never lets it fall off the line', async () => {
  const onact = vi.fn();
  const { rerender } = render(RunLine, { line: line(), onact });
  const button = screen.getByRole('button', { name: 'Pause' });
  button.focus();
  await rerender({ line: line({ id: 'paused', acts: [{ id: 'resume', label: 'Resume', main: true }, { id: 'cancel', label: 'Cancel' }] }), onact });
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Resume' }));
  await rerender({ line: line({ id: 'waiting', acts: [{ id: 'sign', label: 'Looks right, continue', main: true }] }), onact });
  await tick(); await tick();
  expect(document.activeElement).toHaveClass('run-line'); // not on the new button: a second press must not sign anything
});
it('does nothing while it is busy, and says so without losing the focus', async () => {
  const onact = vi.fn();
  render(RunLine, { line: line(), busy: true, onact });
  const button = screen.getByRole('button', { name: 'Pause' });
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).not.toBeDisabled();
  await fireEvent.click(button);
  expect(onact).not.toHaveBeenCalled();
});
it('has one white button at most, none when the page has a more important one, and tells how saving stands', async () => {
  const acts: Act[] = [{ id: 'sign', label: 'Looks right, continue', main: true }, { id: 'change', label: 'Change something' }];
  const { container, rerender } = render(RunLine, { line: line({ acts }), save: 'saved', onact: vi.fn() });
  expect(container.querySelectorAll('.primary')).toHaveLength(1);
  expect(screen.getByTestId('save-state')).toHaveTextContent('Saved');
  await rerender({ line: line({ acts }), save: 'failed', plain: true, onact: vi.fn() });
  expect(container.querySelectorAll('.primary')).toHaveLength(0);
  expect(screen.getByTestId('save-state')).toHaveTextContent('Not saved. Trying again…');
  await rerender({ line: line({ acts }), save: 'waiting', onact: vi.fn() });
  expect(screen.getByTestId('save-state')).toHaveTextContent('');
});
