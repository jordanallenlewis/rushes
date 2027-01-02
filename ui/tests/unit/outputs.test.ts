import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import { app } from '../../src/lib/app.svelte';
import OutputsView from '../../src/views/OutputsView.svelte';
import { Client } from '../../src/lib/api';
import { diskPath, exportChoices, fileUrl, gateLine, generatedNote, thumbnailInfo, thumbnailSummary, grouped, groupOf, itemSize, loadOutputs, outputItems, shareLink, srtCues, type OutputFile, folderName } from '../../src/lib/outputs';

const f = (path: string, size = 1024, kind: OutputFile['kind'] = 'other'): OutputFile => ({ path, size, mtime: null, kind });
const RUN = [f('out/short_2.mp4', 2e6, 'video'), f('out/master.mp4', 12 * 1024 ** 2, 'video'), f('out/short_1.mp4', 2e6, 'video'), f('out/thumbnail_1.jpg', 9000, 'image'), f('out/thumbnail_2.jpg', 9000, 'image'), f('out/captions.srt', 300, 'text'), f('out/captions.vtt', 300, 'text'), f('out/meta.json', 200, 'json'), f('out/qa.json', 200, 'json'), f('out/contact.jpg', 5000, 'image'), f('out/timeline.edl', 100, 'text')];

