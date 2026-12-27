import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import DeleteDialog from '../../../src/components/DeleteDialog.svelte';
import { app } from '../../../src/lib/app.svelte';
import { deleteProjects } from '../../../src/lib/projectActions';
import type { DeleteResult } from '../../../src/lib/types';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const answer = (permanent: boolean) => ({ take: 'demo', projects: [{ profile: 'talking-head', name: 'demo', bytes: 5_000_000, trash_id: permanent ? null : 't1' }], bytes: 5_000_000, dry_run: true, permanent, hidden: false }) as unknown as DeleteResult;
const open = () => render(DeleteDialog, { items: [{ take: 'demo', profile: 'talking-head', name: 'Demo' }], onconfirm: vi.fn(), oncancel: vi.fn() });

it('says the footage stays and the delete can be undone where a trash keeps it', async () => {
  vi.spyOn(app.client, 'deleteProjects').mockResolvedValue(answer(false));
  open();
  expect(await screen.findByText(/of renders and working files/)).toBeVisible();
  expect(screen.getByText('The footage is kept. You can undo this for 7 days.')).toBeVisible();
});

it('says everything is gone for good where the server keeps no trash', async () => {
  vi.spyOn(app.client, 'deleteProjects').mockResolvedValue(answer(true));
  open();
  expect(await screen.findByText(/deleted now. This can't be undone/)).toBeVisible();
  expect(screen.queryByText(/The footage is kept/)).toBeNull();
  expect(screen.queryByRole('checkbox')).toBeNull();
});

it('counts the selected projects even when one has two edits', async () => {
  vi.spyOn(app.client, 'deleteProjects').mockResolvedValue(answer(false));
  render(DeleteDialog, { items: [
    { take: 'one', profile: 'vlog', name: 'One' },
    { take: 'one', profile: 'talking-head', name: 'One' },
    { take: 'two', profile: 'vlog', name: 'Two' },
  ], onconfirm: vi.fn(), oncancel: vi.fn() });
  expect(await screen.findByRole('alertdialog', { name: 'Delete 2 projects?' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Delete 2 projects' })).toBeEnabled();
});

it('offers Undo only for what a trash keeps', async () => {
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined as never);
  const call = vi.spyOn(app.client, 'deleteProjects').mockResolvedValue(answer(true));
  await deleteProjects([{ take: 'demo', profiles: ['talking-head'] }]);
  expect(toast.mock.calls[0][3]).toBeUndefined();
  call.mockResolvedValue(answer(false));
  await deleteProjects([{ take: 'demo', profiles: ['talking-head'] }]);
  expect(toast.mock.calls[1][3]).toMatchObject({ label: 'Undo' });
});
