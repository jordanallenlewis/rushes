import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StyleOffer from '../../../src/components/StyleOffer.svelte';
import type { LearnRow, StyleLearn } from '../../../src/lib/types';

const row = (key: string, current: unknown, proposed: unknown): LearnRow => ({
  key, current, proposed, why: 'set on 3 of 4 takes', rule: 'profile', confidence: 0.75,
  evidence: { takes: ['a', 'b', 'c'], decisions: [], of: 4 },
});
const learned = (own: boolean): StyleLearn => ({
  rows: [row('captions.position', 0.915, 0.82), row('sound.music', 'auto', 'none')], blocked_by_lock: [], rejected: [], takes: ['a', 'b', 'c', 'd'], own,
});

function client(own = true) {
  return {
    profileLearn: vi.fn(async () => learned(own)),
    profileLearnAnswer: vi.fn(async () => ({ ...learned(own), written: [] })),
  };
}

describe('StyleOffer', () => {
  afterEach(cleanup);

  it('stays quiet until an apply asks', () => {
    const c = client();
    render(StyleOffer, { profile: 'mine', client: c, ask: 0 });
    expect(c.profileLearn).not.toHaveBeenCalled();
    expect(screen.queryByTestId('style-offer')).toBeNull();
  });

  it('stays quiet when no rule fires', async () => {
    const c = { ...client(), profileLearn: vi.fn(async () => ({ ...learned(true), rows: [] })) };
    render(StyleOffer, { profile: 'mine', client: c, ask: 1 });
    await vi.waitFor(() => expect(c.profileLearn).toHaveBeenCalledWith('mine'));
    expect(screen.queryByTestId('style-offer')).toBeNull();
  });

  it('offers the learned rows after an apply, accepts one and rejects another', async () => {
    const c = client();
    render(StyleOffer, { profile: 'mine', client: c, ask: 1 });
    expect(await screen.findByText('Make this part of your style?')).toBeInTheDocument();
    const pos = document.querySelector('[data-learn="captions.position"]') as HTMLElement;
    expect(pos).toHaveTextContent('seen in 3 of 4 takes: a, b, c');
    await fireEvent.click(pos.querySelector('button') as HTMLElement); // Accept
    expect(c.profileLearnAnswer).toHaveBeenCalledWith('mine', { accept: ['captions.position'] });
    expect(await screen.findByRole('status')).toHaveTextContent('captions.position is now 0.82 in mine');
    expect(document.querySelector('[data-learn="captions.position"]')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Not this' }));
    expect(c.profileLearnAnswer).toHaveBeenLastCalledWith('mine', { reject: ['sound.music'] });
    expect(await screen.findByRole('status')).toHaveTextContent('Not offered again until the evidence changes');
  });

  it('offers no Accept for a built-in profile', async () => {
    render(StyleOffer, { profile: 'talking-head', client: client(false), ask: 1 });
    expect(await screen.findByText(/is built in, so it is not changed/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull();
    expect(screen.getAllByRole('button', { name: 'Not this' })).toHaveLength(2);
  });

  it('closes on Not now', async () => {
    render(StyleOffer, { profile: 'mine', client: client(), ask: 1 });
    await fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    expect(screen.queryByTestId('style-offer')).toBeNull();
  });
});
