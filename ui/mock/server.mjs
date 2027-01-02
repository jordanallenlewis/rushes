#!/usr/bin/env node
// A mock of `rushes serve` (docs/reference/serve-api.yaml) for UI development and tests. Same routes, envelopes,
// token rules and WebSocket behaviour, from a fixture root (see make-fixture.mjs) instead of running Rushes.
// A POST run replays the run's recorded events (mock/sim-events.ndjson) at --speed, with live frames.
//
//   node mock/server.mjs [--root DIR] [--port 8765] [--token T] [--speed 4] [--no-feedback] [--no-draft]
//                        [--no-open] [--ui DIR]
// Prints the ready line ({"url", "token", "port", ...}) on stdout, as `rushes serve` does.
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { WebSocketServer } from 'ws';
import { PROFILE_QUESTIONS, profileDraft, profileExplain, profileSlug, validateDraftBody, validateSaveBody } from './profile-builder.mjs';
import { statusProfile } from './status-profile.mjs';
import { localModels } from './local-models.mjs';
import { hub } from './hub.mjs';
import { styleIn } from '../src/lib/styleMention.ts';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..');
const argv = process.argv.slice(2);
const opt = (k, d) => {
  const i = argv.indexOf(k);
  return i >= 0 ? argv[i + 1] : d;
};
const ROOT = path.resolve(opt('--root', path.join(HERE, 'fixtures', 'root')));
const SHOWN = opt('--shown-root', ROOT);
const PORT = Number(opt('--port', 8765));
const TOKEN = opt('--token', crypto.randomBytes(24).toString('base64url'));
const SPEED = Number(opt('--speed', 4));
const UI = path.resolve(opt('--ui', path.join(HERE, '..', 'dist')));
const CAPS = { feedback: !argv.includes('--no-feedback'), draft: !argv.includes('--no-draft'), open_folder: !argv.includes('--no-open') };
// --no-outputs: behave like an older serve, without the outputs listing and the out/ file endpoint (GUI3 added them).
const NO_OUTPUTS = argv.includes('--no-outputs');
const HISTORY = argv.includes('--history'); // a few changes by both in the edit history
// Like serve (GUI3): `frame_history` lists the kept live frames (#22 live scrub; serve keeps work/live/<stage>/<k>.jpg);
// `--no-frame-history` acts as an older serve. `--no-sched` drops the SCHED graph and lane fields the mock adds.
CAPS.frame_history = !argv.includes('--no-frame-history');
const SCHED = !argv.includes('--no-sched');
// Like serve (GUI3): outputs listing, frame history and feedback are live; `cam_corner` says camoverlay.corner is a
// reviewed key (rushes.setkeys.SAFE_SET_KEYS; it comes with the v03-cam branch). `--cam-corner` acts as a serve that
// has it, so the studio's corner pinning can be tested before it merges.
CAPS.outputs = !NO_OUTPUTS;
CAPS.shorts = !NO_OUTPUTS; // choose the Shorts by sentence (#1074); in memory only
const HELD = { waits_for: 'signoff', group: 'look', message: 'the final render needs cut, look and package signed: look (not signed)', fix: 'sign off the look' };
CAPS.cam_corner = argv.includes('--cam-corner');
// `signoff: true` on run / rerun (hands-on) arrives with a newer serve (capabilities.signoff); off unless --signoff.
// `--scenario failed|hold` replaces the end of each simulated run with a deterministic check failure or sign-off hold.
if (argv.includes('--signoff')) CAPS.signoff = true;
// Keep choices from a finished video (#906): `--keep` offers three on any signed-off run, `--keep-built-in` as for a
// profile that ships with Rushes. In memory only.
const KEEP_BUILT_IN = argv.includes('--keep-built-in');
CAPS.keep = argv.includes('--keep') || KEEP_BUILT_IN;
const keepAnswers = new Map(); // take/profile -> {key: answer}, once answered or closed
const NO_NEW = argv.includes('--no-new-take');
Object.assign(CAPS, { start: !NO_NEW && !argv.includes('--no-start'), new_take: !NO_NEW, upload: !NO_NEW && !argv.includes('--no-upload'), example: !NO_NEW, source_media: !NO_NEW });
const EMPTY = argv.includes('--empty');
// Projects (#256, #257): rename, delete to the trash, restore. In memory only: the fixture folders are never changed.
CAPS.projects = !argv.includes('--no-projects');
// Like serve (#93): run bodies take hardware.where.<stage> in `set`, so "Where steps run" picks a device per step.
CAPS.stage_devices = !argv.includes('--no-stage-devices');
const projectNames = new Map(); // take/profile -> manual name
const hiddenTakes = new Set(); // takes whose card was removed from the list (#268); the take itself is untouched
const trashed = new Map(); // take/profile -> trash entry (the run folder is hidden from the listing while trashed)
const TRASH_DAYS = 7;
function videoTitle(dir) {
  const f = path.join(dir, 'out', 'meta.json');
  if (!exists(f)) return null;
  const m = readJson(f);
  return (m.snippet?.title ?? m.title ?? '').trim() || null;
}
function named(take, profile, dir) {
  const title = videoTitle(dir); const manual = projectNames.get(`${take}/${profile}`);
  if (manual) return { name: manual, name_source: 'manual', title };
  return title ? { name: title, name_source: 'title', title } : { name: take, name_source: 'take', title: null };
}
function dirBytes(dir) {
  let n = 0;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) n += dirBytes(p); else if (e.isFile()) n += fs.statSync(p).size;
  }
  return n;
}
const SCENARIO = opt('--scenario', '');
const SAFE = /^[A-Za-z0-9][A-Za-z0-9._ -]*$/;

// ---------------------------------------------------------------- helpers
const env = (command, data, error = null) => ({ rushes_json: 1, command, ok: !error, data: error ? null : data, error, warnings: [] });
const err = (kind, message, fix, extra = {}) => ({ kind, message, fix, ...extra });
function send(res, status, body, headers = {}) {
  const b = JSON.stringify(body);
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers });
  res.end(b);
}
const fail = (res, status, command, kind, message, fix, extra) => send(res, status, env(command, null, err(kind, message, fix, extra)));
const readJson = (p) => JSON.parse(fs.readFileSync(p, 'utf8'));
const exists = (p) => fs.existsSync(p);
function body(req) {
  return new Promise((resolve) => {
    let s = '';
    req.on('data', (c) => (s += c));
    req.on('end', () => {
      try {
        resolve(s ? JSON.parse(s) : {});
      } catch {
        resolve(null);
      }
    });
  });
}
function cookie(req, name) {
  for (const part of (req.headers.cookie ?? '').split(';')) {
    const [k, ...v] = part.trim().split('=');
    if (k === name) return decodeURIComponent(v.join('='));
  }
  return null;
}
// Like serve: the session cookie is per port, so two servers on one host do not share it.
const COOKIE = `rushes_t_${PORT}`;
// Like serve's Guard: the Host must be this server's address (421), a browser Origin must be its own (403, no CORS).
function guardHostOrigin(req) {
  const port = server.address()?.port ?? PORT;
  const hosts = new Set([`127.0.0.1:${port}`, `localhost:${port}`]);
  const host = String(req.headers.host ?? '').toLowerCase();
  if (!hosts.has(host)) return [421, "the Host header is not this server's address", "use the address the server printed (127.0.0.1 or its LAN address, with the port)"];
  const origin = req.headers.origin;
  if (origin !== undefined && !new Set([...hosts].map((h) => `http://${h}`)).has(String(origin).toLowerCase()))
    return [403, `Origin ${origin} is not allowed`, "load the UI from the server's own address"];
  return null;
}
function authed(req, url) {
  const h = req.headers.authorization ?? '';
  const given = h.startsWith('Bearer ') ? h.slice(7) : url.searchParams.get('t') ?? cookie(req, COOKIE);
  if (!given) return false;
  const a = Buffer.from(given);
  const b = Buffer.from(TOKEN);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}
const runDir = (take, profile) => path.join(ROOT, take, '_rushes', profile);
function within(base, rel) {
  const p = path.resolve(base, rel);
  return p === base || p.startsWith(base + path.sep) ? p : null;
}
const MIME = { '.mp4': 'video/mp4', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2', '.svg': 'image/svg+xml', '.ico': 'image/x-icon' };
function sendFile(req, res, file, extraHeaders = {}) {
  const st = fs.statSync(file);
  const type = MIME[path.extname(file).toLowerCase()] ?? 'application/octet-stream';
  const range = req.headers.range;
  const h = { 'Content-Type': type, 'Accept-Ranges': 'bytes', ...extraHeaders };
  if (range) {
    const m = /bytes=(\d*)-(\d*)/.exec(range);
    let start = m && m[1] ? Number(m[1]) : 0;
    let end = m && m[2] ? Number(m[2]) : st.size - 1;
    if (m && !m[1] && m[2]) (start = st.size - Number(m[2])), (end = st.size - 1);
    if (!m || start >= st.size || end < start) {
      res.writeHead(416, { 'Content-Range': `bytes */${st.size}` });
      return res.end();
    }
    end = Math.min(end, st.size - 1);
    res.writeHead(206, { ...h, 'Content-Range': `bytes ${start}-${end}/${st.size}`, 'Content-Length': end - start + 1 });
    return fs.createReadStream(file, { start, end }).pipe(res);
  }
  res.writeHead(200, { ...h, 'Content-Length': st.size });
  fs.createReadStream(file).pipe(res);
}

// ---------------------------------------------------------------- state
function listTakes() {
  const made = [...created.entries()].filter(([, c]) => c.files.size || c.start).map(([take, c]) => {
    const items = [...c.files.values()];
    return { take, path: path.join(SHOWN, take), videos: items.filter((f) => f.kind === 'video').map((f) => f.name), sources: items.map((f) => ({ file: f.name, role: 'main', size: f.size, duration: 51, width: 1920, height: 1080, fps: 30, from: 'name' })), ...(c.start ? { name: c.start.name, name_source: c.start.named === 'person' ? 'manual' : 'file', updated: c.at ?? null } : {}), ...(boards.has(take) && boardView(take).making?.state === 'running' ? { making: boards.get(take).profile } : {}), profiles: boards.has(take) ? [boards.get(take).profile] : [], runs: boards.has(take) ? [{ profile: boards.get(take).profile, outdir: '', status: 'none', master: false, draft: false, running: null, storyboard: boardView(take).state === 'ready', updated: boards.get(take).at / 1000, ...(c.start ? { name: c.start.name, name_source: c.start.named === 'person' ? 'manual' : 'file' } : {}) }] : [], hidden: hiddenTakes.has(take) };
  });
  if (EMPTY || !exists(ROOT)) return made;
  return [...made, ...fs
    .readdirSync(ROOT, { withFileTypes: true })
    .filter((d) => d.isDirectory() && SAFE.test(d.name) && !d.name.startsWith('.'))
    .map((d) => {
      const dir = path.join(ROOT, d.name);
      const rr = path.join(dir, '_rushes');
      const profiles = exists(rr) ? fs.readdirSync(rr).filter((p) => fs.statSync(path.join(rr, p)).isDirectory() && !trashed.has(`${d.name}/${p}`)) : [];
      const videos = fs.readdirSync(dir).filter((f) => /\.(mp4|mov|mkv|m4v)$/i.test(f));
      const mock = exists(path.join(dir, 'mock.json')) ? readJson(path.join(dir, 'mock.json')) : {};
      if (!videos.length && mock.sources) videos.push(...mock.sources.map((x) => x.file));
      if (!videos.length && mock.master) videos.push(path.basename(mock.master));
      return {
        take: d.name,
        path: dir,
        hidden: hiddenTakes.has(d.name),
        videos,
        ...(mock.sources ? { sources: mock.sources } : {}),
        profiles,
        runs: profiles.map((p) => {
          const r = path.join(rr, p);
          const st = exists(path.join(r, 'state.json')) ? readJson(path.join(r, 'state.json')) : { stages: {} };
          const vals = Object.values(st.stages ?? {});
          const status = !vals.length ? 'none' : vals.some((s) => s.status === 'failed') ? 'failed' : vals.length >= 20 && vals.every((s) => ['done', 'skipped'].includes(s.status)) ? 'done' : 'partial';
          const live = [...runs.values()].find((x) => x.take === d.name && x.profile === p && ['running', 'paused'].includes(x.state));
          const replayed = !!mock.replay?.[p];
          const ats = vals.map((s) => Date.parse(s.at ?? '')).filter((x) => !Number.isNaN(x));
          const report = path.join(r, 'out', 'qa.json');
          const qa = exists(report) && readJson(report);
          const gates = Object.values(qa.gates ?? {});
          return {
            profile: p, outdir: r, status, master: exists(path.join(r, 'out', 'master.mp4')) || (!!mock.master && !replayed), draft: (!!mock.draft && !replayed) || exists(path.join(r, 'work', 'draft', 'draft.mp4')), running: live?.run_id ?? null,
            checks: gates.length && typeof qa.pass === 'boolean' ? { passed: gates.filter(Boolean).length, warned: qa.warned?.length ?? 0, failed: qa.failed?.length ?? 0 } : null,
            // like serve: when the run folder last changed (epoch seconds)
            ...(NO_OUTPUTS ? {} : { updated: live ? live.started : ats.length ? Math.max(...ats) / 1000 : null }),
            ...named(d.name, p, r),
          };
        }),
      };
    })];
}

const runs = new Map(); // run_id -> run
const streams = new Map(); // take/profile -> {events, sockets:Set, liveCount: {stage: k}}
const feedback = new Map(); // take/profile -> feedback
const appliedLog = new Map(); // take/profile -> the decision entries applied before (serve: <run>/feedback_log.json)
const edits = new Map(); // take/profile -> the per-take profile values apply wrote (serve: edits.json profile)
const signoffs = new Map(); // take/profile -> groups

function stream(take, profile) {
  const k = `${take}/${profile}`;
  if (!streams.has(k)) {
    const f = path.join(runDir(take, profile), 'work', 'events.ndjson');
    const recorded = exists(f) ? fs.readFileSync(f, 'utf8').trim().split('\n').filter(Boolean).map((l) => JSON.parse(l)) : [];
    const events = withAgent(recorded).map(({ _hold, ...e }, i) => schedFields({ ...e, seq: i }));
    const s = { take, profile, events: [], sockets: new Set(), liveCount: {}, kept: {}, keptStill: {} };
    for (const e of events) keep(s, e, take, profile, false); // recorded: `kept` as the engine wrote it, never invented
    s.events = events;
    streams.set(k, s);
  }
  return streams.get(k);
}
// A frame event carries `kept` (events.py): its index among the stage's kept frames in this run (from 0, at most
// KEEP_MAX; a new run starts over), and the engine keeps a copy of the latest frame as work/live/<stage>/<k>.jpg.
// Recorded events carry `kept` as the engine wrote it (`engine` false: nothing is invented). A simulated run plays
// the engine (`engine` true): it numbers its frames the same way. The picture of kept frame k is the still the latest
// frame showed at that event (FIXTURE-ONLY: the mock has a few stills per stage), recorded once, never computed
// from k.
const KEEP_MAX = 600;
function liveStills(take, profile, stage) {
  const dir = path.join(runDir(take, profile), 'mock', 'live', stage);
  return exists(dir) ? fs.readdirSync(dir).filter((x) => x.endsWith('.jpg')).sort((a, b) => parseInt(a) - parseInt(b)).map((x) => path.join(dir, x)) : [];
}
function keep(s, e, take, profile, engine) {
  if (e.type === 'run_start') {
    s.kept = {};
    s.keptStill = {};
  }
  if (e.type !== 'frame') return;
  e.captioned = true; // the recorded stills come from a finished render: captions are already burned in
  s.liveCount[e.stage] = (s.liveCount[e.stage] ?? -1) + 1;
  if (engine && e.kept === undefined && (s.kept[e.stage] ?? 0) < KEEP_MAX) e.kept = s.kept[e.stage] ?? 0;
  if (!Number.isInteger(e.kept)) return;
  s.kept[e.stage] = e.kept + 1;
  const stills = liveStills(take, profile, e.stage);
  if (stills.length) (s.keptStill[e.stage] ??= {})[e.kept] = stills[s.liveCount[e.stage] % stills.length];
}
function emit(s, e) {
  keep(s, e, s.take, s.profile, true);
  s.events.push(e);
  for (const ws of s.sockets) if (ws.readyState === 1) ws.send(JSON.stringify(e));
}

function simEvents(take, profile) {
  // A profile listed under mock.json "replay" replays another profile's recorded events (an interrupted older run).
  const from = readMock(take).replay?.[profile] ?? profile;
  const f = path.join(runDir(take, from), 'mock', 'sim-events.ndjson');
  const g = path.join(runDir(take, from), 'work', 'events.ndjson');
  const sample = path.join(runDir('sample-take', 'talking-head'), 'mock', 'sim-events.ndjson');
  const src = exists(f) ? f : exists(g) ? g : created.has(take) && exists(sample) ? sample : g;
  return exists(src) ? fs.readFileSync(src, 'utf8').trim().split('\n').filter(Boolean).map((l) => JSON.parse(l)) : [];
}

const AGENT = exists(path.join(HERE, 'fixtures', 'agent-events.json')) ? readJson(path.join(HERE, 'fixtures', 'agent-events.json')) : {};
// Fixture agent-mind events go in right after their stage starts, until the backend emits its own.
function withAgent(evs) {
  if (evs.some((e) => ['now', 'decided', 'considering'].includes(e.type))) return evs;
  return evs.flatMap((e) => (e.type === 'start' && Array.isArray(AGENT[e.stage]) ? [e, ...AGENT[e.stage].map((x) => ({ schema: e.schema, run: e.run, seq: e.seq, ...x, stage: e.stage, t: e.t }))] : [e]));
}

function startRun(take, profile, argvList, filter) {
  let evs = withAgent(simEvents(take, profile));
  if (!evs.length) return null;
  if (filter) {
    const start = evs.find((e) => e.type === 'run_start');
    const body = evs.filter((e) => e.stage && filter.includes(e.stage));
    const end = evs.find((e) => e.type === 'run_end');
    evs = [{ ...start, stages: filter }, ...body, end];
  }
  if (!filter && SCENARIO) {
    const cutStage = SCENARIO === 'failed' ? 'qa' : SCENARIO === 'hold' ? 'render' : SCENARIO === 'hold-cut' ? (cutSigned(take, profile) ? 'render' : 'picture') : null;
    if (cutStage) {
      const at = evs.findIndex((e) => e.stage === cutStage);
      const kept = at >= 0 ? evs.slice(0, at) : evs.filter((e) => e.type !== 'run_end');
      const base = kept.at(-1)?.t ?? evs[0]?.t ?? 0;
      if (SCENARIO === 'failed') {
        evs = [...kept,
          { type: 'start', stage: 'qa', layer: 'gate', index: Math.max(0, (evs[0]?.stages ?? []).indexOf('qa')), of: evs[0]?.stages?.length ?? 0, t: base + .1 },
          { type: 'gate', stage: 'qa', gate: 'master_exists', ok: true, warn_only: false, t: base + .2 },
          { type: 'gate', stage: 'qa', gate: 'video_stream', ok: true, warn_only: false, t: base + .3 },
          { type: 'gate', stage: 'qa', gate: 'bokeh_band_range', ok: false, warn_only: false, t: base + .4 },
          { type: 'gate', stage: 'qa', gate: 'no_os_chrome', ok: false, warn_only: false, t: base + .45 },
          { type: 'gate', stage: 'qa', gate: 'pause_floor', ok: false, warn_only: true, t: base + .5 },
          { type: 'error', stage: 'qa', kind: 'gate_failed', failed_checks: [
            { id: 'bokeh_band_range', sentence: 'The blur around the person looks uneven.', time: null, value: 0.04, limit: 0.02, fixable: true, profile_key: 'bokeh.strength', command: null },
            { id: 'no_os_chrome', sentence: 'The edges of a window are still visible at 0:23.', time: 23, value: 1, limit: 0, fixable: true, profile_key: 'screen.crop_chrome', command: null },
          ], message: "QA: The blur's edge band around the person is too wide or too narrow in places. (gates failed: bokeh_band_range, no_os_chrome; details: out/qa.json; nothing made from a failing master can be published)", fix: 'Lower bokeh.strength, or turn it off with bokeh.enabled = false.', t: base + .6 },
          { type: 'run_end', stage: null, ok: false, failed: 'qa', t: base + .7 },
        ];
      } else {
        evs = [...kept,
          { type: 'start', stage: cutStage, layer: 'derived', index: Math.max(0, (evs[0]?.stages ?? []).indexOf(cutStage)), of: evs[0]?.stages?.length ?? 0, t: base + .1 },
          { type: 'held', stage: cutStage, ...HELD, secs: 0, t: base + .2 },
          { type: 'run_end', stage: null, ok: false, failed: null, secs: 1, ...HELD, t: base + .3 },
        ];
      }
    }
  }
  evs = evs.map((event) => ({ schema: event.schema ?? 'rushes.event/1', ...event }));
  const id = `${new Date().toISOString().replace(/[-:]/g, '').slice(0, 15)}-${crypto.randomBytes(4).toString('hex')}`;
  const run = { run_id: id, state: 'running', take, profile, argv: argvList, pid: 40000 + runs.size, started: Date.now() / 1000, ended: null, exit_code: null, events_run: id, last_event: null, envelope: null, stderr_tail: '', _evs: evs, _i: 0, _timer: null, _t0: evs[0]?.t ?? 0 };
  runs.set(id, run);
  const s = stream(take, profile);
  s.events = [];
  s.liveCount = {};
  const step = () => {
    if (run.state !== 'running') return;
    const e = run._evs[run._i];
    if (!e) return finish(run, 'done', true);
    const { _hold, ...rest } = e;
    const out = schedFields({ ...rest, run: id, seq: run._i, t: Date.now() / 1000 });
    if (out.type === 'run_start') { out.take = take; out.profile = profile; }
    if (out.type === 'run_end' && filter) out.failed = null;
    if (out.type === 'held' && out.stage === 'render') passedCut.add(`${take}/${profile}`);
    if (out.waits_for && SCENARIO === 'hold-cut') out.group = signoffData(take, profile).groups.find((g) => g.state !== 'signed')?.group ?? out.group;
    emit(s, out);
    run.last_event = out;
    run._i++;
    const next = run._evs[run._i];
    if (!next) return finish(run, out.waits_for ? 'waiting' : 'done', out.ok !== false);
    // _hold (fixture agent events): seconds of wall time to stay on this event, so a choice can be seen and answered.
    const dt = typeof e._hold === 'number' ? e._hold : Math.max(0, Math.min(next.t - e.t, 3)) / SPEED;
    run._timer = setTimeout(step, dt * 1000);
  };
  run._step = step;
  setTimeout(step, 50);
  return run;
}
function finish(run, state, ok) {
  run.state = state;
  if (state === 'done') pastOf(run.take).video = new Set(pastView(run.take).changes.filter((c) => c.state === 'on').map((c) => c.op));
  run.ended = Date.now() / 1000;
  run.exit_code = ok ? 0 : 1;
  if (state === 'waiting') {
    const { waits_for, group } = run.last_event;
    run.envelope = { ...env('run', { waits_for, group }), ok: false };
    return;
  }
  run.envelope = env('run', { take: run.take, profile: run.profile }, ok ? null : err(state === 'cancelled' ? 'interrupted' : 'stage_failed', `run ${state}`, 'run it again'));
}
const view = (r) => Object.fromEntries(Object.entries(r).filter(([k]) => !k.startsWith('_')));

function defaultSignoff(take, profile) {
  const k = `${take}/${profile}`;
  if (!signoffs.has(k)) {
    const f = path.join(runDir(take, profile), 'mock', 'signoff.json');
    const groups = exists(f)
      ? readJson(f).groups
      : [
          ['cut', ['ingest', 'analyze', 'transcribe', 'retakes', 'plan', 'cut', 'scan']],
          ['look', ['picture', 'audio', 'matte', 'skin', 'bokeh', 'camoverlay']],
          ['package', ['graphics', 'captions']],
        ].map(([group, stages], i) => ({ group, stages, missing: [], state: 'unsigned', changed: [], drafts_changed: [], at: null, note: '', sample: '', can_sign: i === 0 }));
    signoffs.set(k, groups);
  }
  return signoffs.get(k);
}
// --scenario hold-cut: a run asks for the cut before the slow steps, so look and package cannot be signed before the next one
const passedCut = new Set();
const cutSigned = (take, profile) => defaultSignoff(take, profile)[0].state === 'signed';
function signoffData(take, profile, signed = null) {
  const groups = defaultSignoff(take, profile);
  if (SCENARIO === 'hold-cut') groups.slice(1).forEach((g) => (g.missing = passedCut.has(`${take}/${profile}`) ? [] : g.stages.slice(-1)));
  if (SCENARIO === 'hold' && !groups.some((group) => group.state === 'signed')) {
    Object.assign(groups.find((group) => group.group === 'cut'), { state: 'signed', at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), missing: [] });
  }
  groups.forEach((g, i) => (g.can_sign = !g.missing.length && groups.slice(0, i).every((x) => x.state === 'signed')));
  return { path: path.join(runDir(take, profile), 'signoff.json'), enforced: !!SCENARIO?.startsWith('hold'), signed, groups };
}

