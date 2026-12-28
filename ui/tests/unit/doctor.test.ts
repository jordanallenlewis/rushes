import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DoctorCheck from '../../src/components/DoctorCheck.svelte';
import { app } from '../../src/lib/app.svelte';

const good = { ok: true, error: null, warnings: [], report: null };

describe('first-run doctor', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it.each(['sudo apt install ffmpeg', 'brew install ffmpeg-full', 'winget install Gyan.FFmpeg'])('shows %s verbatim', async (fix) => {
    const error = { kind: 'missing_tool', message: 'The selected encoder failed.', fix };
    const report = { caps: { tools: { ffmpeg: true, ffprobe: true } }, plan: { 'render/shorts encode': 'libx264' } };
    vi.spyOn(app.client, 'doctor').mockResolvedValue({ ...good, ok: false, report, error });
    render(DoctorCheck, { auto: true });
    expect(await screen.findByText(error.message)).toBeInTheDocument();
    expect(screen.getByText(fix).textContent).toBe(fix);
    expect(screen.queryByText(/^Ready|libx264|models/i)).toBeNull();
  });

  it('shows a failed check without diagnosing the computer, and retries', async () => {
    const error = { kind: 'internal', message: 'The check failed.', fix: 'Run rushes doctor on the server' };
    vi.spyOn(app.client, 'doctor').mockResolvedValueOnce({ ...good, ok: false, error }).mockResolvedValueOnce(good);
    render(DoctorCheck);
    await fireEvent.click(screen.getByRole('button', { name: 'Check this computer' }));
    expect(await screen.findByText(/could not check/i)).toBeInTheDocument();
    expect(screen.getByText(error.message)).toBeInTheDocument();
    expect(screen.getByText(error.fix)).toBeInTheDocument();
    expect(screen.queryByText(/ffmpeg|encoder|models/i)).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Check passed.')).toBeInTheDocument();
    expect(screen.queryByText(error.fix)).toBeNull();
  });

  it('clears the previous result when the server cannot be reached', async () => {
    vi.spyOn(app.client, 'doctor').mockResolvedValueOnce(good).mockRejectedValueOnce(new Error('offline'));
    render(DoctorCheck, { auto: true });
    await fireEvent.click(await screen.findByRole('button', { name: 'Check again' }));
    expect(await screen.findByText(/could not check/i)).toBeInTheDocument();
    expect(screen.queryByText('Check passed.')).toBeNull();
  });
});
