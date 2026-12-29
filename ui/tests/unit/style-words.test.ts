import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { hashFor, parseHash } from '../../src/lib/app.svelte';
import { problemsOf, sayChanges, sayCopy, sayFacts, sayMeasured, sayValue, sayWhat, sentence, styleName, styleOfLink, trouble, when } from '../../src/lib/styleWords';
import { KEYS, saidBy, saySettings } from '../../src/lib/styleSettings';
import type { Envelope, StyleFacts } from '../../src/lib/types';

const facts = { 'cut.max_pause': 0.3, 'captions.burn': true, 'captions.size': 0.11, 'moves.style': 'energetic', 'sound.music': 'none', 'render.width': 1920, 'render.height': 1080 };
const error = (code: string, status = 409, message = 'the hub said no', more = {}) => new ApiError(status, { rushes_json: 1, command: 'x', ok: false, data: { code, ...more }, error: { kind: 'usage', message, fix: 'rushes profile sign-in' }, warnings: [] } as unknown as Envelope);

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
      expect(`${t.title} ${t.text}`).not.toMatch(/\bhub\b|rushes profile|undefined/);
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
      expect(`${t.title}. ${t.text}`).toBe('The site takes in no more today. Nothing was stored there. Finding and getting tastes still works. Try again tomorrow.');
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

describe('everything a style sets, in words', () => {
  const row = (key: string, value: unknown, label = 'Name: of it', about = 'What it is for') => ({ key, label, about, value, usual: null });
  it('groups what people notice first and never shows a code in it', () => {
    const { groups, fine } = saySettings([
      row('sound.music_under_db', 26), row('cut.max_pause', 0.25), row('captions.size', 0.085), row('render.width', 1080), row('render.height', 1920),
      row('platforms', ['shorts', 'tiktok', 'reels']), row('picture.eq', 'contrast=1.18:saturation=1.22:gamma=0.92:gamma_r=1.06:gamma_b=0.94'), row('brand_values.accent_color', '#ff7a1a'),
      row('captions.mode', 'off'), row('graphics.end_card', { template: '' }), row('transitions.broll_in', { style: 'dissolve', duration_s: 0.8 }), row('audio.duck_hold', 3),
    ]);
    expect(groups.map((g) => g.name)).toEqual(['Pace', 'Captions', 'Picture', 'Extras', 'Sound', 'Format', 'Colours and letters']);
    const said = Object.fromEntries(groups.flatMap((g) => g.rows).map((r) => [r.key, r.value]));
    expect(said).toEqual({
      'cut.max_pause': 'up to 0.25 s', 'captions.mode': 'none', 'captions.size': 'big', 'picture.eq': 'more contrast, stronger colours, a little darker, warmer', 'transitions.broll_in': 'a soft change, 0.8 s',
      'graphics.end_card': 'none', 'sound.music_under_db': 'very quiet', shape: 'upright, 1080 by 1920', platforms: 'short upright videos', 'brand_values.accent_color': '#FF7A1A',
    });
    expect(fine).toEqual([{ key: 'audio.duck_hold', what: 'Name: of it', about: 'What it is for', value: '3' }]);
  });
  it('has words for every choice Rushes offers, and for no other', () => {
    interface Node { type?: string; enum?: string[]; items?: { enum?: string[] }; properties?: Record<string, Node> }
    const schema = JSON.parse(readFileSync(join(process.cwd(), '../src/rushes/data/schema/profile.schema.json'), 'utf8')) as Node;
    const at = (key: string) => key.split('.').reduce<Node | undefined>((n, k) => n?.properties?.[k], schema);
    const never = new Set(['cut.engine=auto-editor', 'audio.denoise=deepfilternet']); // a style cannot start these programs
    let seen = 0;
    for (const key of KEYS.filter((k) => k !== 'shape')) {
      const node = at(key);
      expect(node, `${key} is a setting`).toBeDefined();
      for (const v of node!.enum ?? []) {
        if (never.has(`${key}=${v}`)) continue;
        const said = saidBy(key, v); seen++;
        expect(said, `${key} = ${v}`).toBeTruthy();
        if (v !== 'cut') expect(said, `${key} = ${v}`).not.toMatch(/_|^(true|false|on|auto)$/);
      }
      for (const v of node!.items?.enum ?? []) expect(saidBy(key, [v]), `${key} = [${v}]`).not.toBeNull();
      for (const v of node!.properties?.style?.enum ?? []) expect(saidBy(key, { style: v }), `${key}.style = ${v}`).toBeTruthy();
      if (node!.enum) expect(saidBy(key, 'nothing-like-it'), `${key} makes words up`).toBeNull();
    }
    expect(seen).toBeGreaterThan(70);
  });
  it('drops nothing: a value it has no words for is listed by name', () => {
    const rows = [row('sound.sfx', 'thunder'), row('picture.eq', 'hue=3'), row('moves.max_per_min', 'x'), row('brand_values.text_color', 'javascript:1'), row('new.key', [1, 2]), row('render.width', 1920)];
    const { groups, fine } = saySettings(rows, { 'render.height': 1080 });
    expect(groups.flatMap((g) => g.rows).map((r) => r.value)).toEqual(['wide, 1920 by 1080']);
    expect(fine.map((r) => r.key)).toEqual(['sound.sfx', 'picture.eq', 'moves.max_per_min', 'brand_values.text_color', 'new.key']);
  });
  it('says nothing about captions that are off, by either switch', () => {
    for (const off of [{ 'captions.burn': false }, { 'captions.burn': true, 'captions.mode': 'off' }]) {
      const f = { ...facts, ...off } as StyleFacts;
      expect(sayWhat(f).filter((r) => r.what.startsWith('Caption'))).toEqual([{ key: 'captions.burn', what: 'Captions', value: 'none' }]);
      expect(sayFacts(f)).toContain('no captions');
    }
  });
  it('says only what was measured', () => {
    expect(sayMeasured({ cuts_per_min: 19, words_per_caption: 3.5, runtime_s: 12 })).toEqual(['19 cuts a minute', '3.5 words in a caption']);
    expect(sayMeasured({ cuts_per_min: 12.4, mean_piece_s: 4.84, caption_words_per_cue: 3 })).toEqual(['12 cuts a minute', '4.8 seconds between cuts', '3 words in a caption']);
    for (const m of [undefined, {}, { cuts_per_min: NaN }, { cuts_per_min: -1 }] as (Record<string, number> | undefined)[]) expect(sayMeasured(m)).toEqual([]);
  });
});

