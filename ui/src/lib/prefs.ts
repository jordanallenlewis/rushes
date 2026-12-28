import type { Client } from './api';

// Preferences this browser keeps for the studio (theme, autonomy, shortcuts, layout sizes). Every preference goes
// through here, never to localStorage alone (#724). `rushes serve` picks a free port on each start, and
// localStorage belongs to one port, so a choice stored there alone is gone on the next start. Cookies are shared by
// every port of a host, so the cookie is the one that is read; localStorage holds choices made before this existed,
// and stands in where cookies are off. Values are plain words, never anything private: other local servers can see them.
const YEAR_S = 365 * 24 * 60 * 60;

const cookieName = (key: string) => key.replace(/[^a-z0-9]/gi, '_');

export function readPref(key: string): string | null {
  try {
    const name = `${cookieName(key)}=`;
    const hit = document.cookie.split('; ').find((c) => c.startsWith(name));
    if (hit) return decodeURIComponent(hit.slice(name.length));
  } catch {
    /* no cookies here */
  }
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // private mode
  }
}

export function writePref(key: string, value: string): void {
  try {
    document.cookie = `${cookieName(key)}=${encodeURIComponent(value)}; path=/; max-age=${YEAR_S}; samesite=lax`;
  } catch {
    /* no cookies here */
  }
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
}

/** A preference kept as JSON; `fallback` when it was never saved, is saved as '' or is not JSON. */
export function readJsonPref<T>(key: string, fallback: T): T {
  const raw = readPref(key);
  if (raw === null || raw === '') return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeJsonPref(key: string, value: unknown): void {
  writePref(key, JSON.stringify(value));
}

// Old browser choices only fill missing names. Unsent changes must overwrite older server values.
export class NamedChoices<T> {
  private client?: Client;
  private pending = Promise.resolve();
  private changes: Record<string, T>;

  constructor(
    private key: string,
    private store: 'devices' | 'profiles',
    private read: (key: string) => Record<string, T>,
    private merge: (old: T | undefined, change: T) => T = (_, change) => change,
  ) {
    this.changes = read(key + '.pending');
  }

  load(saved = this.read(this.key)): Record<string, T> {
    const updates = Object.entries(this.changes).map(([name, change]) => [name, this.merge(saved[name], change)]);
    return { ...saved, ...Object.fromEntries(updates) };
  }

  async connect(client: Client, apply: (values: Record<string, T>) => void): Promise<void> {
    let saved;
    try {
      saved = await client.post<Record<string, T>>('api/studio/choices', {
        store: this.store, values: this.read(this.key), migrate: true,
      });
    } catch {
      return; // Older servers keep using browser storage.
    }
    this.client = client;
    try {
      localStorage.removeItem(this.key);
    } catch { /* private mode */ }
    const current = this.load(saved);
    apply(current);
    for (const name of Object.keys(this.changes)) this.send(name, current[name]);
    await this.pending;
  }

  save(name: string, value: T, change = value): void {
    this.changes = { ...this.changes, [name]: { ...this.changes[name], ...change } };
    this.keep();
    this.send(name, value);
  }

  private keep(): void {
    try {
      const key = this.key + '.pending';
      if (Object.keys(this.changes).length) localStorage.setItem(key, JSON.stringify(this.changes));
      else localStorage.removeItem(key);
    } catch { /* private mode */ }
  }

  private send(name: string, value: T): void {
    const client = this.client;
    if (!client) return;
    const change = this.changes[name];
    // A reply only clears the change it saved, never a later edit.
    this.pending = this.pending.then(async () => {
      await client.post('api/studio/choices', { store: this.store, values: { [name]: value } });
      if (this.changes[name] === change) {
        delete this.changes[name];
        this.keep();
      }
    }).catch(() => { /* retry on the next connection */ });
  }
}
