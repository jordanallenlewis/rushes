// The studio's suggested set. A fresh mock has one paired computer, one installed model and no manual choices.
import { createHash } from 'node:crypto';

const GiB = 1024 ** 3;
const tools = [
  ['Write titles and a storyboard', 'AI services'],
  ['Understand pictures', 'AI services', 'Sharing pictures is off.'],
  ['Detect speech', 'Silero with Whisper'],
  ['Read screen text', 'RapidOCR or Tesseract'],
  ['Check video quality', 'FFmpeg'],
].map(([title, name, reason = '']) => ({ title, name, reason }));

export function localModels({ route, send, env, fail, body, caps, hardware, offline, setupDefaults = {} }) {
  let usual = caps.first_setup ? ['auto'] : ['en'];
  const choices = new Map();
  let timing = true;
  let work = [];
  const measured = new Map();
  const added = new Set();
  function advice(profile = 'talking-head', spoken = setupDefaults.language) {
    const languages = spoken && spoken !== 'auto' ? [spoken] : usual;
    const devices = [{ id: 'local', name: hardware.name, online: true, disk: 90e9 }];
    if (caps.workers && hardware.worker?.chosen) devices.push({ id: 'desktop', name: 'Paired desktop', online: !offline(), disk: 140e9 });
    const desktop = devices[1]?.online;
    const english = languages.join() === 'en';
    const variant = english ? 'English' : 'Multilingual';
    const suffix = english ? '.en' : '';

    function option(engine, model, name, size, reason, details = {}) {
      const computer = details.computer ?? 'local';
      const where = devices.find((d) => d.id === computer)?.name;
      const installed = added.has(computer + model) || (timing && model === 'wav2vec2-base-960h-onnx');
      const extra = installed ? 0 : size;
      return {
        measurement: measured.get(computer + model), engine, model, variant: '', revision: createHash('sha256').update(model).digest('hex'), computer, name, where,
        backend: computer === 'local' ? 'cpu' : 'cuda', licence: 'MIT', installed, size, extra, disk: extra,
        ram: GiB, graphics: 0, speed: null, evidence: 'Unknown', method: 'There is no comparable speed test yet.',
        unit: 'minute', quality: null, default: false, busy: false, slow: false, reason, ...details,
      };
    }
    const speech = [
      option('asr/faster-whisper', 'small' + suffix, 'Small ' + variant, 486e6,
        english ? 'It recognizes English and fits in memory.' : 'It can recognize speech in several languages.',
        { variant, ram: 2 * GiB, default: true, quality: english ? 78.6 : null, speed: 8, evidence: 'Measured', method: 'Ten seconds of sample speech.' }),
      option('asr/faster-whisper', 'base' + suffix, 'Base ' + variant, 148e6, 'It uses less memory on this computer.',
        { variant, ram: 1.5 * GiB, speed: 5, evidence: 'Measured', method: 'Ten seconds of sample speech.' }),
    ];
    if (desktop) speech.push(option('asr/faster-whisper', 'medium' + suffix, 'Medium ' + variant, 1531e6,
      'The desktop has room for Medium. The time includes sending the sound there.',
      { variant, computer: 'desktop', ram: 2 * GiB, graphics: 4 * GiB, speed: 9, evidence: 'Estimated', method: 'One minute of speech, including transfer.' }));
    const align = option('ctc', 'wav2vec2-base-960h-onnx', 'wav2vec2', 377887594, 'It can time English words on this computer.',
      { licence: 'Apache-2.0', speed: 6, evidence: 'Measured', method: 'Ten seconds of sample speech.', default: true });
    const face = [
      option('face/yunet', 'yunet', 'YuNet', 232589, 'It fits in memory and keeps the pictures here.', { ram: GiB / 2, default: true }),
      option('face/mediapipe', 'mediapipe-face-detector', 'BlazeFace', 229746, 'It finds nearby faces on this computer.', { licence: 'Apache-2.0', ram: GiB / 2 }),
    ];
    const thumbnail = [
      option('matte/birefnet', 'birefnet-general-lite', 'BiRefNet General Lite', 224005088, 'It uses less memory for a single picture.',
        { unit: 'task', variant: 'general-lite', ram: 6.5 * GiB, default: true }),
    ];
    if (desktop) thumbnail.unshift(option('matte/birefnet', 'birefnet-portrait', 'BiRefNet Portrait', 972666916,
      'The desktop can separate a person from the background in one picture.',
      { computer: 'desktop', unit: 'task', variant: 'portrait', ram: 2 * GiB, graphics: 9 * GiB, disk: 2 * 972666916, speed: 1, evidence: 'Measured', method: 'One sample picture.' }));

    function row(job, title, options = [], override) {
      const saved = choices.get(job) ?? {};
      const suggested = override ?? options[0] ?? null;
      const origin = override ? 'profile' : saved.model ? 'manual' : 'automatic';
      const current = origin === 'manual' ? options.find((o) => o.model === saved.model && o.computer === saved.computer) ?? null : suggested;
      const reason = !current && options.length ? 'This choice is unavailable. Check the computer and language or choose another model.' : '';
      return { job, title, enabled: !!options.length, origin, saved, reason, suggested, current, options };
    }
    const rows = [
      row('speech', 'Turn speech into text', speech, profile === 'small-download' ? speech[1] : undefined),
      row('align', 'Time each word', english ? [align] : []),
      row('face', 'Find faces', face),
      row('landmarks', 'Find eyes, mouth and pose', [option('mediapipe', 'mediapipe-face-landmarker', 'Face Landmarker', 3758596,
        'It can locate eyes and mouths in pictures on this computer.', { licence: 'Apache-2.0', default: true })]),
      row('matte', 'Separate a person in video'),
      row('thumbnail', 'Separate a person in a thumbnail', thumbnail),
      row('depth', 'Estimate distance'),
      row('audiotag', 'Recognize sounds'),
    ];
    const copies = timing ? [{ ...align, space: align.size, jobs: ['Time each word'] }] : [];
    return { rows, languages, devices, tools, copies, work };
  }
  // The mock only simulates an install. It never sends a request to Hugging Face.
  let hubWork = { state: 'idle', message: '' };
  route('POST', '/api/local-models/hub', async (req, res) => {
    const b = await body(req);
    const respond = data => send(res, 200, env('serve local models', data));
    const options = advice(b.profile).rows.find(row => row.job === b.job)?.options ?? [];
    const exports = options.filter(o => ['yunet', 'birefnet-general-lite', 'birefnet-portrait', 'wav2vec2-base-960h-onnx'].includes(o.model))
      .map(o => {
        const name = o.name, repo = 'example/' + o.model, revision = o.revision.slice(0, 40);
        const targets = advice(b.profile).devices.map(d => {
          const can_install = o.computer === d.id && d.online;
          return {
            computer: d.id, where: d.name, backend: d.id === 'local' ? 'cpu' : 'cuda', ram: o.ram,
            graphics: o.graphics, free_after: d.disk - o.disk, can_install,
            mark: can_install ? 'Should fit, not tested' : 'Will not run here',
            reason: can_install ? '' : d.id === 'local' ? 'Needs 9 GB of memory. Only 7 GB is free.' : 'This computer cannot review this download.',
          };
        });
        return {
          name, repo, revision, targets, job: b.job, model: o.model, approval: o.revision, licence: o.licence,
          author: o.model === 'yunet' ? 'OpenCV' : o.model.startsWith('birefnet') ? 'ZhengPeng7' : 'facebook',
          exporter: 'example', gated: false, size: o.size, card: 'https://huggingface.co/' + repo + '/blob/' + revision + '/README.md',
          files: [{ name: o.model + '.onnx', size: o.size, sha256: o.revision }],
        };
      });
    if (b.action === 'search') {
      const results = exports.filter(o => o.repo.includes(b.query.toLowerCase().replace(/^@/, '')));
      const message = b.job === 'speech' ? 'Speech uses reviewed Whisper packages. Choose one from the list above.'
        : results.length ? '' : 'No compatible models found. Try author/model for details or choose a suggested model.';
      return respond({ results, message, cursor: '' });
    }
    if (b.action === 'install') {
      const match = exports.find(o => o.repo === b.repo && o.model === b.model && b.approval === o.approval && o.revision === b.revision);
      const target = match?.targets.find(t => t.computer === b.computer && t.can_install);
      if (!target || hubWork.active) return fail(res, 400, 'serve', 'usage', 'Check the model and computer again.', '');
      const waiting = b.computer !== 'local';
      const task = hubWork = {
        id: b.approval, job: b.job, repo: b.repo, computer: b.computer, model: b.model, where: target.where,
        state: waiting ? 'waiting' : 'downloading', active: true, done: waiting ? 0 : Math.floor(match.size / 3), size: match.size,
        message: waiting ? 'Review the download in Local models on the other computer.' : 'Downloading and checking the files.',
      };
      function next() {
        if (!task.active) return;
        if (task.state === 'paused') return setTimeout(next, 500);
        if (task.state === 'testing') {
          added.add(task.computer + task.model);
          Object.assign(task, { active: false, state: 'passed', message: 'The model is installed and passed its test.' });
          return;
        }
        if (task.state === 'waiting') Object.assign(task, { state: 'downloading', done: Math.floor(task.size / 3), message: 'Downloading and checking the files.' });
        else Object.assign(task, { state: 'testing', done: task.size, message: 'Trying the built-in sample.' });
        setTimeout(next, 2500);
      }
      setTimeout(next, 3500);
    } else if (b.action !== 'status') {
      if (b.id !== hubWork.id || !hubWork.active) return fail(res, 400, 'serve', 'usage', 'Check the download.', '');
      if (b.action === 'cancel') Object.assign(hubWork, { active: false, state: 'cancelled', message: 'The installation stopped. Your previous choice is unchanged.' });
      if (b.action === 'pause') Object.assign(hubWork, { state: 'paused', message: 'The download is paused.' });
      if (b.action === 'resume') Object.assign(hubWork, { state: 'downloading', message: 'Downloading and checking the files.' });
    }
    respond(hubWork);
  });
  for (const method of ['GET', 'POST']) route(method, '/api/local-models', async (req, res, _, url) => {
    if (!caps.local_models) return fail(res, 404, 'serve', 'usage', 'Local models are unavailable.', 'Update Rushes.');
    let profile = url.searchParams.get('profile') || 'talking-head';
    if (url.searchParams.get('progress') === 'setup') return send(res, 200, env('serve local models', {
      work, preparation: null, speech: null, hub: hubWork.active ? hubWork : null,
    }));
    if (url.searchParams.get('progress') === '1') return send(res, 200, env('serve local models', work));
    if (method === 'POST') {
      const b = await body(req);
      profile = b?.profile ?? profile;
      const keys = Object.keys(b ?? {}).filter((key) => key !== 'profile');
      if (b.preview) return send(res, 200, env('serve local models', advice(profile, b.preview.set?.['transcribe.language'] ?? 'auto')));
      if (b.reset || b.languages || b.remove) work = [];
      if (keys.length === 3 && b.remove === 'wav2vec2-base-960h-onnx' && b.revision === advice(profile).copies[0]?.revision && b.space === advice(profile).copies[0]?.space) timing = false;
      else if (keys.length === 1 && keys[0] === 'reset' && advice(profile).rows.some((row) => row.job === b.reset)) choices.delete(b.reset);
      else if (keys.length === 1 && keys[0] === 'languages' && Array.isArray(b.languages) && b.languages.every((v) => typeof v === 'string' && /^[a-z]{2,3}$/.test(v))) usual = b.languages.length ? [...new Set(b.languages)] : caps.first_setup ? ['auto'] : ['en'];
      else if (b.control && work.some(t => t.id === b.id && t.active)) {
        const selected = work.find(t => t.id === b.id);
        for (const t of work) {
          if (t !== selected && (t.computer !== selected.computer || !['paused', 'downloading', 'waiting'].includes(t.state))) continue;
          if (b.control === 'cancel') Object.assign(t, { active: false, state: 'cancelled', message: 'The test was cancelled. Your choice is unchanged.' });
          else if (b.control === 'pause') Object.assign(t, { manual: true, state: 'paused', message: 'The download is paused.' });
          else Object.assign(t, { manual: false, state: 'downloading', message: 'Downloading and checking the files.' });
        }
      }
      else if (b.picks?.length && ['use', 'measure', 'install', 'setup'].includes(b.intent)) {
        work = b.picks.map(p => {
          const o = advice(profile).rows.find(r => r.job === p.job).options.find(v => v.model === p.model && v.computer === p.computer);
          const key = p.computer + p.model;
          const intent = b.intent === 'setup' ? (p.use ? 'use' : 'install') : b.intent;
          const t = { ...p, where: o.where, name: o.name, id: p.job, intent, setup: b.intent === 'setup', active: true, download: p.computer,
            state: o.installed ? 'testing' : p.computer !== 'local' ? 'waiting' : 'downloading', done: Math.floor(o.size / 3), size: o.size,
            message: o.installed ? 'Trying the built-in sample…' : p.computer !== 'local' ? 'Waiting for the owner to choose Allow or Not now in Hardware.' : 'Downloading and checking the files.' };
          function finish() {
            if (!t.active) return;
            if (t.manual) return setTimeout(finish, 500);
            if (t.state !== 'testing') {
              added.add(key);
              Object.assign(t, { state: 'testing', done: t.size, message: 'Trying the built-in sample…' });
              return setTimeout(finish, 1300);
            }
            if (b.intent === 'measure') measured.set(key, { seconds: 5.8, load: .2, ram: 900e6, graphics: null });
            if (intent === 'use') choices.set(p.job, o);
            Object.assign(t, { active: false, state: 'passed', message: b.intent === 'measure' ? 'The speed test finished.' : b.intent === 'use' ? 'The test passed. Your choice is saved.' : 'The model is installed and passed its test.' });
          }
          setTimeout(finish, o.installed ? 1600 : 4500);
          return t;
        });
      }
      else return fail(res, 400, 'serve local models', 'usage', 'Check your local model choices.', 'Choose a job to reset or the languages you usually speak.');
    }
    send(res, 200, env('serve local models', advice(profile)));
  });
}
