import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import { app } from '../../src/lib/app.svelte';
import OutputsView from '../../src/views/OutputsView.svelte';
import { Client } from '../../src/lib/api';
import { diskPath, videoName, fileUrl, gateLine, generatedNote, thumbnailInfo, thumbnailSummary, grouped, groupOf, itemSize, loadOutputs, outputItems, shareLink, srtCues, type OutputFile, folderName } from '../../src/lib/outputs';

const f = (path: string, size = 1024, kind: OutputFile['kind'] = 'other'): OutputFile => ({ path, size, mtime: null, kind });
const RUN = [f('out/short_2.mp4', 2e6, 'video'), f('out/master.mp4', 12 * 1024 ** 2, 'video'), f('out/short_1.mp4', 2e6, 'video'), f('out/thumbnail_1.jpg', 9000, 'image'), f('out/thumbnail_2.jpg', 9000, 'image'), f('out/captions.srt', 300, 'text'), f('out/captions.vtt', 300, 'text'), f('out/meta.json', 200, 'json'), f('out/qa.json', 200, 'json'), f('out/contact.jpg', 5000, 'image'), f('out/timeline.edl', 100, 'text')];

describe('the outputs list', () => {
  it('has one row per thing: the videos, what goes with the upload, then every other file', () => {
    const items = outputItems(RUN, true);
    expect(items.map((i) => i.label)).toEqual(['Video', 'Draft', 'Short 1', 'Short 2', 'Thumbnails', 'Captions', 'Title, description, tags', 'Contact sheet', 'Check results', 'timeline.edl', 'meta.json']);
    expect(items.map((i) => i.group)).toEqual(['Video', 'Video', 'Video', 'Video', 'Package', 'Package', 'Package', 'Files', 'Files', 'Files', 'Files']);
    expect(items[0].thumb).toBe('out/thumbnail_1.jpg');
    expect(items.find((i) => i.label === 'Draft')?.files).toEqual([]);
    expect(outputItems(RUN).some((i) => i.label === 'Draft')).toBe(false);
    expect(outputItems([])).toEqual([]);
  });
  it('ends a row with a size or a count', () => {
    const items = outputItems(RUN);
    const size = (label: string) => itemSize(items.find((i) => i.label === label)!);
    expect(size('Video')).toBe('12.0 MB');
    expect(size('Thumbnails')).toBe('2 pictures');
    expect(size('Captions')).toBe('SRT, VTT');
    expect(size('Title, description, tags')).toBe('1 file');
  });
  it('names the local copy after the title without allowing paths or duplicate extensions', () => {
    expect(videoName('  It’s here: yes / no?.mp4')).toBe('It’s here yes no.mp4');
    expect(videoName('../')).toBe('Video.mp4');
    expect(new TextEncoder().encode(videoName('海'.repeat(120))).length).toBeLessThan(256);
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

it('copies and saves required footage credits once, including after an Export edit', async () => {
  const description = 'What a lovely day.';
  const credits = 'Footage\nRiver, CC BY 4.0';
  const write = vi.fn();
  try {
    vi.spyOn(app.client, 'get').mockResolvedValue({ files: [f('out/meta.json', 200, 'json')], running: false });
    vi.spyOn(app, 'toast').mockImplementation(() => undefined as never);
    vi.stubGlobal('navigator', { clipboard: { writeText: write } });
    const meta = { snippet: { title: 'A walk', description: description + '\n\n' + credits } };
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => Response.json(meta)));
    const edits = { text: {}, view: { export: { description } } };
    render(OutputsView, { s: { take: 'demo', profile: 'p', edits } as never, runs: { row: () => null } as never });
    const save = await screen.findByRole('link', { name: 'Save texts' });
    expect(decodeURIComponent(save.getAttribute('href')!)).toContain(meta.snippet.description);
    await fireEvent.click(screen.getByLabelText('Copy the description'));
    expect(write).toHaveBeenCalledWith(meta.snippet.description);
  } finally { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); }
});

it('holds Copy and Save texts when it cannot read the packaged description', async () => {
  try {
    vi.spyOn(app.client, 'get').mockResolvedValue({ files: [f('out/meta.json', 200, 'json')], running: false });
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    const edits = { text: { description: 'New description' }, view: {} };
    render(OutputsView, { s: { take: 'demo', profile: 'p', edits } as never, runs: { row: () => null } as never });
    expect(await screen.findByText(/couldn’t check the footage credits/)).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Save texts' })).toBeNull();
    expect(screen.queryByLabelText('Copy the description')).toBeNull();
  } finally { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); }
});
