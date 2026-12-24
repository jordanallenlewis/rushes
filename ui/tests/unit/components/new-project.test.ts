import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import NewProject from '../../../src/views/NewProject.svelte';
import { app } from '../../../src/lib/app.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function openProject() {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
  const { container } = render(NewProject, { take: 'take' });
  Object.assign(container.querySelector('.new-project')!, { scrollTo: vi.fn() });
}

it('shows loading, a recoverable error and the empty folder before uploading', async () => {
  vi.spyOn(app.client, 'files').mockRejectedValueOnce(new Error('Offline'))
    .mockResolvedValue({ take: 'take', path: 'take', files: [], other: 0 });
  openProject();
  expect(screen.getByText('Loading footage…')).toBeVisible();
  expect(await screen.findByText(/Could not list footage/)).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('Waiting for footage…')).toBeVisible();
});

it('blocks Continue while profiles are missing and allows retry', async () => {
  vi.spyOn(app.client, 'files').mockResolvedValue({
    take: 'take', path: 'take', other: 0, files: [{ name: 'cut.mp4', kind: 'video', size: 123, mtime: 1 }],
  });
  vi.spyOn(app.client, 'profiles').mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce([])
    .mockResolvedValue([{ name: 'talking-head', description: 'Presenter' }]);
  openProject();
  expect(await screen.findByText(/Could not load profiles/)).toBeVisible();
  const next = screen.getByRole('button', { name: 'Continue' });
  expect(next).toBeDisabled();
  await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText(/No profiles available/)).toBeVisible();
  expect(next).toBeDisabled();
  await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('radio')).toBeChecked();
  expect(next).toBeEnabled();
});

it('retries the same file after an upload error without leaving a stale row', async () => {
  const before = app.caps.upload;
  app.caps.upload = true;
  try {
    vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'take', path: 'take', files: [], other: 0 });
    const upload = vi.spyOn(app.client, 'upload').mockRejectedValueOnce(new Error('Disconnected'))
      .mockResolvedValue({ file: 'cut.mp4', size: 3 });
    openProject();
    const input = screen.getByLabelText('Footage files');
    const files = [new File(['abc'], 'cut.mp4')];
    await fireEvent.change(input, { target: { files } });
    expect(await screen.findByRole('alert')).toHaveTextContent('Disconnected');
    await fireEvent.change(input, { target: { files } });
    expect(await screen.findByText('cut.mp4 uploaded')).toBeInTheDocument();
    expect(upload).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).toBeNull();
  } finally { app.caps.upload = before; }
});

it('shows the project by its title, and no folder where there is none to copy into', async () => {
  vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'take', path: '', title: 'Climate from space', files: [], other: 0 });
  openProject();
  expect(await screen.findByText('Climate from space')).toBeVisible();
  expect(screen.queryByText('Or copy files into the project folder')).toBeNull();
});
