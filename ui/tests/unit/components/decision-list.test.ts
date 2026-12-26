import { readFileSync } from 'node:fs';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRawSnippet, tick } from 'svelte';
import DecisionList from '../../../src/components/DecisionList.svelte';
import Inspector from '../../../src/components/Inspector.svelte';
import ReviewView from '../../../src/views/ReviewView.svelte';
import { app } from '../../../src/lib/app.svelte';
import { Session } from '../../../src/lib/session.svelte';
import { shell } from '../../../src/lib/shell.svelte';
import type { ReviewPack } from '../../../src/lib/types';
import type { Decided } from '../../../src/lib/agentModel';
import { emptyFeedback, vote, type Decision } from '../../../src/lib/reviewModel';

const list = [
  { id: 'cut:1', rev: 'a', kind: 'cut', label: 'Piece 1', text: 'Hello there', t0: 0, t1: 2, stale: false, votable: true },
  { id: 'cap:1', rev: 'b', kind: 'caption', label: 'Caption', text: 'Hello', t0: 0, t1: 1, stale: true, votable: true },
  { id: 'move:1', rev: 'c', kind: 'move', label: 'Camera punch in', text: '1.08x', t0: 1, t1: 2, stale: false, votable: true },
] as unknown as Decision[];
const unsure = { id: 'd1', decision: 'move:1', choice: 'Push in', why: 'tightens a pause', rejected: [], confidence: 0.62, t: 0 } as unknown as Decided;

afterEach(cleanup);

vi.mock('../../../src/components/LivePlayer.svelte', () => ({ default: () => {} }));

async function review(check: (s: Session, captions: { id: string; text: string }[]) => Promise<void>, timed = false) {
  const caps = app.caps;
  const scroll = Element.prototype.scrollIntoView;
  try {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    const example = timed ? JSON.parse(readFileSync('../tests/fixtures/player_rules.json', 'utf8')).back[0].rounds[0].before : null;
    const fps = timed ? 30 : 50;
    const runtime = example?.runtime ?? 3;
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(timed ? 2000 : 600); // 200 pixels per second
    Element.prototype.scrollIntoView = vi.fn();
    app.caps = { ...caps, live_edit: true, draft: true };
    const s = new Session('take', 'p');
    s.live.known = true;
    s.live.plan = {
      state: 'ready', rev: 'a', width: 640, height: 360, fps: [fps, 1], frames: Math.round(runtime * fps), fit: 'pad', source_size: [640, 360],
      pieces: [], sources: {}, colour: {}, shades: [], moves: [], layers: [], dissolves: [], captions: example?.letters ?? null,
      sound: { mix: null, voice: null, stamp: '', offset: 0 }, fade_in: 0, fade_out: 0, intro: null, pip: null,
      stamps: {}, stand_ins: [], ready: { film: false }, making: 0,
    };
    vi.spyOn(s.live, 'refresh').mockResolvedValue();
    const captions = example ? example.captions.slice(0, 2) : [
      { id: 'caption:0123456789', rev: 'a', text: 'Then came the winter', t0: 0, t1: 1.467, word_t0: 0 },
      { id: 'caption:1234567890', rev: 'b', text: 'and nothing worked at all.', t0: 1.467, t1: 3, word_t0: 1.467 },
    ];
    vi.spyOn(app.client, 'reviewPack').mockResolvedValue({ captions, out_fps: fps, runtime, cuts: [], removed: [], chapters: [], graphics: [], overlays: [] } as unknown as ReviewPack);
    render(ReviewView, { s });
    await fireEvent.click(await screen.findByText(captions[1].text, { selector: 'li .text' }));
    render(Inspector, { item: shell.slots.item, fallback: 'item', agent: createRawSnippet(() => ({ render: () => '<div></div>' })) });
    await check(s, captions);
  } finally {
    app.caps = caps;
    Element.prototype.scrollIntoView = scroll;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    sessionStorage.clear();
  }
}

