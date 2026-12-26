import { cleanup, render } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import StatusBar from '../../../src/components/StatusBar.svelte';
import { app, parseHash } from '../../../src/lib/app.svelte';
import { commands } from '../../../src/lib/commands.svelte';
import { shell } from '../../../src/lib/shell.svelte';

afterEach(() => { cleanup(); vi.useRealTimers(); shell.status = null; shell.lastMessage = null; app.route = parseHash('#/'); });
const bar = () => document.querySelector('.statusbar');
const draw = (hash: string) => { app.route = parseHash(hash); render(StatusBar); };

it('is not there on a page that has nothing for it, not even when a message comes', async () => {
  draw('#/profiles');
  expect(bar()).toBeNull();
  shell.lastMessage = 'Saved';
  await Promise.resolve();
  expect(bar()).toBeNull();
});
it('keeps its room on the pages of a project, before the state is known', () => {
  draw('#/take/a/b/run');
  expect(bar()).not.toBeNull();
});
it('comes with shortcuts', () => {
  const off = commands.register([{ id: 'x.y', title: 'Do it', group: 'X', keys: 'Y', hint: true, run: () => undefined }]);
  draw('#/');
  expect(bar()).toHaveTextContent('YDo it');
  off();
});
it('says the state and, for a while, the last message beside it', async () => {
  vi.useFakeTimers();
  shell.status = { text: 'Done' }; shell.lastMessage = 'Film is finished.';
  draw('#/take/a/b/review');
  expect(bar()).toHaveTextContent('Done Film is finished.');
  await vi.advanceTimersByTimeAsync(21_000);
  expect(bar()!.textContent!.trim()).toBe('Done');
});
