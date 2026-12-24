// A paired device for the mock (ADR 0027): `--mesh PORT` names a second mock whose projects this one lists and passes on
// at /mesh/<device>/..., as serve does. POST /mock/mesh changes how it is: {"state": "offline"}, {"level": "look"}.
import http from 'node:http';
import net from 'node:net';

export const DEVICE = 'a1b2c3d4e5f60718';
const STAYS = /\/(?:delete|hide|restore|open|keep|mesh)$|^\/api\/(?:workers|sharing|hardware|setup|telemetry|hub|mesh|trash|contract)/;
const ONLY_HERE = ['open_folder', 'keep', 'style', 'hub', 'setup', 'sharing', 'workers', 'readiness', 'telemetry', 'doctor', 'example', 'ai_services', 'mesh_projects', 'profile_keys', 'profile_preview', 'hardware_live', 'stage_devices'];
const READY = { state: 'ready', level: 'full', version: '0.4.5', update: null, hosted_ai: true, own: true };

export function mesh({ port, token, sharing, paired, kept, route, send, env, fail, body }) {
  let there = { ...READY };
  let last = { capabilities: {}, takes: [], seen: null };
  const DEV = { id: 'w-edit', both: true, reached: true, offer: null, said: '', address: 'https://edit-suite.example:8792', name: 'Edit suite', machine: 'Edit suite', source: 'paired', version: '0.4.5', state: 'ok', why: '', update: null, devices: [{ name: 'Example GPU 16', backend: 'cuda', memory_gb: 16, on: true }] };
  paired.push(DEV);
  Object.assign(sharing, { on: true, address: 'https://studio-pc.example:8792' });
  const PAIR = { id: 'p-edit', name: 'Edit suite', added: 1790000000, used: 1790000600, both: true, own: null, projects: null };
  sharing.pairs.push({ ...PAIR });

  const at = (path) => ({ host: '127.0.0.1', port, path, headers: { host: `127.0.0.1:${port}`, authorization: `Bearer ${token}` } });
  const read = (path) => new Promise((resolve, reject) => http.get(at(path), (r) => { let t = ''; r.on('data', (c) => (t += c)); r.on('end', () => { try { resolve(JSON.parse(t).data); } catch (e) { reject(e); } }); }).on('error', reject));

  route('POST', '/mock/mesh', async (req, res) => {
    const b = await body(req);
    if (b.reset) {
      there = { ...READY };
      sharing.pairs = [...sharing.pairs.filter((p) => p.id !== PAIR.id), { ...PAIR }];
      if (!paired.includes(DEV)) paired.push(DEV);
    } else if (b.via !== undefined || b.brought) { Object.assign(sharing.pairs.find((p) => p.id === PAIR.id), b); there = { ...there, ...(b.brought ? { brought: b.brought } : {}) }; }
    else there = { ...there, ...b };
    send(res, 200, env('mock mesh', there));
  });
  route('GET', '/api/mesh', async (req, res) => {
    if (there.state === 'ready') {
      const caps = (await read('/api/contract')).serve.capabilities;
      last = { capabilities: { ...caps, ...Object.fromEntries(ONLY_HERE.map((k) => [k, false])) }, takes: (await read('/api/takes')).map((t) => ({ ...t, path: t.take })), seen: Date.now() / 1000 - 1 };
    }
    const row = { device: DEVICE, worker: 'w-edit', name: 'Edit suite', ...last, ...there };
    send(res, 200, env('serve mesh', { devices: paired.some((w) => w.id === 'w-edit') ? [there.level === 'none' ? { ...row, takes: [] } : row] : [], ask: sharing.pairs.filter((p) => there.here !== false && p.projects === null).map(({ id, name }) => ({ id, name })), opened: sharing.pairs.some((p) => p.projects), here: there.here !== false }));
  });
  route('POST', '/api/sharing/pairs/{pair}/projects', async (req, res, p) => {
    const b = await body(req); const pair = sharing.pairs.find((x) => x.id === p.pair);
    if (!pair) return fail(res, 404, 'worker projects', 'not_found', 'no such pair', 'GET /api/sharing lists them');
    if (b.own !== undefined) pair.own = b.own;
    if (b.allow !== undefined) pair.projects = b.allow;
    send(res, 200, env('worker projects', sharing));
  });
  route('POST', '/api/mesh/leave', async (req, res) => {
    const own = sharing.pairs.filter((p) => p.own && p.both);
    sharing.pairs = sharing.pairs.filter((p) => !own.includes(p));
    if (own.some((p) => p.id === 'p-edit')) paired.splice(paired.findIndex((w) => w.id === 'w-edit'), 1);
    send(res, 200, env('worker leave', { left: own.length, sharing }));
  });
  route('POST', '/api/takes/{take}/mesh', async (req, res, p) => {
    const b = await body(req);
    if (b.shown) kept.delete(p.take); else kept.add(p.take);
    send(res, 200, env('serve take mesh', { take: p.take, kept: !b.shown }));
  });

  const refuse = (method, path) => {
    if (STAYS.test(path)) return [404, 'That works only on the device itself.'];
    if (there.state === 'offline') return [503, 'That device does not answer.'];
    if (there.state !== 'ready') return [403, 'That device does not let this one open its projects.'];
    if (there.level === 'look' && method !== 'GET') return [409, 'The two devices run different releases of Rushes, so you can look at this project, not change it.'];
    return null;
  };
  /** Whether the request was for the other device. */
  return {
    http(req, res) {
      const m = new RegExp(`^/mesh/${DEVICE}(/.*)$`).exec(req.url);
      if (!m) return false;
      const no = refuse(req.method, m[1].split('?')[0]);
      if (no) return fail(res, no[0], 'mesh', 'usage', no[1], ''), true;
      const to = at(m[1].replace(/([?&])t=[^&]*&?/, '$1'));
      for (const h of ['content-type', 'content-length', 'content-range', 'range']) if (req.headers[h]) to.headers[h] = req.headers[h];
      const out = http.request({ ...to, method: req.method }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
      out.on('error', () => fail(res, 503, 'mesh', 'usage', 'That device does not answer.', ''));
      req.pipe(out);
      return true;
    },
    upgrade(req, socket) {
      const m = new RegExp(`^/mesh/${DEVICE}(/api/events/.*)$`).exec(req.url);
      if (!m) return false;
      if (refuse('GET', '/api/events')) return socket.destroy(), true;
      const other = net.connect(port, '127.0.0.1', () => {
        const keep = Object.entries(req.headers).filter(([k]) => k.startsWith('sec-websocket') || k === 'upgrade' || k === 'connection');
        const head = { ...Object.fromEntries(keep), host: `127.0.0.1:${port}`, authorization: `Bearer ${token}` };
        other.write(`GET ${m[1].replace(/([?&])t=[^&]*&?/, '$1')} HTTP/1.1\r\n${Object.entries(head).map(([k, v]) => `${k}: ${v}\r\n`).join('')}\r\n`);
        other.pipe(socket).pipe(other);
      });
      other.on('error', () => socket.destroy()); socket.on('error', () => other.destroy());
      return true;
    },
  };
}
