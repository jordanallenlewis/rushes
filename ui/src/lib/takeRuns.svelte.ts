// Every run folder of one take, kept fresh for the run switcher and the "another run is live" notice (#16).
import { app } from './app.svelte';
import { orderRuns, runTime, type RunRow } from './runs';
import type { Status } from './types';
import { whileVisible } from './whileVisible';

export class TakeRuns {
  rows = $state<RunRow[]>([]);
  times = $state<Record<string, number | null>>({});
  statuses = $state<Record<string, Status | null>>({});
  loaded = $state(false);
  path = $state('');
  checked = $state(-1);
  private asked = 0;
  private stop: (() => void) | null = null;

  constructor(readonly take: string) {}

  get ordered(): RunRow[] {
    return orderRuns(this.rows, this.times);
  }
  row(profile: string): RunRow | undefined {
    return this.rows.find((r) => r.profile === profile);
  }

  async refresh(): Promise<void> {
    try {
      const back = app.back, asked = ++this.asked;
      const t = (await app.client.takes()).find((x) => x.take === this.take);
      if (back !== app.back || asked !== this.asked) return;
      this.path = t?.path ?? '';
      this.checked = back;
      this.rows = (t?.runs ?? []) as RunRow[];
      this.loaded = true;
    } catch {
      return;
    }
    // an older serve does not send `updated`: read each run's stage times once from its status.
    // Status is always asked for a named profile (#17: serve answers a bare status for "talking-head").
    await Promise.all(
      this.rows.map(async (r) => {
        if (typeof r.updated === 'number') return void (this.times[r.profile] = r.updated);
        if (r.profile in this.statuses) return;
        this.statuses[r.profile] = null;
        try {
          this.statuses[r.profile] = await app.client.status(this.take, r.profile);
        } catch {
          /* a run folder without state: no time */
        }
        this.times[r.profile] = runTime(r, this.statuses[r.profile]);
      }),
    );
  }
  open(every = 5000): void {
    void this.refresh();
    this.stop = whileVisible(() => void this.refresh(), every);
  }
  close(): void {
    this.stop?.();
  }
}
