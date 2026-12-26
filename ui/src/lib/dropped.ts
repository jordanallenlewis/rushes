// A project from recordings: dropped on the project list, or chosen on the first screen. The server names it after the
// first file; the files go up by themselves (lib/uploads.svelte.ts) while the start page is open or not.
import { ApiError } from './api';
import { app } from './app.svelte';
import { refusedFile, plainFileName, uploads } from './uploads.svelte';

/** A new project called after a recording. An older server names nothing itself: the first free name is found by asking. */
async function named(file: string): Promise<string> {
  if (app.caps.start) return (await app.client.newProject(file)).take;
  const name = plainFileName(file).replace(/\.[^.]*$/, '');
  for (let n = 1; ; n++) {
    try { return (await app.client.newTake(n === 1 ? name : `${name} ${n}`)).take; } catch (e) { if (!(e instanceof ApiError && e.status === 409) || n > 200) throw e; }
  }
}

let starting = false;
/** Start a project from files and open its page. What is no recording is named, and starts nothing. */
export async function projectFromFiles(files: File[]): Promise<void> {
  const refused: string[] = [];
  const good = files.filter((f) => {
    const reason = refusedFile(f);
    if (reason) refused.push(reason);
    return !reason;
  });
  if (refused.length) app.toast('error', refused.join(' '));
  if (!good.length) return;
  if (!app.caps.new_take || starting) {
    const why = starting ? 'another project is starting' : 'this server cannot start projects';
    app.toast('error', good.map((f) => `${f.name} was left out because ${why}.`).join(' '));
    return;
  }
  starting = true;
  // the longest picture is what the project is about; its own list keeps the order the files were chosen in
  const lead = good.filter((f) => !/\.(wav|flac|m4a|mp3|aac|ogg|opus)$/i.test(f.name)).sort((a, b) => b.size - a.size)[0] ?? good[0];
  try {
    const take = await named(lead.name);
    uploads.add(take, good);
    app.go({ view: 'new', take, section: undefined });
    void app.client.setupDone().catch(() => undefined); // whoever starts a project needs no first-run page any more
  } catch (e) { app.error(e, 'The project could not be started'); } finally { starting = false; }
}

/** A project without a file yet: for footage that comes from elsewhere, or is copied into its folder by hand. */
export async function emptyProject(): Promise<void> {
  if (starting) return;
  starting = true;
  try { app.go({ view: 'new', take: await named(`Video ${new Date().toLocaleDateString('sv-SE')}.mp4`), section: undefined }); } catch (e) { app.error(e, 'The project could not be started'); } finally { starting = false; }
}
