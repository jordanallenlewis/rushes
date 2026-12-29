// The mock's shared styles: /api/hub and below, as src/rushes/serve/shared.py answers them, with every state the pages
// must handle. `--hub open|closed|off|down|nothing|empty|one|many` picks the first state; POST /__mock/hub changes it:
//   open     the made-up styles of hub-styles.mjs         many     500 of them
//   closed   the site has no shared styles yet            empty    open, on its first day
//   down     not reachable: the copy of a date is shown   nothing  not reachable, and no copy here
//   off      switched off by the person                   one      a single style
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { CLIPS } from './hub-clips.mjs';
import { STYLES, USUAL, paceOf, published } from './hub-styles.mjs';

const COPY = '2026-12-19T08:00:00Z';
const LABEL = {
  'cut.max_pause': 'Longest pause kept (s)', 'cut.fillers': 'Filler words', 'captions.burn': 'Captions in the picture', 'captions.style': 'Caption style', 'captions.max_chars': 'Characters per caption line',
  'captions.lines': 'Caption lines', 'captions.size': 'Caption size (share of the frame)', 'captions.position': 'Caption height on the frame', 'render.width': 'Picture width', 'render.height': 'Picture height',
  'moves.style': 'Camera moves', 'sound.music': 'Music', 'shorts.enabled': 'Shorts', 'shorts.count': 'Number of shorts', 'retakes.enabled': 'Repeated takes',
};
const BASES = { 'short-vertical': { 'cut.max_pause': 0.45, 'render.width': 1080, 'render.height': 1920, 'captions.style': 'highlight', 'captions.max_chars': 18, 'captions.size': 0.056, 'captions.position': 0.708, 'moves.style': 'energetic' }, vlog: { 'cut.max_pause': 1.1, 'cut.fillers': 'keep', 'retakes.enabled': false }, gameplay: { 'cut.max_pause': 1.5, 'retakes.enabled': false, 'moves.style': 'off' }, 'screen-tutorial': {}, 'voiceover-essay': { 'shorts.count': 3 } };

