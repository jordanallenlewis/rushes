#!/usr/bin/env node
// Short made-up clips for the mock's shared styles: a drawn person, screen or landscape, the same footage cut in the way
// of each style. Nothing here was recorded, and nothing is committed: `node mock/hub-clips.mjs` draws them into
// mock/.hub-clips (needs ffmpeg and Playwright's Chromium). `--quick` draws two small ones, for the browser tests.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { STYLES } from './hub-styles.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const CLIPS = path.join(HERE, '.hub-clips');
const quick = process.argv.includes('--quick');
const FPS = quick ? 12 : 25;
const SECONDS = quick ? 2 : 8;

/** Runs in the page: draws one frame of one style. */
function scene() {
  const W = 640, TAU = Math.PI * 2;
  const ease = (x) => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };
  // the footage: words with their times, and the pauses between them
  const LINES = ['Start with the one thing you want to show', 'then take out what gets in the way', 'and give the good part some room'];
  const words = []; let at = 0.4;
  for (const [i, l] of LINES.entries()) {
    for (const w of l.split(' ')) { const d = 0.13 + w.length * 0.035; words.push({ w, a: at, b: at + d, line: i }); at += d + 0.045; }
    at += 1.5;
  }
  const END = at;
  // the cut: every pause is kept up to `max`, the rest is gone
  const pieces = (max) => {
    const out = []; let start = Math.max(0, words[0].a - 0.2);
    for (let i = 0; i < words.length; i++) {
      const next = words[i + 1]?.a ?? END;
      if (next - words[i].b > max) { out.push([start, words[i].b + max * 0.55]); start = next - max * 0.45; }
    }
    if (words.at(-1).b > start) out.push([start, Math.min(END, words.at(-1).b + max * 0.55)]);
    return out;
  };
  const round = (g, x, y, w, h, r) => { g.beginPath(); g.roundRect(x, y, w, h, r); g.fill(); };
  const oval = (g, x, y, rx, ry, turn = 0) => { g.beginPath(); g.ellipse(x, y, rx, ry, turn, 0, TAU); g.fill(); };
  const grad = (g, x0, y0, x1, y1, ...stops) => { const l = g.createLinearGradient(x0, y0, x1, y1); stops.forEach((c, i) => l.addColorStop(i / (stops.length - 1), c)); return l; };

  function person(g, t) { // 640 x 360, the head around (320, 150)
    const said = words.find((w) => t >= w.a && t < w.b);
    const open = said ? 0.35 + 0.65 * Math.abs(Math.sin((t - said.a) * 17)) : 0;
    const nod = Math.sin(t * 1.9) * 2 + Math.sin(t * 5.1) * 0.8 + (said ? 0 : 3); const sway = Math.sin(t * 0.83) * 7;
    g.fillStyle = grad(g, 0, 0, 640, 200, '#d8c4a8', '#a98f78', '#7c6a62'); g.fillRect(0, 0, 640, 360);
    g.fillStyle = '#efe6d2'; round(g, 44, 34, 132, 170, 4); g.fillStyle = grad(g, 44, 34, 176, 204, '#bcd3dc', '#f4e3bd'); round(g, 52, 42, 116, 154, 2);
    g.save(); g.beginPath(); g.rect(52, 42, 116, 154); g.clip(); g.fillStyle = '#8fa98c'; oval(g, 84, 196, 46, 30); oval(g, 146, 200, 40, 26); g.restore(); g.fillStyle = '#efe6d2'; g.fillRect(107, 42, 6, 154); g.fillRect(52, 196, 116, 10);
    g.fillStyle = '#5b4a43'; g.fillRect(452, 96, 150, 7); g.fillRect(452, 178, 150, 7);
    [['#b4553f', 44], ['#d9a44e', 38], ['#3f5f66', 50], ['#7d8b6a', 41], ['#e6d6b8', 47], ['#59424a', 36]].forEach(([c, h], i) => { g.fillStyle = c; g.fillRect(462 + i * 15, 96 - h, 12, h); });
    g.fillStyle = '#9b5a40'; round(g, 556, 150, 30, 28, 4); g.fillStyle = '#5d7a57'; for (let i = -2; i < 3; i++) oval(g, 571 + i * 9, 136 - (2 - Math.abs(i)) * 8, 6, 20, i * 0.35);
    g.save(); g.translate(sway, nod * 0.5);
    g.fillStyle = grad(g, 200, 230, 460, 360, '#33565a', '#1f393f'); g.beginPath(); g.moveTo(176, 372); g.bezierCurveTo(182, 268, 232, 248, 286, 238); g.lineTo(354, 238); g.bezierCurveTo(410, 248, 458, 268, 464, 372); g.fill();
    g.fillStyle = '#b87d5c'; g.beginPath(); g.moveTo(290, 190); g.lineTo(350, 190); g.lineTo(356, 240); g.quadraticCurveTo(320, 266, 284, 240); g.fill();
    g.translate(sway * 0.35, nod); g.rotate(sway * 0.0035);
    g.fillStyle = '#2f2422'; oval(g, 320, 122, 66, 70);
    g.fillStyle = '#cf9470'; oval(g, 259, 156, 9, 14); oval(g, 381, 156, 9, 14);
    g.fillStyle = grad(g, 262, 100, 380, 200, '#e6b08b', '#cb8f6b'); g.beginPath(); g.moveTo(262, 134); g.bezierCurveTo(262, 70, 378, 70, 378, 134); g.bezierCurveTo(378, 196, 350, 220, 320, 220); g.bezierCurveTo(290, 220, 262, 196, 262, 134); g.fill();
    g.fillStyle = '#2f2422'; g.beginPath(); g.moveTo(256, 134); g.bezierCurveTo(252, 60, 338, 40, 374, 82); g.bezierCurveTo(390, 100, 384, 130, 380, 138); g.bezierCurveTo(374, 110, 350, 98, 322, 98); g.bezierCurveTo(292, 98, 268, 108, 256, 134); g.fill();
    const blink = (t % 3.1) < 0.12 ? 0.12 : 1;
    for (const x of [297, 345]) { g.fillStyle = '#fbf6ee'; oval(g, x, 148, 9.5, 6 * blink); g.fillStyle = '#33241f'; oval(g, x + sway * 0.12, 148 + (said ? 0 : 2), 4.4, 5 * blink); g.fillStyle = '#3a2a26'; round(g, x - 12, 132 - (said ? open * 2 : 0), 24, 4, 2); }
    g.fillStyle = '#b97c5b'; round(g, 316, 150, 8, 24, 4);
    g.fillStyle = '#7a3a35'; oval(g, 320, 192, 15 + open * 3, 2.4 + open * 8); if (open > 0.4) { g.fillStyle = '#f6ece2'; round(g, 310, 186 - open * 2, 20, 4, 2); }
    g.restore();
    g.fillStyle = grad(g, 0, 326, 0, 360, '#6d4b3a', '#53382c'); g.fillRect(0, 332, 640, 28);
    g.fillStyle = '#e9e2d6'; round(g, 474, 300, 40, 36, 5); g.lineWidth = 5; g.strokeStyle = '#e9e2d6'; g.beginPath(); g.arc(516, 317, 10, -1.4, 1.4); g.stroke();
    const v = g.createRadialGradient(300, 150, 120, 320, 180, 420); v.addColorStop(0, 'rgba(255,240,214,.10)'); v.addColorStop(1, 'rgba(20,12,16,.42)'); g.fillStyle = v; g.fillRect(0, 0, 640, 360);
  }
  function screen(g, t) {
    g.fillStyle = grad(g, 0, 0, 640, 360, '#3a4a63', '#6b5b7b'); g.fillRect(0, 0, 640, 360);
    g.fillStyle = '#f7f5f1'; round(g, 40, 26, 560, 308, 9); g.fillStyle = '#e9e5de'; round(g, 40, 26, 560, 26, 9); g.fillRect(40, 42, 560, 10);
    ['#d9705f', '#dcae55', '#7fae72'].forEach((c, i) => { g.fillStyle = c; oval(g, 56 + i * 14, 39, 4, 4); });
    g.fillStyle = '#efece5'; g.fillRect(40, 52, 130, 282); for (let i = 0; i < 7; i++) { g.fillStyle = i === 2 ? '#c8d4e6' : '#d9d4ca'; round(g, 52, 68 + i * 26, i === 2 ? 104 : 60 + (i * 37) % 42, 12, 4); }
    const bars = [62, 88, 70, 118, 96, 142, 128]; const k = ease((t - 1.2) / 1.6);
    g.fillStyle = '#3d4657'; round(g, 192, 70, 150, 13, 4); g.fillStyle = '#bdb7ab'; round(g, 192, 92, 230, 8, 4);
    bars.forEach((h, i) => { const v = h * (0.35 + 0.65 * ease(k * 1.6 - i * 0.1)); g.fillStyle = i === 5 ? '#d9704f' : '#8ba3c7'; round(g, 200 + i * 54, 306 - v, 34, v, 4); });
    g.fillStyle = '#d5d0c5'; g.fillRect(192, 306, 386, 2);
    const path = [[250, 190], [330, 120], [486, 180], [486, 176], [560, 80], [120, 134]]; const p = (t / 2.2) % (path.length - 1); const i = Math.floor(p), f = ease((p - i) * 1.7);
    const x = path[i][0] + (path[i + 1][0] - path[i][0]) * f, y = path[i][1] + (path[i + 1][1] - path[i][1]) * f;
    if (f >= 1) { g.strokeStyle = 'rgba(217,112,79,.7)'; g.lineWidth = 2; g.beginPath(); g.arc(x, y, 6 + ((t * 2) % 1) * 16, 0, TAU); g.stroke(); }
    g.fillStyle = '#20242c'; g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x, y); g.lineTo(x, y + 18); g.lineTo(x + 5, y + 13.5); g.lineTo(x + 12.5, y + 13); g.closePath(); g.fill(); g.stroke();
    return [x, y];
  }
  function land(g, t, n) {
    const P = [['#f2c79a', '#e89a7c', '#7d5a78', '#4b3f63', '#2b2943'], ['#cfe0e4', '#a9c6cf', '#6f97a0', '#476b72', '#28434a'], ['#2b3358', '#5a4a78', '#3b3a62', '#262a4a', '#15182e']][n % 3];
    g.fillStyle = grad(g, 0, 0, 0, 260, P[1], P[0]); g.fillRect(0, 0, 640, 360);
    g.fillStyle = n % 3 === 2 ? '#f3ecd4' : '#fff1d4'; oval(g, 430 - t * 3, n % 3 === 1 ? 70 : 128, 30, 30);
    for (let l = 0; l < 3; l++) { g.fillStyle = P[2 + l]; g.beginPath(); g.moveTo(-20, 360); for (let x = -20; x <= 660; x += 8) { const u = x + t * (6 + l * 12) + n * 210; g.lineTo(x, 190 + l * 48 - Math.sin(u * 0.011 + l * 2) * 34 - Math.sin(u * 0.027 + l) * 14 - (l === 0 ? Math.abs(Math.sin(u * 0.019)) * 38 : 0)); } g.lineTo(660, 360); g.fill(); }
    g.fillStyle = P[4]; for (let i = 0; i < 9; i++) { const x = ((i * 97 - t * 30 + n * 50) % 720 + 720) % 720 - 40; g.beginPath(); g.moveTo(x, 330); g.lineTo(x + 12, 262 - (i % 3) * 12); g.lineTo(x + 24, 330); g.fill(); }
  }
  function captions(g, W2, H2, f, s, t, group) {
    const px = f['captions.size'] * H2, max = f['captions.max_chars'];
    const lines = []; for (const w of words) { const l = lines.at(-1); if (l && l.line === w.line && l.text.length + w.w.length < max) { l.text += ` ${w.w}`; l.words.push(w); } else lines.push({ line: w.line, text: w.w, words: [w] }); }
    const l = lines.filter((x) => x.words[0].a <= t + 0.05).at(-1); if (!l || t > l.words.at(-1).b + 0.5) return;
    g.font = `${group === 'highlight' ? 800 : 600} ${px}px "Inter Variable", sans-serif`; g.textBaseline = 'middle';
    const upper = group === 'highlight'; const show = l.words.map((w) => (upper ? w.w.toUpperCase() : w.w)); const gap = px * 0.28;
    const width = show.reduce((n, w) => n + g.measureText(w).width, gap * (show.length - 1)); let x = (W2 - width) / 2; const y = f['captions.position'] * H2;
    show.forEach((w, i) => { const on = t >= l.words[i].a && t < (l.words[i + 1]?.a ?? l.words[i].b + 0.2); const ww = g.measureText(w).width;
      if (on && upper) { g.fillStyle = s.ink; round(g, x - px * 0.14, y - px * 0.62, ww + px * 0.28, px * 1.2, px * 0.16); }
      g.lineWidth = px * 0.16; g.lineJoin = 'round'; g.strokeStyle = on && upper ? 'transparent' : 'rgba(12,10,14,.85)'; g.strokeText(w, x, y);
      g.fillStyle = on ? (upper ? '#141216' : s.ink) : '#fff'; g.fillText(w, x, y); x += ww + gap; });
  }
  const base = new OffscreenCanvas(W * 2, 720); const b = base.getContext('2d');
  window.frame = (s, n) => {
    const f = s.facts; const tall = f['render.height'] > f['render.width']; const h = tall ? 640 : Math.round(W * f['render.height'] / f['render.width'] / 2) * 2; const w = tall ? 360 : W;
    const c = document.querySelector('canvas'); if (c.width !== w || c.height !== h) { c.width = w; c.height = h; } const g = c.getContext('2d');
    const cut = pieces(f['cut.max_pause']); const total = cut.reduce((x, [p, q]) => x + q - p, 0); let left = (n / s.fps) % total, k = 0;
    while (left > cut[k][1] - cut[k][0]) left -= cut[k][1] - cut[k++][0];
    const t = cut[k][0] + left; const moves = f['moves.style'];
    b.setTransform(2, 0, 0, 2, 0, 0); let focus = [320, 150];
    if (s.kind === 'screen') focus = screen(b, t); else if (s.kind === 'narrated') land(b, t, k + Math.floor(left / 2.6)); else person(b, t);
    const zoom = moves === 'energetic' ? [1, 1.32, 1.12, 1.42][k % 4] + left * 0.02 : moves === 'subtle' ? 1 + (s.kind === 'screen' ? 0.55 * ease((left - 0.6) / 1) : 0.05 * ease(left / 4) + (k % 2) * 0.08) : 1;
    const scale = Math.max(w / W, h / 360) * zoom; const vw = w / scale, vh = h / scale;
    const x = Math.min(W - vw, Math.max(0, focus[0] - vw / 2)), y = Math.min(360 - vh, Math.max(0, focus[1] - vh * 0.42));
    g.imageSmoothingQuality = 'high'; g.drawImage(base, x * 2, y * 2, vw * 2, vh * 2, 0, 0, w, h);
    if (s.grade) { g.globalCompositeOperation = 'soft-light'; g.fillStyle = s.grade; g.fillRect(0, 0, w, h); g.globalCompositeOperation = 'source-over'; }
    if (f['captions.burn']) captions(g, w, h, f, s, t, f['captions.style']);
    return c.toDataURL('image/jpeg', 0.93).slice(23);
  };
}

