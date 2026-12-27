import { fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ModelNotice from '../../../src/components/ModelNotice.svelte';
import { emptyRun, reduce, withoutModel } from '../../../src/lib/runModel';
import type { RushesEvent, Status } from '../../../src/lib/types';

const at = (type: string, seq: number, t: number, rest: object) => ({ schema: 'rushes.event/1', type, seq, t, run: 'r', stage: null, ...rest }) as unknown as RushesEvent;
const started = reduce(emptyRun(), at('run_start', 0, 1000, { stages: ['ingest', 'plan'], take: 't', profile: 'p', outdir: '/o' }));
const loading = reduce(started, at('model', 1, 1002, { state: 'loading', secs: 2 }));
const status = { stages: { plan: { status: 'done', without_model: { reason: 'loading', parts: 'the chapters and the topic' } }, cut: { status: 'done' }, package: { status: 'done', without_model: { reason: 'loading', parts: 'the title and the description' } } } } as unknown as Status;

afterEach(() => vi.useRealTimers());

describe('ModelNotice', () => {
  it('says that the model is loading and counts the seconds since it was asked', async () => {
    vi.useFakeTimers({ now: 1_005_000 });
    const { rerender } = render(ModelNotice, { run: loading, status: null, live: true });
    expect(screen.getByTestId('model-loading')).toHaveTextContent('The local model is loading. 5 s');
    await vi.advanceTimersByTimeAsync(3000);
    expect(screen.getByTestId('model-loading')).toHaveTextContent('8 s');
    await rerender({ run: reduce(loading, at('model', 2, 1010, { state: 'ready', secs: 10 })) });
    expect(screen.queryByTestId('model-loading')).toBeNull();
  });

  it('names what the rules made, and one press repeats it', async () => {
    const onrepeat = vi.fn();
    const { rerender } = render(ModelNotice, { run: started, status, live: false, onrepeat });
    expect(screen.getByTestId('without-model')).toHaveTextContent('The local model was still loading when it was needed. Built-in rules made the chapters and the topic, and the title and the description.');
    await fireEvent.click(screen.getByRole('button', { name: 'Repeat these with the model' }));
    expect(onrepeat).toHaveBeenCalledOnce();
    await rerender({ live: true });
    expect(screen.queryByTestId('without-model')).toBeNull(); // the last result while a new one is being made
  });

  it('says nothing when the model answered', () => {
    expect(withoutModel({ plan: { status: 'done' } })).toBeNull();
    expect(withoutModel(undefined)).toBeNull();
  });
});
