// A project from recordings: dropped on the project list, or chosen on the first screen. The server names it after the
// first file; the files go up by themselves (lib/uploads.svelte.ts) while the start page is open or not.
import { msg } from './locale';
import { firstLook } from './firstLook';
import { ApiError } from './api';
import { app } from './app.svelte';
import { refusedFile, plainFileName, uploads } from './uploads.svelte';

/** In protected drag mode only the kinds and MIME types are available. */
export function dragLabel(e: DragEvent): string {
  const data = e.dataTransfer;
  if (!data?.types.includes('Files')) return '';
  const items = Array.from(data.items ?? []).filter(item => item.kind === 'file');
  e.preventDefault();
  data.dropEffect = 'copy';
  if (!items.length) return msg('drop.files');
  const kind = items.every(item => item.type.startsWith('video/')) ? 'video'
    : items.every(item => item.type.startsWith('audio/')) ? 'audio' : 'file';
  return msg(`drop.${kind}.${items.length === 1 ? 'one' : 'other'}`, { count: items.length });
}

export function leftZone(e: DragEvent): boolean {
  return !(e.currentTarget instanceof Node && e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget));
}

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
export async function projectFromFiles(files: File[], preview?: (name: string, still: string | null) => void): Promise<void> {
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
  // Read the lead frame while the server creates the project. The upload queue takes ownership of its URL.
  preview?.(lead.name, null);
  const look = firstLook(lead);
  let handed = false;
  void look.then(frame => { if (!handed && frame?.still) preview?.(lead.name, frame.still); });
  try {
    const take = await named(lead.name);
    uploads.add(take, good, { file: lead, look });
    handed = true;
    app.go({ view: 'new', take, section: undefined });
    if (!app.caps.first_setup) void app.client.setupDone().catch(() => undefined); // A first-setup draft can still be resumed.
  } catch (e) { app.error(e, msg('drop.failed')); } finally {
    starting = false;
    if (!handed) void look.then(frame => { if (frame?.still) URL.revokeObjectURL(frame.still); });
  }
}

/** A project without a file yet: for footage that comes from elsewhere, or is copied into its folder by hand. */
export async function emptyProject(): Promise<void> {
  if (starting) return;
  starting = true;
  try { app.go({ view: 'new', take: await named(`Video ${new Date().toLocaleDateString('sv-SE')}.mp4`), section: undefined }); } catch (e) { app.error(e, msg('drop.failed')); } finally { starting = false; }
}