// ---------------------------------------------------------------- SCHED lanes (MOCK-ONLY until SCHED merges)
// serve passes `lane` / `waits_on` through as the engine writes them (events and state.json, `rushes status`); it
// adds none of its own. The engine fields come with SCHED (v03-sched); the lane ids and waits below are the mock's
// guess, for the UI to show.
const MOCK_LANES = { matte: 'worker-5080', skin: 'worker-5080', bokeh: 'worker-5080', render: 'local-vaapi', thumbnails: 'local-vaapi', shorts: 'local-vaapi' };
const MOCK_WAITS = { matte: ['analyze'], skin: ['matte'], bokeh: ['matte', 'worker-5080 busy'], camoverlay: ['bokeh'], render: ['captions', 'camoverlay'], qa: ['render'], package: ['render'], thumbnails: ['render'], shorts: ['render'] };
const MOCK_DEPS = {
  ingest: [], analyze: ['ingest'], transcribe: ['ingest'], retakes: ['transcribe'], plan: ['analyze', 'retakes'],
  cut: ['plan'], scan: ['ingest'], picture: ['cut', 'scan'], audio: ['cut'], matte: ['picture'], skin: ['picture'],
  bokeh: ['matte'], moves: ['picture'], camoverlay: ['matte'], graphics: ['cut'], captions: ['cut'], sfx: ['audio'],
  render: ['audio', 'bokeh', 'camoverlay', 'graphics', 'captions'], qa: ['render'], package: ['render'],
  thumbnails: ['render'], shorts: ['render'],
};
const laneOf = (stage) => MOCK_LANES[stage] ?? 'local-cpu';
const depsFor = (stages) => {
  const selected = new Set(stages);
  const ancestors = (stage, found = new Set()) => {
    for (const dep of MOCK_DEPS[stage] ?? []) if (!found.has(dep)) ancestors(dep, found.add(dep));
    return found;
  };
  return Object.fromEntries(stages.map((stage) => [stage, [...ancestors(stage)].filter((dep) => selected.has(dep)).sort()]));
};
function schedFields(e) {
  if (!SCHED) return e;
  if (e.type === 'run_start') return { ...e, mode: 'dag', deps: depsFor(e.stages) };
  if (e.type !== 'progress' || !e.stage) return e;
  return { ...e, lane: laneOf(e.stage), waits_on: [] };
}
function schedStatus(st) {
  if (!SCHED) return st;
  const stages = {};
  for (const [n, v] of Object.entries(st.stages ?? {})) stages[n] = { ...v, lane: laneOf(n), waits_on: MOCK_WAITS[n] ?? [] };
  return { ...st, stages, schedule: { mode: 'dag', deps: depsFor(Object.keys(stages)) } };
}
// ---------------------------------------------------------------- routes
const routes = [];
const route = (method, pattern, fn) => routes.push({ method, re: new RegExp(`^${pattern.replace(/\{(\w+)\}/g, '(?<$1>[^/]+)')}$`), fn });

// serve's _kept_frames: the frame events of the stage with `kept`, in the latest run, oldest first.
function keptFrames(take, profile, stage) {
  const s = stream(take, profile);
  const evs = s.events;
  const start = evs.findLastIndex((e) => e.type === 'run_start');
  // each only while its file is there (serve: work/live/<stage>/<k>.jpg; here the still recorded for it)
  return evs.slice(Math.max(0, start)).filter((e) => e.type === 'frame' && e.stage === stage && Number.isInteger(e.kept) && s.keptStill[stage]?.[e.kept]).map((e) => ({ k: e.kept, seq: e.seq, t_out: e.t_out ?? null, piece: e.piece ?? null, kind: e.kind }));
}
// Like serve: #22 frame history, the kept live frames of a stage, listed (envelope) and served by index.
route('GET', '/api/takes/{take}/frames', (req, res, p, url) => {
  if (!takeOk(res, p.take, prof(url))) return;
  if (!CAPS.frame_history) return fail(res, 501, 'serve frames', 'usage', 'frame history is not available yet (GUI2 ask)', 'use the live frame');
  const stage = url.searchParams.get('stage') ?? '';
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(stage)) return fail(res, 400, 'serve frames', 'usage', `stage ${JSON.stringify(stage)}`, '?stage=<a stage name>, e.g. matte');
  send(res, 200, env('serve frames', { stage, frames: keptFrames(p.take, prof(url), stage) }));
});
route('GET', '/media/{take}/{profile}/live/{stage}/{file}', (req, res, p) => {
  if (!takeOk(res, p.take, p.profile)) return;
  if (!CAPS.frame_history) return fail(res, 404, 'serve media', 'usage', 'no frame history', 'use the live frame');
  const m = /^(\d{1,6})\.jpg$/.exec(p.file);
  // like serve: exactly the frame kept as k in this run (its recorded still), else 404
  const still = m && keptFrames(p.take, p.profile, p.stage).some((f) => f.k === Number(m[1])) ? stream(p.take, p.profile).keptStill[p.stage][Number(m[1])] : null;
  if (!still) return fail(res, 404, 'serve media', 'usage', `not found: kept frame ${p.file.replace(/\.jpg$/, '')} of ${p.stage}`, 'list them with GET /api/takes/{take}/frames?stage=');
  sendFile(req, res, still, { 'Cache-Control': 'no-store' });
});

// First-run profile builder. The mock keeps saves in memory, but uses the real API's question and response shapes.
const mockProfiles = new Map();
const abouts = new Map(); // what the list says about a profile that came from somewhere else
const tried = new Map(); // take/profile -> the clip that stands for the draft of a shared style
route('GET', '/api/profiles/{profile}/explain', (req, res, p) => send(res, 200, env('profile explain', profileExplain(p.profile))));
route('GET', '/api/profile/questions', (req, res) => send(res, 200, env('profile questions', PROFILE_QUESTIONS)));
// Like a newer serve (capabilities.profile_keys and .profile_preview): a draft or a save may carry "set", reviewed
// keys written into the profile after the answers' own, and a profile that is not saved yet can be rendered on one
// sample piece at draft quality. `--no-profile-keys` and `--no-profile-preview`: a serve without them.
CAPS.profile_keys = !argv.includes('--no-profile-keys');
CAPS.profile_preview = !argv.includes('--no-profile-preview');
// the person's own beside the reviewed keys: how much their profile asks at first (rushes.profile_builder)
const LEVELS = ['', 'hands-off', 'guided', 'hands-on'];
function takeSet(b) {
  if (!b || typeof b !== 'object' || Array.isArray(b) || !('set' in b)) return { set: {}, rest: b, error: null };
  const { set, ...rest } = b;
  if (!CAPS.profile_keys) return { error: "unknown profile field 'set'" };
  if (!set || typeof set !== 'object' || Array.isArray(set)) return { error: 'set must be an object of profile keys' };
  for (const [key, value] of Object.entries(set)) {
    if (key === 'review.level' && !LEVELS.includes(value)) return { error: `${key} must be one of ${LEVELS.filter(Boolean).join(', ')}` };
    if (key === 'transcribe.language' && !['auto','en','es','pt','hi','ar','id','ru','ja','fr','ko','tr','zh','zh-Hans','zh-Hant','de','it'].includes(value)) return { error: 'Choose a supported spoken language.' };
    if (key === 'platforms' && (typeof value !== 'string' || !value.split(',').every(p => ['youtube', 'shorts', 'tiktok', 'reels', 'vimeo', 'linkedin'].includes(p)))) return { error: 'Choose a listed platform.' };
    if (key === 'qa.min_vmaf' && (typeof value !== 'number' || value < 90 || value > 100)) return { error: 'Choose a picture quality score from 90 to 100.' };
    if (key === 'package.tags' && (typeof value !== 'string' || value.length > 500)) return { error: 'Keep tags on one line of up to 500 characters.' };
    if (key === 'scan.on_hit' && !['fail', 'cut'].includes(value)) return { error: 'Stop the edit or cut the whole sentence.' };
    if (key === 'scan.ocr' && (value !== true || !CAPS.scan_ocr)) return { error: 'Screen reading needs RapidOCR on this computer.' };
    if (!['review.level', 'transcribe.language', 'platforms', 'qa.min_vmaf', 'scan.on_hit', 'scan.ocr'].includes(key) && !MOCK_SAFE_SET.has(key)) return { error: `'${key}' is not a key the studio may set` };
    if (!['string', 'number', 'boolean'].includes(typeof value)) return { error: `${key} must be text, a number, or true or false` };
  }
  return { set, rest, error: null };
}
/** The profile text with the set keys in their sections (a key the answers wrote is replaced). */
function withSet(toml, set) {
  const lines = toml.replace(/\n$/, '').split('\n');
  for (const [key, raw] of Object.entries(set)) {
    const list = ['platforms', 'package.tags'].includes(key);
    const value = list ? [...new Set(raw.split(',').map(part => part.trim()).filter(Boolean))] : raw;
    if (key === 'platforms') { lines.splice(lines.findIndex(l => l.startsWith('extends =')) + 1, 0, 'platforms = ' + JSON.stringify(value)); continue; }
    const dot = key.indexOf('.');
    const section = key.slice(0, dot);
    const name = key.slice(dot + 1);
    const line = `${name} = ${typeof value === 'string' || list ? JSON.stringify(value) : String(value)}`;
    const at = lines.indexOf(`[${section}]`);
    if (at < 0) { lines.push('', `[${section}]`, line); continue; }
    let end = at + 1;
    while (end < lines.length && lines[end] !== '' && !lines[end].startsWith('[')) end++;
    const had = lines.slice(at + 1, end).findIndex((l) => l.startsWith(`${name} =`));
    if (had >= 0) lines[at + 1 + had] = line; else lines.splice(end, 0, line);
  }
  return `${lines.join('\n')}\n`;
}
function draftOf(b) {
  const got = takeSet(b);
  if (got.error) return { error: got.error };
  const checked = validateDraftBody(got.rest);
  if (checked.error) return { error: checked.error };
  const draft = profileDraft(checked.answers);
  if (draft.toml && Object.keys(got.set).length) draft.toml = withSet(draft.toml, got.set);
  return { draft, set: got.set, answers: checked.answers, error: null };
}
route('POST', '/api/profile/draft', async (req, res) => {
  const b = await body(req);
  if (!b) return fail(res, 400, 'profile draft', 'usage', 'bad JSON', 'send a JSON body');
  const got = draftOf(b);
  if (got.error) return fail(res, 400, 'profile draft', 'usage', got.error, 'send an object of profile answers');
  send(res, 200, env('profile draft', got.draft));
});
route('POST', '/api/profile/save', async (req, res) => {
  const b = await body(req);
  if (!b) return fail(res, 400, 'profile save', 'usage', 'bad JSON', 'send a JSON body');
  const set = takeSet(b);
  if (set.error) return fail(res, 400, 'profile save', 'usage', set.error, 'send answers and overwrite only');
  const save = validateSaveBody(set.rest);
  if (save.error) return fail(res, 400, 'profile save', 'usage', save.error, 'send answers and overwrite only');
  const { answers } = save;
  const draft = profileDraft(answers);
  if (draft.errors.length) return fail(res, 400, 'profile save', 'usage', draft.errors[0], 'fix the taste answers and preview them again');
  const slug = profileSlug(answers.name);
  if (BUILT_IN.includes(slug)) return fail(res, 409, 'profile save', 'locked', `'${slug}' is a built-in taste`, 'save it under another name');
  if (mockProfiles.has(slug) && !save.overwrite) return fail(res, 409, 'profile save', 'locked', `Profile '${slug}' already exists`, 'send "overwrite": true to replace it');
  if (save.copyOf && profileChoices.get(save.copyOf)?.service === 'none') profileChoices.set(slug, { service: 'none', model: null });
  mockProfiles.set(slug, Object.keys(set.set).length ? withSet(draft.toml, set.set) : draft.toml);
  send(res, 200, env('profile save', { path: path.join(ROOT, '.config', 'rushes', 'profiles', `${slug}.toml`), name: slug }));
});
const BUILT_IN = PROFILE_QUESTIONS.find((q) => q.id === 'base_profile')?.choices ?? ['talking-head'];
const previews = new Map();
const PREVIEW_MS = 1500;
route('POST', '/api/profile/preview', async (req, res) => {
  if (!CAPS.profile_preview) return fail(res, 404, 'serve', 'usage', 'not found: /api/profile/preview', 'update rushes');
  const b = await body(req);
  if (!b) return fail(res, 400, 'profile preview', 'usage', 'bad JSON', 'send a JSON body');
  // {"profile": name}: a profile as it is saved; otherwise the answers (and set) of one that is not saved yet
  let stage = 'render';
  if (typeof b.profile === 'string') {
    if (!BUILT_IN.includes(b.profile) && !mockProfiles.has(b.profile)) return fail(res, 404, 'profile preview', 'missing', `no taste ${b.profile}`, 'choose a taste from the list');
    if (/^enabled = true$/m.test((mockProfiles.get(b.profile) ?? '').split('[bokeh]')[1]?.split('[')[0] ?? '')) stage = 'bokeh';
  } else {
    const got = draftOf(b);
    if (got.error || got.draft.errors.length) return fail(res, 400, 'profile preview', 'usage', got.error ?? got.draft.errors[0], 'fix the taste answers');
    if (got.set['bokeh.enabled'] === true) stage = 'bokeh';
  }
  const id = `pv-${previews.size + 1}`;
  previews.set(id, { started: Date.now(), stage });
  send(res, 200, env('profile preview', { id, expect_s: PREVIEW_MS / 1000 }));
});
route('GET', '/api/profile/preview/{id}', (req, res, p) => {
  const pv = previews.get(p.id);
  if (!CAPS.profile_preview || !pv) return fail(res, 404, 'profile preview', 'usage', `no preview ${p.id}`, 'ask for a new one');
  const progress = Math.min(1, (Date.now() - pv.started) / PREVIEW_MS);
  const done = progress >= 1;
  send(res, 200, env('profile preview', {
    id: p.id, state: done ? 'done' : 'rendering', progress, piece: 'Piece 3 of the sample take', seconds: done ? PREVIEW_MS / 1000 : null,
    picture: done ? { take: 'sample-take', profile: 'talking-head', stage: pv.stage, at: 0 } : null,
  }));
});

