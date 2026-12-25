import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DecisionList from '../../../src/components/DecisionList.svelte';
import type { Decided } from '../../../src/lib/agentModel';
import { emptyFeedback, vote, type Decision } from '../../../src/lib/reviewModel';

const list = [
  { id: 'cut:1', rev: 'a', kind: 'cut', label: 'Piece 1', text: 'Hello there', t0: 0, t1: 2, stale: false, votable: true },
  { id: 'cap:1', rev: 'b', kind: 'caption', label: 'Caption', text: 'Hello', t0: 0, t1: 1, stale: true, votable: true },
  { id: 'move:1', rev: 'c', kind: 'move', label: 'Camera punch in', text: '1.08x', t0: 1, t1: 2, stale: false, votable: true },
] as unknown as Decision[];
const unsure = { id: 'd1', decision: 'move:1', choice: 'Push in', why: 'tightens a pause', rejected: [], confidence: 0.62, t: 0 } as unknown as Decided;

afterEach(cleanup);

describe('DecisionList', () => {
  it('votes, seeks and flags stale decisions', async () => {
    const onvote = vi.fn();
    const onseek = vi.fn();
    render(DecisionList, { list, current: 1, fb: emptyFeedback(), onseek, onvote });
    await fireEvent.click(screen.getByRole('button', { name: 'Keep Piece 1 0:00' }));
    expect(onvote).toHaveBeenCalledWith(list[0], 'approve');
    await fireEvent.click(screen.getByText('Hello there'));
    expect(onseek).toHaveBeenCalledWith(list[0]);
    expect(screen.getByText('stale')).toBeTruthy();
    expect(document.querySelector('[aria-current="true"]')?.getAttribute('data-id')).toBe('cap:1');
  });

  it('shows the picture of a piece without words, and of no other', () => {
    const shot = { ...list[0], id: 'cut:9', label: 'Piece 9', text: 'Chosen for its movement', shot: { t0: 10, t1: 14 } } as Decision;
    render(DecisionList, { list: [list[0], shot], current: -1, fb: emptyFeedback(), picture: (d: Decision) => `/still?at=${d.shot!.t0}`, onseek: () => {}, onvote: () => {} });
    expect([...document.querySelectorAll<HTMLImageElement>('li.dec img')].map((i) => i.getAttribute('src'))).toEqual(['/still?at=10']);
    expect(document.querySelector('li.dec img')?.closest('li')?.getAttribute('data-id')).toBe('cut:9');
  });

  it('a row carries its state, and the counts say kept, rejected and open', () => {
    const fb = vote(vote(emptyFeedback(), list[0], 'approve'), list[1], 'reject');
    render(DecisionList, { list, current: -1, fb, onseek: () => {}, onvote: () => {} });
    const states = [...document.querySelectorAll<HTMLElement>('li.dec')].map((li) => li.dataset.state);
    expect(states).toEqual(['kept', 'rejected', 'open']);
    expect(screen.getByText('1 kept · 1 rejected · 1 open')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Keep Piece 1 0:00' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('filters: Unsure and Worth a look list what the agent flagged, with their counts', async () => {
    render(DecisionList, { list, current: -1, fb: emptyFeedback(), agent: new Map([['move:1', unsure]]), worth: new Set(['move:1']), onseek: () => {}, onvote: () => {} });
    expect(screen.getByRole('tab', { name: /^Worth a look\s*1$/ })).toBeTruthy();
    await fireEvent.click(screen.getByRole('tab', { name: /^Unsure\s*1$/ }));
    expect([...document.querySelectorAll<HTMLElement>('li.dec')].map((li) => li.dataset.id)).toEqual(['move:1']);
    await fireEvent.click(screen.getByRole('tab', { name: 'Captions' }));
    expect([...document.querySelectorAll<HTMLElement>('li.dec')].map((li) => li.dataset.id)).toEqual(['cap:1']);
  });
});
