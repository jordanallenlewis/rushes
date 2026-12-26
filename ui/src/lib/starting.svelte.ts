// "Make storyboard" pressed before the recording has arrived: it waits here, for the whole app, so that the storyboard
// begins by itself wherever the person is by then.
import { app } from './app.svelte';
import type { RunRequest } from './types';
import { copying } from './imports';
import { StartSession } from './startSession.svelte';
import { uploads } from './uploads.svelte';

const LOOK_MS = 400;
interface Begin { take: string; name: string; profile: string; /** Without it the storyboard is made, else the whole video. */ run?: (profile: string) => RunRequest }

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
      const profile = app.caps.start ? await this.chosen(b.take) : b.profile;
      if (!this.is(b.take)) return;
      if (b.run) await app.client.run(b.take, b.run(profile)); else await app.client.storyboardMake(b.take, profile);
      if (open()) app.go({ view: b.run ? 'run' : 'storyboard', take: b.take, profile, section: undefined });
      else app.toast('info', b.run ? `Making ${b.name}` : `Making the storyboard of ${b.name}`, 'It is in the list of projects.');
    } catch (e) { app.error(e, `${b.name} could not be started`); } finally { this.takeBack(b.take); }
  }

  /** The choices as they are now, not as they were when the button was pressed: somebody may have gone on choosing while
   *  the recording was on its way. Answers with the style. */
  private async chosen(take: string): Promise<string> {
    const s = new StartSession(take);
    const [{ files }, styles] = await Promise.all([app.client.files(take), app.client.stylesDrawn(), s.load()]);
    s.files = files.map((f) => { const seen = uploads.look(take, f.name); return { ...f, duration: f.duration ?? seen?.duration, width: f.width ?? seen?.width, height: f.height ?? seen?.height }; });
    s.styles = styles.filter((p) => p.name !== 'base');
    await s.settle();
    return s.styleNow;
  }

  /** Until every recording is whole; false when it was taken back or cancelled. */
  private async here(take: string): Promise<boolean> {
    let before = ''; const came = uploads.busy(take);
    for (;;) {
      if (!this.is(take)) return false;
      if (!uploads.busy(take)) {
        if (uploads.of(take).some((u) => u.state === 'failed')) throw new Error('A recording did not arrive. The project’s page says which one.');
        const coming = !!app.caps.imports && (await app.client.imports(take)).files.some(copying);
        const { files } = await app.client.files(take);
        const now = JSON.stringify(files.map((f) => [f.name, f.size, f.mtime]));
        const sent = files.every((f) => uploads.sentHere(take, f.name)); // whole, or somebody may still copy it into the folder
        if (!coming && files.length && (sent || now === before)) return true;
        if (!coming && !files.length && came) return false; // its only recording was cancelled
        if (!coming && !files.length) throw new Error('There is no recording in it.');
        before = now;
      }
      await new Promise((go) => setTimeout(go, LOOK_MS));
    }
  }
}

export const starting = new Starting();
