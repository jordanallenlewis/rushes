// From ui/ after npm ci and Playwright's Chromium install, run node record-studio.mjs.
import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { chromium } from '@playwright/test';

const cwd = import.meta.dirname;
const fixtures = resolve(cwd, '../tests/fixtures/real');
execFileSync('npm', ['run', 'build'], { cwd, stdio: 'inherit' });
const temp = mkdtempSync(join(cwd, '.capture-'));
const server = spawn('npm', ['--silent', 'run', 'mock', '--', '--port', '0', '--shown-root', 'Projects'], {
  cwd, detached: true, stdio: ['ignore', 'pipe', 'inherit'],
});
let browser;
try {
  const lines = createInterface({ input: server.stdout });
  const ready = await lines[Symbol.asyncIterator]().next();
  if (ready.done) throw new Error('Studio mock stopped before reporting its URL');
  browser = await chromium.launch();
  const page = await browser.newPage({
    viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1, colorScheme: 'dark', reducedMotion: 'reduce',
  });
  await page.goto(JSON.parse(ready.value).url);
  const more = page.locator('[data-take="sample-take"]').getByRole('button', { name: /^More for / });
  await more.waitFor();
  // Keep media previews out of the recording. Chromium omits the OS cursor from screenshots.
  await page.addStyleTag({ content: '.thumb img { visibility: hidden !important }' });
  await page.evaluate(async () => {
    await document.fonts.ready;
    const cursor = document.createElement('div');
    cursor.style.cssText = 'position:fixed;pointer-events:none;z-index:10000;top:0;left:0';
    cursor.innerHTML = '<svg width="22" height="28"><path d="M2 2V23L8 17L13 26L17 24L12 15H21Z" fill="white" stroke="black" stroke-width="1.5"/></svg>';
    document.body.append(cursor);
    window.addEventListener('mousemove', e => {
      cursor.style.transform = `translate(${e.clientX}px,${e.clientY}px)`;
    });
  });
  await more.evaluate(el => el.scrollIntoView({ block: 'center' }));
  const box = await more.boundingBox();
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  for (let i = 0; i < 36; i++) {
    const t = Math.min(1, i / 23);
    await page.mouse.move(380 + (x - 380) * t, 320 + (y - 320) * t);
    if (i === 24) {
      await page.mouse.click(x, y);
      await page.getByRole('menuitem', { name: 'Rename' }).waitFor();
    }
    await page.screenshot({ path: join(temp, `${i}.png`), animations: 'disabled' });
  }
  const output = join(temp, 'studio.mp4');
  execFileSync('ffmpeg', ['-v', 'error', '-framerate', '24', '-i', join(temp, '%d.png'),
    '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20', output], { stdio: 'inherit' });
  const size = statSync(output).size;
  const others = readdirSync(fixtures).filter(f => f !== 'studio.mp4' && /\.(webm|mp4)$/.test(f));
  if (size >= 900000 || others.reduce((sum, f) => sum + statSync(join(fixtures, f)).size, size) >= 5000000)
    throw new Error('Recording exceeds the real footage budget');
  const hash = createHash('sha256').update(readFileSync(output)).digest('hex');
  renameSync(output, join(fixtures, 'studio.mp4'));
  console.log(`Review studio.mp4 and record its SHA-256 in MANIFEST.md\n${hash}`);
} finally {
  if (server.pid && server.exitCode === null) process.kill(-server.pid, 'SIGTERM');
  rmSync(temp, { recursive: true, force: true });
  await browser?.close();
}
