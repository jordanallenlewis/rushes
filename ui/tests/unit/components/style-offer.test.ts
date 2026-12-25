import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StyleOffer from '../../../src/components/StyleOffer.svelte';
import type { LearnRow, StyleLearn } from '../../../src/lib/types';

const row = (key: string, current: unknown, proposed: unknown): LearnRow => ({
  key, current, proposed, why: 'set on 3 of 4 takes', rule: 'profile', confidence: 0.75,
  evidence: { takes: ['a', 'b', 'c'], decisions: [], of: 4 },
});
const learned = (own: boolean): StyleLearn => ({
  rows: [{ ...row('captions.position', 0.915, 0.82), says: 'Captions 194 px from the bottom edge instead of 92', conflicts: [{ kind: 'notes', says: 'Your style notes ask for “captions at the bottom”.' }] }, row('sound.music', 'auto', 'none')], blocked_by_lock: [], rejected: [], takes: ['a', 'b', 'c', 'd'], own, copy_name: own ? 'mine-2' : 'my-talking-head',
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

  it('offers each change as one sentence, for every video or only this one', async () => {
    const c = client();
    render(StyleOffer, { profile: 'mine', client: c, ask: 1 });
    expect(await screen.findByText('Make this part of your style?')).toBeInTheDocument();
    const pos = document.querySelector('[data-learn="captions.position"]') as HTMLElement;
    expect(pos).toHaveTextContent('You did this in 3 of 4 videos: a, b, c');
    expect(pos).toHaveTextContent('Captions 194 px from the bottom edge instead of 92');
    expect(pos).toHaveTextContent('Your style notes ask for “captions at the bottom”.');
    expect(pos).not.toHaveTextContent('captions.position');
    expect(c.profileLearnAnswer).not.toHaveBeenCalled(); // nothing without a click
    await fireEvent.click(within(pos).getByRole('button', { name: 'Every video' }));
    expect(c.profileLearnAnswer).toHaveBeenCalledWith('mine', { accept: ['captions.position'] });
    expect(await screen.findByRole('status')).toHaveTextContent('Every video of mine now: Captions 194 px from the bottom edge instead of 92.');
    expect(document.querySelector('[data-learn="captions.position"]')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Only this video' }));
    expect(c.profileLearnAnswer).toHaveBeenLastCalledWith('mine', { reject: ['sound.music'] });
    expect(await screen.findByRole('status')).toHaveTextContent('It stays with this video.');
  });

  it('takes one answer back without touching the rest', async () => {
    const c = { ...client(), changeRules: vi.fn(async () => ({ profile: 'mine', own: true, notes: '', rules: [], saved: {} })) };
    const onrules = vi.fn();
    render(StyleOffer, { profile: 'mine', client: c, ask: 1, rules: true, onrules });
    await fireEvent.click((await screen.findAllByRole('button', { name: 'Every video' }))[0]);
    await fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(c.changeRules).toHaveBeenCalledWith('mine', { undo: ['captions.position'] });
    expect(await screen.findByRole('status')).toHaveTextContent('Undone.');
    await fireEvent.click(screen.getByRole('button', { name: 'See your rules' }));
    expect(onrules).toHaveBeenCalledWith('mine');
  });

  it('makes one copy of a built-in profile, and the next answer goes into it too', async () => {
    const c = { ...client(false), changeRules: vi.fn(async () => ({ profile: 'my-talking-head', own: true, notes: '', rules: [] })) };
    render(StyleOffer, { profile: 'talking-head', client: c, ask: 1, rules: true });
    expect(await screen.findByText(/is built in and stays as it is/)).toHaveTextContent('my-talking-head');
    await fireEvent.click(screen.getAllByRole('button', { name: 'Every video' })[0]);
    expect(c.profileLearnAnswer).toHaveBeenCalledWith('talking-head', { accept: ['captions.position'], name: 'my-talking-head' });
    expect(await screen.findByRole('status')).toHaveTextContent('Saved in my-talking-head, your own copy of talking-head.');
    await fireEvent.click(screen.getByRole('button', { name: 'Every video' }));
    await vi.waitFor(() => expect(c.changeRules).toHaveBeenCalledWith('my-talking-head', { set: { 'sound.music': 'none' } }));
    expect(c.profileLearnAnswer).toHaveBeenCalledTimes(1);
  });

  it('closes on Not now', async () => {
    render(StyleOffer, { profile: 'mine', client: client(), ask: 1 });
    await fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    expect(screen.queryByTestId('style-offer')).toBeNull();
  });

  it('names a change that a lock keeps out, instead of saying nothing', async () => {
    const held = { ...row('captions.size', 0.07, 0.06), says: 'Captions 64 px high instead of 80' };
    render(StyleOffer, { profile: 'mine', client: { ...client(), profileLearn: vi.fn(async () => ({ ...learned(true), rows: [], blocked_by_lock: [held] })) }, ask: 1 });
    expect(await screen.findByText('Captions 64 px high instead of 80: not offered, because it is locked in mine.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Every video' })).toBeNull();
  });
});
