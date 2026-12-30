import { expect, it, vi } from 'vitest';
import { cleanup, render, screen, fireEvent } from '@testing-library/svelte';
import { app } from '../../src/lib/app.svelte';
import OptionalTools from '../../src/components/OptionalTools.svelte';

it('resumes the remaining optional tools when the system cannot suspend a job', async () => {
  const job = { run_id: 'download', take: 'setup', profile: 'tools' };
  const had = app.caps.pause;
  try {
    app.caps.pause = false;
    vi.spyOn(app.client, 'setupTools').mockResolvedValue({ items: [{ id: 'earshot', name: 'earshot', size: '10 MB', licence: 'MIT' }], guides: [] });
    const begin = vi.spyOn(app.client, 'installBest').mockResolvedValue({ ...job, state: 'running' });
    vi.spyOn(app.client, 'runInfo').mockResolvedValueOnce({ ...job, state: 'running', stderr_tail: 'Getting a package' })
      .mockResolvedValueOnce({ ...job, state: 'cancelled' }).mockResolvedValue({ ...job, state: 'done' });
    const action = vi.spyOn(app.client, 'control').mockResolvedValue({ ...job, state: 'cancelled' });
    render(OptionalTools);
    await fireEvent.click(await screen.findByRole('button', { name: 'Install first-choice tools' }));
    expect(await screen.findByText('Getting a package')).not.toBeVisible();
    await fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(action).toHaveBeenCalledWith('download', 'cancel');
    await screen.findByText(/The current tool may start again/);
    await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Resume' })).toBeEnabled(), { timeout: 3000 });
    await fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    expect(await screen.findByText('Installation complete.')).toBeVisible();
    expect(begin).toHaveBeenCalledTimes(2);
  } finally { cleanup(); app.caps.pause = had; vi.restoreAllMocks(); }
});
