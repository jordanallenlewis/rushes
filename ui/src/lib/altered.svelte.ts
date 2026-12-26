// Which finished videos have changes that are not in them yet. Only the page of a project can work that out, so it tells
// it here, and the list, the sidebar and the version switcher say the same word: "Changed". It holds for the video the
// page saw: once another one is made, nobody has to take it back. In localStorage, never in a cookie (it names folders).
import type { RunRow } from './runs';

const KEY = 'rushes.changed';
const MOST = 200;
type Seen = Record<string, number | null>;

function read(): Seen {
  try {
    const got = JSON.parse(localStorage.getItem(KEY) ?? '{}') as unknown;
    return got && typeof got === 'object' && !Array.isArray(got) ? (got as Seen) : {};
  } catch { return {}; }
}

class Altered {
  private seen = $state.raw<Seen>(read());
  constructor() {
    if (typeof window !== 'undefined') window.addEventListener('storage', (e) => { if (e.key === KEY || e.key === null) this.seen = read(); });
  }
  has(row: RunRow | undefined): boolean {
    return !!row && !row.running && row.status === 'done' && row.outdir in this.seen && this.seen[row.outdir] === (row.updated ?? null);
  }
  tell(row: RunRow, changed: boolean): void {
    const at = row.updated ?? null;
    if (changed ? row.outdir in this.seen && this.seen[row.outdir] === at : !(row.outdir in this.seen)) return;
    const { [row.outdir]: _, ...rest } = read();
    this.seen = changed ? Object.fromEntries([...Object.entries(rest).slice(1 - MOST), [row.outdir, at]]) : rest;
    try { localStorage.setItem(KEY, JSON.stringify(this.seen)); } catch { /* for this page then */ }
  }
}
export const altered = new Altered();
