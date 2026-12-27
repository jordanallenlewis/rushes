<script lang="ts">
  // The first screen: a place for a video, and nothing to decide before it. Rushes finds out itself what this computer
  // can do. The whole area takes a drop; the one white button opens the file picker, on a phone its own videos.
  import type { Snippet } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { emptyProject, projectFromFiles } from '../../lib/dropped';
  import PageHead from '../PageHead.svelte';
  import Icon from '../Icon.svelte';

  let { more, headed = false }: { more?: Snippet; headed?: boolean } = $props();
  let picker = $state<HTMLInputElement | null>(null);
  let over = $state(false);
  let busy = $state(false);
  const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  async function take(files: File[]) { if (!files.length) return; busy = true; await projectFromFiles(files); busy = false; }
  const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files');
</script>

{#snippet choose()}
  <button class="btn primary" data-command="project.choose" disabled={busy || !app.caps.upload} onclick={() => picker?.click()}>{touch ? 'Choose from this phone' : 'Choose a video'}</button>
{/snippet}

{#if headed}
  <PageHead title="New video" facts="Start with a recording.">
    {#snippet action()}{@render choose()}{/snippet}
  </PageHead>
{/if}
<section class="first" class:headed aria-labelledby="first-title">
  <div class="zone" class:over class:touch role="group" aria-labelledby="first-title" data-testid="drop-zone"
    ondragover={(e) => { if (hasFiles(e)) { e.preventDefault(); e.stopPropagation(); over = true; } }} ondragleave={() => (over = false)}
    ondrop={(e) => { if (!hasFiles(e)) return; e.preventDefault(); e.stopPropagation(); over = false; void take([...(e.dataTransfer?.files ?? [])]); }}>
    <span class="mark" aria-hidden="true"><Icon name="film" size={28} /></span>
    <svelte:element this={headed ? 'h2' : 'h1'} id="first-title">{touch ? 'Start with a video' : 'Drop a video here'}</svelte:element>
    <p>Rushes finds the best parts and shows them to you as a storyboard. Your own file stays as it is.</p>
    {#if !headed}{@render choose()}{/if}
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
  .zone.over { border-color: var(--c-text); background: var(--c-hover); }
  .mark { color: var(--c-muted); }
  .headed { padding: var(--s-6); }
  #first-title { margin-top: var(--s-6); font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); }
  .zone p { max-width: 44ch; margin: var(--s-4) 0 var(--s-8); color: var(--c-muted); }
  .more { display: flex; flex-wrap: wrap; justify-content: center; gap: var(--s-4); margin: 0; }
  .more :global(.btn) { color: var(--c-muted); }
  .more :global(.btn:hover) { color: var(--c-text); }
  @media (max-width: 600px) { .zone { min-height: 0; flex: 1; border: 0; background: transparent; padding: var(--s-6) 0; } .zone .btn { width: 100%; } }
</style>
