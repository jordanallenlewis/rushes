// The mock's shared styles: made-up people and made-up styles that really differ.
const wide = { 'render.width': 1920, 'render.height': 1080 };
const tall = { 'render.width': 1080, 'render.height': 1920 };
/** What a talking head usually is; every style below names what it does differently. */
export const USUAL = {
  'cut.max_pause': 0.9, 'cut.fillers': 'remove', 'retakes.enabled': true, 'captions.burn': true, 'captions.style': 'clean', 'captions.max_chars': 32, 'captions.lines': 1,
  'captions.size': 0.078, 'captions.position': 0.879, 'captions.animate': 'none', ...wide, 'moves.style': 'subtle', 'sound.music': 'auto', 'shorts.enabled': true, 'shorts.count': 1,
};
const day = (n) => new Date(Date.UTC(2026, 11, 20) - n * 864e5).toISOString().replace('.000', '');
const style = (id, about, facts, more = {}) => ({
  id, handle: id.split('/')[0], name: id.split('/')[1], version: 1, description: about, extends: 'talking-head', kind: 'camera',
  facts: { ...USUAL, ...facts }, rating: { count: 0, average: null }, comments: 0, good_for: '', not_for: '', clip: true, ink: '#ffd75e', still: 1, age: 10, changes: '', ...more,
});

export const STYLES = [
  style('paper-boat/quick-cuts', 'No waiting. Every pause is gone and the picture moves with the voice.', { 'cut.max_pause': 0.25, 'captions.style': 'highlight', 'captions.max_chars': 16, 'captions.size': 0.115, 'captions.position': 0.8, 'moves.style': 'energetic', 'sound.music': 'none' }, {
    version: 3, more: [['brand_values.accent_color', 'Brand values: accent color', '#FFD75E', '', ''], ['picture.eq', 'Picture: eq', 'contrast=1.05:saturation=1.08', '', ''], ['audio.duck_hold', 'Audio: duck hold', 0.4, 1, 'Pauses in the speech shorter than this keep the music ducked']].map(([key, label, value, usual, about]) => ({ key, label, about, value, usual })),
    rating: { count: 41, average: 4.6 }, good_for: 'Tips, reactions and anything under three minutes.', not_for: 'Long talks. It gets tiring after five minutes.', age: 40, changes: 'Captions sit a little higher, so nothing covers them.',
    videos: [{ title: 'Five kitchen tools I use every day', url: 'https://video.example.org/watch/five-tools', site: 'video.example.org' }, { title: 'How I plan a week', url: 'https://video.example.org/watch/plan-a-week', site: 'video.example.org' }],
  }),
  style('slow-river/calm-talk', 'Leaves the breaths in. Small captions, almost no movement.', { 'cut.max_pause': 1.4, 'cut.fillers': 'keep', 'captions.size': 0.055, 'captions.max_chars': 40, 'moves.style': 'off', 'sound.music': 'none' }, {
    version: 2, rating: { count: 18, average: 4.8 }, good_for: 'Interviews and longer thoughts.', not_for: 'Short clips with a hook.', age: 25, ink: '#ffffff', grade: 'rgba(92,120,140,.35)', still: 2.2,
  }),
  style('kitchen-table/tall-and-bold', 'Upright, close to the face, one or two words at a time.', { ...tall, 'cut.max_pause': 0.3, 'captions.style': 'highlight', 'captions.max_chars': 12, 'captions.size': 0.075, 'captions.position': 0.7, 'moves.style': 'energetic', 'sound.music': 'auto' }, {
    kind: 'vertical', version: 5, rating: { count: 63, average: 4.4 }, good_for: 'Phone screens.', not_for: 'Screen recordings: the text gets too small.', age: 12, ink: '#8ef0c4', still: 1.3,
  }),
  style('north-room/clean-screen', 'Follows the pointer and gets out of the way.', { 'cut.max_pause': 0.7, 'captions.burn': false, 'moves.style': 'subtle', 'sound.music': 'none' }, {
    kind: 'screen', extends: 'screen-tutorial', version: 4, rating: { count: 27, average: 4.7 }, good_for: 'Tutorials and software walkthroughs.', not_for: 'Videos where people should see your face.', age: 31, still: 3.2,
  }),
  style('paper-boat/story-voice', 'Pictures lead, the voice follows. Music under everything.', { 'cut.max_pause': 0.9, 'captions.size': 0.06, 'captions.max_chars': 36, 'sound.music': 'auto', 'moves.style': 'subtle', 'shorts.count': 3 }, {
    kind: 'narrated', extends: 'voiceover-essay', version: 1, rating: { count: 9, average: 4.2 }, good_for: 'Essays and travel.', not_for: 'Talking to the camera.', age: 6, ink: '#ffffff', still: 0.8,
  }),
  style('slow-river/wide-and-quiet', 'A very wide picture, no captions, long shots.', { 'render.width': 2560, 'render.height': 1080, 'cut.max_pause': 1.2, 'captions.burn': false, 'moves.style': 'subtle', 'sound.music': 'auto', 'shorts.enabled': false }, {
    version: 1, rating: { count: 2, average: null }, good_for: 'Portraits of people and places.', age: 3, grade: 'rgba(178,104,52,.42)', still: 0.6,
  }),
  style('lantern/plain-record', 'For meeting notes and lessons nobody has to like.', { 'cut.max_pause': 0.8, 'captions.lines': 2, 'captions.size': 0.062, 'moves.style': 'off', 'sound.music': 'none', 'shorts.enabled': false }, { clip: false, rating: { count: 5, average: 3.8 }, good_for: 'Lessons and recorded meetings.', age: 60, drawn: { 'captions.bold': false, 'captions.box': 0.6, 'brand_values.font': 'Georgia' } }),
  style('north-room/small-window', 'Your screen, upright, for short how-tos.', { ...tall, 'cut.max_pause': 0.45, 'captions.style': 'highlight', 'captions.max_chars': 14, 'captions.size': 0.07, 'captions.position': 0.78, 'moves.style': 'subtle', 'sound.music': 'none' }, { kind: 'vertical', clip: false, rating: { count: 0, average: null }, age: 1, drawn: { 'captions.case': 'upper', 'brand_values.accent_color': '#ff7a1a' } }),
  style('the-long-winded-person-of-it-all/a-name-that-somebody-really-did-type-out-in-full-for-a-style', 'A description may have two hundred characters, and there will be people who use every one of them to say what their style does, for whom it is, and why they made it on a rainy evening in the autumn.', { 'cut.max_pause': 0.6, 'moves.style': 'off', 'sound.music': 'auto' }, { clip: false, age: 90 }),
];
// a handle has at most 30 letters and a name at most 60
const long = STYLES.at(-1);
long.handle = 'the-long-winded-person-of-it'; long.id = `${long.handle}/${long.name.slice(0, 60)}`; long.name = long.name.slice(0, 60);

export const paceOf = (f) => (f['cut.max_pause'] <= 0.5 ? 'tight' : f['cut.max_pause'] < 1 ? 'natural' : 'loose');
export const published = (s) => day(s.age);
