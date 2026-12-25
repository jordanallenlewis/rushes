import { describe, expect, it } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { hashFor, parseHash } from '../../src/lib/app.svelte';
import { problemsOf, sayChanges, sayCopy, sayFacts, sayValue, styleName, trouble, when } from '../../src/lib/styleWords';
import type { Envelope } from '../../src/lib/types';

const facts = { 'cut.max_pause': 0.3, 'captions.burn': true, 'captions.size': 0.11, 'moves.style': 'energetic', 'sound.music': 'none', 'render.width': 1920, 'render.height': 1080 };
const error = (code: string, status = 409, message = 'the hub said no', more = {}) => new ApiError(status, { rushes_json: 1, command: 'x', ok: false, data: { code, ...more }, error: { kind: 'usage', message, fix: 'rushes style sign-in' }, warnings: [] } as unknown as Envelope);

describe('what a style does, in words', () => {
  it('says the four or five things people notice', () => {
    expect(sayFacts(facts)).toBe('Fast cuts, big captions, lively zooms, no music');
    expect(sayFacts({ ...facts, 'cut.max_pause': 1.4, 'captions.burn': false, 'moves.style': 'subtle', 'sound.music': 'auto' })).toBe('Long pauses, no captions, music');
    expect(sayFacts({ ...facts, 'render.width': 1080, 'render.height': 1920, 'captions.size': 0.056 })).toBe('Upright, fast cuts, captions, lively zooms, no music');
    expect(sayFacts({})).toBe('');
  });
  it('says nothing it does not know', () => {
    expect(sayFacts({ 'cut.max_pause': 0.7 })).toBe('Natural pauses');
    expect(sayValue('some.key', { a: 1 })).toBe('{"a":1}');
    expect(sayValue('some.key', 'x'.repeat(200))).toHaveLength(58);
  });
  it('puts width and height together, what people see first, and what is theirs', () => {
    const rows = sayChanges([
      { key: 'sound.music', label: 'Music', from: 'auto', to: 'none' }, { key: 'render.width', label: 'W', from: 1920, to: 1080 }, { key: 'render.height', label: 'H', from: 1080, to: 1920 },
      { key: 'captions.size', label: 'Size', from: 0.078, to: 0.07, yours: 0.05, yours_wins: true }, { key: 'odd.key', label: 'Something new', from: 1, to: 2 },
    ], { 'render.width': 1080, 'render.height': 1920 });
    expect(rows.map((r) => r.what)).toEqual(['Shape of the picture', 'Caption size', 'Music', 'Something new']);
    expect(rows[0]).toMatchObject({ from: 'wide', to: 'upright' });
    expect(rows[1]).toMatchObject({ from: 'medium', to: 'big', yours: 'medium' });
  });
  it('never shows a change that reads the same on both sides', () => {
    for (const [key, from, to] of [['captions.position', 0.88, 0.86], ['captions.size', 0.07, 0.075], ['render.width', 1280, 1920], ['render.fps', 25, 30]] as const) {
      const [r] = sayChanges([{ key, label: key, from, to }]);
      expect(r.from, key).not.toBe(r.to);
    }
  });
  it('writes names and dates for reading', () => {
    expect(styleName('quick-cuts')).toBe('Quick cuts');
    expect(when('2026-12-19T23:59:00Z')).toBe('19 December 2026');
    expect(when('soon')).toBe('');
  });
});

describe('what went wrong, for a person', () => {
  it('names each state and never a command or "hub"', () => {
    for (const [code, kind] of [['closed', 'closed'], ['off', 'off'], ['unreachable', 'unreachable'], ['signed_out', 'signed_out'], ['not_found', 'gone'], ['blocked', 'blocked'], ['bad_signature', 'old'], ['daily_limit', 'busy'], ['gone', 'gone'], ['not_listed', 'busy'], ['hub_full', 'busy'], ['busy', 'busy'], ['resting', 'busy'], ['publishing_rests', 'rests'], ['read_only', 'rests'], ['account_again', 'busy'], ['muted', 'you'], ['no_handle', 'you'], ['new_word', 'other']]) {
      const t = trouble(error(code));
      expect(t.kind).toBe(kind);
      expect(`${t.title} ${t.text}`).not.toMatch(/\bhub\b|rushes (style|profile)|undefined/);
    }
  });
  it('says that a style was taken down, and never more about why', () => {
    expect(trouble(error('blocked', 409, 'a/b was blocked by the people who run the hub: they stopped this version')).text).toBe('The people who run the site stopped this version of it.');
    expect(trouble(error('blocked', 409, 'a/b was blocked by the people who run the hub: a private note')).text).toBe('The people who run the site took it down.');
    expect(trouble(error('removed')).kind).toBe('blocked');
  });
  it('says when to try again, when the site did', () => {
    expect(trouble(error('busy', 503, 'x', { retry_after: 90 })).text).toBe('Try again in 2 minutes.');
    expect(trouble(error('resting', 503, 'x', { retry_after: 20000 })).text).toContain('Try again in 6 hours.');
    expect(trouble(error('hub_full', 503)).text).toContain('Try again later.');
    expect(trouble(error('publishing_rests', 503, 'x', { retry_after: 3600 })).text).toBe('Nothing was published, and everything else works. Publish again in 60 minutes.');
    expect(trouble(error('publishing_rests', 503)).text).toContain('Publish again later.');
    for (const [code, status] of [['busy', 503], ['daily_limit', 429]] as const) {
      const t = trouble(error(code, status, 'x', { retry_after: 30000 }));
      expect(`${t.title}. ${t.text}`).toBe('The site takes in no more today. Nothing was stored there. Finding and getting styles still works. Try again tomorrow.');
      expect(trouble(error(code, status, 'x', { retry_after: 600 })).text).toContain('Try again in 10 minutes.');
    }
    expect(trouble(error('account_again', 429, 'x', { retry_after: 18000 })).text).toContain('Sign in again in 5 hours.');
    expect(sayCopy('2026-12-19T10:00:00Z', 'the hub has answered enough for today')).toBe('The site has answered enough for today. This is the copy of 19 December 2026');
  });
  it('lists what the site found', () => {
    expect(problemsOf(error('refused', 400, 'no', { problems: [{ key: 'good_for', text: 'Take the address out.' }, {}] }))).toEqual(['Take the address out.']);
    expect(problemsOf(error('refused', 422, 'no', { problems: [{ key: 'screen.crop', text: 'is not a yes or no' }] }))).toEqual(['screen.crop: is not a yes or no']);
    expect(problemsOf(new Error('x'))).toEqual([]);
  });
});

describe('addresses', () => {
  it('go there and back', () => {
    for (const h of ['#/styles', '#/styles/sam/loud', '#/styles/%40sam', '#/profiles/my-show/share']) expect(hashFor(parseHash(h))).toBe(h);
    expect(parseHash('#/styles/sam/loud').section).toBe('sam/loud');
    expect(parseHash('#/styles/@sam').section).toBe('@sam');
    expect(parseHash('#/profiles/my-show/share')).toMatchObject({ view: 'styles', section: 'share:my-show' });
    expect(parseHash('#/profiles/my-show').view).toBe('profiles');
  });
});