describe('the outputs list', () => {
  it('has one row per thing: the videos, what goes with the upload, then every other file', () => {
    const items = outputItems(RUN, true);
    expect(items.map((i) => i.label)).toEqual(['Master', 'Draft', 'Short 1', 'Short 2', 'Thumbnails', 'Captions', 'Title, description, tags', 'Contact sheet', 'Check results', 'timeline.edl']);
    expect(items.map((i) => i.group)).toEqual(['Video', 'Video', 'Video', 'Video', 'Package', 'Package', 'Package', 'Files', 'Files', 'Files']);
    expect(items[0].thumb).toBe('out/thumbnail_1.jpg');
    expect(items.find((i) => i.label === 'Draft')?.files).toEqual([]);
    expect(outputItems(RUN).some((i) => i.label === 'Draft')).toBe(false);
    expect(outputItems([])).toEqual([]);
  });
  it('ends a row with a size or a count', () => {
    const items = outputItems(RUN);
    const size = (label: string) => itemSize(items.find((i) => i.label === label)!);
    expect(size('Master')).toBe('12.0 MB');
    expect(size('Thumbnails')).toBe('2 pictures');
    expect(size('Captions')).toBe('SRT, VTT');
    expect(size('Title, description, tags')).toBe('1 file');
  });
  it('offers the presets for the master that a file of the run satisfies', () => {
    const items = outputItems(RUN);
    const master = exportChoices(items[0], RUN);
    expect(master.map((c) => c.label)).toEqual(['YouTube', 'Shorts / vertical']) // only what can be saved: a format nothing makes is not offered;
    expect(master[0].files.map((x) => x.path)).toEqual(['out/master.mp4']);
    expect(master[1]).toMatchObject({ detail: '2 clips' });
    expect(master[1].files).toHaveLength(2);
    expect(exportChoices(items[0], [RUN[1]])[1]).toMatchObject({ detail: 'No Shorts in this run', files: [] });
    expect(exportChoices(items.find((i) => i.label === 'Captions')!, RUN).map((c) => c.label)).toEqual(['Save captions.srt', 'Save captions.vtt']);
    expect(exportChoices(items.find((i) => i.label === 'Short 1')!, RUN).map((c) => c.label)).toEqual(['Shorts / vertical']);
  });
  it('says what is generated in the video, and nothing for older or broken results', () => {
    expect(generatedNote('{"generated":{"video":["clip"],"thumbnail":false,"text":"Marked as containing generated media: it has a generated clip."}}')).toBe('Marked as containing generated media: it has a generated clip.');
    for (const text of [undefined, '', '{', 'null', '{}', '{"generated":null}', '{"generated":{"text":3}}']) expect(generatedNote(text)).toBe('');
    expect(generatedNote('{"generated":{"answer":"no","text":""},"status":{"containsSyntheticMedia":false}}')).toBe('');
  });
  it('says it when somebody changed the mark in the file by hand', () => {
    expect(generatedNote('{"generated":{"answer":"no","text":""},"status":{"containsSyntheticMedia":true}}')).toBe('Marked as containing generated media, because you set it so.');
    expect(generatedNote('{"generated":{"answer":"yes","text":"x"},"status":{"containsSyntheticMedia":false}}')).toBe('Not marked as containing generated media, because you set it so.');
    expect(generatedNote('{"generated":{"answer":"yes","text":"x"},"status":{"containsSyntheticMedia":true}}')).toBe('x');
    expect(generatedNote('{"generated":{"answer":"no","text":""},"status":{"containsSyntheticMedia":"Yes"}}')).toBe('Marked as containing generated media, because you set it so.');
    expect(generatedNote('{"generated":{"answer":"yes","text":"x"},"status":{"containsSyntheticMedia":"false"}}')).toBe('Not marked as containing generated media, because you set it so.');
  });
  it('never calls an older video clean: only the person could have marked it', () => {
    expect(generatedNote('{"status":{"containsSyntheticMedia":false}}')).toContain('Not known whether');
    expect(generatedNote('{"status":{"containsSyntheticMedia":true}}')).toContain('because you set it so');
  });
  it('says why there are fewer thumbnails, and nothing for older or broken results', () => {
    expect(thumbnailSummary('{"items":[],"summary":"2 thumbnails: the other picture was too weak"}')).toBe('2 thumbnails: the other picture was too weak');
    for (const text of [undefined, '', '{', 'null', '{}', '{"summary":""}', '{"summary":3}']) expect(thumbnailSummary(text)).toBe('');
  });
  it('says a thumbnail check in one line', () => {
    expect(gateLine(undefined)).toBeNull();
    expect(gateLine({ pass: true })).toEqual({ text: 'Passes checks', bad: false });
    expect(gateLine({ pass: false, fails: ['contrast'] })).toEqual({ text: 'Fails contrast', bad: true });
    // a picture can pass its measurements and still need a person's eye; both are said
    expect(gateLine({ pass: true, needs_a_look: true })).toEqual({ text: 'Needs a look', bad: true });
    expect(gateLine({ pass: false, needs_a_look: true, gates: { text_contrast: false, one_line: true } })).toEqual({ text: 'Needs a look', bad: true });
    expect(gateLine({ pass: false, gates: { text_contrast: false, one_line: true } })).toEqual({ text: 'Fails text contrast', bad: true });
  });
  it('joins the run folder and the file with the folder\'s own separator', () => {
    expect(diskPath('/runs/talk', 'out/master.mp4')).toBe('/runs/talk/out/master.mp4');
    expect(diskPath('C:\\runs\\talk\\', 'out/master.mp4')).toBe('C:\\runs\\talk\\out\\master.mp4');
    expect(diskPath(null, 'out/master.mp4')).toBe('out/master.mp4');
  });
  it('reads the cues of an SRT file', () => {
    expect(srtCues('1\n00:00:00,000 --> 00:00:02,000\nWelcome to this\nshort sample\n\n2\n00:00:02,000 --> 00:00:04,000\nSecond\n')).toEqual([{ at: '00:00:00', text: 'Welcome to this short sample' }, { at: '00:00:02', text: 'Second' }]);
    expect(srtCues('')).toEqual([]);
  });
});

const c = new Client({ base: 'http://127.0.0.1:9/?t=tok' });