export function hub({ route, send, env, fail, body, sendFile, argv, profiles, builtIn, takeExists, startTry }) {
  const at = argv.indexOf('--hub');
  const s = { state: at >= 0 ? argv[at + 1] : 'open', handle: '', signin: null, own: [], said: new Map(), rated: new Map(), blocked: new Set(), gone: new Set(), slow: 0, news: new Map(), saved: [], about: {}, used: {}, tried: new Map(), look: null, featured: [], newer: new Map(), takes: { writing: true, rating_kind: true, videos: true } };
  const speed = Number(argv[argv.indexOf('--speed') + 1]) || 1;
  const mine = new Map(); // profile -> {style, version, before}
  const fresh = () => {
    s.said = new Map([['paper-boat/quick-cuts', [
      { id: 'c1', handle: 'kitchen-table', author: false, text: 'Does it also work when two people talk at once?', at: '2026-12-14T09:12:00Z', replies: [{ id: 'c2', handle: 'paper-boat', author: true, text: 'Yes, but keep a second between you. It takes the pause for the end of a sentence.', at: '2026-12-14T11:40:00Z' }] },
      { id: 'c3', handle: null, author: false, text: null, at: '2026-12-15T10:00:00Z', replies: [{ id: 'c4', handle: 'lantern', author: false, text: 'Same here, version 3 fixed it for me.', at: '2026-12-16T10:00:00Z' }] },
      { id: 'c5', handle: 'north-room', author: false, text: 'I use it for the first minute only and something calmer after that.\n<b>Works well</b> for me: https is not a link here.', at: '2026-12-18T19:03:00Z', replies: [] },
    ]]]);
    s.rated = new Map([['paper-boat/quick-cuts', [
      { id: 'r1', handle: 'slow-river', stars: 5, version: 3, aspects: { pacing: 'well', captions: 'well' }, good: 'I stopped cutting pauses by hand.', better: '', rated_at: '2026-12-18T10:00:00Z' },
      { id: 'r2', handle: 'lantern', stars: 4, version: 3, aspects: { pacing: 'well', movement: 'badly' }, good: 'Very quick to watch.', better: 'The zooms are a lot when you sit close to the camera.', rated_at: '2026-12-12T10:00:00Z' },
      { id: 'r3', handle: 'kitchen-table', stars: 5, version: 2, aspects: { captions: 'well' }, good: '', better: '', rated_at: '2026-11-30T10:00:00Z' },
    ]]]);
  };
  fresh();
  const all = () => {
    if (s.state === 'empty') return [...s.own];
    const base = s.state === 'one' ? STYLES.slice(0, 1) : s.state === 'many'
      ? Array.from({ length: 500 }, (_, i) => { const x = STYLES[i % STYLES.length]; const n = Math.floor(i / STYLES.length); return n ? { ...x, id: `${x.id.slice(0, 80)}-${n}`, name: `${x.name.slice(0, 55)}-${n}`, from: x.id, age: x.age + n } : x; })
      : STYLES;
    return [...s.own, ...base].filter((x) => !s.gone.has(x.id) && !s.blocked.has(x.id)).map((x) => ({ ...x, ...s.about[x.id], facts: { ...x.facts, ...s.newer.get(x.id) } }));
  };
  const file = (x, ending) => { const f = path.join(CLIPS, `${(x.from ?? x.id).replace('/', '--')}.${ending}`); return x.clip && fs.existsSync(f) ? f : null; };
  const down = () => s.state === 'down' || s.state === 'resting';
  const because = () => (s.state === 'resting' ? 'the hub has answered enough for today' : s.state === 'down' ? 'the hub cannot be reached right now' : '');
  const card = (x) => ({
    id: x.id, handle: x.handle, name: x.name, version: version(x), description: x.description, extends: x.extends, kind: x.kind, pace: paceOf(x.facts), rating: x.rating,
    comments: count(x), published_at: published(x), updated_at: published(x), facts: x.facts, poster: !down() && !!file(x, 'jpg'), clip: !down() && !!file(x, 'mp4'), drawn: { ...x.facts, ...x.drawn }, good_for: x.good_for, not_for: x.not_for, licence: 'CC0-1.0', same_as: null,
  });
  const version = (x) => s.news.get(x.id) ?? x.version;
  const count = (x) => (s.said.get(x.id) ?? []).reduce((n, c) => n + (c.text ? 1 : 0) + c.replies.length, 0);
  const say = (res, status, command, code, message, more = {}) => send(res, status, { ...env(command, null, { kind: status >= 500 ? 'engine_unavailable' : 'usage', message, stage: null, file: null, fix: '' }), data: { code, ...more } });
  /** What stops a request before it is answered; true when it was. */
  const stopped = (res, command, copy = false) => {
    if (s.deny && !copy) return !say(res, 503, command, s.deny[0], 'the hub can take no more', { retry_after: s.deny[1] }) || true;
    if (s.refuse && res.req.method !== 'GET' && /comment|rate|report/.test(command)) return !say(res, 503, command, s.refuse[0], 'the hub takes in no more today', { retry_after: s.refuse[1] }) || true;
    if (s.state === 'off') return !say(res, 409, command, 'off', 'shared tastes from the internet are switched off here') || true;
    if (s.state === 'closed') return !say(res, 503, command, 'closed', 'shared tastes are not open yet') || true;
    if (s.state === 'nothing' || (down() && !copy)) return !say(res, 503, command, 'unreachable', 'the hub cannot be reached right now') || true;
    return false;
  };
  /** The version somebody was shown: `changed` when there is another one now, as src/rushes/serve/shared.py says it. */
  const moved = (res, command, x, seen) => {
    if (!Number.isInteger(seen)) return !say(res, 400, command, 'usage', 'say which version was shown') || true;
    return seen !== version(x) && (!say(res, 409, command, 'changed', `${x.id} has version ${version(x)} now, not ${seen}: nothing was done`, { latest: version(x) }) || true);
  };
  const outside = (res, command) => { if (s.handle) return false; say(res, 409, command, 'signed_out', 'you are not signed in to the hub'); return true; };
  const find = (res, command, p) => {
    const id = `${p.handle}/${p.name}`;
    if (s.blocked.has(id)) { say(res, 409, command, 'blocked', `${id} was blocked by the people who run the hub: they took the whole style down`); return null; }
    const x = all().find((y) => y.id === id);
    if (!x) say(res, 404, command, 'not_found', `there is no shared style ${id}: it may have been withdrawn`);
    return x ?? null;
  };
  const about = (handler, command, { copy = false, person = false } = {}) => async (req, res, p, url) => {
    const b = req.method === 'POST' ? await body(req) : {};
    if (s.slow) await new Promise((r) => setTimeout(r, s.slow));
    if (stopped(res, command, copy) || (person && outside(res, command))) return;
    const x = find(res, command, p);
    if (x) await handler(res, x, b, url, req, p);
  };
  const ONE = '/api/hub/styles/{handle}/{name}';
  const yours = (id) => [...mine].filter(([, v]) => v.style === id).map(([k]) => k);
  const facts = (name) => (mine.has(name) ? STYLES.find((x) => x.id === mine.get(name).style)?.facts ?? USUAL : { ...USUAL, ...(BASES[name] ?? {}) });
  const differ = (from, to) => Object.keys(LABEL).filter((k) => from[k] !== to[k]).map((key) => ({ key, label: LABEL[key], about: '', from: from[key], to: to[key] }));
  const identity = () => ({
    signed_in: !s.away && !!(s.handle || s.label), label: s.away ? '' : s.label || s.handle,
    permissions: s.away || !(s.handle || s.label) ? [] : s.website ? ['hub','saved'] : ['hub'],
    maker: !s.away && s.picture_on ? 'Morning Light' : '', picture_on: !s.away && !!s.picture_on,
    session_only: !s.away && !!s.session_only, legacy: !s.away && !!s.handle && !!s.legacy,
  });
  const state = () => ({ ...identity(), enabled: s.state !== 'off', address: 'https://styles.example', account_page: s.away ? '' : 'https://styles.example/account', here: !s.away, account: !s.server, ending: !s.away && !!s.ending, has_key: true, shared: Object.fromEntries(s.own.filter((x) => x.profile).map((x) => [x.profile, { style: x.id, version: x.version }])), handle: s.away ? '' : s.handle, profiles: Object.fromEntries([...mine].map(([k, v]) => [k, `${v.style}@${v.version}`])), back: Object.fromEntries([...mine].filter(([, v]) => v.before).map(([k, v]) => [k, v.before])), signin: s.away ? null : s.signin, look: lookNow() });
  // a quick look: the start of a project in a style, here a style's own sample after a moment
  const STEPS = ['ingest', 'transcribe', 'cut', 'captions', 'render'];
  const lookNow = () => {
    const l = s.look; if (!l) return null;
    const part = Math.min(1, (Date.now() - l.at) / (12000 / speed)); const over = part >= 1;
    if (over && !l.fail) s.tried.set(l.of, Number(l.style.split('@')[1]));
    return { id: l.id, style: l.style, take: l.take, state: !over ? 'running' : l.fail ? 'failed' : 'done', step: STEPS[Math.min(4, Math.floor(part * 5))], part: over ? 1 : Math.round(part * 100) / 100, seconds: 30, started: l.at / 1000, error: over && l.fail ? { message: 'no words were found in the start of the recording', fix: '' } : null };
  };
  const screenOf = (f) => (f['render.width'] === f['render.height'] ? 'square' : f['render.height'] > f['render.width'] ? 'upright' : 'wide');

  route('POST', '/__mock/hub', async (req, res) => {
    const b = await body(req);
    if (b.reset) { mine.forEach((_, k) => profiles.delete(k)); mine.clear(); s.own = []; s.gone.clear(); s.blocked.clear(); s.news.clear(); s.signin = null; s.handle = ''; s.slow = 0; s.deny = null; s.refuse = null; s.old = null; s.untold = false; s.ending = false; s.server = false; s.away = false; s.paused = false; s.revoked = false; s.state = 'open'; s.saved = []; s.featured = []; s.newer.clear(); s.about = {}; s.used = {}; s.tried.clear(); s.look = null; s.fail = false; s.takes = { writing: true, rating_kind: true, videos: true }; fresh(); }
    if (b.reset) Object.assign(s, { label: '', website: null, published: [], locked: false, session_only: false, picture_on: false, legacy: false });
    for (const key of ['label', 'website', 'published', 'locked', 'legacy']) if (key in b) s[key] = b[key];
    if (b.used) Object.assign(s.used, b.used); // style -> finished videos
    if (b.takes) Object.assign(s.takes, b.takes); // what the site takes now
    if ('fail' in b) s.fail = b.fail; // the next quick look does not work
    if (b.state) s.state = b.state;
    if ('handle' in b) s.handle = b.handle;
    if ('old' in b) s.old = b.old; // the date of a list that no newer one replaced for days
    if ('refuse' in b) s.refuse = b.refuse; // [code, seconds]: what somebody writes, while reading goes on
    if ('deny' in b) s.deny = b.deny; // [code, seconds]: every request that is not the list or a page
    if ('untold' in b) s.untold = b.untold;
    if ('server' in b) s.server = s.away = b.server; // started with --no-account
    if ('away' in b) s.away = b.away; // the studio is open on another device
    if ('paused' in b) s.paused = b.paused; // read_only: from nobody; muted: from this person
    if ('revoked' in b) s.revoked = b.revoked; // the sign-in was ended on the site
    if (b.signin && s.signin) s.signin = { ...s.signin, ...b.signin };
    if ('slow' in b) s.slow = b.slow;
    if (b.approve && s.signin?.method === 'browser' && s.signin.state === 'waiting') {
      s.handle = b.approve.handle || ''; s.label = b.approve.label; s.session_only = s.signin.session_only;
      s.signin = { ...s.signin, state: 'done' };
    }
    if (b.confirm && s.signin?.method === 'code') s.signin = { ...s.signin, state: 'confirm', code: '', link: '', handle: b.confirm, message: '', why: '', offline: false }; // the site named the account
    if (b.refuse && s.signin) s.signin = { state: 'failed', code: '', link: '', message: 'the sign-in was refused in the browser', why: 'access_denied', offline: false };
    if (b.block) s.blocked.add(b.block);
    if (b.withdraw) s.gone.add(b.withdraw);
    if (b.version) { s.news.set(b.version[0], b.version[1]); if (b.version[2]) s.newer.set(b.version[0], b.version[2]); } // the author publishes: style, number, what it changes
    if (b.featured) s.featured = b.featured; // what the people who run the site picked
    if (b.have) { mine.set(b.have[0], { style: b.have[1], version: b.have[2] }); profiles.set(b.have[0], { about: `Shared style ${b.have[1]}, version ${b.have[2]}, by ${b.have[1].split('/')[0]}` }); }
    if (b.own) profiles.set(b.own, { about: 'My own style' });
    send(res, 200, env('mock', state()));
  });
  route('GET', '/api/hub', (req, res) => send(res, 200, env('profile hub', state())));
  route('POST', '/api/hub', async (req, res) => { const b = await body(req); s.state = b.enabled ? 'open' : 'off'; if (!b.enabled) s.signin = null; send(res, 200, env('profile hub', state())); });
  route('GET', '/api/hub/styles', async (req, res, p, url) => {
    if (s.slow) await new Promise((r) => setTimeout(r, s.slow));
    if (stopped(res, 'profile search', true)) return;
    const q = url.searchParams; const words = (q.get('q') ?? '').toLowerCase().split(/\s+/).filter(Boolean); const page = Number(q.get('page') ?? 1);
    const hit = all().filter((x) => words.every((w) => `${x.id} ${x.description} ${x.good_for}`.toLowerCase().includes(w)) && (!q.get('kind') || x.kind === q.get('kind')) && (!q.get('pace') || paceOf(x.facts) === q.get('pace')) && (!q.get('screen') || screenOf(x.facts) === q.get('screen')));
    const by = { best: (a, b) => (b.rating.average ?? 0) - (a.rating.average ?? 0), new: (a, b) => a.age - b.age, name: (a, b) => a.name.localeCompare(b.name) }[q.get('sort') || 'best'];
    hit.sort(by);
    // the first page by kind of video: four on a shelf, a style on one of them, and no empty one (rushes.hub.front)
    const on = new Set(s.featured); const picked = down() ? [] : s.featured.map((id) => all().find((x) => x.id === id)).filter(Boolean);
    const shelf = (kind) => { const of = hit.filter((x) => x.kind === kind && !on.has(x.id)); return { id: kind, styles: of.slice(0, 4).map(card), more: of.length > 4 }; };
    const shelves = [{ id: 'featured', styles: picked.map(card), more: false }, ...['camera', 'screen', 'narrated', 'vertical'].map(shelf)].filter((x) => x.styles.length);
    send(res, 200, env('profile search', { styles: hit.slice((page - 1) * 24, page * 24).map(card), page, more: hit.length > page * 24, copy_of: down() ? COPY : null, copy_because: because(), list_old: s.old, ...(q.get('shelves') === '1' ? { shelves } : {}) }));
  });
  route('GET', '/api/hub/people/{handle}', (req, res, p) => {
    if (stopped(res, 'serve hub person', true)) return;
    const theirs = all().filter((x) => x.handle === p.handle);
    if (!theirs.length) return say(res, 404, 'serve hub person', 'not_found', `nobody called @${p.handle} shares styles`);
    send(res, 200, env('serve hub person', { handle: p.handle, styles: theirs.map(card), page: 1, more: false, copy_of: down() ? COPY : null, copy_because: because(), list_old: s.old }));
  });
  route('GET', '/api/hub/updates', (req, res) => {
    if (stopped(res, 'profile update', true)) return;
    send(res, 200, env('profile update', { profiles: [...mine].map(([profile, v]) => { const x = all().find((y) => y.id === v.style); return { profile, style: v.style, version: v.version, newest: down() ? 0 : x ? version(x) : null, blocked: s.blocked.has(v.style) ? 'it pretends to be someone else' : null }; }) }));
  });
  route('GET', ONE, about((res, x) => {
    const rows = s.rated.get(x.id) ?? []; const votes = {};
    for (const r of rows) for (const [k, v] of Object.entries(r.aspects)) (votes[k] ??= { aspect: k, well: 0, 'so-so': 0, badly: 0 })[v]++;
    const n = version(x);
    send(res, 200, env('profile look', { ...card(x), versions: Array.from({ length: down() ? 1 : n }, (_, i) => ({ version: n - i, release: '0.4.0', extends: x.extends, parent: null, changes: i === 0 ? x.changes : i === n - 1 ? '' : 'Smaller fixes.', changed_settings: i === n - 1 ? [] : ['captions.position'], published_at: new Date(Date.parse(published(x)) - i * 12 * 864e5).toISOString() })),
      videos: x.videos ?? [], measured: down() || !x.clip ? {} : { cuts_per_min: Math.round(60 / (2 + 4 * x.facts['cut.max_pause'])), ...(x.facts['captions.burn'] ? { words_per_caption: Math.round(x.facts['captions.max_chars'] / 5.5 * 10) / 10 } : {}) },
      used: { videos: s.used[x.id] ?? 0, tried: s.tried.has(x.id), version: Math.max(0, s.tried.get(x.id) ?? 0, ...yours(x.id).map((k) => mine.get(k).version)) }, takes: s.takes, copy_of: down() ? COPY : null, copy_because: because(), list_old: s.old, ratings: down() ? [] : rows, aspects: down() ? [] : Object.values(votes), yours: yours(x.id), your_versions: Object.fromEntries(yours(x.id).map((k) => [k, mine.get(k).version])) }));
  }, 'profile look', { copy: true }));
  for (const [ending, what] of [['jpg', 'poster.jpg'], ['mp4', 'clip.mp4']])
    route('GET', `${ONE}/${what}`, about((res, x, b, url, req) => { const f = file(x, ending); if (!f) return say(res, 404, 'serve hub picture', 'not_found', 'this taste has no preview yet'); sendFile(req, res, f, { 'Cache-Control': 'private, max-age=600' }); }, 'serve hub picture'));
  route('POST', `${ONE}/compare`, about((res, x, b) => { const w = b.with ?? ''; send(res, 200, env('profile diff', { style: x.id, version: b.version ?? version(x), facts: x.facts, drawn: { ...x.facts, ...x.drawn }, with: w, changes: differ(facts(w), x.facts), settings: [...differ(USUAL, x.facts).map((r) => ({ key: r.key, label: r.label, about: '', value: r.to, usual: r.from })), ...(x.more ?? [])], works_best_with: [], not_carried: x.id === 'paper-boat/story-voice' ? ['sound.music'] : [], gone: x.id === 'lantern/plain-record' ? ['captions.sparkle'] : [], notes: [] })); }, 'profile diff'));
  route('GET', `${ONE}/comments`, about((res, x) => send(res, 200, env('serve hub comments', { comments: s.said.get(x.id) ?? [] })), 'serve hub comments'));
  route('POST', `${ONE}/comments`, about((res, x, b) => {
    const text = String(b.text ?? '').trim();
    if (!text) return say(res, 400, 'serve hub comment', 'usage', 'write something first');
    if (/https?:\/\/|\S@\S/.test(text)) return say(res, 400, 'serve hub comment', 'refused', 'a comment cannot hold a web or mail address', { problems: [{ code: 'address', key: 'text', text: 'Take the address out.' }] });
    const list = s.said.get(x.id) ?? []; s.said.set(x.id, list);
    const row = { id: `c${crypto.randomUUID().slice(0, 8)}`, handle: s.handle, author: s.handle === x.handle, text, at: new Date().toISOString() };
    const of = list.find((c) => c.id === b.reply_to); if (of) of.replies.push(row); else list.push({ ...row, replies: [] });
    send(res, 200, env('serve hub comment', { style: x.id, comments: list, done: true }));
  }, 'serve hub comment', { person: true }));
  route('POST', '/api/hub/comments/{id}/remove', (req, res, p) => {
    if (stopped(res, 'serve hub comment') || outside(res, 'serve hub comment')) return;
    for (const [k, list] of s.said) s.said.set(k, list.map((c) => (c.id === p.id ? { ...c, text: null, handle: null } : { ...c, replies: c.replies.filter((r) => r.id !== p.id) })).filter((c) => c.text || c.replies.length));
    send(res, 200, env('serve hub comment', { id: p.id, done: true }));
  });
  route('POST', `${ONE}/rating`, about((res, x, b) => {
    if (x.handle === s.handle) return say(res, 403, 'profile rate', 'own_style', 'you cannot rate your own style');
    const old = s.rated.get(x.id) ?? [];
    s.rated.set(x.id, [{ id: `r${crypto.randomUUID().slice(0, 8)}`, handle: s.handle, stars: b.stars, version: b.version ?? version(x), aspects: b.aspects ?? {}, kind: b.used_for ?? '', good: b.good ?? '', better: b.better ?? '', rated_at: new Date().toISOString() }, ...old.filter((r) => r.handle !== s.handle)]);
    send(res, 200, env('profile rate', { style: x.id, done: true }));
  }, 'profile rate', { person: true }));
  route('POST', `${ONE}/rating/remove`, about((res, x) => { s.rated.set(x.id, (s.rated.get(x.id) ?? []).filter((r) => r.handle !== s.handle)); send(res, 200, env('serve hub rating', { style: x.id, done: true })); }, 'serve hub rating', { person: true }));
  route('POST', `${ONE}/report`, about((res, x) => send(res, 200, env('profile report', { style: x.id, done: true })), 'profile report', { person: true }));
  route('POST', `${ONE}/withdraw`, about((res, x, b) => { if (b.yes) { s.gone.add(x.id); s.own = s.own.filter((o) => o.id !== x.id); } send(res, 200, env('profile withdraw', { style: x.id, version: null, done: !!b.yes, lines: [], question: 'withdraw it?' })); }, 'profile withdraw', { person: true }));
  route('POST', `${ONE}/get`, about((res, x, b) => {
    const name = b.name || x.name;
    if (!/^[a-z0-9][a-z0-9._-]{0,63}$/i.test(name)) return say(res, 400, 'profile get', 'usage', `the name ${JSON.stringify(name)} has a character that cannot be used`);
    if (profiles.has(name) || builtIn().includes(name)) return say(res, 400, 'profile get', 'usage', `you have a taste ${name} already`);
    if (b.yes && moved(res, 'profile get', x, b.seen)) return;
    if (b.yes) { mine.set(name, { style: x.id, version: version(x) }); profiles.set(name, { about: `Shared style ${x.id}, version ${version(x)}, by ${x.handle}` }); }
    send(res, 200, env('profile get', { style: x.id, version: version(x), profile: name, changes: [], notes: [], done: !!b.yes }));
  }, 'profile get'));
  route('POST', `${ONE}/describe`, about((res, x, b) => {
    if (x.handle !== s.handle) return say(res, 400, 'serve hub describe', 'not_yours', 'that is not a taste of yours');
    if ((b.videos ?? []).some((v) => !/^https:\/\/[^\s/]+\.[a-z]+\//.test(v.url))) return say(res, 400, 'serve hub describe', 'usage', 'that is not the public address of a video');
    s.about[x.id] = { good_for: b.good_for, not_for: b.not_for, videos: b.videos ? b.videos.map((v) => ({ ...v, site: new URL(v.url).hostname })) : x.videos };
    send(res, 200, env('serve hub describe', { style: x.id, done: true }));
  }, 'serve hub describe', { person: true }));
  route('GET', '/api/hub/saved', (req, res) => send(res, 200, env('serve hub saved', { styles: s.saved })));
  route('POST', '/api/hub/saved', async (req, res) => {
    const b = await body(req); const x = all().find((y) => y.id === b.style);
    s.saved = s.saved.filter((c) => c.id !== b.style); if (b.saved && x) { const { good_for: _g, not_for: _n, licence: _l, same_as: _s, ...c } = card(x); s.saved.unshift(c); }
    send(res, 200, env('serve hub saved', { styles: s.saved }));
  });
  route('POST', `${ONE}/look`, about((res, x, b) => {
    if (!takeExists(b.take)) return say(res, 404, 'serve style look', 'usage', 'there is no such project');
    if (moved(res, 'serve style look', x, b.seen)) return;
    s.look = { id: crypto.randomUUID().slice(0, 12), of: x.id, style: `${x.id}@${version(x)}`, take: b.take, at: Date.now(), clip: file(x, 'mp4'), fail: s.fail };
    send(res, 202, env('serve style look', lookNow()));
  }, 'serve style look'));
  route('GET', '/api/hub/looks/{id}', (req, res, p) => (s.look?.id === p.id ? send(res, 200, env('serve style look', lookNow())) : say(res, 404, 'serve style look', 'no_look', 'that look is over')));
  route('POST', '/api/hub/looks/{id}/stop', async (req, res, p) => { await body(req); if (s.look?.id === p.id) s.look = null; send(res, 200, env('serve style look', { id: p.id, state: 'stopped' })); });
  route('GET', '/api/hub/looks/{id}/video.mp4', (req, res, p) => (s.look?.id === p.id && s.look.clip ? sendFile(req, res, s.look.clip, {}) : say(res, 404, 'serve style look', 'no_look', 'that look is over')));
  route('POST', `${ONE}/try`, about((res, x, b) => {
    if (!takeExists(b.take)) return say(res, 404, 'profile try', 'usage', 'there is no such project');
    const run = startTry(b.take, `${x.handle}--${x.name}`, file(x, 'mp4'));
    send(res, 202, env('profile try', { ...run, style: `${x.id}@${version(x)}`, notes: [] }));
  }, 'profile try'));
  route('POST', '/api/profiles/{profile}/update', async (req, res, p) => {
    const b = await body(req); if (stopped(res, 'profile update')) return;
    const have = mine.get(p.profile); if (!have) return say(res, 400, 'profile update', 'usage', 'not a taste that builds on a shared taste');
    const x = all().find((y) => y.id === have.style); const to = x ? version(x) : 0; const base = { profile: p.profile, style: have.style, from: have.version, blocked: s.blocked.has(have.style) ? 'it pretends to be someone else' : null };
    if (to <= have.version) return send(res, 200, env('profile update', { ...base, to: null, current: !base.blocked, note: '', done: false }));
    if (b.yes && moved(res, 'profile update', x, b.seen)) return;
    if (b.yes) { have.before = have.version; have.version = to; profiles.set(p.profile, { about: `Shared style ${have.style}, version ${to}, by ${x.handle}` }); }
    send(res, 200, env('profile update', { ...base, to, current: false, changes: [{ key: 'captions.position', label: LABEL['captions.position'], from: 0.86, to: 0.8, yours: null, yours_wins: false }, { key: 'captions.size', label: LABEL['captions.size'], from: 0.1, to: 0.115, yours: 0.09, yours_wins: true }], yours: { 'captions.size': 0.09 }, yours_win: ['captions.size'], notes: [], done: !!b.yes }));
  });
  route('POST', '/api/profiles/{profile}/back', (req, res, p) => {
    const have = mine.get(p.profile); if (!have?.before) return say(res, 400, 'profile restore', 'usage', 'there is no older version to go back to');
    const from = have.version; have.version = have.before; delete have.before; profiles.set(p.profile, { about: `Shared style ${have.style}, version ${have.version}, by ${have.style.split('/')[0]}` });
    send(res, 200, env('profile restore', { profile: p.profile, style: have.style, from, version: have.version, done: true }));
  });
  route('POST', '/api/profiles/{profile}/remove', async (req, res, p) => { const b = await body(req); if (b.yes) { mine.delete(p.profile); profiles.delete(p.profile); } send(res, 200, env('profile remove', { profile: p.profile, done: !!b.yes })); });
  route('POST', '/api/profiles/{profile}/publish', async (req, res, p) => {
    const b = await body(req); if (stopped(res, 'profile publish') || outside(res, 'profile publish')) return;
    if (!profiles.has(p.profile)) return say(res, 400, 'profile publish', 'usage', 'you have no profile of that name');
    const name = b.name || p.profile.toLowerCase(); const id = `${s.handle}/${name}`;
    if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(name)) return say(res, 400, 'profile publish', 'usage', 'a taste’s name has small letters, digits and single dashes');
    if (['changes', 'good_for', 'not_for'].some((k) => /https?:\/\/|\S@\S/.test(b[k] ?? ''))) return say(res, 400, 'profile publish', 'refused', 'the text holds a web or mail address', { problems: [{ code: 'address', key: 'good_for', text: 'Take the address out: a taste never carries one.' }] });
    const old = s.own.find((x) => x.id === id); const next = (old?.version ?? 0) + 1;
    const seen = crypto.createHash('sha256').update(JSON.stringify([id, next, b.changes, b.good_for, b.not_for])).digest('hex');
    const file = `description = "My own style"\nextends = "builtin:talking-head"\n\n[share]\nformat = 1\nid = "${id}"\nversion = ${next}\nlicence = "CC0-1.0"\n\n[captions]\nsize = 0.1\nstyle = "highlight"\n\n[cut]\nmax_pause = 0.35\n`;
    const plan = { style: id, version: next, base: next - 1, licence: 'CC0-1.0', changes: b.changes ?? '', good_for: b.good_for ?? '', not_for: b.not_for ?? '', file, status: old ? 'public' : '', description: 'My own style', lock: `${JSON.stringify({ format: 1, settings: { ...USUAL, 'captions.size': 0.1, 'captions.style': 'highlight', 'cut.max_pause': 0.35 }, you_set: ['hardware.where.matte'] }, null, 1)}\n`, lock_says_you_set: ['hardware.where.matte'], seen, changed_settings: old ? ['cut.max_pause'] : [],
      settings: [['audio.duck_hold', 0.4], ['captions.size', 0.1], ['captions.style', 'highlight'], ['cut.max_pause', 0.35]].map(([key, value]) => ({ key, label: LABEL[key] ?? 'Audio: duck hold', about: '', value, usual: USUAL[key] ?? 1 })),
      left_out: [{ key: 'scan.words', class: 'private', why: 'words you look for can be private' }, { key: 'sound.music_file', class: 'path', why: 'a file on your computer' }, { key: 'llm.model', class: 'machine', why: 'the AI service you use' }] };
    if (!b.confirm) return send(res, 200, env('profile publish', { ...plan, done: false }));
    if (s.refuse) return say(res, 503, 'profile publish', s.refuse[0], 'the hub takes in no more today', { retry_after: s.refuse[1] });
    if (b.confirm !== id) return say(res, 403, 'profile publish', 'confirm', 'the name was not typed');
    if (b.seen !== seen) return say(res, 409, 'profile publish', 'changed', 'it is not what you were shown any more');
    s.own = [{ ...STYLES[0], id, profile: p.profile, handle: s.handle, name, version: next, description: 'My own style', facts: { ...USUAL, 'captions.size': 0.1, 'captions.style': 'highlight', 'cut.max_pause': 0.35 }, rating: { count: 0, average: null }, good_for: b.good_for ?? '', not_for: b.not_for ?? '', clip: false, videos: [], age: 0, changes: b.changes ?? '' }, ...s.own.filter((x) => x.id !== id)];
    s.gone.delete(id);
    send(res, 200, env('profile publish', { ...plan, created: true, page: `https://styles.example/styles/${id}`, note: '', done: true }));
  });
  route('GET', '/api/hub/library', (req, res, p, url) => {
    const list = url.searchParams.get('list');
    if (!identity().signed_in) return say(res, 401, 'serve hub library', 'signed_out', 'signed out');
    if (list === 'saved' && !s.website) return say(res, 403, 'serve hub library', 'insufficient_scope', 'website saves off');
    const styles = list === 'saved' ? all().filter((x) => s.website.includes(x.id)).map(card) : [];
    const published = list === 'published' ? s.published : [];
    send(res, 200, env('serve hub library', { styles, published, offline: down() || s.state === 'off', as_of: COPY }));
  });
  route('POST', '/api/hub/library', async (req, res) => {
    const b = await body(req);
    if ('picture' in b) s.picture_on = b.picture;
    send(res, 200, env('serve hub library', {}));
  });
  route('GET', '/api/hub/account', (req, res) => {
    if (stopped(res, 'serve hub account')) return;
    if (s.revoked) { s.handle = ''; s.label = ''; s.revoked = false; }
    if (!s.label && outside(res, 'serve hub account')) return;
    send(res, 200, env('serve hub account', { ...identity(), handle: s.handle, may_write: !s.paused, why_not: s.paused ? { code: s.paused, message: s.paused === 'read_only' ? 'Sharing is paused for everyone right now. You can still browse and get tastes.' : 'You can’t share right now.' } : null, since: '2026-12-01T09:00:00Z' }));
  });
  route('POST', '/api/hub/signin', async (req, res) => {
    const b = await body(req);
    if (stopped(res, 'profile sign-in')) return;
    if (s.locked && !b.session_only && !b.unlock) return say(res, 409, 'profile sign-in', 'store_locked', 'store locked');
    const method = s.legacy ? 'code' : b.method;
    s.signin = { method, state: 'waiting', attempt: crypto.randomUUID(), session_only: !!b.session_only, code: method === 'code' ? 'BCDF-GHJK' : '', link: method === 'code' ? 'https://styles.example/hub/device' : '', message: '', why: '', offline: false };
    send(res, 200, env('profile sign-in', s.signin));
  });
  route('POST', '/api/hub/signin/answer', async (req, res) => {
    const b = await body(req);
    if (b.yes) { if (s.signin?.state !== 'confirm' || s.signin.handle !== b.handle || b.attempt !== s.signin.attempt) return say(res, 409, 'serve hub answer', 'changed', 'that sign-in is over'); s.handle = b.handle; s.session_only = s.signin.session_only; }
    s.signin = b.yes ? { state: 'done', code: '', link: '', handle: '', message: '', why: '', offline: false } : null;
    send(res, 200, env('serve hub answer', state()));
  });
  route('POST', '/api/hub/signout', (req, res) => { const was = identity().signed_in; s.label = ''; s.website = null; s.picture_on = false; s.ending = was && s.untold; s.handle = ''; s.signin = null; send(res, 200, env('profile sign-out', { signed_out: was, told: was && !s.untold })); });
}