const SLOW_MS = Number(opt('--slow-upload', '0')); // so many ms for every piece that arrives
const MEDIA_RE = /\.(mp4|mov|mkv|webm|m4v|avi|mts|wav|flac|m4a|mp3|aac|ogg|opus)$/i;
const kindOf = (name) => (/\.(wav|flac|m4a|mp3|aac|ogg|opus)$/i.test(name) ? 'audio' : 'video');
const created = new Map();
const overlay = new Map();
function nameProblem(name) {
  if (typeof name !== 'string' || !SAFE.test(name) || name.length > 128) return 'use letters, digits, spaces, dots, dashes and underscores (at most 128)';
  if (/[. ]$/.test(name)) return 'a name cannot end with a dot or a space';
  if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9]) *(\.|$)/i.test(name) || ['profiles', 'example'].includes(name.toLowerCase())) return `${name} is reserved`;
  return '';
}
const takeExists = (take) => created.has(take) || (!EMPTY && exists(path.join(ROOT, take)));
function filesOf(take) {
  if (created.has(take)) return [...created.get(take).files.values()];
  const dir = path.join(ROOT, take); const mock = readMock(take);
  const disk = exists(dir) ? fs.readdirSync(dir).filter((f) => MEDIA_RE.test(f)).map((f) => { const st = fs.statSync(path.join(dir, f)); return { name: f, size: st.size, mtime: st.mtimeMs / 1000, kind: kindOf(f) }; }) : [];
  const listed = (mock.sources ?? []).map((source) => ({ name: source.file, size: source.size ?? 734003200, mtime: 1765000000, kind: kindOf(source.file) }));
  const master = !disk.length && !listed.length && mock.master ? [{ name: path.basename(mock.master), size: 922378, mtime: 1765000000, kind: 'video' }] : [];
  return [...disk, ...listed, ...master, ...(overlay.get(take) ?? [])];
}
const baseProfiles = PROFILE_QUESTIONS.find((q) => q.id === 'base_profile')?.choices ?? ['talking-head'];
route('GET', '/api/profiles', (req, res) => {
  const descriptions = {
    'talking-head': 'One person to camera with clean cuts and captions.',
    'screen-tutorial': 'Screen recording, voice and optional camera.',
    'podcast-2cam': 'Two people talking: the wide camera for the whole video, the sound of a separate recorder if there is one, the pauses of a real conversation',
    vlog: 'Tightens a personal, camera-led story.',
    gameplay: 'A recorded game with your voice: silent stretches taken out, captions, and your camera in a corner if you filmed it',
    'short-vertical': 'Creates a vertical edit for short-form video.',
  };
  const facts = (name) => (new URL(req.url, 'http://x').searchParams.get('facts') === '1' ? { facts: { 'render.width': name === 'short-vertical' ? 1080 : 1920, 'render.height': name === 'short-vertical' ? 1920 : 1080, 'picture.fit': /screen|gameplay/.test(name) ? 'pad' : 'crop', 'captions.max_chars': name === 'short-vertical' ? 18 : 32, 'captions.size': name === 'short-vertical' ? 0.056 : 0.078, 'captions.position': name === 'short-vertical' ? 0.708 : 0.879, 'captions.style': name === 'short-vertical' ? 'highlight' : 'clean', 'cut.max_pause': { gameplay: 0.4, 'short-vertical': 0.45, vlog: 0.6 }[name] ?? 0.9 } } : {});
  send(res, 200, env('profile list', [...baseProfiles.map((name) => ({ name, description: descriptions[name] ?? '', ...facts(name) })), ...[...mockProfiles.keys()].map((name) => ({ name, description: abouts.get(name) ?? 'Saved profile' }))]));
});
const setupDefaults = {};
const setupStart = () => ({
  ...(setupDefaults.profile ? { style: setupDefaults.profile } : {}),
  ...(setupDefaults.subtitles ? { subtitles: setupDefaults.subtitles } : {}),
});
function freeName(name, self) {
  const used = new Set([...created].filter(([take]) => take !== self).flatMap(([take, c]) => [take, c.start?.name ?? take]).map((n) => n.toLowerCase()));
  let shown = name;
  for (let n = 2; used.has(shown.toLowerCase()); n++) shown = `${name} ${n}`;
  return shown;
}
route('POST', '/api/takes', async (req, res) => {
  if (NO_NEW) return fail(res, 405, 'serve', 'usage', 'not found', 'update the server to create projects in Studio');
  const b = await body(req); if (!b) return fail(res, 400, 'serve take new', 'usage', 'bad JSON', 'send a JSON body');
  if (typeof b.file === 'string') { // like serve: a new project called after a recording, always one of its own
    if (!CAPS.start) return fail(res, 400, 'serve take new', 'usage', "unknown field 'file'", '');
    const called = b.file.replace(/\.[^.]*$/, '').trim(); const plain = called.normalize('NFKD').replace(/[^A-Za-z0-9._ -]+/g, ' ').replace(/\s+/g, ' ').replace(/^[ ._-]+|[ ._]+$/g, '') || `Video ${new Date().toISOString().slice(0, 10)}`;
    let n = 1; while (takeExists(n === 1 ? plain : `${plain} ${n}`)) n++;
    const take = n === 1 ? plain : `${plain} ${n}`; const name = freeName(called || plain, take);
    created.set(take, { files: new Map(), start: { name, named: 'file', fresh: true, ...setupStart() }, at: Date.now() / 1000 });
    return send(res, 201, env('serve take new', { take, path: path.join(SHOWN, take), created: true, name }));
  }
  const bad = nameProblem(b.name); if (bad) return fail(res, 400, 'serve take new', 'usage', `take name ${JSON.stringify(b.name)}: ${bad}`, 'pick a simple folder name');
  if (takeExists(b.name)) { if (b.exist_ok === true) return send(res, 200, env('serve take new', { take: b.name, path: path.join(SHOWN, b.name), created: false })); return fail(res, 409, 'serve take new', 'locked', `a folder called ${b.name} already exists`, 'pick another name or use the existing folder'); }
  created.set(b.name, { ...(CAPS.first_setup ? { start: { ...setupStart() } } : {}), files: new Map() }); send(res, 201, env('serve take new', { take: b.name, path: path.join(SHOWN, b.name), created: true }));
});
route('POST', '/api/takes/example', async (req, res) => {
  if (!CAPS.example) return fail(res, 501, 'serve example', 'usage', 'the bundled example is not available', 'add a project folder');
  const action = (await body(req))?.interview;
  if (action === 'progress') return send(res, 200, env('serve example', { done: 0, total: 0 }));
  if (action === 'cancel') return send(res, 200, env('serve example', { cancelled: true }));
  if (EMPTY && !created.has('sample-take')) created.set('sample-take', { ...(CAPS.first_setup ? { start: { fresh: true, ...setupStart() } } : {}), files: new Map([['take.mp4', { name: 'take.mp4', size: 922378, mtime: Date.now() / 1000, kind: 'video' }]]) });
  send(res, created.has('sample-take') ? 201 : 200, env('serve example', { take: 'sample-take', path: path.join(SHOWN, 'sample-take'), created: created.has('sample-take'), ...(action === 'start' ? { fallback: true } : {}) }));
});
route('GET', '/api/takes/{take}/files', (req, res, p) => {
  if (NO_NEW) return fail(res, 404, 'serve', 'usage', 'not found', 'update the server');
  if (!takeOk(res, p.take)) return; send(res, 200, env('serve take files', { take: p.take, path: path.join(SHOWN, p.take), files: filesOf(p.take).sort((a, b) => a.name.localeCompare(b.name)), other: 0 }));
});
// What the start page shows of a project, and the speech model: `--speech missing|offline` (default: it is here).
const starts = new Map(); // of projects that were not begun here
const startOf = (take) => { const c = created.get(take); if (c) return (c.start ??= { name: take, named: 'folder' }); if (!starts.has(take)) starts.set(take, { name: take, named: 'folder' }); return starts.get(take); };
const startView = (take) => ({ take, name: take, named: 'folder', style: null, shape: null, length: null, about: '', likely: [], ...startOf(take) });
route('GET', '/api/takes/{take}/start', (req, res, p) => { if (!CAPS.start) return fail(res, 404, 'serve', 'usage', 'not found', ''); if (takeOk(res, p.take)) send(res, 200, env('serve start', startView(p.take))); });
route('POST', '/api/takes/{take}/start', async (req, res, p) => {
  const b = await body(req); if (!CAPS.start) return fail(res, 404, 'serve', 'usage', 'not found', ''); if (!takeOk(res, p.take)) return;
  const odd = Object.keys(b ?? {}).find((k) => !['name', 'style', 'shape', 'length', 'about', 'likely', 'subtitles'].includes(k)); if (!b || odd) return fail(res, 400, 'serve start', 'usage', `unknown field ${odd}`, '');
  const old = startOf(p.take); const picked = (b.likely ?? []).filter((k) => old[k] != null && !(old.likely ?? []).includes(k)); // picked on another page: it stays
  for (const k of picked) delete b[k]; if (b.likely) b.likely = b.likely.filter((k) => !picked.includes(k));
  if (b.name) b.name = freeName(b.name, p.take);
  Object.assign(startOf(p.take), { likely: (startOf(p.take).likely ?? []).filter((k) => !(k in b)) }, b, b.name ? { named: 'person' } : {}); send(res, 200, env('serve start', startView(p.take)));
});
route('POST', '/api/takes/{take}/discard', (req, res, p) => {
  if (!takeOk(res, p.take)) return; if (!created.has(p.take) || created.get(p.take).files.size) return fail(res, 400, 'serve start', 'usage', `${p.take} has files in it, so it stays.`, 'Remove it from the list instead: your files are kept.');
  created.delete(p.take); send(res, 200, env('serve start', { take: p.take, removed: true }));
});
const speech = { state: { missing: 'missing', offline: 'missing' }[opt('--speech', '')] ?? 'ready', since: 0, offline: opt('--speech', '') === 'offline' };
const SPEECH = 486_000_000, SPEECH_MS = 4000;
function speechView() {
  const base = { state: speech.state, name: 'English speech model', size: speech.state === 'ready' ? null : SPEECH, tools: '', transcript: speech.own ?? '' };
  if (speech.state !== 'downloading') return speech.state === 'failed' ? { ...base, message: 'Your footage is safe, but Rushes could not download the speech model, so check your internet connection.', reason: 'network' } : base;
  const share = ((speech.held || Date.now()) - speech.since) / SPEECH_MS;
  if (speech.offline && share > 0.05) { speech.state = 'failed'; return speechView(); }
  if (share >= 1) { speech.state = 'ready'; return speechView(); }
  return { ...base, paused: !!speech.held, done: Math.round(SPEECH * share), total: SPEECH, left: Math.round((1 - share) * 160) };
}
route('GET', '/api/speech', (req, res) => (CAPS.start ? send(res, 200, env('serve speech', speechView())) : fail(res, 404, 'serve', 'usage', 'not found', '')));
route('POST', '/api/speech', async (req, res) => {
  const b = (await body(req)) ?? {};
  if (b.stop && speech.state === 'downloading') { speech.state = 'missing'; speech.held = 0; }
  else if ('pause' in b && speech.state === 'downloading') {
    if (b.pause) speech.held = Date.now();
    else if (speech.held) { speech.since += Date.now() - speech.held; speech.held = 0; }
  }
  else if (!b.stop && ['missing', 'failed'].includes(speech.state)) { speech.state = 'downloading'; speech.since = Date.now(); }
  send(res, 200, env('serve speech', speechView()));
});
// `--board`: a storyboard that is made when somebody asks for one: first the speech model, then the example of the tests.
const BOARD = argv.includes('--board'); if (BOARD) Object.assign(CAPS, { storyboard: true, storyboard_approval: true });
const boards = new Map(); const BOARD_MS = 900;
const boardData = BOARD ? JSON.parse(fs.readFileSync(path.join(REPO, 'tests', 'data', 'storyboard-edits.json'), 'utf8')) : null;
function boardView(take) {
  const b = boards.get(take); const brief = startOf(take).about ? { brief: startOf(take).about } : {};
  if (!b) return { state: 'none', stamp: '', making: null, ...brief };
  const making = { state: 'running', step: 'files', started: b.at / 1000, files: b.waits ? [] : filesOf(take).map((f) => ({ name: f.name, kind: f.kind, duration: 51, words: null, pictures: false })), improved: 0, problems: [], error: '' };
  if (b.waits) {
    const v = speechView();
    if (v.state === 'failed' || v.state === 'missing') return { state: 'none', stamp: '', making: { ...making, state: 'failed', step: 'speech-model', error: v.message ?? '', needs: 'speech-model' }, ...brief };
    if (v.state === 'downloading') return { state: 'none', stamp: '', making: { ...making, step: 'speech-model', waits: v }, ...brief };
    b.waits = false; b.at = Date.now();
  }
  if (Date.now() - b.at < BOARD_MS) return { state: 'none', stamp: '', making, ...brief };
  const start = { ...(startOf(take).about ? { brief: startOf(take).about } : {}) };
  const frame = startOf(take).shape === 'upright' ? { width: 1080, height: 1920 } : { width: 1920, height: 1080 };
  const file = (key) => ({ key, kind: 'video', duration: 25, width: 1920, height: 1080, fps: 30, voice: true, light: [true] });
  return { state: 'ready', stamp: `s${b.at}`, making: { ...making, state: 'done', step: 'done' }, rev: 'aaaaaaaa', newest: 'aaaaaaaa', board: boardData.board, words: boardData.words, captions: boardData.captions, frame, files: { 'harbour.mov': file('h'), 'low-water.mp4': file('l') }, pictures: [], offers: [], log: { start, operations: [] }, approval: { state: 'none', seen: '00000000', at: null, by: null, changes: [] } };
}
if (BOARD) {
  route('GET', '/api/takes/{take}/storyboard', (req, res, p) => { if (takeOk(res, p.take)) send(res, 200, env('storyboard show', boardView(p.take))); });
  route('POST', '/api/takes/{take}/storyboard/make', async (req, res, p) => {
    const b = (await body(req)) ?? {}; if (!takeOk(res, p.take)) return;
    if (b.stop) { boards.delete(p.take); if (speech.state === 'downloading') speech.state = 'missing'; return send(res, 200, env('storyboard make', { making: null })); }
    if (!b.silent && ['missing', 'failed'].includes(speech.state)) { speech.state = 'downloading'; speech.since = Date.now(); }
    boards.set(p.take, { profile: b.profile, at: Date.now(), waits: !b.silent && speech.state !== 'ready' });
    send(res, 202, env('storyboard make', { making: boardView(p.take).making }));
  });
}
Object.assign(CAPS, { thread: true, versions: !NO_OUTPUTS, edits: !NO_OUTPUTS, doctor: true, upload_resume: CAPS.upload });
const partials = new Map(), sentAs = new Map(); // by take, name and which file of that name it is
const markOf = (req) => new URL(req.url, 'http://x').searchParams.get('mark') ?? '';
route('GET', '/api/takes/{take}/upload/{name}', (req, res, { take, name }) => {
  if (!CAPS.upload) return fail(res, 404, 'serve', 'usage', 'not found', 'copy footage into the folder');
  if (!takeOk(res, take)) return;
  const done = filesOf(take).some((file) => file.name === name);
  const mark = markOf(req);
  send(res, 200, env('serve upload', { take, file: name, offset: partials.get(`${take}/${name}~${mark}`) ?? 0, done, ...(mark ? { there: filesOf(take).find((file) => sentAs.get(`${take}/${file.name}`) === mark)?.name ?? '' } : {}) }));
});
route('PUT', '/api/takes/{take}/upload/{name}', async (req, res, p) => {
  if (!CAPS.upload) return fail(res, 404, 'serve', 'usage', 'not found', 'copy footage into the folder');
  if (!takeOk(res, p.take)) return; if (/^transcript\.(srt|vtt)$/.test(p.name)) { for await (const _ of req); speech.state = 'ready'; speech.own = p.name; return send(res, 201, env('serve upload', { take: p.take, file: p.name, size: 1 })); }
  if (nameProblem(p.name) || !MEDIA_RE.test(p.name)) return fail(res, 400, 'serve upload', 'usage', `file name ${JSON.stringify(p.name)}`, 'upload a video or audio file');
  let size = 0; for await (const chunk of req) { size += chunk.length; if (SLOW_MS) await new Promise((go) => setTimeout(go, SLOW_MS)); }
  if (filesOf(p.take).some((f) => f.name === p.name)) return fail(res, 409, 'serve upload', 'locked', 'file exists', 'rename the file');
  const key = `${p.take}/${p.name}~${markOf(req)}`;
  const range = req.headers['content-range'];
  if (range) {
    const match = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(range);
    if (!match) return fail(res, 400, 'serve upload', 'usage', 'bad range', 'send bytes first-last/total');
    const [first, last, total] = match.slice(1).map(Number);
    if (last >= total || last - first + 1 !== size) return fail(res, 400, 'serve upload', 'usage', 'wrong size', 'check range');
    if (first !== (partials.get(key) ?? 0)) return fail(res, 416, 'serve upload', 'usage', 'wrong offset', 'check upload status');
    if (last + 1 < total) {
      partials.set(key, last + 1);
      return send(res, 202, env('serve upload', { take: p.take, file: p.name, offset: last + 1, size: total }));
    }
    size = total;
  }
  partials.delete(key); sentAs.set(`${p.take}/${p.name}`, markOf(req));
  const file = { name: p.name, mark: markOf(req), size, mtime: Date.now() / 1000, kind: kindOf(p.name) };
  if (created.has(p.take)) created.get(p.take).files.set(p.name, file); else overlay.set(p.take, [...(overlay.get(p.take) ?? []), file]);
  send(res, 201, env('serve upload', { take: p.take, file: p.name, size }));
});
// Footage the server fetches itself (capabilities.imports): `--imports google,dropbox` names the places, `--imports ""` has
// none switched on. `rushes serve` has no such thing. The start page stands in for the place's own window.
const IMPORTS = argv.includes('--imports') ? opt('--imports', '').split(',').filter(Boolean) : null;
CAPS.imports = IMPORTS !== null;
const importFiles = []; // newest first
// `--here`: a recording that arrived before there was a project for it.
const importHere = argv.includes('--here') ? [{ id: 'up1', name: 'garden walk.mp4', bytes: 8_801_252, until: Math.floor(Date.now() / 1000) + 80_000 }] : [];
const IMPORTABLE = {
  'interview.mp4': { bytes: 36_912_209, takes: 1500 }, 'long talk.mov': { bytes: 734_003_200, takes: 600_000 },
  'view only.mp4': { refused: "The owner of this file doesn't allow downloading it. Ask them to allow it, or for a copy of your own." },
};
/** The file as it is now: it waits a moment, moves at a steady pace, and is footage of the project once it is whole. */
function importNow(f) {
  const { bytes, takes, refused } = IMPORTABLE[f.name]; const ms = Date.now() - f.at;
  const base = { id: f.id, source: f.source, project: f.take, name: f.name, bytes: bytes ?? null, moved: 0, retrying: false, message: null };
  if (ms < 400) return { ...base, name: null, bytes: null, state: 'waiting' };
  if (refused) return { ...base, state: 'failed', message: refused };
  if (ms < 400 + takes) return { ...base, state: 'moving', moved: Math.max(1, Math.floor((bytes * (ms - 400)) / takes)) };
  if (!f.kept) { f.kept = true; const file = { name: f.name, size: bytes, mtime: Date.now() / 1000, kind: kindOf(f.name) }; if (created.has(f.take)) created.get(f.take).files.set(f.name, file); else overlay.set(f.take, [...(overlay.get(f.take) ?? []), file]); }
  return { ...base, state: 'done', moved: bytes };
}
route('GET', '/api/imports', (req, res) => {
  if (!IMPORTS) return fail(res, 404, 'serve', 'usage', 'not found', 'this server imports nothing');
  const take = new URL(req.url, 'http://x').searchParams.get('take');
  send(res, 200, env('serve imports', { sources: IMPORTS, files: importFiles.filter((f) => f.take === take).map(importNow), here: importHere }));
});
route('POST', '/api/imports', async (req, res) => {
  const b = (await body(req)) ?? {}; if (!IMPORTS || !takeOk(res, b.take)) return;
  const at = importHere.findIndex((f) => f.id === b.id); if (at < 0) return fail(res, 404, 'serve', 'usage', 'That recording is no longer here, or another project uses it.', '');
  const [f] = importHere.splice(at, 1); const file = { name: f.name, size: f.bytes, mtime: Date.now() / 1000, kind: kindOf(f.name) };
  if (created.has(b.take)) created.get(b.take).files.set(f.name, file); else overlay.set(b.take, [...(overlay.get(b.take) ?? []), file]);
  send(res, 200, env('serve imports', {}));
});
route('DELETE', '/api/imports/{id}', (req, res, { id }) => {
  const at = importFiles.findIndex((f) => f.id === id); if (at >= 0) importFiles.splice(at, 1);
  send(res, 200, env('serve imports', {}));
});
route('GET', '/api/imports/start/told.js', (req, res) => { res.writeHead(200, { 'Content-Type': 'text/javascript' }); res.end("new BroadcastChannel('rushes-import').postMessage({ r: 'ok' });"); });
route('GET', '/api/imports/start/{place}', (req, res, { place }) => {
  if (!IMPORTS?.includes(place)) return fail(res, 404, 'serve', 'usage', 'not found', 'this server imports nothing');
  const q = new URL(req.url, 'http://x').searchParams; const take = q.get('take'); const pick = q.get('pick');
  if (!takeOk(res, take)) return;
  if (pick in IMPORTABLE) importFiles.unshift({ id: `im${crypto.randomBytes(4).toString('hex')}`, source: place, take, name: pick, at: Date.now() });
  q.delete('pick'); res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
  res.end(`<!doctype html><title>Choose a file</title><h1>${pick ? 'You can close this window' : 'Choose a file'}</h1>${pick ? '<script src="told.js"></script>' : Object.keys(IMPORTABLE).map((n) => `<p><a href="?${new URLSearchParams([...q, ['pick', n]]).toString().replace(/&/g, '&amp;')}">${n}</a></p>`).join('')}`);
});
route('POST', '/__mock/drop', async (req, res) => {
  const b = (await body(req)) ?? {}; if (!created.has(b.take)) return fail(res, 404, 'mock', 'usage', 'no such created take', 'create it first');
  created.get(b.take).files.set(b.name, { name: b.name, size: b.size ?? 1000, mtime: Date.now() / 1000, kind: kindOf(b.name) }); send(res, 200, env('mock drop', { ok: true }));
});
route('GET', '/media/{take}/source/{name}/poster.jpg', (req, res, p) => {
  if (!CAPS.source_media || !takeOk(res, p.take)) return; const still = path.join(HERE, 'fixtures', 'root', 'sample-take', '_rushes', 'talking-head', 'mock', 'live', 'render', '0.jpg');
  if (p.take !== 'sample-take' || !exists(still)) return fail(res, 404, 'serve media', 'usage', 'no poster', 'needs a video source'); sendFile(req, res, still, { 'Cache-Control': 'no-store' });
});
route('GET', '/media/{take}/source/{name}', (req, res, p) => {
  if (!CAPS.source_media || !takeOk(res, p.take)) return;
  const file = path.join(REPO, 'examples', 'sample-take', 'take.mp4');
  if (p.take !== 'sample-take' || p.name !== 'take.mp4' || !exists(file)) return fail(res, 404, 'serve media', 'usage', `no source ${p.name}`, 'use a source file from the take');
  sendFile(req, res, file, { 'Cache-Control': 'no-store' });
});