describe('outputs', () => {
  it('groups out/ files and orders numbered ones naturally', () => {
    expect(groupOf('out/master.mp4')).toBe('video');
    expect(groupOf('out/short_2.mp4')).toBe('shorts');
    expect(groupOf('out/thumbnail_10.jpg')).toBe('thumbnails');
    expect(groupOf('out/meta.json')).toBe('words');
    expect(groupOf('out/captions.vtt')).toBe('captions');
    expect(groupOf('out/contact.jpg')).toBe('checks');
    expect(groupOf('out/timeline.edl')).toBe('edit');
    expect(groupOf('out/master.json')).toBe('other');
    const g = grouped(['out/thumbnail_10.jpg', 'out/thumbnail_2.jpg'].map((path) => ({ path, size: 1, mtime: 1, kind: 'image' as const })));
    expect(g.thumbnails!.map((f) => f.path)).toEqual(['out/thumbnail_2.jpg', 'out/thumbnail_10.jpg']);
  });

  it('serves media through preview, text through the file endpoint, and shares links without the token', () => {
    expect(fileUrl(c, 'a', 'p', 'out/thumbnail_1.jpg')).toContain('/media/a/p/preview/out/thumbnail_1.jpg');
    expect(fileUrl(c, 'a', 'p', 'out/captions.srt', true)).toContain('/media/a/p/file/captions.srt');
    expect(fileUrl(c, 'a', 'p', 'out/captions.srt', true)).toContain('download=1');
    const link = shareLink(fileUrl(c, 'a', 'p', 'out/master.mp4'));
    expect(link).not.toContain('t=tok');
  });

  it('uses the listing when serve has it', async () => {
    const files = [{ path: 'out/master.mp4', size: 10, mtime: 1, kind: 'video' }];
    const cl = new Client({ base: 'http://x/?t=k', fetch: async () => new Response(JSON.stringify({ ok: true, data: { take: 'a', profile: 'p', running: true, files } }), { status: 200 }) });
    const l = await loadOutputs(cl, 'a', 'p');
    expect(l).toMatchObject({ listed: true, text: true, running: true });
    expect(l.files).toHaveLength(1);
  });

  it('probes known media by name when serve cannot list out/ (404)', async () => {
    const cl = new Client({ base: 'http://x/?t=k', fetch: async () => new Response(JSON.stringify({ ok: false, error: { kind: 'usage', message: 'not found' } }), { status: 404 }) });
    const have = new Set(['/media/a/p/master', '/media/a/p/preview/out/thumbnail_1.jpg']);
    const l = await loadOutputs(cl, 'a', 'p', async (u) => {
      const p = new URL(u).pathname;
      return have.has(p) ? new Response('x', { status: 206, headers: { 'Content-Range': 'bytes 0-0/1234' } }) : new Response('', { status: 404 });
    });
    expect(l.listed).toBe(false);
    expect(l.text).toBe(false);
    expect(l.files.map((f) => [f.path, f.size])).toEqual([['out/master.mp4', 1234], ['out/thumbnail_1.jpg', 1234]]);
  });
});

it('shows the version and form of each skill with its job, once across retries', async () => {
  const { jobSkills } = await import('../../src/lib/outputs');
  const row = { job: 'plan', skills: [{ name: 'hook-writing', form: 'short', sha256: '123456789abcdef' }] };
  expect(jobSkills([row, row, { job: 'review' }])).toEqual(['Content plan: hook writing (short version)']);
  expect(jobSkills([{ job: "plan", skills: [{ ...row.skills[0], form: "none", reason: "insufficient context" }] }])[0]).toBe("Content plan: no skills used, the local model's context is too small");
});

describe('what the run knows of each thumbnail', () => {
  it('finds the picture in the listing, also when the run wrote its full path', () => {
    const doc = { items: [
      { file: '/srv/takes/launch/_rushes/plain/out/thumbnail_1.jpg', needs_a_look: true, needs_a_look_reasons: ['no real frame: a drawn background was used'] },
      { file: 'C:\\takes\\out\\thumbnail_2.jpg', pass: true },
      { pass: false },
    ] };
    const info = thumbnailInfo(JSON.stringify(doc));
    expect(Object.keys(info)).toEqual(['out/thumbnail_1.jpg', 'out/thumbnail_2.jpg', 'out/thumbnail_3.jpg']);
    expect(info['out/thumbnail_1.jpg']!.needs_a_look_reasons).toEqual(['no real frame: a drawn background was used']);
    expect(thumbnailInfo('not json')).toEqual({});
    expect(thumbnailInfo(undefined)).toEqual({});
  });
});

it('names the folder of an output without the folders of the person around it', () => {
  expect(folderName('/srv/videos/takes/launch/_rushes/talking-head', 'out/master.mp4')).toBe('talking-head/out');
  expect(folderName('D:\\videos\\takes\\_rushes\\vlog\\', 'out/shorts/one.mp4')).toBe('vlog/out/shorts');
  expect(folderName(null, 'out/master.mp4')).toBe('out');
});

