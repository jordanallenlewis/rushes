import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ShapePanel from '../../../src/components/ShapePanel.svelte';
import { app } from '../../../src/lib/app.svelte';
import { Session } from '../../../src/lib/session.svelte';
import { shell } from '../../../src/lib/shell.svelte';

const original = app.caps;
beforeEach(() => { app.caps = { ...original, thread: true }; });
afterEach(() => { cleanup(); app.caps = original; vi.restoreAllMocks(); });

it('opens a note on demand, moving only the text and its original time to the box', async () => {
  const s = new Session('take', 'profile');
  const talk = vi.spyOn(shell, 'talk');
  const { rerender } = render(ShapePanel, { s, at: 21.3 });
  expect(screen.queryByRole('textbox')).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Add note' }));
  const note = screen.getByRole('textbox');
  expect(note).toHaveFocus();
  expect(screen.queryByText('Send to agent')).toBeNull();
  await fireEvent.input(note, { target: { value: 'Shorten the pause' } });
  await rerender({ s, at: 25 });
  await fireEvent.click(screen.getByText('Send to agent'));
  expect(s.point).toEqual({ at: 21.3, label: '0:21.30' });
  expect(s.draft).toBe('Shorten the pause');
  expect(talk).toHaveBeenCalledOnce();
  expect(s.fb.notes).toEqual([]);
  expect(screen.queryByRole('textbox')).toBeNull();
});

it('protects an existing message and keeps normal notes independent of the agent', async () => {
  const s = new Session('take', 'profile');
  s.draft = 'My existing message';
  vi.spyOn(app, 'toast').mockImplementation(() => {});
  const { component } = render(ShapePanel, { s, at: 10 });
  await component.focus();
  const note = screen.getByRole('textbox');
  await fireEvent.input(note, { target: { value: 'Another thought' } });
  await fireEvent.click(screen.getByText('Send to agent'));
  expect(s.draft).toBe('My existing message');
  expect(note).toHaveValue('Another thought');
  await fireEvent.click(screen.getByRole('button', { name: 'Add' }));
  expect(s.fb.notes).toEqual([{ t: 10, text: 'Another thought' }]);
});
