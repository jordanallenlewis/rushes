// The made pictures of one project as the server has them, and the work under way: asked for often while something is
// made, seldom otherwise (a terminal or an agent can start it too).
import type { Client } from './api';
import { ApiError } from './api';
import { going, type MadeAnswer, type MadeJob, type MadePicture, type MakeRequest } from './madePictures';

const FAST = 1000;
const SLOW = 15_000;

export class MadePictures {
  pictures = $state.raw<MadePicture[]>([]);
  jobs = $state.raw<MadeJob[]>([]);
  /** Finished here and not looked at yet, by part. */
  fresh = $state.raw<string[]>([]);
  readonly active = $derived(this.jobs.filter(going));
  private timer: ReturnType<typeof setTimeout> | null = null;
  private open_ = false;
  private known = new Set<string>();
  private asked = 0;

  constructor(private client: Client, private take: string, private profile: string, private changed: () => void) {}

  open(): void {
    this.open_ = true;
    void this.refresh();
  }
  close(): void {
    this.open_ = false;
    if (this.timer) clearTimeout(this.timer);
  }
  async refresh(): Promise<void> {
    if (this.timer) clearTimeout(this.timer);
    const mine = ++this.asked;
    try {
      const got = await this.client.storyboardPictures(this.take, this.profile);
      if (mine === this.asked && this.open_) this.take_(got);
    } catch { /* the storyboard says that the server is gone; this only waits for it */ }
    if (mine === this.asked && this.open_) this.timer = setTimeout(() => void this.refresh(), this.active.length ? FAST : SLOW);
  }
  /** Start, stop or delete; what the server answers is shown at once. Throws what the server said. */
  async act(what: MakeRequest | { do: 'stop'; job: string } | { do: 'delete'; file: string }): Promise<void> {
    const got = await this.client.storyboardPicture(this.take, this.profile, what);
    ++this.asked;
    this.take_(got);
    if (this.timer) clearTimeout(this.timer);
    if (this.open_) this.timer = setTimeout(() => void this.refresh(), FAST);
  }
  seen(part: string): void {
    if (this.fresh.includes(part)) this.fresh = this.fresh.filter((p) => p !== part);
  }
  job(part: string): MadeJob | undefined { return this.jobs.filter((j) => j.part === part).at(-1); }

  private take_(got: MadeAnswer): void {
    for (const j of got.jobs) {
      if (going(j)) this.known.add(j.id);
      else if (this.known.delete(j.id) && j.made.length && !this.fresh.includes(j.part)) this.fresh = [...this.fresh, j.part];
    }
    const files = (rows: MadePicture[]) => rows.map((r) => r.file).join();
    const other = files(got.pictures) !== files(this.pictures);
    this.jobs = got.jobs;
    if (!other) return;
    this.pictures = got.pictures;
    this.changed(); // the storyboard can show them now
  }
}
export const messageOf = (e: unknown): string => (e instanceof ApiError && e.status !== 0 ? e.message : 'Rushes is not reachable.');