describe('the checks on the master', () => {
  const open = () => {
    vi.spyOn(app.client, 'get').mockResolvedValue({ files: [RUN[1]], running: false });
    render(OutputsView, { s: { take: 'demo', profile: 'talking-head' } as never, runs: { row: () => null } as never });
  };

  it.each([null, {}, { pass: true, gates: {} }, { gates: { sound: true } }, { pass: true, gates: { sound: 'yes' } }])('never assumes a pass for %j', async (report) => {
    try {
      vi.spyOn(app.client, 'qa').mockImplementation(async () => { if (!report) throw new Error('missing'); return report; });
      open();
      expect(await screen.findByText('Checks needed')).toBeVisible();
      expect(screen.queryByText(/checks passed/)).toBeNull();
    } finally { cleanup(); vi.restoreAllMocks(); }
  });

  it('lists warnings separately from failed checks', async () => {
    try {
      vi.spyOn(app.client, 'qa').mockResolvedValue({ pass: false, gates: { sync: true, sound: false, picture: false }, failed: ['sound'], warned: ['picture'] });
      open();
      expect(await screen.findByText('1 of 3 checks passed · 1 warning')).toBeVisible();
      expect(document.querySelectorAll('li.failed')).toHaveLength(1);
      expect(document.querySelector('li.failed')).toHaveTextContent('sound');
      expect(screen.getByText('picture').closest('li')).toHaveTextContent('warning');
    } finally { cleanup(); vi.restoreAllMocks(); }
  });

  it('ignores a late pass from the previous video', async () => {
    const { Session } = await import('../../src/lib/session.svelte');
    const s = new Session('demo', 'talking-head');
    let finish!: (report: Record<string, unknown>) => void;
    const old = new Promise<Record<string, unknown>>(resolve => { finish = resolve; });
    vi.useFakeTimers();
    try {
      vi.spyOn(app.client, 'get').mockResolvedValue({ files: [RUN[1]], running: false });
      const qa = vi.spyOn(app.client, 'qa').mockReturnValueOnce(old).mockRejectedValue(new Error('missing'));
      render(OutputsView, { s, runs: { row: () => null } as never });
      await vi.advanceTimersByTimeAsync(0);
      expect(qa).toHaveBeenCalledOnce();
      expect(screen.queryByText('Checks needed')).toBeNull();
      s.status = { schema: '', take: s.take, profile: s.profile, stages: { render: { status: 'done', key: 'new' } } };
      await vi.advanceTimersByTimeAsync(0);
      expect(qa).toHaveBeenCalledTimes(2);
      finish({ pass: true, gates: { sound: true } });
      await vi.advanceTimersByTimeAsync(0);
      expect(screen.getByText('Checks needed')).toBeVisible();
      expect(screen.queryByText(/checks passed/)).toBeNull();
    } finally { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); }
  });
});

it('explains why there is no thumbnail even when the gallery is missing', async () => {
  try {
    const files = [RUN[1], f('out/thumbnails.json', 150, 'json')];
    const summary = 'Rushes made no thumbnail because it could not crop out private text.';
    vi.spyOn(app.client, 'get').mockResolvedValue({ files, running: false });
    vi.spyOn(app.client, 'qa').mockResolvedValue({} as never);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ items: [], summary })));
    render(OutputsView, { s: { take: 'demo', profile: 'talking-head' } as never, runs: { row: () => null } as never });
    expect(await screen.findByText(summary)).toBeVisible();
  } finally { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); }
});

