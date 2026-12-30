// Draws what the app says (`Screen` in src-tauri/src/boot.rs) and reports the buttons. It decides nothing itself.
// Every text is set as text, never as HTML: parts of it come from other programs.
'use strict';

const $ = (id) => document.getElementById(id);
const invoke = (command, args) => window.__TAURI_INTERNALS__.invoke(command, args);
let drawn = '';

function draw(screen) {
  // The studio's theme, as the app last read it from the studio: System leaves the page to the system's setting.
  const root = document.documentElement;
  if (screen.theme === 'dark' || screen.theme === 'light') root.dataset.theme = screen.theme;
  else delete root.dataset.theme;
  const now = JSON.stringify(screen);
  if (now === drawn) return;
  const before = drawn ? JSON.parse(drawn) : null;
  drawn = now;
  $('title').textContent = screen.title;
  $('detail').textContent = screen.detail;
  const bar = $('busy');
  bar.hidden = !screen.busy;
  if (screen.total > 0) {
    const done = Math.min(screen.done, screen.total);
    bar.setAttribute('aria-valuemax', screen.total);
    bar.setAttribute('aria-valuenow', done);
    bar.firstElementChild.style.width = (100 * done / screen.total) + '%';
  } else {
    bar.removeAttribute('aria-valuemax');
    bar.removeAttribute('aria-valuenow');
    bar.firstElementChild.style.removeProperty('width');
  }
  $('details').hidden = !screen.log.length;
  if (before?.busy !== screen.busy) $('details').open = !screen.busy && screen.log.length > 0;
  $('log').textContent = screen.log.join('\n');

  // The buttons and the tick box are only made anew when they change, so a press or the focus is never lost to a redraw.
  if (JSON.stringify([before?.buttons, before?.tick]) !== JSON.stringify([screen.buttons, screen.tick])) {
    $('tick').hidden = !screen.tick;
    $('tick').querySelector('span').textContent = screen.tick?.label ?? '';
    $('tick').querySelector('input').checked = screen.tick?.on ?? false;
    $('buttons').replaceChildren(
      ...screen.buttons.map((b) => {
        const el = document.createElement('button');
        el.textContent = b.label;
        el.className = b.primary ? 'primary' : '';
        el.addEventListener('click', () => press(b.id));
        return el;
      }),
    );
  }
  if (before && before.title !== screen.title) $('title').focus(); // a screen reader hears the new step
}

async function press(id) {
  for (const b of $('buttons').children) b.disabled = true;
  const ticked = $('tick').hidden ? null : $('tick').querySelector('input').checked;
  try {
    await invoke('boot_action', { id, ticked });
  } finally {
    for (const b of $('buttons').children) b.disabled = false;
  }
}

async function poll() {
  try {
    draw(await invoke('boot_state'));
  } catch {
    /* the app is closing */
  }
  setTimeout(poll, 250);
}
poll();
