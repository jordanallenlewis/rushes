<script lang="ts">
  import { onMount } from 'svelte';
  import { tools } from '../lib/tools.svelte';
  import InstallStatus from './InstallStatus.svelte';

  const uses: Record<string, string> = {
    deepfilternet: 'Reduces background noise in speech.',
    hyperframes: 'Renders animated titles and overlays.',
    cinetic: 'Draws motion graphics for the edit.',
    earshot: 'Recognises sounds such as laughter and applause.',
    'ffmpeg-normalize': 'Evens out the volume.',
    'flux2-klein': 'Makes pictures locally for a scene.',
  };
  onMount(() => { void tools.load(); });
</script>

<h3>Optional downloads</h3>
{#if tools.plan?.items.length}
  <ul>
    {#each tools.plan.items as item (item.id)}
      <li>{item.name} · {item.size} · {item.licence}
        <small>{item.id.startsWith('birefnet-') ? 'Separates a person from the background.' : uses[item.id] ?? ''}</small>
      </li>
    {/each}
  </ul>
{:else if tools.plan && !tools.plan.guides.length && !tools.result && !tools.installing && !tools.held}
  <p>The available tools are installed.</p>
{/if}
{#if !tools.busy && tools.plan?.items.length}
  <button class="btn" onclick={() => tools.install()}>{tools.failed && !tools.plugin ? 'Try again' : 'Install first-choice tools'}</button>
{/if}
{#each tools.plan?.guides ?? [] as guide}<p>{guide}</p>{/each}
<InstallStatus />

<style>
  h3 { font-size: var(--fs-md); margin: var(--s-4) 0; }
  ul { margin: var(--s-2) 0 var(--s-4); padding-left: var(--s-6); }
  small, p { display: block; color: var(--c-muted); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  li, p:not(:empty), button { margin-block: var(--s-2); }
</style>