it('shows only the credit text from the current listing, even if an earlier read finishes late', async () => {
  vi.useFakeTimers();
  try {
    const files = [f('out/short_1.mp4', 1000, 'video'), f('out/short_1.txt', 50, 'text')];
    const listing = vi.spyOn(app.client, 'get').mockResolvedValue({ files, running: true });
    vi.spyOn(app.client, 'qa').mockResolvedValue({} as never);
    let finish!: (value: Response) => void;
    const pending = new Promise<Response>((done) => { finish = done; });
    const text = (maker: string) => new Response('Title\n\nFootage by ' + maker);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(text('First')).mockReturnValueOnce(pending).mockResolvedValueOnce(text('Last')));
    render(OutputsView, { s: { take: 'demo', profile: 'talking-head' } as never, runs: { row: () => null } as never });
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByText('Footage by First')).toBeVisible();
    await vi.advanceTimersByTimeAsync(4000);
    expect(screen.queryByLabelText('Copy the description')).toBeNull();
    await vi.advanceTimersByTimeAsync(4000);
    finish(text('Middle'));
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByText('Footage by Last')).toBeVisible();
    vi.spyOn(app, 'toast').mockImplementation(() => undefined as never);
    const write = vi.fn();
    vi.stubGlobal('navigator', { clipboard: { writeText: write } });
    vi.mocked(fetch).mockResolvedValueOnce(text('Changed'));
    await fireEvent.click(screen.getByLabelText('Copy the description'));
    await vi.advanceTimersByTimeAsync(0);
    expect(write).not.toHaveBeenCalled();
    expect(screen.queryByText('Footage by Last')).toBeNull();
    vi.mocked(fetch).mockResolvedValue(text('Changed'));
    await fireEvent.click(screen.getByLabelText('Copy the description'));
    await vi.advanceTimersByTimeAsync(0);
    expect(write).toHaveBeenCalledWith('Footage by Changed');
    for (let n = 0; n < 20; n++) {
      vi.mocked(fetch).mockResolvedValueOnce(text('Maker ' + n));
      await vi.advanceTimersByTimeAsync(4000);
      expect(screen.getByText('Footage by Maker ' + n)).toBeVisible();
    }
    listing.mockResolvedValue({ files: files.map((x, i) => ({ ...x, mtime: 10 - i })), running: true });
    vi.mocked(fetch).mockResolvedValue(text('Older'));
    await vi.advanceTimersByTimeAsync(4000);
    expect(screen.queryByLabelText('Copy the description')).toBeNull();
    listing.mockResolvedValue({ files: files.slice(0, 1), running: false });
    await vi.advanceTimersByTimeAsync(4000);
    expect(screen.queryByLabelText('Copy the description')).toBeNull();
  } finally {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it.each(['running', 'idle'])('the open player loads a new master when the previous poll was %s', async (state) => {
  const { Session } = await import('../../src/lib/session.svelte');
  const { tick } = await import('svelte');
  const s = new Session('demo', 'talking-head');
  s.status = { schema: '', take: s.take, profile: s.profile, stages: { render: { status: 'done', key: 'first' } } };
  const run = { run_id: 'edit', take: s.take, profile: s.profile };
  vi.spyOn(app.client, 'runs').mockResolvedValueOnce(state === 'running' ? [{ ...run, state }] : []).mockResolvedValue([{ ...run, state: 'done' }]);
  vi.spyOn(app.client, 'status').mockResolvedValue({ ...s.status, stages: { render: { status: 'done', key: 'second' } } });
  vi.spyOn(app.client, 'get').mockResolvedValue({ files: [f('out/master.mp4', 1000, 'video')] });
  vi.spyOn(app.client, 'qa').mockResolvedValueOnce({ pass: true, gates: { sound: true } }).mockRejectedValue(new Error('missing'));
  try {
    render(OutputsView, { s, runs: { row: () => null } as never });
    const first = await screen.findByLabelText('Master', { selector: 'video' });
    expect(await screen.findByText('1 of 1 checks passed')).toBeVisible();
    expect(first.getAttribute('src')).toContain('rev=first');
    s.status = { ...s.status };
    await s.refreshRun();
    await tick();
    expect(screen.getByLabelText('Master', { selector: 'video' })).toBe(first);
    // The poll can be the first to hear that the edit finished while the event stream reconnects.
    await s.refreshRun();
    await tick();
    const next = screen.getByLabelText('Master', { selector: 'video' });
    expect(next.getAttribute('src')).toContain('rev=second');
    expect(await screen.findByText('Checks needed')).toBeVisible();
    expect(screen.queryByText(/checks passed/)).toBeNull();
    await s.refreshRun();
    expect(app.client.status).toHaveBeenCalledOnce();
  } finally { cleanup(); vi.restoreAllMocks(); }
});

it('exports an editable ZIP from the keyboard and keeps the download with its project', async () => {
  const { notices } = await import('../../src/lib/notices.svelte');
  const before = app.caps.nle_export;
  app.caps.nle_export = true;
  const key = 'timeline:demo/talking-head/resolve';
  try {
    const listing = { files: [RUN[1]], running: false };
    const get = vi.spyOn(app.client, 'get').mockResolvedValue(listing);
    const post = vi.spyOn(app.client, 'post').mockResolvedValue({ id: 'job' });
    vi.spyOn(app.client, 'qa').mockResolvedValue({} as never);
    render(OutputsView, { s: { take: 'demo', profile: 'talking-head' } as never, runs: { row: () => null } as never });
    const button = await screen.findByRole('button', { name: 'Export…' });
    await fireEvent.click(button);
    const editors = screen.getByRole('group', { name: 'Finish in another editor' });
    expect(editors).toBeVisible();
    const logos = [...editors.querySelectorAll('img[data-product][alt=""]')];
    expect(logos.map(img => img.getAttribute('data-product'))).toEqual(['premiere', 'resolve', 'fcp', 'kdenlive']);
    expect(screen.getAllByRole('menuitem').map(b => b.querySelector('.what')?.textContent)).toEqual([
      'YouTube', 'Shorts / vertical', 'Premiere Pro', 'DaVinci Resolve', 'Final Cut Pro', 'Kdenlive',
    ]);
    await fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(document.activeElement).toHaveTextContent('Premiere Pro');
    await fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(document.activeElement).toHaveTextContent('DaVinci Resolve');
    get.mockResolvedValueOnce({ state: 'running', done: 1, total: 3 })
      .mockResolvedValueOnce({ state: 'done', path: 'out/timeline-resolve.zip', missing: 0 });
    vi.useFakeTimers();
    await fireEvent.click(document.activeElement!);
    await vi.advanceTimersByTimeAsync(0);
    expect(button).toHaveFocus();
    expect(post).toHaveBeenCalledWith('api/takes/demo/export', { format: 'resolve' }, { profile: 'talking-head' });
    expect(notices.find(key)?.progress).toMatchObject({ done: 1, total: 3 });
    await vi.advanceTimersByTimeAsync(800);
    expect(get).toHaveBeenCalledWith('api/takes/demo/export/job', { profile: 'talking-head' });
    let saved = '';
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { saved = this.href; });
    notices.find(key)?.main?.run();
    expect(saved).toContain('/media/demo/talking-head/file/timeline-resolve.zip?download=1');
  } finally {
    app.caps.nle_export = before;
    notices.list = notices.list.filter(n => n.key !== key);
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  }
});

