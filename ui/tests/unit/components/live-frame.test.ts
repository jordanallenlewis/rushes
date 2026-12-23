import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import LiveFrame from '../../../src/components/LiveFrame.svelte';
import { emptyRun } from '../../../src/lib/runModel';
import type { Session } from '../../../src/lib/session.svelte';

const session = (active: { state: string } | null) => ({ take: 'take1', profile: 'mine', run: emptyRun(), active, words: null }) as unknown as Session;

describe('LiveFrame before the first picture', () => {
  afterEach(cleanup);
  it('uses the main recording poster before a live frame exists', () => {
    const previous = app.caps.source_media;
    app.caps.source_media = true;
    try {
      const s = Object.assign(session({ state: 'running' }), {
        sources: [{ role: 'audio', file: 'sound.wav' }, { role: 'main', file: 'ride.mp4' }],
      });
      render(LiveFrame, { s });
      expect(screen.getByAltText('Source recording')).toHaveAttribute('src', app.client.poster(s.take, 'ride.mp4'));
    } finally {
      app.caps.source_media = previous;
    }
  });
  it('never says "Nothing running" while a run is starting', () => {
    render(LiveFrame, { s: session({ state: 'running' }) });
    expect(screen.queryByText('Nothing running')).toBeNull();
    expect(screen.getByText('Getting your files ready')).toBeInTheDocument();
  });
  it('says it when nothing runs', () => {
    render(LiveFrame, { s: session(null) });
    expect(screen.getByText('Nothing running')).toBeInTheDocument();
  });
});
