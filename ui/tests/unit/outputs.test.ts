import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import OutputsView from '../../src/views/OutputsView.svelte';
import { app } from '../../src/lib/app.svelte';
import { Session } from '../../src/lib/session.svelte';
import { TakeRuns } from '../../src/lib/takeRuns.svelte';
import { describe, expect, it, vi } from 'vitest';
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
  it('offers the presets for the master and marks what needs a new encode', () => {
    const items = outputItems(RUN);
    const master = exportChoices(items[0], RUN);
    expect(master.map((c) => c.label)).toEqual(['YouTube', 'Shorts / vertical', 'ProRes master', 'H.264 small']);
    expect(master[0].files.map((x) => x.path)).toEqual(['out/master.mp4']);
    expect(master[1]).toMatchObject({ detail: '2 clips', soon: false });
    expect(master[1].files).toHaveLength(2);
    expect(master.filter((c) => c.soon).map((c) => c.id)).toEqual(['prores', 'small']);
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

  it('checks the finished clips again after adding and removing a Short', async ({ onTestFinished }) => {
    const s = new Session('take', 'talking-head');
    const caps = app.caps;
    onTestFinished(() => { cleanup(); app.caps = caps; vi.restoreAllMocks(); vi.unstubAllGlobals(); });
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    app.caps = { ...caps, shorts: true };
    const sentences = ['First line', 'Last line'].map((text, id) => ({ text, id, t0: id, t1: id + 1, opening: false }));
    const view = { sentences, chosen: [], changed: false, off: false, written: true };
    const master = f('out/master.mp4', 100, 'video');
    const clip = f('out/short_1.mp4', 50, 'video');
    vi.spyOn(s.edits, 'refresh').mockResolvedValue(undefined);
    vi.spyOn(app.client, 'shorts').mockResolvedValueOnce(view).mockResolvedValueOnce({ ...view, chosen: [{ from: 0, to: 1 }], changed: true });
    vi.spyOn(app.client, 'chooseShorts').mockImplementation(async (_, __, chosen) => ({ ...view, chosen, changed: !!chosen.length }));
    vi.spyOn(app.client, 'qa').mockResolvedValue({});
    vi.spyOn(app.client, 'get').mockResolvedValueOnce({ files: [master, clip] })
      .mockResolvedValueOnce({ files: [master, { ...clip, outdated: 'The selection changed.' }] })
      .mockResolvedValueOnce({ files: [master, clip] });
    render(OutputsView, { s, runs: new TakeRuns(s.take) });
    await fireEvent.click(await screen.findByText('Choose the Shorts'));
    await fireEvent.click(await screen.findByText('First line'));
    await fireEvent.click(screen.getByText('Last line'));
    await fireEvent.click(screen.getByText('Add Short'));
    await screen.findByText('Outdated');
    await fireEvent.click(screen.getByRole('button', { name: /^Master/ }));
    await fireEvent.click(screen.getByText('Export…'));
    expect(screen.getByRole('menuitem', { name: /Shorts \/ vertical/ })).toHaveAttribute('aria-disabled', 'true');
    await fireEvent.click(screen.getByText('Export…'));
    await fireEvent.click(screen.getByText('Choose the Shorts'));
    await fireEvent.click(await screen.findByLabelText('Remove Short 1'));
    await screen.findByText('Rushes picks the Shorts');
    await screen.findByText('Short 1');
    expect(screen.queryByText('Outdated')).toBeNull();
  });

  it('never exports an outdated Short with the good ones, and says so on its own row', () => {
    const file = (n: string, outdated?: string) => ({ path: `out/${n}`, size: 2_000_000, mtime: 1, kind: 'video' as const, ...(outdated ? { outdated } : {}) });
    const presets = (files: ReturnType<typeof file>[]) => exportChoices(outputItems(files)[0], files).find((x) => x.id === 'vertical')!;
    const mixed = [file('master.mp4'), file('short_1.mp4'), file('short_2.mp4', 'left over')];
    expect(presets(mixed)).toMatchObject({ detail: '1 clip', files: [mixed[1]] });
    const old = [file('master.mp4'), file('short_1.mp4', 'made before the change')];
    expect(presets(old)).toMatchObject({ detail: 'Outdated: run again first', files: [] });
    expect(exportChoices(outputItems(old)[1], old)[0].detail).toMatch(/^Outdated, /);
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