it('selects and rejects the caption on Master after moving its neighbour on Live', async () => {
  await review(async (s, captions) => {
    const earlier = screen.getByRole('button', { name: 'Caption one frame earlier' });
    for (let i = 0; i < 25; i++) await fireEvent.click(earlier);
    s.review!.seek(1.2);
    await tick();
    const caption = () => screen.getByRole('textbox', { name: 'Caption' });
    expect(caption()).toHaveValue(captions[1].text);
    expect(document.querySelector('.item .when')).toHaveTextContent('0:00.97');
    await fireEvent.click(screen.getByRole('tab', { name: 'Master' }));
    expect(caption()).toHaveValue(captions[0].text);
    await fireEvent.click(screen.getByText(captions[1].text, { selector: 'li .text' }));
    expect(s.point?.at).toBe(1.467);
    for (let i = 0; i < 20; i++) {
      s.review!.seek(0.98 + i * 0.025);
      await tick();
      expect(caption()).toHaveValue(captions[0].text);
    }
    s.review!.seek(1.2);
    await tick();
    await fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect(s.feedbackFile().decisions).toMatchObject([{ id: captions[0].id, action: 'reject' }, { id: captions[1].id, action: 'change', time: 0.967 }]);
  });
});

async function drag(id: string, end: boolean, dx: number) {
  const grip = document.querySelector<HTMLElement>(`[data-mark="${id}"]${end ? ' .end' : ''}`)!;
  grip.setPointerCapture = vi.fn();
  await fireEvent.pointerDown(grip, { clientX: 300, button: 0 });
  await fireEvent.pointerMove(grip, { clientX: 300 + dx, altKey: true });
  await fireEvent.pointerUp(grip);
}

it('nudges from the latest chat time without replacing the length', async () => {
  await review(async (s, captions) => {
    const { id } = captions[1];
    await drag(id, false, -100);
    s.live.keep([{ id, label: '', asked: s.changes[0].asked! + 1, fb: { time: 0.8, hold: 1 } }]);
    await tick();
    await fireEvent.click(screen.getByRole('button', { name: 'Caption one frame earlier' }));
    expect(s.feedbackFile().decisions).toMatchObject([{ id, time: 0.78 }]);
    expect(s.feedbackFile().decisions![0].hold).toBeUndefined();
  });
});

for (const name of ['Master', 'Draft']) {
  it.each([false, true])(`keeps both edits across Live and ${name} (length first %s)`, async (end) => {
    await review(async (s, captions) => {
      const id = captions[1].id;
      for (const dx of [20, 40, 80, 100, 140]) {
        await fireEvent.click(screen.getByRole('tab', { name: 'Live' }));
        await drag(id, end, -dx);
        await fireEvent.click(screen.getByRole('tab', { name }));
        await drag(id, !end, -dx);
        const timing = { time: (1467 - 5 * dx) / 1000, on: { word: 1.469 }, hold: (2067 - 5 * dx) / 1000 };
        expect(s.feedbackFile().decisions).toMatchObject([{ id, ...timing }]);
        expect(s.ordered.live).toMatchObject([{ id, fb: timing }]);
        s.undo();
        s.undo();
        await tick();
      }
    }, true);
  });

  it(`keeps nudging the selected caption at its place on ${name}`, async () => {
    await review(async (s, captions) => {
      const { id, text } = captions[1];
      await drag(id, false, -100);
      await fireEvent.click(screen.getByRole('tab', { name }));
      await fireEvent.click(screen.getByText(text, { selector: 'li .text' }));
      for (let i = 1; i <= 10; i++) {
        await fireEvent.click(screen.getByRole('button', { name: 'Caption one frame earlier' }));
        expect(screen.getByRole('textbox', { name: 'Caption' })).toHaveValue(text);
        expect(document.querySelector('.item .when')).toHaveTextContent('0:01.47');
        expect(s.feedbackFile().decisions).toMatchObject([{ id, time: Math.round((29 - i) * 1000 / 30) / 1000 }]);
      }
    }, true);
  });
}

describe('DecisionList', () => {
  it('votes, seeks and flags stale decisions', async () => {
    const onvote = vi.fn();
    const onseek = vi.fn();
    render(DecisionList, { list, current: 1, fb: emptyFeedback(), onseek, onvote });
    await fireEvent.click(screen.getByRole('button', { name: 'Keep Piece 1' }));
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
    expect(screen.getByRole('button', { name: 'Keep Piece 1' }).getAttribute('aria-pressed')).toBe('true');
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
