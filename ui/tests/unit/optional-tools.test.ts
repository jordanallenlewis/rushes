import { expect, it, vi } from 'vitest';
import { cleanup, render, screen, fireEvent } from '@testing-library/svelte';
import { app } from '../../src/lib/app.svelte';
import OptionalTools from '../../src/components/OptionalTools.svelte';
import InstallStatus from '../../src/components/InstallStatus.svelte';
import { tools } from '../../src/lib/tools.svelte';
import { shell } from '../../src/lib/shell.svelte';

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

it('keeps the same plugin and update choice on retry, with details open on failure', async () => {
  const job = { run_id: 'update-one', take: 'setup', profile: 'tools' };
  const start = vi.spyOn(app.client, 'installPlugin').mockResolvedValue({ ...job, state: 'running' });
  vi.spyOn(app.client, 'runInfo').mockResolvedValueOnce({ ...job, state: 'failed', stderr_tail: 'No disk space.' }).mockResolvedValue({ ...job, state: 'done' });
  vi.spyOn(app.client, 'setupTools').mockResolvedValue({ items: [], guides: [] });
  try {
    render(InstallStatus);
    await tools.installPlugin('graphics/hyperframes', 'update');
    expect(await screen.findByText('No disk space.')).toBeVisible();
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Installation complete.')).toBeVisible();
    expect(start.mock.calls).toEqual([['graphics/hyperframes', 'update'], ['graphics/hyperframes', 'update']]);
  } finally { cleanup(); vi.restoreAllMocks(); }
});

it('rejoins the plugin job the studio reports after a reload without restarting it', async () => {
  const job = { run_id: 'install-one', take: 'setup', profile: 'tools', state: 'running', plugin: { id: 'graphics/cinetic', action: 'install' } } as const;
  const start = vi.spyOn(app.client, 'installPlugin');
  const info = vi.spyOn(app.client, 'runInfo').mockResolvedValue({ ...job, state: 'done' });
  vi.spyOn(app.client, 'setupTools').mockResolvedValue({ items: [], guides: [] });
  try {
    const previous = tools.revision;
    shell.runs = [job];
    render(InstallStatus);
    await vi.waitFor(() => expect(tools.revision).toBe(previous + 1));
    expect(info).toHaveBeenCalledWith(job.run_id);
    expect(tools.plugin).toEqual(job.plugin);
    expect(start).not.toHaveBeenCalled();
  } finally { cleanup(); shell.runs = []; vi.restoreAllMocks(); }
});