route('GET', '/api/contract', (req, res) => {
  const loop = ['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress);
  send(res, 200, env('contract', { rushes_json: 1, serve: { capabilities: { ...CAPS, open_folder: CAPS.open_folder && loop } }, commands: {} }));
});
route('GET', '/api/takes', (req, res) => send(res, 200, env('serve takes', listTakes())));

// Like serve: the AI services screen (GET /api/ai, POST /api/ai/test). One of each state, with stand-in agent programs
// and a pretend local server; the test answers from here and sends nothing anywhere. `--no-ai-services`: an older serve.
CAPS.copilot = CAPS.feedback;
CAPS.ai_services = !argv.includes('--no-ai-services');
const agent = (id, o) => ({ id, command: id, installed: true, version: '1.0.0', problem: null, login: 'unknown', adapter: false, sends: 'text and frames', ...o });
let aiChoice = { service: argv.includes('--no-service') ? 'none' : 'local', model: null }; // what POST /api/ai/choose last wrote
let aiJobs = { mode: '', frames: false, services: [], pins: {} };
const profileChoices = new Map(); // a profile's own choice, as POST /api/ai/choose with "profile" saves it
const AI_JOBS = [
  ['plan', 'Content plan', false, true], ['retakes', 'Best takes'], ['package', 'Titles and description'], ['shorts', 'Shorts picks'],
  ['copilot', 'Edit brief and direction', false, true], ['critic', 'Co-pilot draft critic', false, true],
  ['ideas', 'Cards and B-roll ideas'], ['concept', 'Thumbnail concepts', false, true], ['judge', 'Thumbnail judging', true, true], ['review', 'Draft review', true, true],
];
function aiServices(profile) {
  const choice = profileChoices.get(profile) ?? aiChoice;
  const own = profileChoices.has(profile);
  const on = (id) => choice.service === id;
  return {
    profile, provider: on('local') ? 'auto' : choice.service, own, here: own, can_choose: mockProfiles.has(profile),
    none: { sends: 'nothing', in_use: on('none') },
    local: { url: 'http://127.0.0.1:11434/v1', model: 'demo-model', why: 'local endpoint answered at http://127.0.0.1:11434/v1', sends: 'text', in_use: on('local') && !argv.includes('--no-local-server') },
    providers: [
      { id: 'anthropic', label: 'Anthropic API', sends: 'text', key_env: 'ANTHROPIC_API_KEY', key_set: false, installed: false, install: 'pip install "rushes[llm-anthropic]"', model: null, in_use: false },
      { id: 'openai', label: 'OpenAI API', sends: 'text', key_env: 'OPENAI_API_KEY', key_set: true, installed: true, install: null, model: on('openai') ? choice.model : null, in_use: on('openai') },
    ],
    agents: [
      agent('demo-agent', { login: 'signed-in', adapter: true }),
      agent('other-agent', { login: 'signed-out' }),
      agent('broken-agent', { version: null, problem: '`--version` exited with code 3' }),
      agent('absent-agent', { installed: false, version: null }),
    ],
    agent_terms_issue: 589,
    routing: {
      ...aiJobs, available: ['local', 'cli:claude-code', 'cli:codex'],
      jobs: AI_JOBS.map(([id, label, frames = false, hard = false]) => ({ id, label, hard, sends: frames ? ['text', 'frames'] : ['text'], default: id === 'review' ? 'off' : 'auto', services: frames ? ['local'] : ['local', 'cli:claude-code', 'cli:codex'] })),
    },
  };
}
route('GET', '/api/ai', (req, res, p, url) => {
  if (!CAPS.ai_services) return fail(res, 404, 'serve', 'usage', 'not found: /api/ai', 'update rushes');
  if (url.searchParams.get('job') === 'copilot') {
    const copilot = aiChoice.service !== 'none' && aiJobs.pins.copilot !== 'off';
    return send(res, 200, env('serve ai', { copilot }));
  }
  send(res, 200, env('serve ai', aiServices(url.searchParams.get('profile') || 'talking-head')));
});
route('POST', '/api/ai/test', async (req, res) => {
  const b = await body(req);
  const ids = ['local', 'anthropic', 'openai'];
  if (!b || !ids.includes(b.service) || Object.keys(b).some((k) => !['service', 'profile'].includes(k))) return fail(res, 400, 'serve ai test', 'usage', `service ${JSON.stringify(b?.service)}`, `"service": one of ${ids.join(', ')}`);
  const profile = b.profile || 'talking-head';
  const out = b.service === 'local'
    ? { ok: true, sent: true, message: 'answered in 0.4 s', reply: 'ready' }
    : b.service === 'openai'
      ? { ok: false, sent: false, message: 'no model to ask: set llm.provider = "openai" and llm.model in the profile' }
      : { ok: false, sent: false, message: 'ANTHROPIC_API_KEY is not set' };
  send(res, 200, env('serve ai test', { service: b.service, profile, ...out }));
});
route('POST', '/api/ai/choose', async (req, res) => {
  const b = await body(req);
  if (b?.service === 'jobs') {
    const j = b.jobs;
    if (!j || Object.keys(j).sort().join() !== 'frames,mode,pins,services') return fail(res, 400, 'serve ai choose', 'usage', 'Invalid job choices', 'Choose a routing mode, allowed services, frame permission and compatible job preferences.');
    aiJobs = j;
    return send(res, 200, env('serve ai choose', { service: 'jobs' }));
  }
  if (b && 'profile' in b) {
    if (!mockProfiles.has(b.profile)) return fail(res, 400, 'serve ai choose', 'usage', `${b.profile} comes with Rushes, so it holds no choice of its own`, 'duplicate it, save the copy, then choose');
    if (b.service === 'inherit') { profileChoices.delete(b.profile); return send(res, 200, env('serve ai choose', { service: 'inherit', profile: b.profile, off_too: [] })); }
  }
  if (!b || !['none', 'local', 'openai', 'cli:demo-agent'].includes(b.service)) return fail(res, 400, 'serve ai choose', 'usage', `service ${JSON.stringify(b?.service)}`, 'none, local or openai');
  if (b.service === 'openai' && !b.model) return fail(res, 400, 'serve ai choose', 'usage', 'OpenAI API needs a model name', 'send the model you want to use');
  if ('profile' in b) {
    profileChoices.set(b.profile, { service: b.service, model: b.model ?? null });
    return send(res, 200, env('serve ai choose', { service: b.service, profile: b.profile, off_too: [] }));
  }
  aiChoice = { service: b.service, model: b.model ?? null };
  aiJobs = { mode: '', frames: false, services: [], pins: {} };
  send(res, 200, env('serve ai choose', { service: b.service }));
});

// Like serve: the first run and the hardware settings. One GPU Rushes uses, one it does not, a worker and a program
// using GPU memory; in memory only. `--no-setup`: an older serve. `--empty` starts with the first run not done.
CAPS.setup = !argv.includes('--no-setup');
CAPS.local_models = CAPS.setup && !argv.includes('--no-local-models');
let setupDone = !EMPTY;
const hardware = {
  name: 'Editing desk',
  gpus: [
    { id: 'nvidia-0', name: 'Example GPU 16', kind: 'GPU', builtin: false, memory_gb: 16, backend: 'cuda', usable: true, does: 'models_and_export', does_text: 'Runs models and exports video', why: '' },
    { id: 'intel-0', name: 'Built-in graphics', kind: 'Built-in graphics', builtin: true, memory_gb: null, backend: null, usable: false, does: 'none', does_text: 'Not used', why: 'Rushes runs models on one GPU at a time and uses Example GPU 16. Video export runs on Example GPU 16.' },
  ],
  gpu: { available: true, chosen: true, missing: null },
  cpu: { cores: 16, name: 'Example CPU 16', does_text: 'Always used' },
  worker: { address: 'http://gpu-box.example:8477', name: 'Example GPU 24', machine: 'Example GPU 24', memory_gb: 24, state: 'ok', why: '', chosen: true },
  reserve: 'run',
  reserved: { studio: false, run: null },
  programs: { known: true, big: [{ pid: 4242, name: 'example-game', mib: 4300 }] },
};
const setupRoute = (method, where, command, answer) => route(method, where, async (req, res) => {
  if (!CAPS.setup) return fail(res, 404, 'serve', 'usage', `not found: ${where}`, 'update rushes');
  const b = method === 'POST' ? await body(req) : {};
  if (!b) return fail(res, 400, command, 'usage', 'bad JSON', 'send a JSON body');
  send(res, 200, env(command, answer(b)));
});
Object.assign(MIME, { '.webm': 'video/webm', '.webp': 'image/webp' });
route('GET', '/api/plugins/samples/{name}', (req, res, { name }) => {
  if (!/^(cinetic|bloodshot|hyperframes)\.(webp|webm)$/.test(name)) return fail(res, 404, 'serve plugins', 'usage', 'Missing sample.', '');
  sendFile(req, res, path.join(REPO, 'src', 'rushes', 'data', 'plugin-samples', name));
});
CAPS.first_setup = CAPS.setup && argv.includes('--first-setup');
if (!CAPS.first_setup) {
  setupRoute('GET', '/api/setup', 'serve setup', () => ({ done: setupDone, first: !setupDone && !listTakes().length }));
  setupRoute('POST', '/api/setup', 'serve setup', () => ({ done: (setupDone = true) }));
} else {
  CAPS.scan_ocr = argv.includes('--ocr');
  CAPS.scan_gitleaks = argv.includes('--gitleaks');
  const journal = { version: 1, revision: 0, step: 'language', done: setupDone, owner: true, dismissed: false, choices: {}, defaults: setupDefaults, writer: null };
  // Serve the reviewed examples offline. Successful installations only change this in-memory inventory.
  const plugins = [
    ['Cinetic', 'Animate your title between waves of light.', '3.0.0', 'MIT', 50000000],
    ['HyperFrames', 'Time your words to speech over a moonlit landscape.', '0.10.63', 'Apache-2.0', 250000000],
    ['Bloodshot', 'Add a 3D planet with orbiting rings and satellites.', '0.1.0', 'MIT', 706661],
  ].map(([name, description, version, licence, download_bytes]) => ({
    id: 'graphics/' + name.toLowerCase(), name, description, version, licence, download_bytes, sample: true,
    installable: true, state: 'install', reason: '', systems: [], mem_gb: 0, temp_bytes: 0, installed_estimate_bytes: download_bytes,
    dependencies: [], shared: [], projects: [], busy: false, ready: false,
    setup_eligible: true, setup_suggested: true, setup_disk: 1, setup_available_bytes: 80e9, setup_reason: '',
  }));
  setupRoute('GET', '/api/plugins', 'serve plugins', () => ({ owner: true, plugins }));
  setupRoute('POST', '/api/plugins', 'serve plugins', ({ id, action }) => {
    const plugin = plugins.find(p => p.id === id);
    const ok = plugin?.installable && action === 'install';
    if (ok) Object.assign(plugin, { ready: true, installable: false, state: 'ready', download_bytes: 0 });
    return { run_id: crypto.randomUUID(), take: 'setup', profile: 'tools', state: ok ? 'done' : 'failed', plugin: { id, action } };
  });
  const status = () => ({ ...journal, first: !journal.dismissed && !journal.done && !listTakes().length });
  setupRoute('GET', '/api/setup', 'serve setup', status);
  route('POST', '/api/setup', async (req, res) => {
    const patch = await body(req);
    if (patch?.revision !== journal.revision) return fail(res, 409, 'serve setup', 'locked', 'Setup changed in another window.', 'Check the saved answers.');
    const revision = ++journal.revision;
    for (const [id, state] of Object.entries(patch.choices ?? {})) journal.choices[id] = { state, source: patch.source ?? 'person', revision };
    if (patch.choices?.speech) {
      journal.jobs = patch.jobs ?? [];
      journal.skipped = patch.skipped ?? [];
    }
    Object.assign(journal.defaults, patch.defaults);
    if (patch.builtin_writer && !journal.writer) journal.writer = 'none';
    if (patch.choices?.extras) journal.features = patch.features ?? [];
    journal.step = patch.step;
    journal.dismissed ||= !!(patch.leave || patch.finish);
    journal.done ||= !!patch.finish;
    send(res, 200, env('serve setup', status()));
  });
  setupRoute('POST', '/api/setup/storage', 'serve setup', () => ({
    desktop: false, ram: 12,
    disks: ['Projects, work and exports', 'Models', 'Cache', 'Temporary files', 'Settings'].map((label, i) => ({
      label, path: i ? label : 'Videos/Rushes', free: 90e9, reserve: 10e9, disk: 1, ok: true,
    })),
  }));
  // Serve the public-domain interview excerpt offline. A mock never certifies a recogniser.
  const examples = new Set();
  setupRoute('POST', '/api/setup/movie', 'serve setup movie', b => {
    if (b.release) { examples.delete(b.release); return {}; }
    const key = crypto.randomBytes(16).toString('hex');
    examples.add(key);
    return { key, seconds: 6.5, ready: false, rows: [
      { what: 'Speech', where: hardware.name, state: 'skipped', text: 'The example uses a transcript.', step: 'speech' },
      ...plugins.filter(p => p.ready && b.features?.includes(p.id)).map(p => ({
        what: p.name, where: hardware.name, state: 'ok', text: 'Drew a sample on this computer.', step: 'extras',
      })),
      { what: 'Example', where: hardware.name, state: 'ok', text: 'The example has sound.', step: 'video' },
    ] };
  });
  route('GET', '/api/setup/movie/{key}', (req, res, p) => {
    if (!examples.has(p.key)) return fail(res, 404, 'serve setup movie', 'usage', 'The example closed.', 'Make it again.');
    sendFile(req, res, path.join(REPO, 'examples', 'example-interview', 'setup.mp4'), { 'Cache-Control': 'no-store' });
  });
}
// Like serve: the anonymous usage reports. Nobody collects them yet; `--reports` is a serve with an address, on which
// the notice is due. In memory only, and nothing is ever sent.
CAPS.telemetry = CAPS.setup;
const usage = { collecting: argv.includes('--reports'), enabled: true, seen: false, id: null };
const usageId = () => crypto.randomBytes(16).toString('hex');
const usageStatus = () => {
  const sending = usage.collecting && usage.enabled && usage.seen;
  const why = !usage.collecting ? 'Reports are not being collected yet: this version of Rushes has no address to send them to.' : !usage.enabled ? 'You switched reports off.' : usage.seen ? '' : 'Nothing is sent before you have seen the notice.';
  return { collecting: usage.collecting, enabled: usage.enabled, sending, why, notice_due: usage.collecting && usage.enabled && !usage.seen, waiting: 0, id: usage.id };
};
setupRoute('GET', '/api/telemetry', 'telemetry status', usageStatus);
setupRoute('POST', '/api/telemetry', 'telemetry status', (b) => {
  if ('enabled' in b) Object.assign(usage, { enabled: b.enabled, id: b.enabled ? usage.id ?? usageId() : null });
  if (b.reset) usage.id = usage.enabled ? usageId() : null;
  if (b.seen && usage.collecting) Object.assign(usage, { seen: true, id: usage.enabled ? usage.id ?? usageId() : null });
  return usageStatus();
});
setupRoute('GET', '/api/telemetry/report', 'telemetry show', () => ({
  kind: 'example',
  reports: [`${JSON.stringify({
    schema: 'rushes.telemetry/1', id: usage.id ?? '0'.repeat(32), version: '0.4.0b1', system: 'linux-debian', processor: 'amd-ryzen-9-5950x', graphics: ['nvidia-rtx-4090'],
    memory_gb: 32, paired: ['cuda'], footage: { length: '5-15-min', resolution: '4k', rate: '26-30' }, outcome: 'finished', planned_s: 1000, actual_s: 430,
    steps: [{ step: 'transcribe', device: 'cuda', makers: ['asr/faster-whisper'], planned_s: 30, actual_s: 31 }, { step: 'matte', device: 'together', makers: ['matte/birefnet'], planned_s: 900, actual_s: 400 }],
    features: ['captions'], generators: [], failed_step: 'none', error: 'none',
  })}\n`],
}));
setupRoute('GET', '/api/hardware', 'serve hardware', () => hardware);
setupRoute('POST', '/api/hardware', 'serve hardware', (b) => {
  if ('gpu' in b) hardware.gpu.chosen = b.gpu;
  if ('worker' in b && hardware.worker) hardware.worker.chosen = b.worker;
  if ('reserve' in b) hardware.reserve = b.reserve;
  hardware.reserved.studio = hardware.gpu.chosen && hardware.reserve === 'studio';
  return hardware;
});
setupRoute('POST', '/api/hardware/release', 'serve hardware release', () => {
  const released = hardware.reserved.studio ? ['pid 1: the Rushes studio'] : [];
  hardware.reserved = { studio: false, run: null };
  return { released, kept: [] };
});
// Like a newer serve (capabilities.hardware_live and .workers): each device's meters about once a second with its last
// jobs, and a worker added by its address. `--no-hardware-live` and `--no-workers`: a serve without them.
// POST /mock/hardware {"worker":"offline"|"ok"} is the mock's own switch (the worker stops answering), for tests.
CAPS.hardware_live = CAPS.setup && !argv.includes('--no-hardware-live');
CAPS.workers = CAPS.setup && !argv.includes('--no-workers');
const BOOT = Date.now() / 1000;
let workerOffline = null;
const JOBS = [['matte', 96], ['transcribe', 41], ['bokeh', 133], ['render', 58], ['matte', 88], ['transcribe', 39], ['render', 61], ['thumbnails', 204], ['matte', 92], ['transcribe', 44], ['render', 57], ['matte', 90]];
const jobsOf = (from, count) => JOBS.slice(from, from + count).map(([what, seconds], i) => ({ what, project: i % 3 === 2 ? 'obs-take' : 'sample-take', seconds, ended: Math.round(BOOT - 600 * (i + 1)) }));
function liveSample() {
  const t = Date.now() / 1000;
  const wave = (period, phase = 0) => (Math.sin((t / period + phase) * 2 * Math.PI) + 1) / 2;
  const going = hardware.gpu.chosen && [...runs.values()].some((x) => x.state === 'running');
  const other = hardware.programs.big.reduce((n, p) => n + p.mib, 0);
  const none = { doing: null, since: null, used_mib: null, total_mib: null, util: null, temp_c: null };
  const devices = [
    { ...none, id: 'nvidia-0', state: going ? 'busy' : 'ready', doing: going ? 'matte' : null, used_mib: Math.round(other + 620 + (going ? 5200 : 0) + 180 * wave(7)), total_mib: 16384, util: Math.round((going ? 62 : 9) + 24 * wave(5)), temp_c: Math.round((going ? 66 : 51) + 4 * wave(11)) },
    { ...none, id: 'intel-0', state: 'ready', util: Math.round(3 + 5 * wave(9, 0.3)) },
    { ...none, id: 'cpu', state: 'ready', used_mib: Math.round(9800 + 700 * wave(13)), total_mib: 32768, util: Math.round((going ? 38 : 7) + 12 * wave(4, 0.5)), temp_c: Math.round(47 + 5 * wave(17)) },
  ];
  if (hardware.worker) {
    devices.push(workerOffline
      ? { ...none, id: 'worker', state: 'offline', since: workerOffline }
      : { ...none, id: 'worker', state: hardware.worker.state === 'busy' ? 'busy' : 'ready', doing: hardware.worker.state === 'busy' ? 'matte' : null, used_mib: Math.round(1400 + 260 * wave(8, 0.2)), total_mib: (hardware.worker.memory_gb ?? 24) * 1024, util: Math.round(4 + 9 * wave(6, 0.7)), temp_c: Math.round(44 + 3 * wave(15)) });
  }
  return { at: t, devices, jobs: { 'nvidia-0': jobsOf(0, 10), worker: hardware.worker ? jobsOf(2, 4) : [], cpu: jobsOf(1, 3), 'intel-0': [] } };
}
const liveRoute = (method, where, cap, command, answer) => route(method, where, async (req, res, p) => {
  if (!CAPS[cap]) return fail(res, 404, 'serve', 'usage', `not found: ${where}`, 'update rushes');
  const b = method === 'POST' ? await body(req) : {};
  if (!b) return fail(res, 400, command, 'usage', 'bad JSON', 'send a JSON body');
  const data = answer(b, p);
  if (data.refused) return fail(res, data.status ?? 400, command, data.status === 404 ? 'not_found' : 'usage', data.refused, 'check the address and the code shown on the other computer');
  send(res, 200, env(command, data));
});
liveRoute('GET', '/api/hardware/live', 'hardware_live', 'serve hardware live', () => liveSample());
// Like serve's /api/workers (#776): the worker RUSHES_REMOTE_URL names, plus workers paired with a code. A host that
// ends in .example answers (down.* does not) and is showing the code 246 810 on its own screen (a code opens only on
// the device that shares itself); this one can be shared too, with its own code and pairs. A pair works both ways; an
// address that starts with old- is a device with an older Rushes, one with blocked- does not reach this one.
const PAIR_CODE = '246810';
const paired = [];
const SHARE_ABOUT = "Devices you pair with can send footage here and run Rushes' models on this device. Your own edits come first. With discovery installed, this network also sees its GPU, memory and Rushes version.";
const NO_WALL = { id: '', state: null, text: '', steps: [], command: '', scope: '', reached: false, permission: false };
const sharing = { asks: [], declined: false, on: false, address: null, code: null, code_s: null, error: null, restored: false, waiting: false, pairs: [], paired: null, firewall: { ...NO_WALL }, about: SHARE_ABOUT };
sharing.copies = { bytes: 18.2e9, files: 14, limit: 20e9, about: 'These are copies of footage that paired devices sent here. Removing them never touches an original: a device that needs one again sends it again. One that no edit used for 3 days goes by itself.' };
// The firewall of the mock's computer (POST /mock/firewall): null lets others in; "ask" is a new Windows computer whose
// owner says Yes, "no" one who says No; "public" a network Windows calls public. The words are those of firewall.py.
let wall = null;
const ASK = { ...NO_WALL, id: 'private', state: 'ask', text: 'Windows keeps other devices out until you allow Rushes.', steps: ['Press Continue. Windows then asks if an app may make changes to this device.', 'The question names Windows PowerShell, not Rushes: only an administrator may change the firewall, and Rushes uses that part of Windows to add its permission.', "Choose Yes. If Windows asks for a password, it is the one of this device's administrator.", 'No question in sight? Look for a shield in the taskbar and press it.'], scope: 'The permission is a firewall rule named Rushes sharing. It lets in only devices on this private network, only to the program that shares, on port 8792 and 5353 (so that Find devices sees this one).' };
const SAID_NO = { ...ASK, text: 'Windows did not get your permission, so nothing is shared and nothing was changed.', steps: ['To try again, press Continue and choose Yes when Windows asks.', ...ASK.steps.slice(1)] };
const PUBLIC = { ...NO_WALL, id: 'public', state: 'blocked', text: 'Windows treats this network as public, like one in a café, so it hides this device from the others. If this is your home or office network, tell Windows so.', steps: ['Open Windows Settings, then Network & internet.', 'Choose Properties of the network you are connected to (Ethernet or Wi-Fi).', 'Under Network profile type, choose Private network.'] };
/** Switch sharing on, unless the firewall has a question first: whether it is on. */
function shareNow(allow) {
  if (sharing.on) return true;
  const stop = wall === 'public' ? PUBLIC : wall && !allow ? ASK : wall === 'no' ? SAID_NO : null;
  if (stop) { sharing.firewall = stop; return false; }
  const permission = !!wall || sharing.firewall.permission;
  Object.assign(sharing, { on: true, declined: false, address: 'https://studio-pc.local:8792', restored: false, firewall: { ...NO_WALL, id: 'open', state: 'open', text: 'Windows Firewall lets devices on this network reach Rushes.', permission } });
  return true;
}
// {out: [names]}: paired devices that get no answer from this one, with what the firewall says then ("public" or lets others in)
route('POST', '/mock/firewall', async (req, res) => { const b = await body(req); if (b?.out) { sharing.firewall = { ...(b.wall === 'public' ? PUBLIC : { ...sharing.firewall, id: 'open', state: 'open' }), reached: false, kept_out: b.out }; return send(res, 200, env('mock firewall', {})); } if (b?.undo) { sharing.firewall = { ...NO_WALL, undo: b.undo }; return send(res, 200, env('mock firewall', {})); } wall = b?.wall ?? null; sharing.firewall = { ...NO_WALL }; send(res, 200, env('mock firewall', { wall })); });
function hostOf(text) {
  const t = String(text ?? '').trim();
  try { return new URL(/^[a-z]+:\/\//i.test(t) ? t : `https://${t}`).hostname; } catch { return ''; }
}
const envRow = () => hardware.worker && { id: 'env', address: hardware.worker.address, name: hardware.worker.name, machine: hardware.worker.machine, source: 'environment', version: '0.4.0', state: hardware.worker.state, why: hardware.worker.why, update: null, devices: [{ backend: 'cuda', memory_gb: hardware.worker.memory_gb, on: hardware.worker.chosen }] };
const workerRows = () => [envRow(), ...paired].filter(Boolean);
const workerById = (id) => (id === 'env' ? envRow() : paired.find((w) => w.id === id));
localModels({ route, send, env, fail, body, caps: CAPS, hardware, setupDefaults, offline: () => !!workerOffline });
// the page says that it drew (only the desktop app asks)
let drew = false;
liveRoute('GET', '/api/studio/shown', 'setup', 'serve studio shown', () => ({ shown: drew }));
liveRoute('POST', '/api/studio/shown', 'setup', 'serve studio shown', () => ({ shown: (drew = true) }));
// Versions (rushes.newest). POST /mock/updates changes what is said, and `finds` what a check then finds; for tests.
CAPS.updates = true;
const pageScript = () => { try { return /<script[^>]*\ssrc="[^"]*assets\/([\w.-]+\.js)"/.exec(fs.readFileSync(path.join(UI, 'index.html'), 'utf8'))?.[1] ?? null; } catch { return null; } };
const RELEASES = 'https://github.com/jordanallenlewis/rushes/releases';
const versions = { version: '0.4.0b2', build: '', system: 'Example OS 1, x86_64', method: 'pipx', how: 'This copy was installed with pipx. Close Rushes, then run this in a terminal:', command: 'pipx upgrade rushes', auto: true, checked: null, newest: null, newer: false, summary: '', url: `${RELEASES}/latest`, notes: `${RELEASES}/tag/v0.4.0b2`, why: null, here: true };
let finds = {}; let room = { free: 90e9, low: false };
const versionsNow = () => ({ ...versions, page: versions.page ?? pageScript() });
route('POST', '/mock/updates', async (req, res) => { const b = await body(req); finds = b.finds ?? finds; delete b.finds; Object.assign(versions, b); send(res, 200, env('mock updates', versionsNow())); });
route('POST', '/mock/room', async (req, res) => { room = await body(req); send(res, 200, env('mock room', room)); });
CAPS.going = true;
let doing = []; // POST /mock/going: what else goes on beside the runs
route('POST', '/mock/going', async (req, res) => { doing = (await body(req)).work; send(res, 200, env('mock going', { work: doing })); });
liveRoute('GET', '/api/going', 'going', 'serve going', () => {
  const edits = [...runs.values()].filter((r) => ['running', 'paused'].includes(view(r).state)).length;
  const work = [...(edits ? [{ kind: 'edit', count: edits }] : []), ...doing.map((kind) => ({ kind, count: 1 }))];
  return { busy: work.length > 0, closed: false, work };
});
liveRoute('GET', '/api/updates', 'updates', 'serve updates', versionsNow);
liveRoute('POST', '/api/updates', 'updates', 'serve updates', (b) => { versions.auto = b.auto; return versionsNow(); });
liveRoute('POST', '/api/updates/check', 'updates', 'serve updates check', (b) => {
  if (b.auto && !versions.auto) return versionsNow();
  if (finds.why) return { ...versionsNow(), why: finds.why };
  Object.assign(versions, { checked: Math.floor(Date.now() / 1000), newest: versions.version }, finds);
  return versionsNow();
});
liveRoute('GET', '/api/takes/{take}/room', 'updates', 'serve room', () => room);
liveRoute('GET', '/api/workers', 'workers', 'serve workers', () => ({ local: hardware.name, workers: workerRows(), sharing }));
liveRoute('POST', '/api/workers/search', 'workers', 'serve workers search', () => ({ workers: [], note: 'No devices found.' }));
liveRoute('POST', '/api/workers', 'workers', 'serve workers pair', (b) => {
  const host = hostOf(b.address);
  if (b.share && !shareNow(b.allow === ASK.id)) {
    const asked = { ...sharing };
    sharing.firewall = { ...NO_WALL };
    return { worker: null, pair: null, sharing: asked };
  }
  if (!host) return { refused: "type the other computer's address: the one it shows, or its name such as gpu-box.local" };
  if (!host.endsWith('.example') || host.startsWith('down.')) return { refused: `the other device does not answer at https://${host}:8792. Its firewall may be keeping this one out: on that device, open Hardware in Rushes and look under Others may use this device. It says whether its firewall lets others in, and what to press. Check too that both are on the same network.` };
  if (String(b.code).replace(/\D/g, '') !== PAIR_CODE) return { refused: 'wrong code (2 tries left), or that address is not the computer showing it: check the code shown on that computer' };
  const address = `https://${host}:8792`;
  const big = host.startsWith('gpu-box');
  const old = host.startsWith('old-');
  const reached = old || !sharing.on ? null : !host.startsWith('blocked-');
  if (reached) sharing.firewall = { ...sharing.firewall, reached: true };
  const w = { id: `w${Date.now().toString(36)}`, reached: reached !== false, both: !old, offer: null, said: '', address, name: big ? 'Example GPU 24' : 'Example GPU 12', source: 'paired', version: '0.4.0', state: 'ok', why: '', update: null, devices: [{ backend: 'cuda', memory_gb: big ? 24 : 12, on: true }] };
  w.devices[0].name = w.machine = w.name;
  paired.splice(0, paired.length, ...paired.filter((x) => x.address !== address), w);
  if (!old) sharing.pairs = [...sharing.pairs, { id: `p-${w.id}`, name: w.name, added: Math.round(Date.now() / 1000), used: null, both: true }];
  return { worker: w, workers: workerRows(), pair: { both: !old, reached }, sharing };
});
liveRoute('POST', '/api/workers/{worker}/both', 'workers', 'serve workers both', (b, p) => {
  const w = paired.find((x) => x.id === p.worker);
  if (!w) return { refused: 'that device is not paired here', status: 404 };
  if (!shareNow(false)) return { number: null, state: 'firewall', workers: workerRows(), sharing };
  w.offer = '482 913';
  return { number: w.offer, state: 'waiting', workers: workerRows(), sharing };
});
liveRoute('POST', '/api/sharing/pairs/{pair}/answer', 'sharing', 'serve sharing pair answer', (b, p) => {
  const ask = sharing.asks.find((x) => x.id === p.pair);
  if (!ask) return { refused: 'that question is no longer open: ask again on the other device' };
  sharing.asks = sharing.asks.filter((x) => x !== ask);
  if (b.allow) sharing.pairs = sharing.pairs.map((x) => (x.id === p.pair ? { ...x, both: true } : x));
  return sharing;
});
CAPS.readiness = CAPS.workers;
const prepared = new Set();
// What this device misses (POST /mock/readiness {missing: [{task, parts}]}); a download then takes a few looks.
let lacking = null; let fetching = null; let added = [];
route('POST', '/mock/readiness', async (req, res) => { const b = await body(req); lacking = b.missing ?? null; fetching = null; added = b.added ?? []; if (b.fails) lacking.fails = b.fails; if (b.full) lacking.full = true; send(res, 200, env('mock readiness', {})); });
const lackingParts = () => [...new Map(lacking.flatMap((t) => t.parts).map((p) => [p.id, p])).values()]; // two tasks may miss the same part
function lackingReport() {
  const parts = lackingParts();
  const report = { ...(added.length ? { added } : {}), tasks: lacking.map((t) => ({ id: t.task, name: t.task, state: 'missing', missing: t.parts.map((p) => p.id) })), parts };
  if (!fetching) return report;
  if (fetching.manual) return { ...report, job: { ...fetching, state: 'paused', message: 'Download paused.' } };
  fetching.done = Math.min(fetching.total, fetching.done + fetching.total * 0.35);
  if (lacking.fails) return { ...report, job: { ...fetching, state: 'failed', message: lacking.fails } };
  if (lacking.full) { fetching.done = fetching.total * 0.4; return { ...report, job: { ...fetching, state: 'paused', need: 160e6, message: 'Paused: the disk is full. Free 160 MB more on this computer, and it goes on by itself.' } }; }
  if (fetching.done < fetching.total) return { ...report, job: { ...fetching, state: 'downloading', message: '' } };
  return { tasks: lacking.map((t) => ({ id: t.task, name: t.task, state: 'ready', missing: [] })), parts: [], job: { ...fetching, state: 'done', message: '' } };
}
const readiness = (id) => {
  if (id === 'local' && lacking) return lackingReport();
  const ready = id === 'local' || prepared.has(id);
  const part = { id: 'birefnet-general-lite', name: 'Person separation', does: 'Separates you from the background', size: 224005088, licence: 'MIT', download: true };
  const summary = ready ? { state: 'ready', text: 'Ready to help. It can separate a person, smooth skin and export video.' } : { state: 'partly', text: 'Partly ready. It can smooth skin and export video. Parts are missing to separate a person.' };
  const tasks = [{ id: 'matte/birefnet', name: 'Separate a person', state: ready ? 'ready' : 'missing', missing: ready ? [] : [part.id] }, { id: 'skin/torch', name: 'Smooth skin', state: 'ready', missing: [] }, { id: 'encode/ffmpeg', name: 'Export video', state: 'ready', missing: [] }];
  return { summary, tasks, parts: ready ? [] : [part] };
};
liveRoute('GET', '/api/workers/{worker}/readiness', 'readiness', 'serve readiness', (_, p) => readiness(p.worker));
liveRoute('POST', '/api/workers/{worker}/readiness', 'readiness', 'serve readiness', (b, p) => {
  if (p.worker === 'local' && fetching && 'pause' in b) { fetching.manual = b.pause; return lackingReport(); }
  if (p.worker === 'local' && lacking && b.stop) { fetching = null; return lackingReport(); }
  if (p.worker === 'local' && lacking && b.remove) { added = added.filter((a) => a.id !== b.remove); return lackingReport(); }
  if (p.worker === 'local' && lacking) {
    fetching = { done: 0, total: lackingParts().filter((x) => b.ids.includes(x.id)).reduce((n, x) => n + x.size, 0) };
    return lackingReport();
  }
  if (b.ids?.[0] !== 'birefnet-general-lite') return { refused: 'Unknown part' };
  prepared.add(p.worker);
  return { ...readiness(p.worker), job: { state: 'downloading', done: 12000000, total: 224005088 } };
});
liveRoute('POST', '/api/sharing/preparation', 'readiness', 'serve sharing preparation', b => {
  if ('automatic' in b) sharing.automatic = b.automatic;
  else if (b.allow) sharing.preparation = { ...sharing.preparation, state: 'downloading', done: 90e6 };
  else sharing.preparation = null;
  return sharing;
});

liveRoute('POST', '/api/workers/{worker}/name', 'workers', 'serve computer name', (b, p) => {
  const target = p.worker === 'local' ? hardware : p.worker === 'env' ? hardware.worker : workerById(p.worker);
  if (!target) return { refused: 'No such computer.' };
  target.default_name ??= target.name;
  target.name = b.name || target.default_name;
  return { name: b.name };
});
liveRoute('POST', '/api/workers/{worker}/test', 'workers', 'serve workers test', (b, p) => {
  const w = workerById(p.worker);
  if (!w) return { refused: 'no such device', status: 404 };
  const ok = w.state === 'ok' || w.state === 'busy';
  return { ok, name: w.name, memory_gb: w.devices[0]?.memory_gb ?? null, message: ok ? 'Answered in 12 ms. No footage was sent.' : `It does not answer (${w.why}).`, worker: w };
});
liveRoute('POST', '/api/workers/{worker}/device', 'workers', 'serve workers device', (b, p) => {
  const w = paired.find((x) => x.id === p.worker);
  if (!w) return { refused: 'that device is not paired with this one', status: 404 };
  for (const d of w.devices) if (d.backend === b.backend) d.on = b.on === true;
  return { workers: workerRows() };
});
liveRoute('POST', '/api/workers/{worker}/remove', 'workers', 'serve workers remove', (b, p) => {
  const at = paired.findIndex((x) => x.id === p.worker);
  if (at < 0) return { refused: 'no such device', status: 404 };
  sharing.pairs = sharing.pairs.filter((x) => x.id !== `p-${paired[at].id}`);
  paired.splice(at, 1);
  return { workers: workerRows() };
});
CAPS.sharing = CAPS.workers;
liveRoute('GET', '/api/sharing', 'sharing', 'serve sharing', () => sharing);
liveRoute('POST', '/api/sharing', 'sharing', 'serve sharing', (b) => {
  if (b.on === true) shareNow(b.allow === ASK.id);
  else {
    const permission = b.forget ? false : sharing.firewall.permission;
    Object.assign(sharing, { on: false, declined: true, asks: [], automatic: false, preparation: null, address: null, code: null, code_s: null, error: null, restored: false, waiting: false, firewall: { ...NO_WALL, permission } });
  }
  return sharing;
});
// Show a code: the mock's other computer then pairs at once (as if someone typed it there), so the list and the
// announcement show.
liveRoute('POST', '/api/sharing/code', 'sharing', 'serve sharing code', () => {
  if (!sharing.on) return { refused: 'switch on Others may use this device first' };
  const added = Math.round(Date.now() / 1000);
  const pair = { id: `p${added.toString(36)}`, name: 'Example laptop', added, used: null, both: true };
  if (!sharing.automatic) sharing.preparation = { key: 'one', pair: pair.id, state: 'waiting', total: 224005088, parts: readiness('other').parts };
  return Object.assign(sharing, { code: '135 790', code_s: 120, pairs: [...sharing.pairs, pair], paired: { ...pair, reached: true } });
});
liveRoute('POST', '/api/sharing/copies/clear', 'sharing', 'serve sharing copies clear', () => {
  const kept = Math.min(1.2e9, sharing.copies.bytes); const freed = sharing.copies.bytes - kept;
  sharing.copies = { ...sharing.copies, bytes: kept, files: 1 };
  const said = `${freed ? `Freed ${(freed / 1e9).toFixed(1)} GB.` : 'Nothing was freed.'} Kept 1.2 GB in use: a device works with it now or did in the last 30 minutes.`;
  return { ...sharing, cleared: { freed, kept, locked: 0, said } };
});
liveRoute('POST', '/api/sharing/pairs/{pair}/remove', 'sharing', 'serve sharing pair remove', (b, p) => {
  if (!sharing.pairs.some((x) => x.id === p.pair)) return { refused: 'no such pair', status: 404 };
  sharing.pairs = sharing.pairs.filter((x) => x.id !== p.pair);
  if (sharing.paired?.id === p.pair) sharing.paired = null;
  const at = paired.findIndex((x) => `p-${x.id}` === p.pair);
  if (at >= 0) paired.splice(at, 1);
  return sharing;
});
// POST /mock/ask {}: a laptop paired in one direction asks for the other one, for tests.
route('POST', '/mock/ask', async (req, res) => {
  const id = 'pask';
  Object.assign(sharing, { on: true, address: 'https://studio-pc.local:8792' });
  sharing.pairs = [...sharing.pairs.filter((x) => x.id !== id), { id, name: 'Example laptop', added: Math.round(Date.now() / 1000), used: null, both: false }];
  sharing.asks = [{ id, name: 'Example laptop', address: 'https://laptop.example:8792', number: '482 913', left_s: 290 }];
  send(res, 200, env('mock ask', {}));
});
route('POST', '/mock/hardware', async (req, res) => {
  const b = await body(req);
  if (!b || !hardware.worker) return fail(res, 400, 'mock hardware', 'usage', 'bad JSON, or no worker', 'send {"worker":"offline"}');
  workerOffline = b.worker === 'offline' ? Math.round(Date.now() / 1000) : null;
  Object.assign(hardware.worker, workerOffline ? { state: 'missing', why: 'no answer in 2 s' } : { state: 'ok', why: '' });
  send(res, 200, env('mock hardware', { worker: hardware.worker.state }));
});
setupRoute('POST', '/api/setup/check', 'serve setup check', () => ({
  rows: [
    { what: 'Model calculation', where: hardware.gpu.chosen ? 'Example GPU 16' : 'CPU', state: 'ok', text: 'Ran in 1.9 ms' },
    { what: 'Video export', where: hardware.gpu.chosen ? 'GPU' : 'CPU', state: 'ok', text: '2 s of 1080p video in 0.3 s (h264_nvenc)' },
    ...(hardware.worker?.chosen ? [{ what: 'Other device', where: hardware.worker.name, state: 'ok', text: 'Answered in 12 ms. No footage was sent.' }] : []),
    aiChoice.service === 'none' ? { what: 'AI', where: 'No AI', state: 'skipped', text: 'Off. Every step uses its own rules.' } : { what: 'AI', where: 'Local model server', state: 'ok', text: 'Answered in 0.4 s' },
  ],
  estimate: { speed: 6.67, encoder: 'h264_nvenc' },
  ok: true,
}));
const hasProject = (take, profile) => typeof profile === 'string' && SAFE.test(profile) && !trashed.has(`${take}/${profile}`) && exists(runDir(take, profile));
route('POST', '/api/takes/{take}/name', async (req, res, p) => {
  const b = (await body(req)) ?? {};
  if (!hasProject(p.take, b.profile)) return fail(res, 400, 'project rename', 'usage', `no project ${JSON.stringify(b.profile)} in ${p.take}`, 'list them with rushes project list <take>');
  if (b.name != null && typeof b.name !== 'string') return fail(res, 400, 'project rename', 'usage', 'name must be text or null', 'send {"profile", "name"}');
  const clean = (b.name ?? '').split(/\s+/).filter(Boolean).join(' ');
  if (clean.length > 120) return fail(res, 400, 'project rename', 'usage', 'the project name is longer than 120 characters', 'shorten it');
  if (clean) projectNames.set(`${p.take}/${b.profile}`, clean); else projectNames.delete(`${p.take}/${b.profile}`);
  const n = named(p.take, b.profile, runDir(p.take, b.profile));
  send(res, 200, env('project rename', { take: p.take, profile: b.profile, name: n.name, source: n.name_source, title: n.title, untitled: n.name_source === 'take' }));
});
route('POST', '/api/takes/{take}/delete', async (req, res, p) => {
  const b = (await body(req)) ?? {};
  const profiles = b.profiles ?? (b.profile ? [b.profile] : []);
  if (!Array.isArray(profiles) || !profiles.length) return fail(res, 400, 'project delete', 'usage', 'name the projects to delete', 'send {"profiles": [...]}');
  if (profiles.length === 1 && tried.has(`${p.take}/${profiles[0]}`)) { // the draft of a shared style
    if (b.dry_run !== true) tried.delete(`${p.take}/${profiles[0]}`);
    return send(res, 200, env('project delete', { take: p.take, dry_run: b.dry_run === true, permanent: false, bytes: 0, projects: [{ profile: profiles[0], name: profiles[0], bytes: 0 }] }));
  }
  for (const prof of profiles) {
    if (!hasProject(p.take, prof)) return fail(res, 400, 'project delete', 'usage', `no project ${JSON.stringify(prof)} in ${p.take}`, 'list them with rushes project list <take>');
    const live = [...runs.values()].find((x) => x.take === p.take && x.profile === prof && ['running', 'paused'].includes(x.state));
    if (live) return fail(res, 409, 'project delete', 'locked', `${p.take}/${prof} is running; it cannot be deleted until it stops`, `POST /api/runs/${live.run_id}/cancel, then delete it`);
  }
  const now = Date.now() / 1000;
  const rows = profiles.map((prof) => ({ profile: prof, name: named(p.take, prof, runDir(p.take, prof)).name, bytes: dirBytes(runDir(p.take, prof)) }));
  if (b.dry_run !== true) for (const r of rows) {
    r.trash_id = b.permanent === true ? null : `${r.profile}~${new Date(now * 1000).toISOString().replace(/[-:]/g, '').slice(0, 15)}`;
    r.expires = b.permanent === true ? null : now + TRASH_DAYS * 86400;
    trashed.set(`${p.take}/${r.profile}`, { take: p.take, trash_id: r.trash_id, profile: r.profile, name: r.name, bytes: r.bytes, trashed_at: now, expires: r.expires, expired: false, permanent: b.permanent === true });
  }
  if (b.hide === true && b.dry_run !== true) hiddenTakes.add(p.take);
  send(res, 200, env('project delete', { take: p.take, dry_run: b.dry_run === true, permanent: b.permanent === true, bytes: rows.reduce((n, r) => n + r.bytes, 0), projects: rows, ...(b.hide === true && b.dry_run !== true ? { hidden: true } : {}) }));
});
route('POST', '/api/takes/{take}/hide', async (req, res, p) => {
  const b = (await body(req)) ?? {};
  if (!listTakes().some((t) => t.take === p.take)) return fail(res, 404, 'project hide', 'usage', `not found: take ${p.take}`, 'list takes with GET /api/takes');
  const hidden = b.hidden ?? true;
  if (typeof hidden !== 'boolean') return fail(res, 400, 'project hide', 'usage', 'send only hidden: true or false', 'send {"hidden": true}');
  const changed = hiddenTakes.has(p.take) !== hidden;
  if (hidden) hiddenTakes.add(p.take); else hiddenTakes.delete(p.take);
  send(res, 200, env('project hide', { take: p.take, hidden, changed }));
});
route('POST', '/api/takes/{take}/restore', async (req, res, p) => {
  const b = (await body(req)) ?? {};
  const hit = [...trashed.entries()].find(([, e]) => e.take === p.take && e.trash_id === b.id && !e.permanent);
  if (!hit) return fail(res, 400, 'project restore', 'usage', `nothing called ${b.id} in the trash of ${p.take}`, 'it may have been emptied');
  trashed.delete(hit[0]);
  const n = named(p.take, hit[1].profile, runDir(p.take, hit[1].profile));
  send(res, 200, env('project restore', { take: p.take, profile: hit[1].profile, trash_id: b.id, name: n.name, source: n.name_source, title: n.title, untitled: n.name_source === 'take' }));
});
route('GET', '/api/trash', (req, res) => send(res, 200, env('project trash', { trash: [...trashed.values()].filter((e) => !e.permanent).map(({ permanent, ...e }) => e), days: TRASH_DAYS })));
route('GET', '/api/runs', (req, res) => send(res, 200, env('serve runs', [...runs.values()].reverse().map(view))));
route('GET', '/api/runs/{id}', (req, res, p) => {
  const r = runs.get(p.id);
  return r ? send(res, 200, env('serve runs', view(r))) : fail(res, 404, 'serve runs', 'usage', `no run ${p.id}`, 'GET /api/runs lists the runs');
});
route('POST', '/api/runs/{id}/{action}', (req, res, p) => {
  const r = runs.get(p.id);
  if (!r) return fail(res, 404, 'serve runs', 'usage', `no run ${p.id}`, 'GET /api/runs lists the runs');
  if (!['cancel', 'pause', 'resume'].includes(p.action)) return fail(res, 404, 'serve runs', 'usage', 'unknown action', 'cancel, pause or resume');
  if (!['running', 'paused'].includes(r.state)) return fail(res, 409, 'serve runs', 'usage', `the run already ended (${r.state})`, 'start a new run');
  if (p.action === 'pause') {
    r.state = 'paused';
    clearTimeout(r._timer);
  } else if (p.action === 'resume') {
    r.state = 'running';
    r._step();
  } else {
    clearTimeout(r._timer);
    const s = stream(r.take, r.profile);
    const cur = r.last_event?.stage;
    const base = { schema: 'rushes.event/1', run: r.run_id, t: Date.now() / 1000 };
    if (cur && r.last_event.type !== 'done') emit(s, { ...base, type: 'error', seq: r._i++, stage: cur, kind: 'interrupted', message: 'cancelled', fix: 'run it again', secs: 0 });
    emit(s, { ...base, type: 'run_end', seq: r._i++, stage: null, ok: false, failed: cur ?? null, secs: 0 });
    finish(r, 'cancelled', false);
  }
  send(res, 200, env('serve runs', view(r)));
});

function takeOk(res, take, profile = 'talking-head') {
  if (!SAFE.test(take) || !(created.has(take) || (!EMPTY && exists(path.join(ROOT, take))))) {
    fail(res, 404, 'serve', 'usage', `no take ${take}`, 'GET /api/takes lists the takes');
    return false;
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(profile)) {
    fail(res, 404, 'serve', 'usage', 'bad profile', 'a profile name');
    return false;
  }
  return true;
}
const prof = (url) => url.searchParams.get('profile') ?? 'talking-head';

route('GET', '/api/doctor', (req, res) => {
  const report = { caps: { tools: { ffmpeg: true, ffprobe: true } }, plan: { 'render/shorts encode': 'libx264' }, core_models: { missing: [] } };
  send(res, 200, env('serve doctor', { ok: true, report, error: null, warnings: [] }));
});

const threads = new Map();
const threadEdits = new Map();
const undoEdits = new Map();
route('GET', '/api/takes/{take}/thread', (req, res, { take }) => {
  if (takeOk(res, take)) send(res, 200, env('thread show', { messages: threads.get(take) ?? [] }));
});
route('POST', '/api/takes/{take}/thread', async (req, res, { take }) => {
  if (!takeOk(res, take)) return;
  const input = await body(req);
  if (typeof input?.text !== 'string' || !input.text.trim()) return fail(res, 400, 'thread say', 'usage', 'empty message', 'enter a note');
  const messages = threads.get(take) ?? [];
  const at = new Date().toISOString();
  const message = { id: String(messages.length + 1), from: 'you', text: input.words ?? input.text.trim(), at, profile: input.profile };
  const reply = { id: String(messages.length + 2), from: 'rushes', reply_to: message.id, at };
  const key = take + '/' + input.profile;
  const edits = threadEdits.get(key) ?? new Map();
  threadEdits.set(key, edits);
  const style = input.mode !== 'undo' && styleIn(input.text);
  const multiple = style && styleIn(style.without);
  const missing = multiple || (style && !baseProfiles.includes(style.name) && !mockProfiles.has(style.name));
  if (style?.whole && !missing && input.mode === 'change' && style.name !== input.profile && input.confirm_style !== style.name) {
    return send(res, 200, env('thread say', { confirm_style: style.name, next: null, run: null }));
  }
  const low = (style?.without ?? input.text).toLowerCase().trim().replace(/[.!]+$/, '');
  const caption = low.match(/^captions: (every sentence|key lines only|off)(?:, instead of .+)?$/);
  const pick = low.match(/^script line 3: use take ([12])$/);
  const removal = input.id && /^remove (this|zoom at \d+:\d\d)$/.test(low);
  const field = style?.whole ? 'style' : caption ? 'captions.mode' : pick ? 'line 3' : removal ? input.id : low === 'no music' ? 'sound.music' : null;
  const value = style?.whole ? style.name : caption ? caption[1] : pick ? pick[1] : 'removed';
  if (missing) {
    reply.status = 'unchanged';
    reply.text = multiple ? 'Choose one taste per message. Remove the other # names and try again.'
      : `I can’t find #${style.name} on this computer. Type # to choose an installed taste.`;
  } else if (input.mode === 'ask') reply.text = 'I used the recorded edit to check the timing.';
  else if (input.mode === 'undo') {
    const prior = messages.find(m => m.id === input.undo && m.undoable);
    const undo = undoEdits.get(key + '/' + input.undo);
    if (!prior || !undo) return fail(res, 400, 'thread say', 'usage', 'Unknown change', 'Reload');
    edits.set(undo.field, undo.before);
    prior.undoable = false;
    reply.text = 'Undone. Run again to update the video.';
  } else if (!field) {
    reply.status = 'noted';
    reply.text = "I can't change that yet. Saved as a note. The video has not changed.";
  } else if (edits.get(field) === value) {
    reply.status = 'unchanged';
    reply.text = 'Nothing changed: the edit already does that.';
  } else {
    undoEdits.set(key + '/' + reply.id, { field, before: edits.get(field) });
    edits.set(field, value);
    reply.status = 'applied';
    reply.undoable = true;
    reply.rerun_from = caption ? 'captions' : pick ? 'retakes' : input.id?.startsWith('move:') ? 'moves' : removal || field === 'style' ? 'cut' : 'audio';
    reply.text = 'Changed: ' + (style?.without || input.text);
  }
  if (style && !missing) reply.text = `I used #${style.name}. ${reply.text}`;
  threads.set(take, [...messages, message, reply]);
  send(res, 200, env('thread say', { message, reply, rerun_from: reply.rerun_from ?? null, next: null, run: null }));
});

// The edit history like serve (#850), small: rows of the log, worked out again for every answer. `--history` starts
// with a few changes by both; Apply adds one row for each decision.
const pasts = new Map(); // take -> { rows, video: ops in force when the video was made }
const pastRow = (by, what, minutes = 0) => ({ op: crypto.randomUUID().replaceAll('-', ''), by, at: new Date(Date.now() - minutes * 60_000).toISOString(), ...what });
function pastOf(take) {
  if (!pasts.has(take)) {
    const rows = [];
    if (HISTORY) {
      rows.push(pastRow('model', { say: 'Leave out “Let me start again”', set: ['cut/4'], section: 'cut' }, 64));
      rows.push(pastRow('person', { say: 'Bring back “This part took a week”', set: ['keep/7'], section: 'keep' }, 41));
      rows.push(pastRow('person', { say: 'Caption at 0:42: “took a week”', set: ['captions/42'], needs: ['keep/7'], section: 'captions' }, 39));
      rows.push(pastRow('person', { name: 'Before the shorter opening' }, 30));
      rows.push(pastRow('agent', { say: 'Start with “Nobody checks this”', set: ['cold_open'], section: 'cold_open' }, 22));
      rows.push(pastRow('person', { say: 'Quieter music under the voice', set: ['profile/sound.music_db'], section: 'profile' }, 5));
    }
    pasts.set(take, { rows, video: new Set(rows.filter((r) => r.set).slice(0, -1).map((r) => r.op)) });
  }
  return pasts.get(take);
}
const pastOff = (rows) => { const off = new Set(); for (const r of [...rows].reverse()) if (!off.has(r.op)) for (const op of r.undo ?? []) off.add(op); return off; };
const PAST_STAGES = { cut: ['cut', 'layout', 'audio', 'captions', 'render', 'qa', 'shorts'], keep: ['cut', 'layout', 'audio', 'captions', 'render', 'qa', 'shorts'], cold_open: ['cut', 'layout', 'audio', 'captions', 'render', 'qa', 'shorts'], captions: ['captions', 'render', 'qa', 'shorts'], profile: ['audio', 'sfx', 'render', 'qa', 'shorts'] };
function pastEffect(sections, kept = false) {
  const stages = Object.values(PAST_STAGES).flat().filter((n, i, all) => all.indexOf(n) === i && sections.some((x) => (PAST_STAGES[x] ?? PAST_STAGES.profile).includes(n)));
  const say = !stages.length ? 'Nothing has to be made again.' : kept ? 'Nothing has to be made again: the earlier result is still here.' : `Makes ${stages.length} steps again. Time: about ${stages.length > 5 ? '4 minutes' : '40 seconds'}.`;
  return { stages, pieces: [], seconds: kept || !stages.length ? 0 : stages.length > 5 ? 240 : 40, kept, say };
}
function pastView(take, profile) {
  const own = edits.get(take) ?? {};
  const start = created.get(take)?.start;
  const { rows, video } = pastOf(take);
  const off = pastOff(rows);
  const sets = rows.filter((r) => r.set);
  let after = 0;
  const versions = [];
  for (const r of rows) { if (r.set) after++; else if (r.name && !off.has(r.op)) versions.push({ op: r.op, name: r.name, at: r.at, by: r.by, after }); }
  let redo = null;
  for (const r of [...rows].reverse()) { if (off.has(r.op)) continue; if (r.set) break; if (r.undo?.some((op) => sets.some((x) => x.op === op))) { redo = r.op; break; } }
  const differs = sets.filter((r) => video.has(r.op) === off.has(r.op));
  return {
    captions: { mode: own['captions.mode'] ?? (start?.subtitles === 'off' ? 'off' : 'running'), burn: own['captions.burn'] ?? (start?.subtitles !== 'shorts'), upright: start?.shape === 'upright' || profile === 'short-vertical', lock: '' },
    changes: sets.map((r) => ({ op: r.op, say: r.say, by: r.by, at: r.at, state: off.has(r.op) ? 'undone' : 'on', why: [], sections: [r.section] })),
    versions, undo: sets.filter((r) => !off.has(r.op)).at(-1)?.op ?? null, redo, total: rows.length,
    written: ![...runs.values()].some((x) => x.take === take && ['running', 'paused'].includes(x.state)),
    waiting: differs.length ? pastEffect(differs.map((r) => r.section)) : null,
  };
}
function pastStep(take, b) {
  const { rows } = pastOf(take);
  const off = pastOff(rows);
  const row = rows.find((r) => r.op === b.op);
  const push = (what) => rows.push(pastRow('person', what));
  if (b.action === 'name') { push({ name: b.name.trim() }); return { changed: true, say: `Named this version “${b.name.trim()}”.` }; }
  if (b.action === 'forget') { push({ undo: [b.op] }); return { changed: true, say: `Took the name “${row.name}” away. The changes stay.` }; }
  if (b.action === 'back') {
    const later = rows.slice(b.op === 'start' ? 0 : rows.indexOf(row) + 1).filter((r) => !r.name && !(r.undo && r.undo.every((op) => rows.find((x) => x.op === op)?.name)));
    if (!later.length) return { changed: false, say: 'Nothing is different: the edit is as it was then.' };
    push({ undo: later.map((r) => r.op) });
    return { changed: true, say: `Went back ${b.op === 'start' ? 'before the first change' : row.name ? `to “${row.name}”` : `to: ${row.say}`}.` };
  }
  if (b.action === 'undo') {
    if (off.has(b.op)) return { changed: false, say: `Undone already: ${row.say}.` };
    const later = rows.filter((r) => r.set && !off.has(r.op) && r.needs?.some((k) => row.set.includes(k)));
    if (b.alone) { push({ undo: [b.op] }); return { changed: true, say: [`Undone: ${row.say}.`, ...(later.length ? [`Not in the video until it is back: ${later.map((r) => r.say).join('; ')}.`] : [])].join(' ') }; }
    if (later.some((r) => !(b.agreed ?? []).includes(r.op))) return { changed: false, say: `${row.say}: one later change goes with it.`, ask: later.map((r) => ({ op: r.op, say: r.say, why: 'It needs a sentence that stays, which this change made.' })) };
    push({ undo: [b.op, ...later.map((r) => r.op)] });
    return { changed: true, say: `Undone: ${row.say}${later.length ? ` and ${later.length} later` : ''}.` };
  }
  if (row.set ? !off.has(row.op) : off.has(row.op)) return { changed: false, say: 'This is in place already.' };
  if (!row.set) push({ undo: [row.op] });
  else {
    const want = new Set([...rows.filter((r) => !r.undo && !off.has(r.op)).map((r) => r.op), row.op]);
    const lift = [], hold = [];
    for (;;) {
      const now = pastOff([...rows, { op: 'hold', undo: hold }, { op: 'lift', undo: lift }]);
      const above = rows.filter((r) => !now.has(r.op) && r.undo?.some((k) => want.has(k) && now.has(k)));
      const others = rows.filter((r) => !r.undo && !now.has(r.op) && !want.has(r.op));
      if (!above.length && !others.length) break;
      lift.push(...above.map((r) => r.op));
      hold.push(...others.map((r) => r.op));
    }
    for (const undo of [hold, lift]) if (undo.length) push({ undo });
  }
  const after = pastOff(rows);
  const back = rows.filter((r) => r.set && off.has(r.op) && !after.has(r.op));
  return { changed: true, say: back.length ? `Back in place: ${back.length === 1 ? back[0].say : `${back.length} changes`}.` : 'Nothing is different.' };
}
route('GET', '/api/takes/{take}/edits', (req, res, { take }, url) => {
  if (takeOk(res, take, prof(url))) send(res, 200, env('edits list', pastView(take, prof(url))));
});
// The Shorts a person chooses, by the rule of src/rushes/shorts_choice.py. Sentence 4 opens the video as well.
const shortsOf = new Map();
const SAID = ['Welcome to this short sample.', 'It shows how a take becomes a video.', 'First we cut the pauses.', 'Then the picture gets its look.', 'Here is the part that surprises people.', 'The captions follow the words as they are said.', 'And that is the whole idea.'];
function shortsView(take) {
  const chosen = shortsOf.get(take) ?? [];
  let t = 0;
  const sentences = [4, 0, 1, 2, 3, 4, 5, 6].map((id, i) => ({ id, t0: t, t1: (t += 4 + SAID[id].length / 12), text: SAID[id], opening: i === 0 }));
  const rows = chosen.map((c) => {
    if (c.to > 6 || c.from > 6) return { ...c, message: `There is no sentence ${Math.max(c.from, c.to)} in this recording.`, fix: 'choose again' };
    const pairs = sentences.flatMap((a) => sentences.filter((b) => a.id === c.from && b.id === c.to && a.t0 <= b.t0 && (a.id !== b.id || a === b)).map((b) => [a, b]));
    const [a, b] = pairs.sort((x, y) => x[1].t1 - x[0].t0 - (y[1].t1 - y[0].t0))[0];
    return { ...c, t0: a.t0, t1: b.t1, dur: b.t1 - a.t0, text: sentences.filter((x) => x.t0 >= a.t0 && x.t1 <= b.t1).map((x) => x.text).join(' '), chosen: true };
  });
  return { sentences, chosen: rows, changed: !!chosen.length, off: false, written: true };
}
route('GET', '/api/takes/{take}/shorts', (req, res, { take }, url) => {
  if (takeOk(res, take, prof(url))) send(res, 200, env('edits shorts', shortsView(take)));
});
route('POST', '/api/takes/{take}/shorts', async (req, res, { take }, url) => {
  if (!takeOk(res, take, prof(url))) return;
  const b = (await body(req)) ?? {};
  if (!Array.isArray(b.shorts)) return fail(res, 400, 'edits shorts', 'usage', 'shorts is a list of passages', '"shorts": [{"from": 3, "to": 10}]');
  shortsOf.set(take, b.shorts);
  send(res, 200, env('edits shorts', shortsView(take)));
});
route('GET', '/api/takes/{take}/edits/compare', (req, res, { take }, url) => {
  if (!takeOk(res, take)) return;
  const { rows } = pastOf(take);
  const at = (op) => { const part = op ? rows.slice(0, rows.findIndex((r) => r.op === op) + 1) : rows; const off = pastOff(part); return new Map(part.filter((r) => r.set && !off.has(r.op)).map((r) => [r.set[0], r])); };
  const [a, b] = [at(url.searchParams.get('a')), at(url.searchParams.get('b'))];
  const WORD = { cut: 'A cut', keep: 'A sentence that stays', captions: 'A caption', cold_open: 'The opening', profile: 'A taste setting' };
  const rowsOf = [...new Set([...a.keys(), ...b.keys()])].filter((k) => a.has(k) !== b.has(k));
  send(res, 200, env('edits compare', { differences: rowsOf.map((k) => ({ entry: k, say: `${WORD[k.split('/')[0]] ?? 'A graphic'}: only in the ${a.has(k) ? 'first' : 'second'}`, was: a.get(k)?.say ?? null, now: b.get(k)?.say ?? null })) }));
});
route('POST', '/api/takes/{take}/edits', async (req, res, { take }, url) => {
  if (!takeOk(res, take, prof(url))) return;
  const b = (await body(req)) ?? {};
  if (!['undo', 'redo', 'back', 'name', 'forget'].includes(b.action)) return fail(res, 400, 'edits step', 'usage', 'There is no such step.', 'Use undo, redo, back, name or forget.');
  if (b.action !== 'name' && b.op !== 'start' && !pastOf(take).rows.some((r) => r.op === b.op)) return fail(res, 400, 'edits step', 'usage', 'This change is not in the history.', 'Reload the page.');
  const done = pastStep(take, b);
  const seen = pastView(take, prof(url));
  send(res, 200, env('edits step', { ops: [], ask: [], written: seen.written, effect: seen.waiting ?? pastEffect([]), ...done, edits: seen }));
});

// The recorded fixture has one playable master. Both example versions preview that same media.
const histories = new Map();
function historyOf(take, profile) {
  const key = runDir(take, profile);
  if (!histories.has(key)) {
    const file = mockOutput(take, profile, 'out/master.mp4') ?? path.join(key, 'out/master.mp4');
    const outputs = [{ kind: 'main', label: 'Main cut', path: 'out/master.mp4', duration_s: 60, width: 1920, height: 1080, aspect: '16:9' }];
    histories.set(key, exists(file) ? [1, 2].map((n) => ({
      n, version: `versions/${n}`, at: new Date().toISOString(), run: `run-${n}`, stages: ['render'], decisions: [],
      summary: n === 1 ? 'Rendered the main cut.' : 'Rendered a shorter cut.', outputs, size_bytes: fs.statSync(file).size, pinned: false,
    })) : []);
  }
  return histories.get(key);
}
route('GET', '/api/takes/{take}/versions', (req, res, { take }, url) => {
  if (takeOk(res, take, prof(url))) send(res, 200, env('version list', { versions: historyOf(take, prof(url)) }));
});
route('GET', '/api/takes/{take}/versions/compare', (req, res, { take }, url) => {
  if (!takeOk(res, take, prof(url))) return;
  const versions = historyOf(take, prof(url));
  const [a, b] = ['a', 'b'].map((key) => versions.find((v) => v.n === Number(url.searchParams.get(key))));
  if (!a || !b) return fail(res, 400, 'version compare', 'usage', 'unknown version', 'choose two versions');
  send(res, 200, env('version compare', { a, b, edits_changed: a.version === b.version ? [] : ['cut'] }));
});
route('POST', '/api/takes/{take}/versions/{n}/revert', (req, res, { take, n }, url) => {
  if (!takeOk(res, take, prof(url))) return;
  const versions = historyOf(take, prof(url));
  const target = versions.find((v) => v.n === Number(n));
  if (!target) return fail(res, 400, 'version revert', 'usage', 'unknown version', 'choose a kept version');
  const turn = { ...target, n: versions.length + 1, at: new Date().toISOString(), run: null, stages: [], reverted_to: target.n, summary: `Went back to version ${n}.` };
  versions.push(turn);
  send(res, 200, env('version revert', { turn, restored: target.version, edits_before: null, next: 'status' }));
});

route('GET', '/api/takes/{take}/status', (req, res, p, url) => {
  const profile = statusProfile(ROOT, runs, p.take, url);
  if (!takeOk(res, p.take, profile)) return;
  const f = path.join(runDir(p.take, profile), 'state.json');
  const turns = CAPS.versions ? historyOf(p.take, profile) : [];
  return exists(f) ? send(res, 200, env('status', { ...schedStatus(readJson(f)), turns, versions: turns })) : fail(res, 404, 'status', 'usage', 'no run yet', `rushes run ${p.take}`);
});
// The same reviewed keys as serve (rushes.setkeys.SAFE_SET_KEYS; tests/test_ui_mock_keys.py keeps them equal).
const MOCK_SAFE_SET = new Set([...readJson(path.join(HERE, 'safe-set-keys.json')), ...(CAPS.cam_corner ? ['camoverlay.corner'] : [])]);
// Use --no-service for a disabled choice or --copilot-failed to exercise a service failure after a permitted start.
function copilotReport(level) {
  if (!level || level === 'off') return;
  const report = { level, suggestions: [], applied: [], rounds: [], calls: 1, seconds: 2 };
  if (argv.includes('--copilot-failed')) return { ...report, stopped: 'TimeoutError' };
  const decision = { id: 'cut:0123456789', rev: '12345678', action: 'reject' };
  const reason = 'The next line repeats this introduction more clearly.';
  const active = level === 'run-it';
  return {
    ...report, calls: 3, brief: { topic: 'An introduction to the sample take', audience: 'New viewers', hook: 'Start with the result.', pace: 'Keep the opening short.' },
    suggestions: [{ decision, reason, active }],
    applied: active ? [{ ...decision, reason }] : [],
    rounds: [[{ time: 5.2, kind: 'sound', reason: 'Check the pause before the next sentence.' }]],
  };
}
function lastCopilot(take, profile) {
  return [...runs.values()].findLast(r => r.take === take && r.profile === profile && '_copilot' in r)?._copilot;
}

const RUN_KEYS = ['copilot', 'profile', 'from', 'to', 'only', 'set', 'force', 'no_signoff', 'tier', 'height'];
async function startFrom(req, res, p, filterFn) {
  const b = await body(req);
  if (!b) return fail(res, 400, 'serve run', 'usage', 'bad JSON', 'send a JSON body');
  const allowed = new Set([...RUN_KEYS, ...(CAPS.signoff ? ['signoff'] : []), ...(filterFn.rerun ? ['stage'] : [])]);
  const unknown = Object.keys(b).filter((k) => !allowed.has(k));
  if (unknown.length) return fail(res, 400, 'serve run', 'usage', `unknown key ${unknown.join(', ')}`, `the run body takes ${[...allowed].join(', ')}`);
  if ('signoff' in b && b.signoff !== true) return fail(res, 400, 'serve run', 'usage', `signoff ${JSON.stringify(b.signoff)}`, '"signoff": true, or "no_signoff": true to render without');
  if (b.signoff && b.no_signoff) return fail(res, 400, 'serve run', 'usage', 'signoff and no_signoff together', 'send one of them');
  const profile = b.profile ?? 'talking-head';
  if (!takeOk(res, p.take, profile)) return;
  const level = b.copilot ?? 'off';
  if (!['off', 'advise', 'run-it'].includes(level) || (level !== 'off' && (b.tier === 'draft' || filterFn(b) || b.from || b.to))) {
    return fail(res, 400, 'serve run', 'usage', 'Invalid co-pilot choice', 'Choose Off, Advise or Run it on a full run.');
  }
  if (b.tier === 'draft' && !CAPS.draft) return fail(res, 501, 'serve run', 'usage', 'draft renders are not available yet (R1)', 'run the full tier');
  const busy = [...runs.values()].find((x) => x.take === p.take && x.profile === profile && ['running', 'paused'].includes(x.state));
  if (busy) return fail(res, 409, 'run', 'locked', 'another run holds the run folder', `wait for run ${busy.run_id} or cancel it`);
  // Like serve: `set` takes only reviewed keys (rushes.setkeys.SAFE_SET_KEYS); this is the subset the UI sends.
  const bad = (b.set ?? []).map((x) => String(x).split('=')[0]).find((k) => !MOCK_SAFE_SET.has(k));
  if (bad) return fail(res, 400, 'serve run', 'usage', `--set ${bad} is not allowed here`, 'use a reviewed key (rushes.setkeys)');
  if (b.tier === 'draft') {
    // R1: a draft run streams no events; it is polled through GET /api/runs/{id}.
    if (['from', 'to', 'only', 'no_signoff'].some((k) => b[k] != null)) return fail(res, 400, 'serve run', 'usage', 'a draft run takes no from/to/only/no_signoff', 'send tier, height and set only');
    const id = `${new Date().toISOString().replace(/[-:]/g, '').slice(0, 15)}-${crypto.randomBytes(4).toString('hex')}`;
    const d = { run_id: id, state: 'running', take: p.take, profile, argv: ['run', p.take, '--profile', profile, '--tier', 'draft'], pid: 40000 + runs.size, started: Date.now() / 1000, ended: null, exit_code: null, events_run: null, last_event: null, envelope: null, stderr_tail: '' };
    runs.set(id, d);
    setTimeout(() => finish(d, 'done', true), 2000 / Math.max(1, SPEED / 4));
    return send(res, 202, env('serve run', view(d)));
  }
  const flags = level === 'off' ? [] : ['--copilot', level];
  const r = startRun(p.take, profile, ['run', p.take, '--profile', profile, ...flags], filterFn(b));
  if (!r) return fail(res, 400, 'serve run', 'usage', 'this fixture has no events to replay', 'build it with make-fixture.mjs');
  r._copilot = copilotReport(level);
  send(res, 202, env('serve run', view(r)));
}
// Shared styles (#826, #827): `--hub <state>`, see hub.mjs; `--no-hub`: a serve without them.
CAPS.hub = !argv.includes('--no-hub');
if (CAPS.hub) hub({
  route, send, env, fail, body, sendFile, argv, takeExists,
  builtIn: () => BUILT_IN,
  profiles: { has: (n) => mockProfiles.has(n), set: (n, { about }) => { mockProfiles.set(n, mockProfiles.get(n) ?? ''); abouts.set(n, about); }, delete: (n) => { mockProfiles.delete(n); abouts.delete(n); } },
  startTry(take, profile, clip) {
    const id = `${new Date().toISOString().replace(/[-:]/g, '').slice(0, 15)}-${crypto.randomBytes(4).toString('hex')}`;
    const d = { run_id: id, state: 'running', take, profile, argv: ['run', take, '--tier', 'draft'], pid: 40000 + runs.size, started: Date.now() / 1000, ended: null, exit_code: null, events_run: null, last_event: null, envelope: null, stderr_tail: '' };
    runs.set(id, d);
    if (clip) tried.set(`${take}/${profile}`, clip);
    setTimeout(() => { if (d.state === 'running') finish(d, 'done', true); }, 12000 / SPEED);
    return view(d);
  },
});
route('POST', '/api/takes/{take}/run', (req, res, p) => startFrom(req, res, p, (b) => b.only ?? null));
route('POST', '/api/takes/{take}/rerun', (req, res, p) => startFrom(req, res, p, Object.assign((b) => [b.stage], { rerun: true })));

// FIXTURE-ONLY: the CC0 sample take has no face, so its run placed no graphic and no camera overlay. For #20
// (Arrange) the mock adds one lower third and one camera overlay in the review pack's own shape (ids follow
// rushes.decision-id/1); `--no-arrange` serves the pack as recorded.
const ARRANGE = !argv.includes('--no-arrange');
function arrangeFixture(pack) {
  if (!ARRANGE || pack.graphics?.length || pack.overlays?.length) return pack;
  // and one punch-in (the moves stage's shape, with its framing) so the crop can be dragged
  const m = { id: 'move:5d1e7c3a90', rev: '2b7f4c1d', n: 1, anchor: 'take', key: ['punch-in', 'main', 9200], kind: 'punch-in', out0: 8.6, out1: 12.4, src: 9.2, scale0: 1.18, scale1: 1.18, ease: 'hold', reason: '1.18x punch-in at the jump cut: covers the jump cut', ref: 'move:5d1e7c3a90', stale: false, centre: [[0.5, 0.42], [0.5, 0.42]] };
  const g = { id: 'graphic:lower-third:4a7c19e2b0', rev: '1f0c2a9e', n: 1, anchor: 'take', key: ['lower-third', { sid: 0 }], kind: 'lower-third', template: 'lower-third', params: { name: 'Sample Speaker', title: 'Example take' }, out0: 0.5, out1: 6.5, f0: 15, f1: 195, src: 0.8, box: { x: 0.04, y: 0.74, w: 0.36, h: 0.14 }, stale: false };
  const o = { id: 'overlay:camoverlay:9b3e2d7a41', rev: '6c2d8e10', n: 1, anchor: 'take', key: ['camoverlay', 'camoverlay', 0], kind: 'camoverlay', owner: 'camoverlay', out0: 0, out1: pack.runtime, src0: 0.3, src1: 51, box: { x: 0.755, y: 0.6, w: 0.22, h: 0.375 }, stale: false };
  // and the second move the fixture agent says it was unsure about (agent-events.json, 62%), so Review has one "Unsure"
  const m2 = { id: 'move:7a2f10c3d4', rev: '9d1e5b7a', n: 2, anchor: 'take', key: ['punch-in', 'main', 21000], kind: 'punch-in', out0: 21.0, out1: 24.0, src: 26.4, scale0: 1.0, scale1: 1.08, ease: 'ease', reason: '1.08x punch-in: tightens a long pause', ref: 'move:7a2f10c3d4', stale: false, centre: [[0.5, 0.45], [0.5, 0.45]] };
  return { ...pack, graphics: [g], overlays: [o], moves: [m, m2], counts: { ...pack.counts, graphics: 1, overlays: 1, moves: 2 } };
}
route('GET', '/api/takes/{take}/review-pack', (req, res, p, url) => {
  if (!takeOk(res, p.take, prof(url))) return;
  const f = path.join(runDir(p.take, prof(url)), 'work', 'draft', 'review.json');
  return exists(f) ? send(res, 200, env('review-pack', arrangeFixture(readJson(f)))) : fail(res, 400, 'review-pack', 'usage', 'no work/edl.json yet', `rushes run ${p.take} --to cut`);
});
const fbKey = (p) => p.take; // like serve: one feedback file per take (<take>/feedback.json), whatever the profile
const fbRev = (file) => file ? crypto.createHash('sha256').update(JSON.stringify(file)).digest('hex').slice(0, 16) : 'none';
const fbChanged = (res, command) => send(res, 409, {
  ...env(command, null, err('locked', 'The saved choices changed.', 'Load them again.')), data: { code: 'changed' },
});
const notYet = (res, cmd) => fail(res, 501, cmd, 'usage', 'feedback is not available yet (R3)', 'it comes with the R3 feedback step');
// The rushes.feedback/1 shape (schema/artifacts/feedback.json), checked as strictly as the real file: no unknown keys.
const FB_ID = /^(cut|removed|chapter|caption|move|cover|broll|card|layout|intro|music|ambience|sfx|graphic:[a-z0-9-]+|overlay:[a-z0-9-]+):[0-9a-f]{7,}(-[0-9]+)?$/;
const FB_DEC_KEYS = new Set(['id', 'action', 'rev', 'key', 'text', 'title', 'params', 'hold', 'place', 'note', 'edges', 'time']);
const FB_PLACES = new Set(['top-left', 'top-right', 'bottom-left', 'bottom-right', 'top-center', 'bottom-center', 'center']);
const FB_CHANGE = { caption: ['text'], chapter: ['title'], graphic: ['params', 'hold', 'place', 'time'], overlay: ['params'], move: ['params'], cut: ['edges'], broll: ['hold', 'time'] };
// rushes.feedback.move_params_errors: a move's framing is {centre: [x, y] (0-1), scale (1-3)}
const MOVE_SCALE_MAX = 3;
function moveParamsErrors(p) {
  if (!p || typeof p !== 'object' || Array.isArray(p) || !Object.keys(p).length) return ['params must name centre and/or scale'];
  const errs = Object.keys(p).filter((k) => !['centre', 'scale'].includes(k)).map((k) => `params.${k} is not a move's framing`);
  const num = (v) => typeof v === 'number' && Number.isFinite(v);
  if ('centre' in p && !(Array.isArray(p.centre) && p.centre.length === 2 && p.centre.every((v) => num(v) && v >= 0 && v <= 1))) errs.push('params.centre must be [x, y], each 0-1');
  if ('scale' in p && !(num(p.scale) && p.scale >= 1 && p.scale <= MOVE_SCALE_MAX)) errs.push(`params.scale must be a number 1-${MOVE_SCALE_MAX}`);
  return errs;
}
function feedbackErrors(b, pack = null) {
  const errs = [];
  if (!b || typeof b !== 'object') return ['not an object'];
  for (const k of Object.keys(b)) if (!['schema', 'decisions', 'notes', 'text', 'profile'].includes(k)) errs.push(`unknown key ${k}`);
  // rushes.feedback.profile_errors: per-take profile values, reviewed keys only (the captions band: captions.position)
  if (b.profile !== undefined) {
    if (!b.profile || typeof b.profile !== 'object' || Array.isArray(b.profile)) errs.push('profile must be an object');
    else for (const k of Object.keys(b.profile)) if (!MOCK_SAFE_SET.has(k)) errs.push(`profile: ${k}: not a profile key a take may set`);
    if (typeof b.profile?.['captions.position'] === 'number' && !(b.profile['captions.position'] >= 0.1 && b.profile['captions.position'] <= 0.98)) errs.push('profile: captions.position must be 0.1-0.98');
  }
  const seen = new Set();
  if (b.schema !== undefined && b.schema !== 'rushes.feedback/1') errs.push('schema must be rushes.feedback/1');
  const ids = pack ? new Map(Object.values(pack).filter(Array.isArray).flat().filter((x) => x && typeof x.id === 'string').map((x) => [x.id, x])) : null;
  for (const [i, d] of (b.decisions ?? []).entries()) {
    const entry = ids?.get(d.id);
    // like serve (feedback.save): with a pack, each id must be one of it (without one, apply checks later)
    if (ids && !entry) errs.push(`decision ${i}: unknown decision id ${JSON.stringify(d.id)}`);
    for (const k of Object.keys(d)) if (!FB_DEC_KEYS.has(k)) errs.push(`decision ${i}: unknown key ${k}`);
    if (seen.has(d.id)) errs.push(`decision ${d.id} appears twice`);
    seen.add(d.id);
    if (!FB_ID.test(d.id ?? '')) errs.push(`decision ${i}: id ${d.id} is not a review-pack id`);
    if (!['approve', 'reject', 'change'].includes(d.action)) errs.push(`decision ${i}: action ${d.action}`);
    if (d.place !== undefined && !FB_PLACES.has(d.place)) errs.push(`decision ${i}: place ${d.place}`);
    const given = ['text', 'title', 'params', 'hold', 'place', 'edges', 'time'].filter((f) => f in d);
    if (d.action === 'change') {
      const allowed = FB_CHANGE[String(d.id).split(':', 1)[0]] ?? [];
      if (!given.length || given.some((f) => !allowed.includes(f))) errs.push(`decision ${i}: change ${given.join(',') || '(nothing)'} not taken by ${d.id}`);
      if (d.params && String(d.id).startsWith('overlay:')) {
        const owner = entry?.owner ?? String(d.id).split(':')[1]; // the pack entry's owner, as serve reads it
        for (const k of Object.keys(d.params)) if (!MOCK_SAFE_SET.has(`${owner}.${k}`)) errs.push(`decision ${i}: ${owner}.${k}: not a profile key a take may set (rushes.setkeys.SAFE_SET_KEYS)`);
      }
      if (String(d.id).startsWith('move:') && 'params' in d) errs.push(...moveParamsErrors(d.params).map((m) => `decision ${i}: ${m}`));
    } else if (given.length) errs.push(`decision ${i}: ${given.join(',')} only go with change`);
  }
  for (const [i, n] of (b.notes ?? []).entries()) {
    for (const k of Object.keys(n)) if (!['t', 'text', 'scope', 'mark'].includes(k)) errs.push(`note ${i}: unknown key ${k}`);
    if (typeof n.t !== 'number' || n.t < 0 || typeof n.text !== 'string') errs.push(`note ${i}: needs t and text`);
    if (n.scope !== undefined && !['video', 'always'].includes(n.scope)) errs.push(`note ${i}: scope video or always`);
    // like the schema (feedback.json notes.mark, #601): a shape in fractions of the picture, what it points at
    if (n.mark !== undefined) {
      const m = n.mark;
      const frac = (v) => typeof v === 'number' && v >= 0 && v <= 1;
      if (!m || typeof m !== 'object' || !['circle', 'box', 'arrow'].includes(m.shape) || !['x0', 'y0', 'x1', 'y1'].every((k) => frac(m[k]))) errs.push(`note ${i}: mark needs a shape and x0, y0, x1, y1 in 0..1`);
      else {
        for (const k of Object.keys(m)) if (!['shape', 'x0', 'y0', 'x1', 'y1', 'src', 'version', 'decisions'].includes(k)) errs.push(`note ${i}: mark: unknown key ${k}`);
        if (m.decisions !== undefined && (!Array.isArray(m.decisions) || m.decisions.length > 16 || !m.decisions.every((d) => typeof d === 'string'))) errs.push(`note ${i}: mark decisions: at most 16 ids`);
      }
    }
  }
  if (b.text !== undefined && typeof b.text !== 'string') errs.push('text must be a string');
  return errs;
}

route('GET', '/api/takes/{take}/feedback', (req, res, p, url) => {
  if (!CAPS.feedback) return notYet(res, 'feedback show');
  if (!takeOk(res, p.take, prof(url))) return;
  const file = feedback.get(fbKey(p));
  send(res, 200, env('feedback show', { ...(file ?? { schema: 'rushes.feedback/1', decisions: [], notes: [] }), rev: fbRev(file) }));
});
route('POST', '/api/takes/{take}/feedback', async (req, res, p, url) => {
  if (!CAPS.feedback) return notYet(res, 'feedback save');
  if (!takeOk(res, p.take, prof(url))) return;
  const b = await body(req);
  const pf = path.join(runDir(p.take, prof(url)), 'work', 'draft', 'review.json');
  // like serve: an entry the applied-log holds is not checked again (a re-run renamed the piece it named)
  const log = appliedLog.get(fbKey(p)) ?? new Set();
  const fresh = Array.isArray(b?.decisions) ? { ...b, decisions: b.decisions.filter((d) => !log.has(JSON.stringify(d))) } : b;
  const bad = feedbackErrors(fresh, exists(pf) ? arrangeFixture(readJson(pf)) : null);
  if (bad.length) return fail(res, 400, 'feedback save', 'usage', `bad feedback: ${bad.join('; ')}`, 'use the ids and fields of the current review pack');
  if (url.searchParams.has('rev') && url.searchParams.get('rev') !== fbRev(feedback.get(fbKey(p)))) return fbChanged(res, 'feedback save');
  const fb = { schema: 'rushes.feedback/1', ...(b.decisions ? { decisions: b.decisions } : { decisions: [] }), notes: b.notes ?? [], ...(b.text ? { text: b.text } : {}), ...(b.profile ? { profile: b.profile } : {}) };
  feedback.set(fbKey(p), fb);
  // like serve: the file is the take's own <take>/feedback.json
  send(res, 200, env('feedback save', { path: path.join(ROOT, p.take, 'feedback.json'), ...fb, rev: fbRev(fb) }));
});
// The mock's own, serve has nothing like it: the take as nobody has reviewed it. Saving empty feedback is not enough: what
// was applied stays in the log and in the edits, and the same change applied again then changes nothing.
route('POST', '/api/mock/forget/{take}', (req, res, p) => {
  for (const kept of [feedback, appliedLog, edits]) kept.delete(fbKey(p));
  send(res, 200, env('mock forget', { take: p.take }));
});
// Like serve (`rushes feedback apply`): maps the saved feedback onto edits.json and answers what changed; it starts
// no run (the studio re-runs the take when edits.json changed; the cache picks the stages).
route('POST', '/api/takes/{take}/feedback/apply', async (req, res, p, url) => {
  if (!CAPS.feedback) return notYet(res, 'feedback apply');
  if (!takeOk(res, p.take, prof(url))) return;
  // like serve: edits.json is the take's, so a live run of ANY profile of the take refuses apply
  const busy = [...runs.values()].find((x) => x.take === p.take && ['running', 'paused'].includes(x.state));
  if (busy) return fail(res, 409, 'feedback apply', 'locked', `run ${busy.run_id} (${busy.take}, ${busy.profile}) is using the take's edits.json`, `wait for run ${busy.run_id} or cancel it`);
  const request = await body(req);
  if (request?.copilot) {
    const report = lastCopilot(p.take, prof(url));
    const item = report?.suggestions.find(s => s.decision.id === request.copilot.id && s.decision.rev === request.copilot.rev);
    if (!item || !['apply', 'undo'].includes(request.action)) return fail(res, 400, 'feedback apply', 'usage', 'Unknown suggestion', 'Review the latest run.');
    const active = request.action === 'apply';
    const changed = active !== item.active;
    item.active = active;
    return send(res, 200, env('feedback apply', { edits_changed: changed, applied: active ? [item.decision] : [], conflicts: [], warnings: [] }));
  }
  const fb = feedback.get(fbKey(p));
  if (request?.rev !== undefined && (request.rev !== fbRev(fb) || !isDeepStrictEqual(request.feedback, fb))) return fbChanged(res, 'feedback apply');
  if (request?.dry_run && request.feedback) {
    const sections = [...(request.feedback.decisions ?? []).filter((d) => d.action !== 'approve').map((d) => ({ caption: 'captions', cut: 'cut', removed: 'cut' })[d.id.split(':')[0]] ?? 'profile'), ...Object.keys(request.feedback.profile ?? {}).map(() => 'profile')];
    return send(res, 200, env('feedback apply', { dry_run: true, applied: [], changes: [], conflicts: [], warnings: [], edits_changed: sections.length > 0, effect: pastEffect(sections) }));
  }
  if (request?.feedback && request.rev === undefined) return fail(res, 400, 'feedback apply', 'usage', 'Missing revision.', 'Send the saved revision.');
  if (!fb) return fail(res, 400, 'feedback apply', 'usage', `no feedback to apply: ${path.join(ROOT, p.take, 'feedback.json')} not found`, 'save feedback first');
  const changes = [];
  const applied = [];
  // like serve: an overlay's profile section is its pack entry's owner, not a part of its id
  const pf = path.join(runDir(p.take, prof(url)), 'work', 'draft', 'review.json');
  const pack = exists(pf) ? arrangeFixture(readJson(pf)) : null;
  const ownerOf = (id) => pack?.overlays?.find((o) => o.id === id)?.owner;
  // like serve: the applied-log (<run>/feedback_log.json) holds every entry applied before; those are skipped
  const log = appliedLog.get(fbKey(p)) ?? new Set();
  appliedLog.set(fbKey(p), log);
  const already = [];
  for (const d of fb.decisions ?? []) {
    if (log.has(JSON.stringify(d))) {
      already.push({ id: d.id, action: d.action });
      continue;
    }
    if (d.action !== 'approve') log.add(JSON.stringify(d));
    if (d.action === 'approve') continue;
    if (d.id.startsWith('overlay:') && !ownerOf(d.id)) return fail(res, 400, 'feedback apply', 'usage', `unknown decision id ${JSON.stringify(d.id)}`, 'use the ids of the current pack: rushes review-pack <take>');
    const ch = d.action === 'reject' ? [{ path: d.id.startsWith('overlay:') ? `profile.${ownerOf(d.id)}.enabled` : d.id.split(':')[0], op: 'set', value: d.id.startsWith('overlay:') ? false : { hide: true } }] : Object.entries(d).filter(([k]) => ['text', 'title', 'params', 'hold', 'place', 'edges'].includes(k)).flatMap(([k, v]) => (d.id.startsWith('overlay:') && k === 'params' ? Object.entries(v).map(([pk, pv]) => ({ path: `profile.${ownerOf(d.id)}.${pk}`, op: 'set', value: pv, scope: 'this take' })) : [{ path: d.id.split(':')[0], op: 'set', value: { [k]: v } }]));
    for (const c of ch) c.source = d.id;
    applied.push({ id: d.id, action: d.action, changes: ch });
    pastOf(p.take).rows.push(pastRow('person', { say: d.action === 'reject' ? `Left out ${d.id.split(':')[0]}` : `Changed ${d.id.split(':')[0]}`, set: [d.id], section: d.id.startsWith('caption') ? 'captions' : 'profile' }));
    changes.push(...ch);
  }
  const takeValues = edits.get(fbKey(p)) ?? {};
  for (const [k, v] of Object.entries(fb.profile ?? {})) {
    if (JSON.stringify(takeValues[k]) === JSON.stringify(v)) continue; // like serve: a value edits.json already holds changes nothing
    takeValues[k] = v;
    changes.push({ path: `profile.${k}`, op: 'set', value: v, scope: 'this take', source: 'profile' });
  }
  edits.set(fbKey(p), takeValues);
  const changed = changes.length > 0;
  // like serve (feedback.rerun_from): the earliest stage what apply wrote touches, a reject included. An overlay's
  // reject sets <owner>.enabled, which picture reads for the camera overlay; captions.position is read by broll first.
  const STAGE_OF = { cut: 'cut', removed: 'cut', chapter: 'plan', caption: 'captions', graphic: 'graphics', move: 'moves', broll: 'broll', card: 'cards', layout: 'layout', sfx: 'sfx', music: 'audio', ambience: 'audio' };
  const stageOf = (id) => (id.startsWith('overlay:') ? (ownerOf(id) === 'camoverlay' ? 'picture' : ownerOf(id)) : STAGE_OF[id.split(':')[0]]);
  const ORDER = ['ingest', 'analyze', 'transcribe', 'retakes', 'plan', 'cut', 'scan', 'picture', 'broll', 'cards', 'layout', 'audio', 'moves', 'matte', 'skin', 'bokeh', 'camoverlay', 'graphics', 'chapterstrip', 'captions', 'sfx', 'render'];
  const touched = [...applied.map((a) => stageOf(a.id)), ...(changes.some((c) => c.source === 'profile') ? ['broll'] : [])].filter(Boolean);
  const rerunFrom = changed && touched.length ? ORDER.find((x) => touched.includes(x)) : null;
  send(res, 200, env('feedback apply', { applied, approved: (fb.decisions ?? []).filter((d) => d.action === 'approve').map((d) => ({ id: d.id })), already, conflicts: [], changes, profile_changes: Object.fromEntries(changes.filter((c) => c.path.startsWith('profile.')).map((c) => [c.path.slice(8), c.value])), for_agent: { notes: fb.notes ?? [], text: fb.text ?? null, unmapped: [] }, proposals: [], profile_proposal: {}, edits_changed: changed, edits: path.join(ROOT, p.take, 'edits.json'), dry_run: false, rerun_from: rerunFrom, next: changed ? `rushes run ${p.take}` : null, warnings: [] }));
});
// Like serve (`rushes feedback parse`, #453): a typed direction as proposed changes. The mock knows a few of the
// parser's forms (remove this, put this back, the captions or the camera to a place); the rest is NOT applied, as
// serve answers with no language model set up.
route('POST', '/api/takes/{take}/feedback/parse', async (req, res, p, url) => {
  if (!CAPS.feedback) return notYet(res, 'feedback parse');
  if (!takeOk(res, p.take, prof(url))) return;
  const b = (await body(req)) ?? {};
  if (typeof b.text !== 'string') return fail(res, 400, 'feedback parse', 'usage', 'text must be a string', '"text": "..."');
  const pf = path.join(runDir(p.take, prof(url)), 'work', 'draft', 'review.json');
  const pack = exists(pf) ? arrangeFixture(readJson(pf)) : { cuts: [], removed: [] };
  const all = Object.values(pack).filter(Array.isArray).flat().filter((x) => x && typeof x.id === 'string');
  // like the server's grammar, the WHOLE direction must match (after "please" and end punctuation); a question never does
  const low = b.text.toLowerCase().trim().replace(/[.!]+$/, '').replace(/^please,? |,? please$/, '').trim();
  const ok = (changes) => send(res, 200, env('feedback parse', { understood: true, via: 'rules', changes, message: changes.map((c) => c.say).join('; '), text: b.text }));
  if (low.startsWith('captions: key lines only')) return ok([{ stage: 'captions', say: 'Caption key lines only', profile: { 'captions.mode': 'emphasis' } }]);
  const sel = all.find((x) => x.id === b.id);
  const m = low.match(/^(?:(?:move|put) )?(?:the )?captions (?:to|at|in) the (top|middle|bottom)$/);
  if (m) return ok([{ profile: { 'captions.position': { top: 0.2, middle: 0.55, bottom: 0.879 }[m[1]] }, say: `Put the captions at the ${m[1]}`, stage: 'broll', t: null }]);
  if (/^(?:put|bring) (?:this|it|that) back$|^restore (?:this|it|that)$/.test(low) && sel?.id.startsWith('removed:')) return ok([{ decision: { id: sel.id, rev: sel.rev, action: 'reject' }, say: `Put back “${sel.text}”`, stage: 'cut', t: null }]);
  const onScreen = (x) => typeof x.out0 === 'number' && x.out0 <= (b.at ?? -1) && (b.at ?? -1) < x.out1;
  const target = sel ?? all.find((x) => x.id.startsWith('cut:') && onScreen(x));
  if (/^(?:remove|delete|get rid of|cut) (?:this|it|that)$|^take (?:this|it|that) out$/.test(low) && target) return ok([{ decision: { id: target.id, rev: target.rev, action: 'reject' }, say: `Remove ${target.id.startsWith('cut:') ? `piece ${target.n}` : 'it'}`, stage: target.id.startsWith('cut:') ? 'cut' : null, t: target.out0 ?? null }]);
  send(res, 200, env('feedback parse', { understood: false, via: null, changes: [], text: b.text, message: 'NOT applied: Rushes did not understand this; it understands longer or shorter by some seconds, remove this, put this back, and move the camera or the captions to a place. There is no language model set up ([llm] in the profile) to read it. It stays a note for whoever drives Rushes.' }));
});
route('GET', '/api/takes/{take}/signoff',(req, res, p, url) => takeOk(res, p.take, prof(url)) && send(res, 200, env('signoff status', signoffData(p.take, prof(url)))));
route('POST', '/api/takes/{take}/signoff/{group}', async (req, res, p) => {
  const b = (await body(req)) ?? {};
  const profile = b.profile ?? 'talking-head';
  if (!takeOk(res, p.take, profile)) return;
  const groups = defaultSignoff(p.take, profile);
  const i = groups.findIndex((g) => g.group === p.group);
  if (i < 0) return fail(res, 404, 'signoff', 'usage', 'unknown group', 'cut, look or package');
  if (!groups.slice(0, i).every((g) => g.state === 'signed')) return fail(res, 400, 'signoff', 'usage', `sign ${groups[i - 1].group} first`, `rushes signoff ${groups[i - 1].group} ${p.take}`);
  if (groups[i].missing.length) return fail(res, 400, 'signoff', 'usage', `${p.group} covers stages that have not finished: ${groups[i].missing.join(', ')}`, `rushes run ${p.take}`);
  Object.assign(groups[i], { state: 'signed', at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), note: b.note ?? '', changed: [] });
  send(res, 200, env(`signoff ${p.group}`, signoffData(p.take, profile, p.group)));
});
const KEEP_ROWS = [
  { key: 'captions.position', label: 'Caption height on the frame', was: '88 %', now: '70 %', why: 'You set this while editing', current: 0.879, proposed: 0.7 },
  { key: 'cut.max_pause', label: 'Longest pause kept', was: '0.9 s', now: '0.4 s', why: 'You set this while editing', current: 0.9, proposed: 0.4 },
  { key: 'sound.music', label: 'Music', was: 'auto', now: 'none', why: 'You set this while editing', current: 'auto', proposed: 'none' },
];
function keepData(take, profile) {
  const given = keepAnswers.get(`${take}/${profile}`);
  const rows = KEEP_ROWS.filter((r) => given?.[r.key] !== 'always').map((r) => ({ ...r, answer: given?.[r.key] ?? null }));
  return { profile, own: !KEEP_BUILT_IN, copy_name: `my-${profile}`, accepted: true, answered: !!given, ask: !given, rev: `r${rows.length}`, rows, blocked_by_lock: [], picture: true };
}
route('GET', '/api/takes/{take}/keep', (req, res, p, url) => takeOk(res, p.take, prof(url)) && send(res, 200, env('keep', keepData(p.take, prof(url)))));
route('POST', '/api/takes/{take}/keep', async (req, res, p, url) => {
  const b = (await body(req)) ?? {};
  if (!takeOk(res, p.take, prof(url))) return;
  const k = `${p.take}/${prof(url)}`;
  const answers = b.close ? {} : (b.answers ?? {});
  const written = Object.keys(answers).filter((key) => answers[key] === 'always');
  if (written.length && KEEP_BUILT_IN && !b.name) return fail(res, 400, 'keep', 'usage', `${prof(url)} is built in, so it is not changed`, 'save a copy under a name of your own');
  if (b.name === 'taken') return fail(res, 400, 'keep', 'usage', 'there is already a taste named taken', 'choose another name');
  keepAnswers.set(k, { ...(keepAnswers.get(k) ?? {}), ...answers });
  send(res, 200, env('keep', { profile: b.name ?? prof(url), file: null, written, undo: written.length && !b.name ? 1 : null, answers }));
});
route('POST', '/api/profiles/{profile}/restore', async (req, res, p) => {
  for (const [k, given] of keepAnswers) if (k.endsWith(`/${p.profile}`)) keepAnswers.set(k, Object.fromEntries(Object.entries(given).filter(([, a]) => a !== 'always')));
  send(res, 200, env('profile restore', { profile: p.profile, restored: (await body(req))?.n }));
});
route('GET', '/media/{take}/{profile}/keep/{view}', (req, res, p) => {
  if (takeOk(res, p.take, p.profile)) sendFile(req, res, path.join(runDir(p.take, p.profile), 'mock', 'beforeafter', `bokeh-${p.view}.png`));
});
route('GET', '/api/takes/{take}/qa', (req, res, p, url) => {
  if (!takeOk(res, p.take, prof(url))) return;
  const f = path.join(runDir(p.take, prof(url)), 'out', 'qa.json');
  const copilot = lastCopilot(p.take, prof(url));
  return exists(f) || copilot ? send(res, 200, env('serve qa', { ...(exists(f) ? readJson(f) : {}), copilot })) : fail(res, 404, 'serve qa', 'usage', 'no out/qa.json yet', `rushes run ${p.take}`);
});
// The recording's own waveform (of=source): the video's bars where its pieces lie in the take, a low murmur between them.
function recordingPeaks(video, pieces, n) {
  const duration = Math.max(...pieces.map((x) => x.src1)) + 5;
  const peaks = Array.from({ length: n }, (_, i) => {
    const t = ((i + 0.5) / n) * duration;
    const on = pieces.find((x) => t >= x.src0 && t < x.src1);
    const bar = on && video.peaks[Math.floor(((on.out0 + t - on.src0) / video.duration) * video.peaks.length)];
    return bar || [-0.03 - 0.02 * Math.sin(t * 9) ** 2, 0.03 + 0.02 * Math.sin(t * 7) ** 2];
  });
  return { ...video, source: 'work/voice.wav', from: 'source', duration, peaks };
}
route('GET', '/api/takes/{take}/data/{name}', (req, res, p, url) => {
  if (!takeOk(res, p.take, prof(url))) return;
  const file = { words: 'work/words_out.json', edl: 'work/edl.json', peaks: 'work/peaks.json' }[p.name];
  if (!file) return fail(res, 404, 'serve data', 'usage', 'unknown data', 'words, edl or peaks');
  const f = path.join(runDir(p.take, prof(url)), file);
  if (p.name === 'peaks' && url.searchParams.get('of') === 'source' && exists(f)) return send(res, 200, env('serve data', recordingPeaks(readJson(f), readJson(path.join(path.dirname(f), 'edl.json')).pieces, Number(url.searchParams.get('n') ?? 2000))));
  return exists(f) ? send(res, 200, env('serve data', readJson(f))) : fail(res, 404, 'serve data', 'usage', `no ${file} yet`, `rushes run ${p.take}`);
});
route('POST', '/api/takes/{take}/open', async (req, res, p) => {
  const b = (await body(req)) ?? {};
  const profile = b.profile ?? 'talking-head';
  if (!takeOk(res, p.take, profile)) return;
  const dir = b.what === 'take' ? path.join(ROOT, p.take) : b.what === 'run' ? runDir(p.take, profile) : path.join(runDir(p.take, profile), 'out');
  if (!CAPS.open_folder) return fail(res, 403, 'serve open', 'usage', `open it on the machine that runs Rushes: ${dir}`, 'copy the path', { file: dir });
  send(res, 200, env('serve open', { path: dir }));
});

// media
route('GET', '/media/{take}/{profile}/{what}', (req, res, p) => {
  if (!takeOk(res, p.take, p.profile)) return;
  const dir = path.join(ROOT, p.take);
  const mock = exists(path.join(dir, 'mock.json')) ? readJson(path.join(dir, 'mock.json')) : {};
  const rd = runDir(p.take, p.profile);
  let f = null;
  if (p.what === 'master') f = exists(path.join(rd, 'out', 'master.mp4')) ? path.join(rd, 'out', 'master.mp4') : mock.master && !mock.replay?.[p.profile] && path.resolve(REPO, mock.master);
  if (p.what === 'draft' && tried.has(`${p.take}/${p.profile}`)) return sendFile(req, res, tried.get(`${p.take}/${p.profile}`));
  if (p.what === 'draft') {
    if (!CAPS.draft) return fail(res, 404, 'serve media', 'usage', 'no draft (R1 is not merged yet)', 'play the master');
    f = exists(path.join(rd, 'work', 'draft', 'draft.mp4')) ? path.join(rd, 'work', 'draft', 'draft.mp4') : mock.draft && path.resolve(REPO, mock.draft);
  }
  if (!f || !exists(f)) return fail(res, 404, 'serve media', 'usage', `no ${p.what} yet`, `rushes run ${p.take}`);
  sendFile(req, res, f);
});
route('GET', '/media/{take}/{profile}/live/{file}', (req, res, p) => {
  if (!takeOk(res, p.take, p.profile)) return;
  const stage = p.file.replace(/\.jpg$/, '');
  const dir = path.join(runDir(p.take, p.profile), 'mock', 'live', stage);
  const files = exists(dir) ? fs.readdirSync(dir).filter((x) => x.endsWith('.jpg')).sort((a, b) => parseInt(a) - parseInt(b)) : [];
  if (!files.length) return fail(res, 404, 'serve media', 'usage', `no live frame for ${stage}`, 'wait for the stage to start');
  const k = stream(p.take, p.profile).liveCount[stage] ?? files.length - 1;
  sendFile(req, res, path.join(dir, files[Math.max(0, k) % files.length]), { 'Cache-Control': 'no-store' });
});
// Like serve (#455): which stages Before / after can show. The mock's skin stands for a finished run whose passed
// master removed work/mezz (below), so it is off with the reason and the run that keeps the pictures.
route('GET', '/api/takes/{take}/compare', (req, res, p, url) => {
  if (!takeOk(res, p.take, prof(url))) return;
  const why = 'the stage pictures (work/mezz) are removed once the master passes QA';
  const fix = `rushes run ${p.take} --profile ${prof(url)} --force --only skin bokeh --set render.keep_mezzanine=true`;
  const run = { only: ['skin', 'bokeh'], force: true, set: ['render.keep_mezzanine=true'] };
  send(res, 200, env('serve compare', { stages: [{ stage: 'skin', ok: false, why, fix, run }, { stage: 'bokeh', ok: true }, { stage: 'render', ok: true }] }));
});
route('GET', '/media/{take}/{profile}/beforeafter/{stage}', (req, res, p, url) => {
  if (!takeOk(res, p.take, p.profile)) return;
  if (url.searchParams.get('at') === null) return fail(res, 400, 'serve media', 'usage', 'at is required', 'add ?at=<seconds>');
  const viewName = url.searchParams.get('view') ?? 'side';
  const dir = path.join(runDir(p.take, p.profile), 'mock', 'beforeafter');
  const f = path.join(dir, `${p.stage}-${viewName}.png`);
  if (p.stage === 'skin')
    // The mock's skin pictures stand for a real run whose passed master removed work/mezz: answer as the server does.
    return fail(res, 404, 'serve media', 'usage', 'no skin picture for piece 3: the stage pictures (work/mezz) are removed once the master passes QA', 'rushes run <take> --profile talking-head --force --only skin bokeh --set render.keep_mezzanine=true');
  if (!exists(f)) return fail(res, 404, 'serve media', 'usage', `no picture for ${p.stage}`, 'stages with a picture: skin, bokeh, render');
  sendFile(req, res, f);
});

function preview(req, res, take, profile, rel) {
  if (!takeOk(res, take, profile)) return;
  const rd = runDir(take, profile);
  const version = /^(versions\/\d+)\/out\/master\.mp4$/.exec(rel);
  if (version && historyOf(take, profile).some((v) => v.version === version[1])) rel = 'out/master.mp4';
  if (!/^(out|work)\//.test(rel)) return fail(res, 404, 'serve media', 'usage', 'not found', 'a path under out/ or work/');
  // Like serve: previews are images and videos only (MEDIA_EXT); text outputs need the file endpoint (GUI2 ask A4).
  if (!/\.(mp4|mov|mkv|m4v|webm|jpe?g|png|webp|gif|wav|m4a|mp3)$/i.test(rel)) return fail(res, 404, 'serve media', 'usage', `preview ${JSON.stringify(rel)}`, 'previews are images and videos under out/ or work/');
  let f = within(rd, rel);
  if (f && !exists(f)) f = mockOutput(take, profile, rel);
  if (!f || !exists(f)) return fail(res, 404, 'serve media', 'usage', 'not there yet', 'wait for the stage');
  sendFile(req, res, f);
}

// ---------------------------------------------------------------- server
// The same policy serve sends (rushes.serve.app.CSP; tests/test_serve_csp.py checks the text), so the suite runs the
// built UI under it.
const CSP = "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const server = http.createServer(async (req, res) => {
  res.setHeader('Content-Security-Policy', CSP);
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  const refused = guardHostOrigin(req);
  if (refused) return fail(res, refused[0], 'serve', 'usage', refused[1], refused[2]);
  const url = new URL(req.url, `http://${req.headers.host}`);
  if (!authed(req, url)) {
    if (url.pathname === '/' || url.pathname === '/index.html') return fail(res, 401, 'serve', 'usage', 'open the URL serve printed (with ?t=)', 'rushes serve --open');
    return fail(res, 401, 'serve', 'usage', 'missing or wrong token', 'send the session token');
  }
  // Like serve: a page load with ?t= sets the cookie and redirects (303) to the same URL without the token.
  if (url.searchParams.get('t') && req.method === 'GET' && !url.pathname.startsWith('/api/') && !url.pathname.startsWith('/media/')) {
    url.searchParams.delete('t');
    res.writeHead(303, { 'Set-Cookie': `${COOKIE}=${encodeURIComponent(TOKEN)}; HttpOnly; SameSite=Lax; Path=/`, Location: url.pathname + url.search, 'Cache-Control': 'no-store' });
    return res.end();
  }
  if (req.method === 'POST' && !/^application\/json\b/i.test(req.headers['content-type'] ?? '')) {
    return fail(res, 415, 'serve', 'usage', 'POST bodies must be application/json', 'send Content-Type: application/json');
  }
  const pv = /^\/media\/([^/]+)\/([^/]+)\/preview\/(.+)$/.exec(url.pathname);
  if (pv && req.method === 'GET') return preview(req, res, decodeURIComponent(pv[1]), decodeURIComponent(pv[2]), pv[3].split('/').map(decodeURIComponent).join('/'));
  for (const r of routes) {
    if (r.method !== req.method) continue;
    const m = r.re.exec(url.pathname);
    if (m) {
      const params = Object.fromEntries(Object.entries(m.groups ?? {}).map(([k, v]) => [k, decodeURIComponent(v)]));
      try {
        return await r.fn(req, res, params, url);
      } catch (e) {
        return fail(res, 500, 'serve', 'internal', String(e), 'see the mock log');
      }
    }
  }
  if (req.method === 'GET' && !url.pathname.startsWith('/api/') && !url.pathname.startsWith('/media/')) {
    const rel = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    const f = within(UI, rel);
    if (f && exists(f) && fs.statSync(f).isFile()) return sendFile(req, res, f, { 'Cache-Control': 'no-cache' });
    if (url.pathname === '/') {
      res.writeHead(200, { 'Content-Type': 'text/html' });
      return res.end('<!doctype html><title>Rushes</title><p>The UI is not built: run <code>npm run build</code> in ui/.</p>');
    }
  }
  fail(res, 404, 'serve', 'usage', 'not found', 'see docs/reference/serve-api.yaml');
});

const wss = new WebSocketServer({ noServer: true });
server.on('upgrade', (req, socket, head) => {
  if (guardHostOrigin(req)) return socket.destroy();
  const url = new URL(req.url, `http://${req.headers.host}`);
  const m = /^\/api\/events\/([^/]+)$/.exec(url.pathname);
  if (!m || !authed(req, url)) return socket.destroy();
  const take = decodeURIComponent(m[1]);
  const profile = url.searchParams.get('profile') ?? 'talking-head';
  wss.handleUpgrade(req, socket, head, (ws) => {
    // Like serve: 1008 for a take or profile it does not know, 4404 when this take never ran with this profile
    // (no run folder, no live run), 1013 past 8 sockets per take and profile or 32 in all.
    if (!SAFE.test(take) || !(created.has(take) || (!EMPTY && exists(path.join(ROOT, take)))) || !/^[a-z0-9][a-z0-9-]*$/.test(profile)) return ws.close(1008, 'unknown take');
    const live = [...runs.values()].some((x) => x.take === take && x.profile === profile && ['running', 'paused'].includes(x.state));
    if (!live && !exists(runDir(take, profile))) return ws.close(4404, 'no run yet');
    const s = stream(take, profile);
    const total = [...streams.values()].reduce((n, x) => n + x.sockets.size, 0);
    if (s.sockets.size >= 8 || total >= 32) return ws.close(1013, 'too many event sockets');
    for (const e of s.events) ws.send(JSON.stringify(e));
    s.sockets.add(ws);
    ws.on('close', () => s.sockets.delete(ws));
  });
});

server.listen(PORT, '127.0.0.1', () => {
  const port = server.address().port;
  process.stdout.write(JSON.stringify({ url: `http://127.0.0.1:${port}/?t=${TOKEN}`, token: TOKEN, port, host: '127.0.0.1', root: ROOT, pid: process.pid, lan: false, mock: true }) + '\n');
});
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => process.exit(0));

// ---------------------------------------------------------------- outputs (like serve's GET /outputs and /file/{name})
// mock.json "outputs" maps an out/ path to a file already in the repo, so the fixture commits no new media.
function readMock(take) {
  const f = path.join(ROOT, take, 'mock.json');
  return exists(f) ? readJson(f) : {};
}
function mockOutput(take, profile, rel) {
  const m = readMock(take);
  if (m.replay?.[profile]) return null;
  const to = m.outputs?.[rel] ?? (rel === 'out/master.mp4' ? m.master : null);
  return to ? path.resolve(REPO, to) : null;
}
// serve's _kind: by extension; `other` (HTML and SVG included) is sent as application/octet-stream
const KINDS = [['video', /\.(mp4|mov|mkv|webm|m4v|avi|mts)$/i], ['image', /\.(jpe?g|png|webp|gif)$/i], ['audio', /\.(wav|flac|m4a|mp3|aac|ogg|opus)$/i], ['json', /\.json$/i], ['text', /\.(txt|srt|vtt|ass|ssa|md|csv|tsv|edl|log|xml|fcpxml|otio|ya?ml|toml)$/i]];
const KIND = (n) => KINDS.find(([, re]) => re.test(n))?.[0] ?? 'other';
function outputs(take, profile) {
  const rd = runDir(take, profile);
  const names = new Set(exists(path.join(rd, 'out')) ? fs.readdirSync(path.join(rd, 'out')) : []);
  for (const rel of Object.keys(readMock(take).outputs ?? {})) if (!readMock(take).replay?.[profile]) names.add(rel.replace(/^out\//, ''));
  return [...names].sort().map((n) => {
    const f = exists(path.join(rd, 'out', n)) ? path.join(rd, 'out', n) : mockOutput(take, profile, `out/${n}`);
    const st = f && exists(f) ? fs.statSync(f) : null;
    return { path: `out/${n}`, size: st?.size ?? null, mtime: st ? st.mtimeMs / 1000 : null, kind: KIND(n) };
  });
}
// GET /api/takes/{take}/outputs?profile= lists the run's out/ files (serve: files directly under out/).
route('GET', '/api/takes/{take}/outputs', (req, res, p, url) => {
  if (NO_OUTPUTS) return fail(res, 404, 'serve', 'usage', 'not found', 'see docs/reference/serve-api.yaml');
  if (!takeOk(res, p.take, prof(url))) return;
  const live = [...runs.values()].some((x) => x.take === p.take && x.profile === prof(url) && ['running', 'paused'].includes(x.state));
  send(res, 200, env('serve outputs', { take: p.take, profile: prof(url), running: live, files: outputs(p.take, prof(url)) }));
});
// Any file directly under out/, text included (as text/plain or JSON, never a page); ?download=1 asks the browser
// to save it.
route('GET', '/media/{take}/{profile}/file/{name}', (req, res, p, url) => {
  if (NO_OUTPUTS) return fail(res, 404, 'serve', 'usage', 'not found', 'see docs/reference/serve-api.yaml');
  if (!takeOk(res, p.take, p.profile)) return;
  if (!SAFE.test(p.name) || p.name.startsWith('.')) return fail(res, 404, 'serve media', 'usage', `file ${JSON.stringify(p.name)}`, 'a file name under out/');
  const rd = runDir(p.take, p.profile);
  const f = exists(path.join(rd, 'out', p.name)) ? path.join(rd, 'out', p.name) : mockOutput(p.take, p.profile, `out/${p.name}`);
  if (!f || !exists(f)) return fail(res, 404, 'serve media', 'usage', `out/${p.name} is not there yet`, 'wait for the stage that writes it');
  const extra = url.searchParams.get('download') ? { 'Content-Disposition': `attachment; filename="${p.name}"` } : {};
  if (KIND(p.name) === 'text' || KIND(p.name) === 'json') {
    res.writeHead(200, { 'Content-Type': `${KIND(p.name) === 'json' ? 'application/json' : 'text/plain'}; charset=utf-8`, 'Cache-Control': 'no-store', ...extra });
    return res.end(fs.readFileSync(f));
  }
  if (KIND(p.name) === 'other') {
    res.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Cache-Control': 'no-store', ...extra });
    return res.end(fs.readFileSync(f));
  }
  sendFile(req, res, f, { 'Cache-Control': 'no-store', ...extra });
});
