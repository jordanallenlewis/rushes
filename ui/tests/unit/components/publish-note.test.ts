import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import PublishNote from '../../../src/components/PublishNote.svelte';
import type { Status } from '../../../src/lib/types';

const old = { publish_outdated: { why: 'the thumbnails are not finished', fix: 'rushes run t' } } as Status;

afterEach(cleanup);

describe('PublishNote', () => {
  it('says why in one sentence and has one button', async () => {
    const onupdate = vi.fn();
    render(PublishNote, { status: old, live: false, onupdate });
    expect(screen.getByRole('note').textContent).toContain('Not ready to publish. The thumbnails are not finished.');
    screen.getByRole('button', { name: 'Bring them up to date' }).click();
    expect(onupdate).toHaveBeenCalledOnce();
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
