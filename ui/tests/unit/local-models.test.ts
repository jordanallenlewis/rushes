import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { app, parseHash } from '../../src/lib/app.svelte';
import LocalModels from '../../src/components/LocalModels.svelte';
import { modelLink, totals, type Advice, type ModelOption, type ModelRow } from '../../src/lib/localModels';

const here = { computer: 'local', name: 'Small English', model: 'small.en', where: 'Here', revision: 'one', size: 486e6, extra: 486e6, disk: 486e6, speed: null, reason: 'It fits here.' } as ModelOption;
const other = { ...here, computer: 'other', where: 'There', revision: 'two', model: 'medium.en', name: 'Medium English' };
const row = { job: 'speech', title: 'Turn speech into text', enabled: true, saved: {}, suggested: here, current: here, options: [here, other], origin: 'automatic' } as ModelRow;
const advice: Advice = { rows: [row], languages: ['en'], tools: [], devices: [
  { id: 'local', name: 'Here', disk: 500e6, online: true }, { id: 'other', name: 'There', disk: 400e6, online: true },
] };

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('distinguishes a computer checking its models from an offline computer', async () => {
  vi.spyOn(app.client, 'localModels').mockResolvedValue({ ...advice, rows: [{ ...row, saved: other, options: [here] }], devices: [
    advice.devices[0], { ...advice.devices[1], name: 'the laptop', online: false, checking: true },
    { id: 'quiet', name: 'Another computer', online: false, disk: 0 },
  ] });
  render(LocalModels);
  expect(await screen.findByText(/Another computer is offline/)).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('The models available on the laptop are not known yet.');
  expect(screen.getByText(/Your choice is/)).not.toHaveTextContent('missing');
});

it('shares one file across jobs and counts each destination separately', () => {
  const set = { ...advice, rows: [row, { ...row, job: 'second' }] };
  expect(totals(set, {}, [])[0]).toMatchObject({ extra: 486e6, space: 14e6 });
  expect(totals(set, {}, ['speech', 'second'])).toEqual([]);
  expect(parseHash(modelLink('yunet', 'mine'))).toMatchObject({ section: 'models', profile: 'mine', modelJob: 'yunet' });
});

it('highlights a missing job, changes computers, restores advice and skips without saving', async () => {
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue(advice);
  render(LocalModels, { profile: 'mine', highlight: 'speech' });
  const speech = await screen.findByRole('region', { name: row.title });
  await waitFor(() => expect(speech).toHaveFocus());
  const change = within(speech).getByRole('button', { name: /Change Turn speech/ });
  await fireEvent.click(change);
  expect(change).toHaveAttribute('aria-expanded', 'true');
  const select = screen.getByRole('combobox', { name: 'Model and computer' });
  await fireEvent.change(select, { target: { value: 'other|medium.en|two' } });
  expect(screen.getByRole('status')).toHaveTextContent('Free another 86 MB');
  await fireEvent.click(screen.getByText('Always use the recommended one'));
  expect(screen.getByRole('status')).toHaveTextContent('14 MB will be available');
  await fireEvent.click(screen.getByRole('button', { name: /Skip Turn/ }));
  expect(screen.getByRole('status')).toHaveTextContent('No jobs are selected.');
  expect(api).toHaveBeenCalledExactlyOnceWith('mine', undefined);
});

it('sends only selected jobs and their reviewed revisions to the set installer', async () => {
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue({
    ...advice, rows: [row, { ...row, job: 'face', title: 'Find faces' }],
  });
  render(LocalModels, { profile: 'mine' });
  await fireEvent.click(await screen.findByRole('button', { name: 'Skip Find faces' }));
  await fireEvent.click(screen.getByRole('button', { name: 'Install the suggested models' }));
  expect(api).toHaveBeenLastCalledWith('mine', { intent: 'install', picks: [
    { job: 'speech', computer: 'local', revision: 'one', model: 'small.en' },
  ] });
});

it('previews removal and never offers to remove a shared copy', async () => {
  const api = vi.spyOn(app.client, 'localModels').mockResolvedValue({
    ...advice, copies: [
      { ...here, jobs: [row.title], space: here.size },
      { ...other, jobs: [row.title], space: 0 },
    ],
  });
  render(LocalModels, { profile: 'mine' });
  await fireEvent.click(await screen.findByText('Installed on this computer'));
  expect(screen.queryByRole('button', { name: 'Remove Medium English' })).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Remove Small English' }));
  expect(screen.getByRole('listitem')).toHaveTextContent(row.title);
  expect(screen.getByText(/Removing Small English/)).toHaveTextContent('486 MB');
  await fireEvent.click(screen.getByRole('button', { name: 'Keep it' }));
  expect(api).toHaveBeenCalledTimes(1);
  await fireEvent.click(screen.getByRole('button', { name: 'Remove Small English' }));
  await fireEvent.click(screen.getByRole('button', { name: 'Remove these files' }));
  expect(api).toHaveBeenLastCalledWith('mine', { remove: 'small.en', revision: 'one', space: here.size });
});
