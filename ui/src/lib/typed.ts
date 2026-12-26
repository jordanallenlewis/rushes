// Text somebody has typed and not sent yet, kept in this browser per project and field: it is there after another page, a
// reload, and in a new tab, until it is sent or cancelled. Never in a cookie: other local servers can read those
// (lib/prefs.ts). Without room or in a private window it lasts as long as the page.
const PREFIX = 'rushes.typed.';
export const TYPED_MS = 300;
/** This page's own copy: what was typed a moment ago is there at once, before it is written. */
const here = new Map<string, string>();
const due = new Map<string, ReturnType<typeof setTimeout>>();

export const typedKey = (take: string, profile: string, field: string) => `${PREFIX}${take}/${profile}/${field}`;

function write(key: string): void {
  clearTimeout(due.get(key));
  due.delete(key);
  const value = here.get(key);
  try {
    if (value === undefined) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch { /* the page's own copy stays */ }
}

/** Keep `value` (any small object, or null for nothing). Clearing is written at once, typing after a short rest. */
export function keepTyped(key: string, value: unknown): void {
  if (value === null || value === undefined || value === '') {
    here.delete(key);
    return write(key);
  }
  const text = JSON.stringify(value);
  if (here.get(key) === text) return;
  here.set(key, text);
  clearTimeout(due.get(key));
  due.set(key, setTimeout(() => write(key), TYPED_MS));
}

export function readTyped<T>(key: string): T | null {
  let text = here.get(key);
  if (text === undefined) {
    try { text = localStorage.getItem(key) ?? undefined; } catch { /* none */ }
  }
  if (text === undefined) return null;
  try { return JSON.parse(text) as T; } catch { return null; }
}

/** The page goes away: write what is still waiting. */
export function writeTyped(): void { for (const key of [...due.keys()]) write(key); }
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', writeTyped);
  document.addEventListener('visibilitychange', () => { if (document.hidden) writeTyped(); });
}
