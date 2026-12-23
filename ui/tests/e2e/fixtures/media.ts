// Test media made with ffmpeg: light copies (960x540 is what the light read makes; 320x180 is enough here) whose
// pictures carry their file and frame number as 16 black or white blocks along the top, so what is on screen can be
// read back and compared with what should be there; and a 24 kHz mono voice file.
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { FILES, FPS } from './example-board';

export const W = 320;
export const H = 180;

async function video(path: string, code: number, seconds: number): Promise<void> {
  const ff = spawn('ffmpeg', ['-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', `${W}x${H}`, '-r', String(FPS), '-i', '-',
    '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-g', '15', '-bf', '0', '-threads', '4', '-movflags', '+faststart', path], { stdio: ['pipe', 'ignore', 'inherit'] });
  const done = new Promise<void>((ok, bad) => {
    ff.on('error', bad);
    ff.on('close', (rc) => (rc === 0 ? ok() : bad(new Error(`ffmpeg ${rc}`))));
  });
  for (let n = 0; n < seconds * FPS; n++) {
    const frame = Buffer.alloc(W * H, 70 + code * 30);
    const value = (code << 12) | n;
    for (let bit = 0; bit < 16; bit++) {
      const shade = (value >> bit) & 1 ? 255 : 0;
      for (let y = 0; y < 60; y++) frame.fill(shade, y * W + bit * 20, y * W + (bit + 1) * 20);
    }
    if (!ff.stdin.write(frame)) await new Promise((r) => ff.stdin.once('drain', r));
  }
  ff.stdin.end();
  await done;
}

function voice(path: string, seconds: number): void {
  const rate = 24000;
  const data = Buffer.alloc(44 + seconds * rate * 2);
  data.write('RIFF', 0);
  data.writeUInt32LE(data.length - 8, 4);
  data.write('WAVEfmt ', 8);
  data.writeUInt32LE(16, 16);
  data.writeUInt16LE(1, 20);
  data.writeUInt16LE(1, 22);
  data.writeUInt32LE(rate, 24);
  data.writeUInt32LE(rate * 2, 28);
  data.writeUInt16LE(2, 32);
  data.writeUInt16LE(16, 34);
  data.write('data', 36);
  data.writeUInt32LE(seconds * rate * 2, 40);
  for (let i = 0; i < seconds * rate; i++) data.writeInt16LE(Math.round(3000 * Math.sin((2 * Math.PI * 220 * i) / rate)), 44 + i * 2);
  writeFileSync(path, data);
}

export async function makeMedia(dir: string): Promise<void> {
  if (existsSync(join(dir, 'done'))) return;
  mkdirSync(dir, { recursive: true });
  for (const f of FILES) await video(join(dir, f.name), f.code, f.seconds);
  voice(join(dir, 'talk.wav'), 45);
  voice(join(dir, 'music.wav'), 20);
  writeFileSync(join(dir, 'still.svg'), `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 9"><rect width="16" height="9" fill="#456"/></svg>`);
  writeFileSync(join(dir, 'done'), '');
}
