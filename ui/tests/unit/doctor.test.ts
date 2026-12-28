import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DoctorCheck from '../../src/components/DoctorCheck.svelte';
import { app } from '../../src/lib/app.svelte';
import { doctorLine, doctorRows, type DoctorAnswer } from '../../src/lib/doctor';

const good: DoctorAnswer = {
  ok: true,
  error: null,
  warnings: ['core models present'],
  report: {
    caps: { tools: { ffmpeg: '/x/ffmpeg', ffprobe: '/x/ffprobe' } },
    plan: { 'render/shorts encode': 'h264_nvenc (nvidia)' },
    core_models: { missing: [], fix: 'rushes models fetch --core' },
    best_tools: { HyperFrames: { ready: true, fix: '' }, DeepFilterNet: { ready: false, fix: 'put the deep-filter program on PATH (docs/stages/audio.md)' } },
  },
};
const bad: DoctorAnswer = {
  ok: false,
  error: { kind: 'missing_tool', message: 'ffmpeg not found', fix: 'install ffmpeg 6+ and put it on PATH' },
  warnings: [],
  report: { caps: { tools: { ffmpeg: null, ffprobe: null } }, plan: {}, core_models: { missing: ['silero-vad'], fix: 'rushes models fetch --core' }, best_tools: {} },
};

describe('first-run doctor', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it.each(['sudo apt install ffmpeg', 'brew install ffmpeg-full', 'winget install Gyan.FFmpeg'])('shows %s verbatim', (fix) => {
    const rows = doctorRows({ ...bad, error: { ...bad.error!, fix } });
    expect(rows.find((row) => row.id === 'ffmpeg')).toMatchObject({ detail: bad.error!.message, fix });
  });

  it('gives every failure a fix text', () => {
    for (const a of [good, bad, { ok: false, error: null, warnings: [], report: null }]) {
      for (const row of doctorRows(a)) if (!row.ok) expect(row.fix, row.id).not.toBe('');
    }
    const rows = doctorRows(bad);
    expect(rows.filter((r) => !r.ok).map((r) => [r.id, r.fix])).toEqual([
      ['ffmpeg', bad.error!.fix],
      ['encoder', 'Install ffmpeg 6 or newer and put it on PATH, then check again.'],
      ['models', 'Get them on the Hardware page.'],
    ]);
    expect(doctorLine(rows)).toBe('2 things to fix before a run.');
  });
  it('raises no alarm for models a video is made without, and names no file or command', () => {
    const rows = doctorRows({ ...good, report: { ...good.report, core_models: { missing: ['silero-vad', 'yunet'], fix: 'rushes models fetch --core' } } });
    expect(rows.filter((r) => r.needed && !r.ok)).toEqual([]);
    expect(rows.find((r) => r.id === 'models')).toMatchObject({ detail: '2 are not here yet (optional).', fix: 'Get them on the Hardware page.' });
  });
  it('reads a good computer as ready, optional tools apart', () => {
    const rows = doctorRows(good);
    expect(rows.find((r) => r.id === 'encoder')?.detail).toBe('The render uses h264_nvenc (nvidia).');
    expect(rows.filter((r) => !r.ok).map((r) => r.id)).toEqual(['tool:DeepFilterNet']);
    expect(doctorLine(rows)).toBe('Ready to run. 1 optional tool is not set up.');
  });
  it('has an empty, a loading, an error and a result view, all reached by buttons', async () => {
    let answer: (a: DoctorAnswer) => void = () => {};
    const call = vi.spyOn(app.client, 'doctor')
      .mockRejectedValueOnce(new Error('offline'))
      .mockImplementationOnce(() => new Promise<DoctorAnswer>((ok) => (answer = ok)));
    render(DoctorCheck);
    await fireEvent.click(screen.getByRole('button', { name: 'Check this computer' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('offline');
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(screen.getByText(/Checking ffmpeg/)).toBeInTheDocument();
    answer(bad);
    expect(await screen.findByText('2 things to fix before a run.')).toBeInTheDocument();
    expect(screen.getAllByTestId('doctor-row')).toHaveLength(3);
    expect(screen.getByText('Get them on the Hardware page.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check again' })).toBeInTheDocument();
    expect(call).toHaveBeenCalledTimes(2);
  });
});
