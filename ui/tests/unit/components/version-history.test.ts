import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import VersionHistory from '../../../src/components/VersionHistory.svelte';
import { app } from '../../../src/lib/app.svelte';
import type { Version } from '../../../src/lib/types';

const v = (n: number, extra: Partial<Version> = {}): Version => ({
  n, version: `versions/${n}`, at: '2026-12-21T00:00:00Z', run: `run-${n}`, summary: `Summary ${n}.`, decisions: [],
  outputs: [{ kind: 'main', label: 'Main cut', path: 'out/master.mp4', duration_s: 60 + n, width: 1920, height: 1080, aspect: '16:9' }],
  ...extra,
});

describe('VersionHistory', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it('lists every version newest first and compares two side by side', async () => {
    const compare = vi.spyOn(app.client, 'compareVersions').mockResolvedValue({ a: v(1), b: v(3), edits_changed: ['cut'] });
    render(VersionHistory, { take: 't', profile: 'p', versions: [v(1, { size_bytes: 2048, pinned: true }), v(2), v(3)] });
    const row = screen.getByRole('button', { name: 'Versions 3' });
    expect(row).toHaveAttribute('aria-expanded', 'false'); // closed first: the video matters most on this screen
    expect(screen.queryByRole('button', { name: 'Compare the two picked' })).toBeNull();
    await fireEvent.click(row);
    expect(screen.getByText(/2.0 KB/)).toHaveTextContent('pinned');
    expect(screen.getAllByText(/^Version \d$/).map((e) => e.textContent)).toEqual(['Version 3', 'Version 2', 'Version 1']);
    const button = screen.getByRole('button', { name: 'Compare the two picked' });
    expect(button).toBeDisabled();
    await fireEvent.click(screen.getByLabelText('Pick version 3 to compare'));
    await fireEvent.click(screen.getByLabelText('Pick version 1 to compare'));
    await fireEvent.click(button);
    expect(compare).toHaveBeenCalledWith('t', 'p', 1, 3);
    const region = await screen.findByRole('region', { name: 'Version 1 beside version 3' });
    const videos = region.querySelectorAll('video');
    expect([...videos].map((x) => x.getAttribute('src'))).toEqual([
      expect.stringContaining('preview/versions/1/out/master.mp4'),
      expect.stringContaining('preview/versions/3/out/master.mp4'),
    ]);
    expect(screen.getByText('Edits that differ: cut')).toBeInTheDocument();
  });

  it('goes back to a version only after a confirm, and never offers it for the current one', async () => {
    const revert = vi.spyOn(app.client, 'revertVersion').mockResolvedValue({ turn: { summary: 'Went back to version 1.' } as never, restored: 'versions/1', edits_before: null, next: '' });
    const done = vi.fn();
    render(VersionHistory, { take: 't', profile: 'p', versions: [v(1), v(2)], onreverted: done });
    await fireEvent.click(screen.getByRole('button', { name: 'Versions 2' }));
    expect(screen.getAllByRole('button', { name: 'Go back to this, version 1' })).toHaveLength(1); // version 2 is current
    await fireEvent.click(screen.getByRole('button', { name: 'Go back to this, version 1' }));
    expect(revert).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole('button', { name: 'Go back' }));
    expect(revert).toHaveBeenCalledWith('t', 'p', 1);
    await vi.waitFor(() => expect(done).toHaveBeenCalledOnce());
  });
});
