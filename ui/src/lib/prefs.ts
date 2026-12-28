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

// Larger, named choices live beside the server settings. Keep the old browser
// store until migration succeeds, and use it as before with older servers.
export class NamedChoices<T> {
  private client?: Client;
  private pending = Promise.resolve();
  /** Chosen while the saved choices were still on their way: these win over them. */
  private early: Record<string, T> = {};

  constructor(private key: string, private store: 'devices' | 'profiles') {}

  async connect(client: Client, values: Record<string, T>): Promise<Record<string, T>> {
    try {
      const saved = await client.post<Record<string, T>>('api/studio/choices', { store: this.store, values, migrate: true });
      this.client = client;
      try {
        localStorage.removeItem(this.key);
      } catch { /* private mode */ }
      const early = Object.entries(this.early);
      this.early = {};
      for (const [name, value] of early) {
        saved[name] = { ...saved[name], ...value };
        this.save(name, saved);
      }
      return saved;
    } catch {
      return values;
    }
  }

  save(name: string, values: Record<string, T>): void {
    const fallback = () => {
      try {
        localStorage.setItem(this.key, JSON.stringify(values));
      } catch { /* private mode */ }
    };
    const client = this.client;
    if (!client) {
      this.early[name] = values[name];
      return fallback();
    }
    // Serialize quick successive changes so an earlier response cannot undo a reset.
    this.pending = this.pending.then(async () => {
      await client.post('api/studio/choices', { store: this.store, values: { [name]: values[name] } });
    }).catch(fallback);
  }
}
