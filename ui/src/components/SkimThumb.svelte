<script lang="ts" module>
  // the frames a project's last run kept, asked for once per project and shared by the grid and the list
  const kept = new Map<string, Promise<number[]>>();
</script>

<script lang="ts">
  // A project's picture. Pointing at it skims: moving across it shows the frames the run kept, in order, with a line
  // where the pointer is. Only pictures the server already has are shown; no video is opened or decoded.
  import { app } from '../lib/app.svelte';
  import type { RunRow } from '../lib/runs';
  import type { Take } from '../lib/types';
  import Icon from './Icon.svelte';

  let { take, device = '', run, label, disabled = false, onclick }: { take: Take; device?: string; run: RunRow | undefined; label: string; disabled?: boolean; onclick: () => void } = $props();
  const client = $derived(app.clientOf(device));
  const caps = $derived(app.capsOf(device));
  const ran = $derived(!!run && run.status !== 'none');
  const poster = $derived(ran && run ? client.preview(take.take, run.profile, 'out/thumbnail_1.jpg') : caps.source_media && take.videos[0] ? client.poster(take.take, take.videos[0]) : null);
  let frames = $state<number[]>([]);
  let at = $state<number | null>(null); // the pointer, 0 to 1 across the picture
  const frame = $derived(at === null || !frames.length ? null : frames[Math.min(frames.length - 1, Math.floor(at * frames.length))]);

  function fallback(e: Event) {
    const img = e.currentTarget as HTMLImageElement;
    const n = Number(img.dataset.fallback ?? 0);
    img.dataset.fallback = String(n + 1);
    if (!n && ran && run) img.src = client.live(take.take, run.profile, 'render', 0);
    else if (n <= 1 && ran && caps.source_media && take.videos[0]) img.src = client.poster(take.take, take.videos[0]);
    else img.style.visibility = 'hidden';
  }
  function load() {
    if (!ran || !run || !caps.frame_history) return;
    const key = `${device}/${take.take}/${run.profile}`;
    let list = kept.get(key);
    if (!list) {
      list = client.frameIndex(take.take, run.profile, 'render').then((idx) => idx.frames.filter((f) => typeof f.t_out === 'number').sort((a, b) => (a.t_out as number) - (b.t_out as number)).map((f) => f.k), () => []);
      kept.set(key, list);
    }
    void list.then((ks) => (frames = ks));
  }
  function move(e: PointerEvent) {
    if (e.pointerType !== 'mouse') return;
    const box = (e.currentTarget as HTMLElement).getBoundingClientRect();
    at = Math.min(0.9999, Math.max(0, (e.clientX - box.left) / box.width));
  }
</script>

<button class="thumb" aria-label={label} {disabled} data-skim={frame ?? undefined} {onclick} onpointerenter={load} onpointermove={move} onpointerleave={() => (at = null)}>
  <span class="placeholder"><Icon name={take.videos.length ? 'film' : 'folder'} size={20} /></span>
  {#if poster}<img src={poster} alt="" loading="lazy" onerror={fallback} />{/if}
  {#if frame !== null && run}
    <img class="skim" src={client.keptFrame(take.take, run.profile, 'render', frame)} alt="" />
    <i class="line" style="left:{(at ?? 0) * 100}%" aria-hidden="true"></i>
  {/if}
</button>

<style>
  .thumb { position: relative; display: block; width: 100%; aspect-ratio: 16 / 9; padding: 0; border: 0; overflow: hidden; border-radius: var(--r-sm); background: var(--c-raised); }
  .thumb:disabled { cursor: default; }
  img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
  .placeholder { position: absolute; inset: 0; display: grid; place-items: center; color: var(--c-faint); }
  .line { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-on-media); pointer-events: none; }
</style>
