import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import ImportFrom from '../../../src/components/ImportFrom.svelte';
import { app } from '../../../src/lib/app.svelte';
import { copySays, type ImportFile } from '../../../src/lib/imports';
import { fmtBytes } from '../../../src/lib/home';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const file = (more: Partial<ImportFile> = {}): ImportFile => ({ id: 'a', source: 'google', name: 'talk.mp4', state: 'moving', bytes: 100, moved: 40, ...more });
const open = (files: ImportFile[], sources = ['google', 'dropbox']) => {
  const imports = vi.spyOn(app.client, 'imports').mockResolvedValue({ sources, files });
  const said: string[] = []; const onarrived = vi.fn();
  render(ImportFrom, { take: 'p', onannounce: (t: string) => said.push(t), onarrived });
  return { imports, said, onarrived };
};
const back = () => fireEvent(window, new Event('focus'));

it('shows nothing while the server has no place switched on', async () => {
  const { imports } = open([], []);
  await vi.waitFor(() => expect(imports).toHaveBeenCalled());
  expect(screen.queryByRole('group')).toBeNull();
});

it('keeps a copy in view after its place was switched off, without the way to choose again', async () => {
  open([file({ state: 'failed', message: 'The file is no longer there.' })], []);
  expect(await screen.findByText('The file is no longer there.')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Choose again/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Remove talk.mp4 from this list' })).toBeVisible();
});

it('tells when a file arrived, once, and not about files that were there before', async () => {
  const { imports, said, onarrived } = open([file(), file({ id: 'old', name: 'old.mp4', state: 'done', moved: 100 })]);
  await screen.findByText('talk.mp4');
  expect(screen.queryByText('old.mp4')).toBeNull();
  imports.mockResolvedValue({ sources: ['google'], files: [file({ state: 'done', moved: 100 })] });
  await back();
  await vi.waitFor(() => expect(said).toEqual(['talk.mp4 is in the project']));
  await back();
  await vi.waitFor(() => expect(imports.mock.calls.length).toBeGreaterThan(2));
  expect(onarrived).toHaveBeenCalledTimes(1);
});

it('keeps what it shows when the server does not answer, and a copy that could not be stopped', async () => {
  const { imports } = open([file()]);
  await screen.findByText('talk.mp4');
  imports.mockRejectedValue(new Error('gone'));
  await back();
  vi.spyOn(app.client, 'dropImport').mockRejectedValue(new Error('gone'));
  const told = vi.spyOn(app, 'error').mockImplementation(() => {});
  await fireEvent.click(screen.getByRole('button', { name: 'Cancel copying talk.mp4' }));
  await vi.waitFor(() => expect(told).toHaveBeenCalledWith(expect.anything(), 'Could not stop copying talk.mp4'));
  expect(screen.getByText('talk.mp4')).toBeVisible();
});

it('says each state in plain words', () => {
  const says = (f: Partial<ImportFile>) => copySays(file(f), fmtBytes);
  expect(says({ state: 'waiting' })).toBe('Waiting to be copied from Google Drive');
  expect(says({ bytes: null, name: null })).toBe('Looking at the file in Google Drive');
  expect(says({ source: 'dropbox', retrying: true })).toBe('The connection to Dropbox dropped. Trying again.');
  expect(says({ bytes: 2 ** 21, moved: 2 ** 20 })).toBe('1.0 MB of 2.0 MB copied from Google Drive');
});

it('offers what is with the server already, and says when that failed', async () => {
  const imports = vi.spyOn(app.client, 'imports').mockResolvedValue({ sources: [], files: [], here: [{ id: 'h', name: 'walk.mp4', bytes: 2 ** 21, until: null }] });
  const onarrived = vi.fn();
  render(ImportFrom, { take: 'p', onannounce: () => {}, onarrived });
  const use = await screen.findByRole('button', { name: 'Use this: walk.mp4' });
  expect(screen.getByText('2.0 MB')).toBeVisible();
  const told = vi.spyOn(app, 'error').mockImplementation(() => {});
  const put = vi.spyOn(app.client, 'useImport').mockRejectedValueOnce(new Error('gone')).mockResolvedValue({});
  await fireEvent.click(use);
  await vi.waitFor(() => expect(told).toHaveBeenCalledWith(expect.anything(), 'Could not use walk.mp4'));
  expect(onarrived).not.toHaveBeenCalled();
  imports.mockResolvedValue({ sources: [], files: [], here: [] });
  await vi.waitFor(() => expect(use).toBeEnabled());
  await fireEvent.click(use);
  await vi.waitFor(() => expect(onarrived).toHaveBeenCalledTimes(1));
  expect(put).toHaveBeenLastCalledWith('p', 'h');
  await vi.waitFor(() => expect(screen.queryByRole('group')).toBeNull());
});
