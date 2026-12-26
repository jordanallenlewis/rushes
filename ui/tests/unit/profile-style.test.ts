import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { PROFILE_QUESTIONS, profileDraft } from '../../mock/profile-builder.mjs';
import { defaultAnswers, duplicateOf, keysOf, macroKeys, MACROS, moveTo, nameProblem, profileSlug, sameDraft, setKey, saysOf, shownValue, stopOf, synced, takenBack, tomlKeys, withWritten, wordOf, type ProfileDraft } from '../../src/lib/profileStyle';
import type { ProfileQuestion } from '../../src/lib/types';

// mock/profile-builder.mjs is the profile builder of `rushes profile new --ask` (kept equal to it by the repo's tests):
// what it writes for a set of answers is what the CLI writes.
const QUESTIONS = PROFILE_QUESTIONS as ProfileQuestion[];
const BASES = QUESTIONS.find((q) => q.id === 'base_profile')!.choices as string[];
const SAFE = new Set<string>(JSON.parse(readFileSync(join(__dirname, '..', '..', 'mock', 'safe-set-keys.json'), 'utf8')) as string[]);
const fresh = (base = 'talking-head'): ProfileDraft => ({ answers: { ...defaultAnswers(QUESTIONS), name: 'Parity', base_profile: base }, set: {} });
const written = (draft: ProfileDraft) => {
  const got = profileDraft(draft.answers) as { toml: string | null; errors: string[] };
  expect(got.errors).toEqual([]);
  return tomlKeys(got.toml!);
};

describe('saving a profile further', () => {
  it('names the answers that were emptied or left out, and no others', () => {
    const draft = (answers: ProfileDraft['answers'], set: ProfileDraft['set'] = {}): ProfileDraft => ({ answers, set });
    const was = draft({ render_fps: 50, brand_font_family: 'Inter', render_width: 1280, accent_colour: '' });
    expect(takenBack(was, draft({ brand_font_family: '', render_width: 1280 })).sort()).toEqual(['brand_values.font', 'render.fps']);
    expect(takenBack(was, was)).toEqual([]);
    const file = draft({ brand_font_file: '/f/Mine.ttf', brand_font_family: '' });
    expect(takenBack(file, draft({ brand_font_file: '', brand_font_family: '' }))).toEqual(['brand_values.font_dir', 'brand_values.font']);
    expect(takenBack(file, draft({ brand_font_file: '', brand_font_family: 'Inter' }))).toEqual(['brand_values.font_dir']);
    expect(takenBack(draft({ brand_font_file: '/f/Mine.ttf', brand_font_family: 'Mine' }), draft({}))).toEqual(['brand_values.font', 'brand_values.font_dir']);
    expect(takenBack(was, draft({ ...was.answers, render_fps: null as never }, { 'render.fps': 25 }))).toEqual([]);
  });
});

