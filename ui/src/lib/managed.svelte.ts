// Only the desktop window knows which extras its current managed engine can safely add.
// It owns the work, so leaving Hardware or reloading the studio cannot lose a download.
import { app } from './app.svelte';
import { bytes, ofBytes } from './noticeModel';
import { notices } from './notices.svelte';
import { chrome, os } from './platform';
import { updates } from './updates.svelte';

export type Part = 'nvidia' | 'processor' | 'ffmpeg' | 'extras';
export type PartAction = Part | 'hello' | 'pause' | 'resume' | 'cancel' | 'ffmpeg-size';
export interface Install {
  part: Part;
  state: 'downloading' | 'paused' | 'checking' | 'waiting' | 'failed' | 'done' | 'cancelled';
  done: number; total: number; message: string; log: string[];
}
export interface Parts {
  nvidia: 'unavailable' | 'offer' | 'skipped' | 'installed' | 'disabled';
  mb: number; ffmpeg: boolean; extras: boolean; job: Install | null;
  ffmpeg_bytes?: number | null; checking_size?: boolean;
}
export const names = { nvidia: 'NVIDIA support', processor: 'Processor', ffmpeg: 'FFmpeg', extras: 'Extra tools' };
export const licence = 'https://docs.nvidia.com/cuda/eula/index.html';
export const nvidiaUse = 'Your graphics card can separate people from the background and turn speech into text faster.';
export const videoUse = 'Rushes needs FFmpeg to read and export video.';
export const videoSize = (parts: Parts) => parts.checking_size ? 'Checking the download size…'
  : parts.ffmpeg_bytes ? bytes(parts.ffmpeg_bytes) : parts.ffmpeg_bytes === 0 ? 'The download size is unavailable.' : 'You can check the size in Hardware.';
export const active = (job: Install) => !['done', 'failed', 'cancelled'].includes(job.state);
export const progress = (job: Install) => [job.message, ofBytes(job.done, job.total)].filter(Boolean).join(' · ');
export const nvidiaSize = (parts: Parts) => bytes(parts.mb * 1e6);
export const extrasSize = { mac: '13 MB', windows: '16 MB', linux: '18 MB' }[os]; // locked auto-editor wheels

interface Bridge { __RUSHES_UPDATES__?: string; __RUSHES_PARTS__?: (parts: Parts) => void }

class Managed {
  parts = $state.raw<Parts | null>(null);
  private pending = $state<PartAction | null>(null);
  private timer?: ReturnType<typeof setTimeout>;
  get busy() { return !!this.pending || !!(this.parts?.job && active(this.parts.job)); }

  start() {
    const bridge = window as unknown as Bridge;
    if (chrome !== 'native' || !bridge.__RUSHES_UPDATES__) return;
    bridge.__RUSHES_PARTS__ = (parts) => {
      clearTimeout(this.timer);
      this.pending = null;
      this.parts = parts;
    };
    updates.part('hello');
    return () => { clearTimeout(this.timer); delete bridge.__RUSHES_PARTS__; };
  }

  ask(action: PartAction) {
    if (this.pending) return;
    this.pending = action;
    updates.part(action);
    this.timer = setTimeout(() => {
      this.pending = null;
      updates.part('hello');
      app.toast('error', 'The installer has not answered yet.', 'You can check the download in Hardware.');
    }, 12000);
  }

  // Hardware and the first-run sheet show the controls themselves. Everywhere else
  // the same keyed notice follows the download and takes you back to those controls.
  tell(parts: Parts | null, here: boolean) {
    if (!parts || here) return notices.withdraw('managed');
    const job = parts.job;
    const open = { label: 'View in Hardware', run: () => app.go({ view: 'hardware' }) };
    const key = 'managed';
    if (job) {
      const title = names[job.part];
      if (active(job)) {
        const moving = job.state === 'downloading' || job.state === 'checking';
        return notices.post({ key, title, weight: 'progress', text: job.message, main: open,
          progress: moving ? { done: job.done, total: job.total, text: ofBytes(job.done, job.total) } : undefined });
      }
      if (job.state === 'failed') return notices.post({ key, title, weight: 'card', tone: 'error', text: job.message, main: open });
      return notices.post({ key, title, tone: job.state === 'done' ? 'ok' : 'info', text: job.message });
    }
    if (parts.ffmpeg) {
      return notices.post({ key, title: 'FFmpeg', weight: 'card', text: videoUse, fix: `GPL · ${videoSize(parts)}`,
        main: { label: 'Install', run: () => this.ask('ffmpeg') }, later: { label: 'Later', run: () => undefined } });
    }
    if (parts.nvidia === 'offer') {
      return notices.post({ key, title: 'NVIDIA support', weight: 'card', patient: true, topic: 'models', text: nvidiaUse,
        fix: `About ${nvidiaSize(parts)}. You can change this in Hardware.`, link: { label: "NVIDIA’s licence", href: licence },
        main: { label: 'Install', run: () => this.ask('nvidia') },
        later: { label: 'Stay on the processor', run: () => this.ask('processor') } });
    }
    notices.withdraw(key);
  }
}
export const managed = new Managed();
