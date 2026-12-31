import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DecisionList from '../../../src/components/DecisionList.svelte';
import DeleteDialog from '../../../src/components/DeleteDialog.svelte';
import JobChoice from '../../../src/components/JobChoice.svelte';
import PageHead from '../../../src/components/PageHead.svelte';
import StateMark from '../../../src/components/StateMark.svelte';
import { spoken, type Marker } from '../../../src/components/Timeline.svelte';
import { app } from '../../../src/lib/app.svelte';
import { markOf, runMark, type MarkKind } from '../../../src/lib/home';
import { emptyFeedback } from '../../../src/lib/reviewModel';
import type { AiServices, DeleteResult } from '../../../src/lib/types';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('the mark of a state', () => {
  it('draws a shape of its own for every state, and leaves the word to the text beside it', () => {
    const drawn = (['idle', 'running', 'review', 'done', 'stopped'] as MarkKind[]).map((kind) => {
      const { container, unmount } = render(StateMark, { kind });
      const mark = container.querySelector('.mark')!;
      expect(mark.getAttribute('aria-hidden')).toBe('true');
      const shape = mark.querySelector('svg')?.innerHTML ?? `dot ${kind}`;
      unmount();
      return shape;
    });
    expect(new Set(drawn).size).toBe(5);
  });
  it('comes from the state of the project, or of one run', () => {
    expect([markOf('empty'), markOf('new'), markOf('review'), markOf('stopped')]).toEqual(['idle', 'idle', 'review', 'stopped']);
    expect(runMark({ running: { pid: 1 }, status: 'done' })).toBe('running');
    expect(['done', 'waiting', 'failed', 'partial', 'none'].map((status) => runMark({ status }))).toEqual(['done', 'review', 'stopped', 'stopped', 'idle']);
    expect(runMark(null)).toBe('idle');
  });
});

it('a page head has the name of the page as its one main heading, and facts only where there are some', () => {
  const { container } = render(PageHead, { title: 'Hardware' });
  expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Hardware');
  expect(container.querySelector('.facts')).toBeNull();
});

it('a mark on the timeline is read out with the words written on it', () => {
  const m = { id: 'a', t0: 0, t1: 1, state: 'open', label: 'Caption at 0:02' } as Marker;
  expect(spoken(m)).toBe('Caption at 0:02');
  expect(spoken({ ...m, short: 'caption' })).toBe('Caption at 0:02');
  expect(spoken({ ...m, short: 'Hello there' })).toBe('Hello there: Caption at 0:02');
});

it('the decisions say nothing about their number before they have loaded', () => {
  const props = { list: [], current: -1, fb: emptyFeedback(), onseek: () => {}, onvote: () => {} };
  const { container, unmount } = render(DecisionList, { ...props, loading: true });
  expect(container.textContent).not.toMatch(/0 kept/);
  unmount();
  render(DecisionList, props);
  expect(document.body.textContent).toMatch(/0 kept/);
});

it('several edits of one project are one project to delete', async () => {
  const projects = ['talking-head', 'podcast'].map((profile) => ({ profile, name: 'demo', bytes: 5_000_000, trash_id: 't' }));
  vi.spyOn(app.client, 'deleteProjects').mockResolvedValue({ take: 'demo', projects, bytes: 10_000_000, dry_run: true, permanent: false, hidden: false } as unknown as DeleteResult);
  render(DeleteDialog, { items: projects.map((p) => ({ take: 'demo', profile: p.profile, name: 'Demo' })), onconfirm: vi.fn(), oncancel: vi.fn() });
  expect(await screen.findByText(/of renders and working files/)).toBeVisible();
  expect(document.body.textContent).toMatch(/2 edits/);
  expect(document.body.textContent).not.toMatch(/2 projects/);
});

it('a job choice that is not saved says that the old one still counts, until it is saved', async () => {
  const routing = { mode: 'local', services: [], frames: false, pins: {}, available: ['local', 'openai'], jobs: [] } as unknown as NonNullable<AiServices['routing']>;
  const choose = vi.spyOn(app.client, 'aiChoose').mockResolvedValue({} as never);
  vi.spyOn(app, 'toast').mockImplementation(() => undefined as never);
  render(JobChoice, { routing, reload: async () => {} });
  expect(screen.queryByText(/Not saved yet/)).toBeNull();
  await fireEvent.click(screen.getByRole('radio', { name: /This computer first/ }));
  expect(screen.getByText('Not saved yet. Your old choices are still in use.')).toBeVisible();
  expect(choose).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: /^Save/ }));
  await vi.waitFor(() => expect(screen.queryByText(/Not saved yet/)).toBeNull());
  expect(choose).toHaveBeenCalledOnce();
});