describe('the sliders', () => {
  it('are the six of the style, each with its two end words and a word per stop', () => {
    expect(MACROS.map((m) => [m.label, ...m.ends])).toEqual([
      ['Pacing', 'Relaxed', 'Tight'], ['Camera motion', 'Still', 'Lively'], ['Captions', 'Minimal', 'Highlighted'],
      ['Look', 'As filmed', 'Blurred background'], ['Room sound', 'Off', 'On'], ['Graphics', 'None', 'All cards'],
    ]);
    for (const m of MACROS) {
      expect(m.stops.length).toBeGreaterThanOrEqual(2);
      expect([m.stops[0].word, m.stops.at(-1)!.word]).toEqual(m.ends);
      for (const s of m.stops) expect(Object.keys(s.keys).length).toBeGreaterThan(0);
    }
  });

  for (const macro of MACROS.filter((m) => m.through === 'answers')) {
    it(`${macro.label}: each stop writes the keys the builder writes, on every base profile`, () => {
      const family = new Set(macro.stops.flatMap((s) => Object.keys(s.keys)));
      for (const base of BASES) {
        const files = macro.stops.map((_, i) => written(moveTo(macro, fresh(base), i)));
        macro.stops.forEach((stop, i) => {
          // nothing of this slider's keys is written that the stop does not name
          expect(Object.keys(files[i]).filter((k) => family.has(k) && !(k in stop.keys))).toEqual([]);
          for (const [key, value] of Object.entries(stop.keys)) {
            if (key in files[i]) { expect(files[i][key], `${base} ${stop.word} ${key}`).toBe(value); continue; }
            // not written: the base has this value itself, so every stop with another value writes its own
            macro.stops.forEach((other, j) => { if (other.keys[key] !== value) expect(files[j][key], `${base} ${other.word} ${key}`).toBe(other.keys[key]); });
          }
        });
      }
    });
  }

  it('a slider that sets keys beside the answers names only reviewed keys, each stop the same ones or more', () => {
    for (const macro of MACROS.filter((m) => m.through === 'set')) {
      for (const stop of macro.stops) {
        expect(stop.answers).toBeUndefined();
        expect(stop.set).toEqual(stop.keys);
        for (const key of Object.keys(stop.keys)) expect(SAFE.has(key), key).toBe(true);
      }
    }
  });

  it('every stop says what it changes, and names what it switches on', () => {
    for (const m of MACROS) for (const s of m.stops) {
      expect(s.says, `${m.label} ${s.word}`).toMatch(/^[A-Z].{12,}\.$/);
      if (s.keys['bokeh.enabled'] === true) expect(s.word + s.says).toMatch(/background.*blurred/i);
      if (s.keys['graphics.subscribe'] === true) expect(s.says).toMatch(/subscribe/);
      if (s.keys['sound.ambience'] === 'auto') expect(m.label + s.says).toMatch(/room sound/i);
    }
    expect(saysOf(MACROS[0], fresh())).toBe('Pauses longer than 0.75 s are shortened.');
    expect(saysOf(MACROS[0], setKey(fresh(), 'cut.max_pause', 0.9))).toBe(''); // typed by hand: no stop's words fit
  });

  it('values written beside the sliders reach them, so saving the profile again keeps them', () => {
    const d = withWritten(moveTo(MACROS[1], fresh(), 1), { 'moves.max_per_min': 3, 'cut.max_pause': 1.2, 'moves.style': 'off', 'captions.highlight': 'both', 'sound.ambience': 'none', 'sound.sfx_on': ['graphics'] });
    expect(d.set).toEqual({ 'moves.max_per_min': 3, 'cut.max_pause': 1.2, 'moves.style': 'off' });
    expect(d.answers).toMatchObject({ caption_highlight: 'both', ambience: false });
    expect(wordOf(MACROS[1], d)).toBe('Still');
  });

  it('starts on the builder\'s defaults, and a key slider starts unset', () => {
    const d = fresh();
    expect(Object.fromEntries(MACROS.map((m) => [m.id, stopOf(m, d)]))).toEqual({ pacing: 1, camera: null, captions: 1, look: null, sound: 1, graphics: null });
  });

  it('moving a slider changes its answers or its keys and nothing else; clearing takes its keys away', () => {
    const [pacing, camera, , look] = MACROS;
    let d = moveTo(pacing, fresh(), 2);
    expect(d.answers.pacing).toBe('tight');
    expect(d.set).toEqual({});
    d = moveTo(camera, d, 2);
    d = moveTo(look, d, 2);
    expect(d.set).toMatchObject({ 'moves.style': 'energetic', 'bokeh.enabled': true, 'matte.enabled': true });
    expect([stopOf(pacing, d), stopOf(camera, d), stopOf(look, d)]).toEqual([2, 2, 2]);
    d = moveTo(look, d, 0); // a lower stop drops the keys only the higher one named
    expect(d.set).toEqual({ 'moves.style': 'energetic', 'skin.enabled': false, 'bokeh.enabled': false });
    d = moveTo(look, d, null);
    expect(d.set).toEqual({ 'moves.style': 'energetic' });
    expect(stopOf(look, d)).toBeNull();
    expect(moveTo(pacing, d, null)).toBe(d); // an answers slider always has a value
    expect(moveTo(pacing, d, 9).answers.pacing).toBe('tight');
    // answers changed by hand to something no stop names: the slider is between stops
    expect(stopOf(MACROS[2], { answers: { ...d.answers, caption_style: 'highlight', caption_highlight: 'keywords' }, set: {} })).toBeNull();
  });
});