async function main() {
  fs.mkdirSync(CLIPS, { recursive: true });
  const font = fs.readFileSync(path.join(HERE, '..', 'node_modules', '@fontsource-variable', 'inter', 'files', 'inter-latin-opsz-normal.woff2')).toString('base64');
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.setContent(`<style>@font-face{font-family:"Inter Variable";src:url(data:font/woff2;base64,${font});font-weight:100 900}</style><canvas></canvas><p style="font-family:'Inter Variable'">a</p>`);
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(`(${scene.toString()})()`);
  for (const s of STYLES.filter((x) => x.clip).slice(0, quick ? 2 : undefined)) {
    const name = s.id.replace('/', '--'); const style = { ...s, fps: FPS };
    const out = path.join(CLIPS, `${name}.mp4`);
    if (quick && fs.existsSync(out) && fs.existsSync(out.replace('.mp4', '.jpg'))) continue;
    const ff = spawn('ffmpeg', ['-v', 'error', '-y', '-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', String(FPS), '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p', '-g', String(FPS), '-movflags', '+faststart', out], { stdio: ['pipe', 'inherit', 'inherit'] });
    for (let n = 0; n < FPS * SECONDS; n++) {
      const b = Buffer.from(await page.evaluate(([x, i]) => window.frame(x, i), [style, n]), 'base64');
      if (n === Math.min(Math.round((s.still ?? 1) * FPS), FPS * SECONDS - 1)) fs.writeFileSync(path.join(CLIPS, `${name}.jpg`), b);
      if (!ff.stdin.write(b)) await new Promise((r) => ff.stdin.once('drain', r));
    }
    ff.stdin.end();
    const code = await new Promise((r) => ff.on('close', r));
    if (code) throw new Error(`ffmpeg ended with ${code} on ${name}`);
  }
  await browser.close();
}
if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
