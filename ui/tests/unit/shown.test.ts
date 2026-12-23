import { expect, it, vi } from 'vitest';
import { sayShown } from '../../src/lib/shown';

const page = (html: string) => { const el = document.createElement('div'); el.innerHTML = html; return el; };

it('says that the studio is on screen, again until the engine heard it', async () => {
  const post = vi.fn().mockRejectedValueOnce(new Error('busy')).mockResolvedValue({ shown: true });
  expect(await sayShown({ post }, page('<nav></nav>'), 0)).toBe(true);
  expect(post.mock.calls).toEqual([['api/studio/shown', {}], ['api/studio/shown', {}]]);
});

it('never says it for an empty page', async () => {
  const post = vi.fn();
  expect(await sayShown({ post }, page(''), 0)).toBe(false);
  expect(await sayShown({ post }, null, 0)).toBe(false);
  expect(post).not.toHaveBeenCalled();
});
