import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import LiveFrame from '../../../src/components/LiveFrame.svelte';
import { emptyRun } from '../../../src/lib/runModel';
import type { Session } from '../../../src/lib/session.svelte';

const session = (active: { state: string } | null) => ({ take: 'take1', profile: 'mine', run: emptyRun(), active, words: null }) as unknown as Session;

describe('LiveFrame before the first picture', () => {
  afterEach(cleanup);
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
