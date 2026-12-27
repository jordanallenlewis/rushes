import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import PublishNote from '../../../src/components/PublishNote.svelte';
import type { Status } from '../../../src/lib/types';

const old = { publish_outdated: { why: 'the thumbnails are not finished', fix: 'rushes run t', run: { only: ['package'] } } } as Status;

afterEach(cleanup);

describe('PublishNote', () => {
  it('says why in one sentence and has one button', async () => {
    const onupdate = vi.fn();
    render(PublishNote, { status: old, live: false, onupdate });
    expect(screen.getByRole('note').textContent).toContain('Not ready to publish. The thumbnails are not finished.');
    screen.getByRole('button', { name: 'Bring them up to date' }).click();
    expect(onupdate).toHaveBeenCalledWith({ only: ['package'] });
  });

  it('says that the Shorts are outdated and makes them again', () => {
    const onupdate = vi.fn();
    const shorts_outdated = { why: 'the Shorts are from a different edit than the finished video', fix: 'rushes run t', run: {} };
    render(PublishNote, { status: { shorts_outdated } as Status, live: false, onupdate });
    expect(screen.getByTestId('shorts-outdated').textContent).toContain('Do not post these Shorts yet. The Shorts are from a different edit than the finished video.');
    screen.getByRole('button', { name: 'Make the Shorts again' }).click();
    expect(onupdate).toHaveBeenCalledWith({});
  });

  it('starts nothing twice', () => {
    render(PublishNote, { status: old, live: false, busy: true, onupdate: vi.fn() });
    expect((screen.getByRole('button') as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows the command when a setting is in the way of the button', () => {
    render(PublishNote, { status: { publish_outdated: { why: 'x', fix: 'rushes run t --set a=b' } } as Status, live: false, onupdate: vi.fn() });
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByRole('note').textContent).toContain('To bring them up to date: rushes run t --set a=b');
  });

  it('says which changes wait where it is asked to, beside a refusal or alone', () => {
    const waits = { why: 'your last changes wait', fix: 'rushes run t', run: {} };
    const onupdate = vi.fn();
    const { rerender } = render(PublishNote, { status: { publish_waits: waits } as Status, live: false, onupdate });
    expect(screen.queryByRole('note')).toBeNull();
    void rerender({ waiting: true, status: { ...old, publish_waits: waits } as Status });
    return vi.waitFor(() => {
      expect(screen.getAllByRole('note').map((n) => n.textContent?.trim())).toEqual([
        'Not ready to publish. The thumbnails are not finished. Bring them up to date', 'Your last changes wait. Update the video']);
      screen.getByRole('button', { name: 'Update the video' }).click();
      expect(onupdate).toHaveBeenCalledWith({});
    });
  });

  it('has no button where nothing can be run, and says nothing during a run, without a fault or with an older server', () => {
    const { unmount } = render(PublishNote, { status: old, live: false });
    expect(screen.queryByRole('button')).toBeNull();
    unmount();
    for (const props of [{ status: old, live: true }, { status: {} as Status, live: false }, { status: null, live: false }]) {
      const shown = render(PublishNote, props);
      expect(screen.queryByRole('note')).toBeNull();
      shown.unmount();
    }
  });
});