describe('profile texts', () => {
  it('reads the keys of a profile file', () => {
    const toml = '# a comment\nname = "My Channel"\nextends = "builtin:vlog"\n\n[cut]\nmax_pause = 0.5\nmax_cuts_per_min = 20\n\n[sound]\nambience = "none"\n\n[bokeh]\nenabled = true\n';
    expect(tomlKeys(toml)).toEqual({ name: 'My Channel', extends: 'builtin:vlog', 'cut.max_pause': 0.5, 'cut.max_cuts_per_min': 20, 'sound.ambience': 'none', 'bokeh.enabled': true });
    expect([shownValue('auto'), shownValue(0.5), shownValue(false)]).toEqual(['"auto"', '0.5', 'false']);
  });

  it('names: the slug the builder uses, and a built-in profile\'s name is refused', () => {
    expect(profileSlug(' My  Channel_two ')).toBe('my-channel-two');
    expect(nameProblem('My Channel', BASES)).toBe('');
    expect(nameProblem('', BASES)).toMatch(/Give the profile a name/);
    expect(nameProblem('Talking Head', BASES)).toMatch(/built-in/);
    expect(nameProblem('a/b', BASES)).toMatch(/letters, numbers/);
    expect(nameProblem('x'.repeat(81), BASES)).toMatch(/80/);
  });

  it('a duplicate of a built-in profile is the builder\'s defaults on that base, under a free name', () => {
    const d = duplicateOf('vlog', 'Vlog', QUESTIONS, []);
    expect(d.answers).toMatchObject({ name: 'Vlog copy', base_profile: 'vlog', pacing: 'natural' });
    expect(d.set).toEqual({});
    expect(duplicateOf('vlog', 'Vlog', QUESTIONS, ['vlog-copy', 'vlog-copy-2']).answers.name).toBe('Vlog copy 3');
    expect(tomlKeys((profileDraft(d.answers) as { toml: string }).toml).extends).toBe('builtin:vlog');
    expect(sameDraft(d, { answers: { ...d.answers }, set: {} })).toBe(true);
    expect(sameDraft(d, moveTo(MACROS[0], d, 0))).toBe(false);
    expect(sameDraft(d, moveTo(MACROS[1], d, 0))).toBe(false);
  });

  it('the keys of a slider are its stop\'s values, with any typed over them', () => {
    const by = (id: string) => MACROS.find((m) => m.id === id)!;
    const d: ProfileDraft = { answers: defaultAnswers(QUESTIONS), set: {} };
    expect(macroKeys(by('pacing'))).toEqual(['cut.max_pause', 'cut.pre_roll', 'cut.post_roll', 'cut.max_cuts_per_min']);
    expect(keysOf(by('pacing'), d).map((k) => [k.key, k.value, k.own])).toEqual([['cut.max_pause', 0.75, false], ['cut.pre_roll', 0.25, false], ['cut.post_roll', 0.32, false], ['cut.max_cuts_per_min', 12, false]]);
    expect(wordOf(by('pacing'), d)).toBe('Natural');
    // a slider with keys of its own that nobody moved writes nothing
    expect(keysOf(by('look'), d).every((k) => k.value === null && !k.own)).toBe(true);
    expect(wordOf(by('look'), d)).toBe('As the base');
    expect(keysOf(by('camera'), d)[0].choices).toEqual(['off', 'subtle', 'energetic']);

    const typed = setKey(d, 'cut.max_pause', 0.9);
    expect(typed.set).toEqual({ 'cut.max_pause': 0.9 });
    expect(keysOf(by('pacing'), typed)[0]).toMatchObject({ value: 0.9, own: true });
    expect(wordOf(by('pacing'), typed)).toBe('Custom');
    // moving the slider takes the typed value with it; clearing the key does too
    expect(moveTo(by('pacing'), typed, 2).set).toEqual({});
    expect(wordOf(by('pacing'), moveTo(by('pacing'), typed, 2))).toBe('Tight');
    expect(sameDraft(setKey(typed, 'cut.max_pause', null), d)).toBe(true);

    const graded = moveTo(by('look'), d, 2);
    expect(wordOf(by('look'), graded)).toBe('Blurred background');
    expect(wordOf(by('look'), setKey(graded, 'bokeh.strength', 0.5))).toBe('Custom');
    expect(wordOf(by('look'), setKey(d, 'skin.enabled', true))).toBe('Custom');
    expect(moveTo(by('look'), setKey(graded, 'bokeh.strength', 0.5), null).set).toEqual({});
  });
});

