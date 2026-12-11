import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import ConfirmDialog from '../../../src/components/ConfirmDialog.svelte';

describe('ConfirmDialog', () => {
  it('puts default focus on the safe action and Escape cancels', async () => {
    const cancel = vi.fn();
    render(ConfirmDialog, { title: 'Pause?', message: 'Pause this run?', confirmLabel: 'Pause', onconfirm: vi.fn(), oncancel: cancel });
    await Promise.resolve();
    expect(screen.getByRole('button', { name: 'Keep running' })).toHaveFocus();
    await fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Escape' });
    expect(cancel).toHaveBeenCalledOnce();
  });
  it('calls confirm from the named action', async () => {
    const confirm = vi.fn();
    render(ConfirmDialog, { title: 'Again?', message: 'Start over?', confirmLabel: 'Run again', cancelLabel: 'Cancel', onconfirm: confirm, oncancel: vi.fn() });
    await fireEvent.click(screen.getByRole('button', { name: 'Run again' }));
    expect(confirm).toHaveBeenCalledOnce();
  });
});
