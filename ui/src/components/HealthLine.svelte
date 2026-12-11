<script lang="ts">
  import type { RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';
  let { notices }: { notices: RunView['notices'] } = $props();
  let open = $state(false);
  const plain = (text: string) => text.replace(/\bpiece (\d+)/gi, 'part $1 of the video').replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
</script>

{#if notices.length}
  <section class="health">
    <button aria-expanded={open} onclick={() => (open = !open)}><span class="dot" aria-hidden="true"></span><span class="line"><b>{notices.length} note{notices.length === 1 ? '' : 's'}:</b> {plain(notices.at(-1)?.message ?? '')}</span><Icon name="chevron-down" /></button>
    {#if open}
      <ul>
        {#each notices as notice (notice.stage + notice.message)}
          <li><b>{plain(notice.stage)}</b> — {plain(notice.message)}{#if notice.fix}<details><summary>Technical details</summary><code class="mono">{notice.fix}</code></details>{/if}</li>
        {/each}
      </ul>
    {/if}
  </section>
{/if}

<style>
  .health { border-top: 1px solid var(--c-line); }
  button { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: 48px; align-items: flex-start; padding: var(--s-8) var(--s-16); border: 0; background: transparent; color: var(--c-muted); text-align: left; cursor: pointer; }
  .line { flex: 1; min-width: 0; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
  button b { color: var(--c-text); }
  button :global(svg) { flex: none; }
  .dot { margin-top: 6px; width: 8px; height: 8px; flex: none; border-radius: 50%; background: var(--c-warning); }
  ul { margin: 0; padding: 0 var(--s-16) var(--s-16) var(--s-32); color: var(--c-muted); font-size: var(--fs-xs); }
  li + li { margin-top: var(--s-8); }
  details { margin-top: var(--s-4); }
  code { display: block; margin-top: var(--s-4); overflow-wrap: anywhere; }
</style>
