// "Make storyboard" pressed before the recording has arrived: it waits here, for the whole app, so that the storyboard
// begins by itself wherever the person is by then.
import { app } from './app.svelte';
import type { RunRequest } from './types';
import { copying } from './imports';
import { uploads } from './uploads.svelte';

const LOOK_MS = 400;
interface Begin { take: string; name: string; profile: string; /** Without it the storyboard is made, else the whole video. */ run?: RunRequest }

class Starting {
  /** The projects whose storyboard is asked for and has not begun. */
  waiting = $state<Record<string, true>>({});
  is(take: string): boolean { return !!this.waiting[take]; }
  /** Not after all: nothing starts when the file is here. */
  takeBack(take: string): void { const { [take]: _, ...rest } = this.waiting; this.waiting = rest; }

  async begin(b: Begin): Promise<void> {
    if (this.is(b.take)) return;
    this.waiting = { ...this.waiting, [b.take]: true };
    const open = () => app.route.view === 'new' && app.route.take === b.take;
    try {
      if (!(await this.here(b.take))) return;
      if (b.run) await app.client.run(b.take, b.run); else await app.client.storyboardMake(b.take, b.profile);
      if (open()) app.go({ view: b.run ? 'run' : 'storyboard', take: b.take, profile: b.profile, section: undefined });
      else app.toast('info', b.run ? `Making ${b.name}` : `Making the storyboard of ${b.name}`, 'It is in the list of projects.');
    } catch (e) { app.error(e, `${b.name} could not be started`); } finally { this.takeBack(b.take); }
  }

  /** Until every recording is whole; false when it was taken back or cancelled. */
  private async here(take: string): Promise<boolean> {
    let before = '';
    for (;;) {
      if (!this.is(take)) return false;
      if (!uploads.busy(take)) {
        if (uploads.of(take).some((u) => u.state === 'failed')) throw new Error('A recording did not arrive. The project’s page says which one.');
        const coming = !!app.caps.imports && (await app.client.imports(take)).files.some(copying);
        const { files } = await app.client.files(take);
        const now = JSON.stringify(files.map((f) => [f.name, f.size, f.mtime]));
        const sent = files.every((f) => uploads.sentHere(take, f.name)); // whole, or somebody may still copy it into the folder
        if (!coming && files.length && (sent || now === before)) return true;
        if (!coming && !files.length) throw new Error('There is no recording in it.');
        before = now;
      }
      await new Promise((go) => setTimeout(go, LOOK_MS));
    }
  }
}

export const starting = new Starting();