describe('the link of a style', () => {
  const site = 'https://rushes.example';
  it('names one style, in the form of the app and of the page on the site', () => {
    for (const text of ['rushes://style/paper-boat/quick-cuts', ' rushes:style/paper-boat/quick-cuts/ ', 'https://rushes.example/styles/paper-boat/quick-cuts', 'https://rushes.example/styles/paper-boat/quick-cuts/?a=b#c'])
      expect(styleOfLink(text, site), text).toBe('paper-boat/quick-cuts');
  });
  it('is nothing else: no other site, no other page, no name that is none', () => {
    for (const text of [
      'quick cuts', 'paper-boat/quick-cuts', 'https://elsewhere.example/styles/a-b/c', 'http://rushes.example/styles/paper-boat/x', 'https://rushes.example.evil.example/styles/paper-boat/x', 'https://rushes.example@example.com/styles/paper-boat/x',
      'rushes://style/paper-boat', 'rushes://style/paper-boat/../x', 'rushes://style/paper-boat/a%2Fb', 'rushes://style/paper-boat/x/get', 'rushes://take/a/b', 'rushes://style/ab/x', `rushes://style/abc/${'a'.repeat(61)}`, "rushes://style/paper-boat/x');alert(1)", 'rushes://style/-a/b', 'javascript://style/abc/x', '',
    ]) expect(styleOfLink(text, site), text).toBe('');
    expect(styleOfLink('https://rushes.example/styles/abc/x', '')).toBe('');
  });
});

describe('one word for it', () => {
  it('the pages of shared tastes use the same word throughout', () => {
    const src = join(process.cwd(), 'src');
    const names = [...['components/styles', 'views/styles'].flatMap((d) => readdirSync(join(src, d)).map((f) => `${d}/${f}`)), 'views/Styles.svelte', 'lib/styleWords.ts', 'lib/styleSettings.ts', 'lib/hub.svelte.ts'];
    const files = Object.fromEntries(names.map((f) => [f, readFileSync(join(src, f), 'utf8')]));
    expect(Object.keys(files).length).toBeGreaterThan(18);
    const found: string[] = [];
    const look = (file: string, said: string) => { if (/(?<![./-])\b(?:profiles?|styles?)\b(?!\/)/i.test(said) && !/^(#\/(?:profiles|styles).*|api\/.*|(?:profiles?|styles?)(?:[-.:]\S*)?|new|\.\.\/.*|\/styles\/saved)$/i.test(said.trim())) found.push(`${file}: ${said.trim().slice(0, 80)}`); };
    for (const [file, text] of Object.entries(files)) {
      // what a person reads: the texts in quotes, and the text between tags once what is computed is out of it
      const code = text.replace(/<style>[\s\S]*<\/style>/, '').replace(/^\s*(\/\/|\*|\/\*\*).*$/gm, '').replace(/^\s*import .*$/gm, '');
      for (const said of code.matchAll(/'([^'\n]*)'|"([^"\n]*)"|`([^`]*)`/g)) look(file, (said[1] ?? said[2] ?? said[3] ?? '').replace(/\$?\{[^}]*\}/g, ''));
      let page = code.split('</script>')[1] ?? '';
      for (let was = ''; was !== page;) { was = page; page = page.replace(/\{[^{}]*\}/g, ''); }
      for (const said of page.matchAll(/>([^<>]*)</g)) look(file, said[1]);
    }
    expect(found).toEqual([]);
  });
  it('what the server says is said in the same word', () => {
    expect(sentence('style paper-boat/style from /styles/paper-boat/style')).toBe('Taste paper-boat/style from /styles/paper-boat/style.');
    expect(sentence('you have a profile quick already')).toBe('You have a taste quick already.');
    expect(trouble(error('odd', 400, 'yours are: 2 profiles')).text).toBe('Yours are: 2 tastes.');
  });
});
