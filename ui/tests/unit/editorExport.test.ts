import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import EditorExport from '../../src/components/EditorExport.svelte';
import { app } from '../../src/lib/app.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const props = { take: 'An edit', profile: 'talking-head' };

it('shows the limits and missing files before saving the zip', async () => {
  vi.spyOn(app.client, 'request').mockResolvedValue({ blocked: null, missing: ['scene.mov'], limits: ['Check the colour.'], steps: ['Open timeline.fcpxml first.'] });
  const post = vi.spyOn(app.client, 'post').mockResolvedValue({ file: 'timeline-resolve.zip', size: 2048, missing: ['scene.mov'], withheld: [] });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  render(EditorExport, { props });
  await fireEvent.click(screen.getByText('Continue in another editor'));
  expect(await screen.findByText('Check the colour.')).toBeVisible();
  expect(screen.getByText(/scene.mov/)).toBeVisible();
  expect(screen.getAllByRole('option')).toHaveLength(4);
  expect(post).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByText('Save project zip'));
  expect(await screen.findByText('Save again (2 KB)')).toBeVisible();
  expect(post).toHaveBeenCalledWith('api/takes/An%20edit/export', {}, { profile: props.profile, format: 'resolve' });
  expect(click).toHaveBeenCalledTimes(1);
});

it('explains why a hidden section stops the export', async () => {
  vi.spyOn(app.client, 'request').mockResolvedValue({ blocked: 'Save the finished video instead.' });
  render(EditorExport, { props });
  await fireEvent.click(screen.getByText('Continue in another editor'));
  expect(await screen.findByText('Save the finished video instead.')).toBeVisible();
  expect(screen.getByText('Save project zip')).toBeDisabled();
});