it('copies typed profile answers, including custom timing, without forwarding arbitrary keys', () => {
  const values = {
    'cut.max_pause': 0.41, 'cut.pre_roll': 0.11, 'cut.post_roll': 0.17, 'cut.max_cuts_per_min': 19,
    'captions.position': 0.72, 'captions.style': 'highlight', 'captions.highlight': 'both',
    'sound.ambience': 'none', 'moves.style': 'energetic', 'skin.enabled': false, 'bokeh.enabled': false,
    'render.width': 720, 'render.height': 1280, 'render.fps': 25, 'ingest.audio_track': 0,
    'camoverlay.style': 'circle', 'camoverlay.corner': 'left', 'brand_values.accent_color': '#abcdef',
    'render.intro': 'opening.mp4', 'render.outro': 'end.mp4', 'plugins.allow': true,
  };
  const draft = duplicateOf('gameplay', 'Gameplay', QUESTIONS, [], Object.entries(values).map(([key, value]) => ({ key, value, from: 'base' })));
  expect(draft.answers).toMatchObject({
    caption_style: 'highlight', caption_highlight: 'both', ambience: false, render_width: 720, render_height: 1280,
    render_fps: 25, audio_track: 0, camoverlay_style: 'circle', camoverlay_corner: 'left', accent_colour: '#abcdef',
    intro: 'opening.mp4', outro: 'end.mp4',
  });
  expect(draft.set).toMatchObject({ 'captions.position': 0.72, 'cut.max_pause': 0.41, 'moves.style': 'energetic', 'skin.enabled': false });
  expect(draft.set).not.toHaveProperty('plugins.allow');
  expect(wordOf(MACROS[0], draft)).toBe('Custom');
  expect(wordOf(MACROS[2], draft)).toBe('Highlighted');
  expect(moveTo(MACROS[0], draft, 2).set['cut.max_pause']).toBeUndefined();
});

describe('a draft beside its saved rules', () => {
  it('keeps file-only rules out of the draft when a slider changes', () => {
    const own = { 'moves.flow': false, 'moves.cover_screen_cuts': true, 'render.crf': 18, 'captions.size': 0.07 };
    const next = moveTo(MACROS.find((m) => m.id === 'sound')!, synced(fresh(), own, own), 0);
    expect(next.answers.ambience).toBe(false);
    expect(next.set).toEqual({ 'captions.size': 0.07 });
  });

  it('follows the saved profile after a rule was switched off, undone or learned', () => {
    const draft: ProfileDraft = { answers: { base_profile: 'talking-head', pacing: 'tight', caption_position: 'bottom', ambience: true, caption_highlight: 'none' }, set: { 'moves.style': 'off', 'captions.size': 0.06 } };
    const built = { 'cut.max_pause': 0.5, 'cut.pre_roll': 0.15, 'cut.post_roll': 0.2, 'cut.max_cuts_per_min': 20, 'captions.position': 0.879, 'captions.highlight': 'none', 'sound.ambience': 'auto' };
    // the size was switched off, a pause learned, a transition set (no slider holds one)
    const own = { ...built, 'moves.style': 'off', 'cut.max_pause': 0.4, 'transitions.cut': { style: 'none' } };
    const next = synced(draft, own, { ...own, 'captions.size': 0.078 });
    expect(next.set).toEqual({ 'moves.style': 'off', 'cut.max_pause': 0.4 });
    expect(next.answers).toEqual(draft.answers);
    expect(synced(draft, built, built).set).toEqual({}); // what the answers give is not written twice
    // a caption style the answers hold is no change either
    const styled: ProfileDraft = { answers: { ...draft.answers, caption_style: 'word' }, set: {} };
    expect(synced(styled, { ...built, 'captions.style': 'word' }, { ...built, 'captions.style': 'word' }).set).toEqual({});
    // a rule another answer gave, switched off: the answer goes too, so the next save does not bring it back
    const copied: ProfileDraft = { answers: { ...draft.answers, camoverlay_corner: 'left', render_height: 720 }, set: {} };
    const off = synced(copied, built, { ...built, 'camoverlay.corner': 'auto', 'render.height': 1080 });
    expect([off.answers.camoverlay_corner, off.answers.render_height, off.set]).toEqual(['auto', 1080, {}]);
    // a corner only a rule can name stays a key of its own, and a frame rate that follows the source is no answer
    const corner = synced(copied, { ...built, 'camoverlay.corner': 'top-left', 'render.height': 720 }, built);
    expect([corner.set, corner.answers.camoverlay_corner]).toEqual([{ 'camoverlay.corner': 'top-left' }, 'left']);
    const rate = synced({ answers: { ...draft.answers, render_fps: 25 }, set: {} }, built, { ...built, 'render.fps': 0 });
    expect([rate.answers.render_fps, rate.set]).toEqual([undefined, {}]);
    // the pause was taken out: what holds now is the base's, not the answer's
    const { 'cut.max_pause': _gone, ...rest } = built;
    expect(synced(draft, rest, { ...built, 'cut.max_pause': 0.9 }).set).toEqual({ 'cut.max_pause': 0.9 });
  });
});
