<script lang="ts">
  // The first screen: a place for a video, and nothing to decide before it. Rushes finds out itself what this computer
  // can do. The whole area takes a drop; the one white button opens the file picker, on a phone its own videos.
  import type { Snippet } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { dragLabel, leftZone, emptyProject, projectFromFiles } from '../../lib/dropped';
  import Icon from '../Icon.svelte';

  let { more }: { more?: Snippet } = $props();
  let picker = $state<HTMLInputElement | null>(null);
  let over = $state('');
  let name = $state('');
  let still = $state<string | null>(null);
  let busy = $state(false);
  const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  async function take(files: File[]) {
    if (!files.length || busy) return;
    busy = true;
    try {
      await projectFromFiles(files, (label, url) => { name = label; still = url; });
    } finally { busy = false; still = null; name = ''; }
  }
  function dragging(e: DragEvent) {
    if (!app.caps.upload) return;
    over = dragLabel(e);
    if (over) e.stopPropagation();
  }
</script>

<section class="first" aria-labelledby="first-title">
  <div class="zone" class:over class:touch role="group" aria-labelledby="first-title" data-testid="drop-zone"
    ondragenter={dragging} ondragover={dragging} ondragleave={(e) => { if (leftZone(e)) over = ''; }}
    ondrop={(e) => { if (!e.dataTransfer?.types.includes('Files')) return; e.preventDefault(); e.stopPropagation(); over = ''; if (app.caps.upload) void take([...e.dataTransfer.files]); }}>
    {#if still}<img src={still} alt="A moment of {name}" />
    {:else}<span class="mark" aria-hidden="true"><Icon name={over ? 'upload' : 'film'} size={28} /></span>{/if}
    <h1 id="first-title" aria-live="polite">{name || (over ? `Release to add ${over}` : touch ? 'Start with a video' : 'Drop a video here')}</h1>
    <p>{busy ? 'Opening your project…' : over ? 'A new project will open with your recording.' : 'Rushes finds the best parts and shows them to you as a storyboard. Your own file stays as it is.'}</p>
    <button class="btn primary" data-command="project.choose" disabled={busy || !app.caps.upload} onclick={() => picker?.click()}>{touch ? 'Choose from this phone' : 'Choose a video'}</button>
    <input bind:this={picker} hidden type="file" aria-label="Video files" multiple accept="video/*,audio/*,.mkv,.mts" onchange={(e) => { const f = [...(e.currentTarget.files ?? [])]; e.currentTarget.value = ''; void take(f); }} />
  </div>
  <p class="more">
    {@render more?.()}
    <button class="btn ghost" disabled={busy} onclick={emptyProject}>{app.caps.imports ? 'My video is somewhere else' : 'Start without a file'}</button>
  </p>
</section>

<style>
  .first { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--s-6); flex: 1; min-height: 0; width: 100%; max-width: 760px; margin: auto; }
  .zone { display: flex; flex-direction: column; align-items: center; justify-content: center; width: 100%; min-height: min(420px, 56vh); padding: var(--s-9) var(--s-8); border: 1px dashed var(--c-line-strong); border-radius: var(--r-lg); background: var(--c-bg); text-align: center; transition: background-color var(--m-fast) var(--ease), border-color var(--m-fast) var(--ease); }
  .zone.over { border: 1px solid var(--c-you); box-shadow: inset 0 0 0 1px var(--c-you); background: color-mix(in oklch, var(--c-you) 8%, var(--c-bg)); }
  .zone.over > * { pointer-events: none; }
  .zone.over .mark { color: var(--c-you); }
  .zone img { width: min(100%, 320px); aspect-ratio: 16 / 9; object-fit: contain; border-radius: var(--r-md); }
  h1 { overflow-wrap: anywhere; max-width: 100%; }
  .mark { color: var(--c-muted); }
  h1 { margin-top: var(--s-6); font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); }
  .zone p { max-width: 44ch; margin: var(--s-4) 0 var(--s-8); color: var(--c-muted); }
  .more { display: flex; flex-wrap: wrap; justify-content: center; gap: var(--s-4); margin: 0; }
  .more :global(.btn) { color: var(--c-muted); }
  .more :global(.btn:hover) { color: var(--c-text); }
  @media (max-width: 600px) { .zone { min-height: 0; flex: 1; border: 0; background: transparent; padding: var(--s-6) 0; } .zone .btn { width: 100%; } }
</style>