it('explains an export without a cut and clears the progress notice', async () => {
  const { notices } = await import('../../src/lib/notices.svelte');
  const before = app.caps.nle_export;
  const key = 'timeline:demo/talking-head/fcp';
  app.caps.nle_export = true;
  try {
    vi.spyOn(app.client, 'get').mockResolvedValue({ files: [RUN[1]], running: false });
    vi.spyOn(app.client, 'qa').mockResolvedValue({} as never);
    vi.spyOn(app.client, 'post').mockRejectedValue(new Error('There is no cut to export yet.'));
    render(OutputsView, { s: { take: 'demo', profile: 'talking-head' } as never, runs: { row: () => null } as never });
    await fireEvent.click(await screen.findByRole('button', { name: 'Export…' }));
    await fireEvent.click(screen.getByRole('menuitem', { name: /Final Cut Pro/ }));
    expect(notices.find(key)).toMatchObject({ tone: 'error', weight: 'card', text: 'There is no cut to export yet.' });
  } finally {
    app.caps.nle_export = before;
    notices.list = notices.list.filter(n => n.key !== key);
    cleanup();
    vi.restoreAllMocks();
  }
});

it('ranks only checked passes, including when a stale best flag contradicts individual gates', () => {
  for (const bad of [{ pass: false }, { pass: true, gates: { skin: false } }, { fails: ['eyes'] }, { pass: true, needs_a_look: true }, {}]) {
    const checks = { 'out/thumbnail_1.jpg': { ...bad, judged_best: true }, 'out/thumbnail_2.jpg': { pass: true } };
    const items = outputItems(RUN, false, false, checks);
    expect(items[0].thumb).toBe('out/thumbnail_2.jpg');
    expect(items.find(i => i.kind === 'thumbnails')?.files[0].path).toBe('out/thumbnail_2.jpg');
  }
  const info = thumbnailInfo(JSON.stringify({ items: [{ pass: true, score: { rank: 2 } }, { pass: true, score: { rank: 1 } }] }));
  expect(outputItems(RUN, false, false, info)[0].thumb).toBe('out/thumbnail_2.jpg');
  expect(gateLine({})).toBeNull();
});

it('keeps rejected pictures out of both sidebar rows even if none passed', () => {
  const checks = { 'out/thumbnail_1.jpg': { needs_a_look: true }, 'out/thumbnail_2.jpg': { gates: { contrast: false } } };
  const items = outputItems(RUN, false, false, checks);
  expect(items[0].thumb).toBeNull();
  expect(items.find(i => i.kind === 'thumbnails')).toMatchObject({ thumb: null, files: [RUN[3], RUN[4]] });
});
