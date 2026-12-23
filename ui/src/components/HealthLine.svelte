<script lang="ts">
  // The run's notes, said by the agent as one message in the conversation: the newest in plain words, the others and
  // the technical details behind one quiet button.
  import { noticeLine } from '../lib/conversation';
  import Icon from './Icon.svelte';
  import type { RunView } from '../lib/runModel';
  let { notices }: { notices: RunView['notices'] } = $props();
  let open = $state(false);
  const plain = (text: string) => text.replace(/\bpiece (\d+)/gi, 'part $1 of the video').replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
  const newest = $derived([...notices].reverse());
</script>

{#if newest.length}
  <div class="msg note enter" data-testid="agent-notes">
    <p>{noticeLine(newest[0].message)}</p>
    <div class="acts">
      <button class="btn sm ghost" aria-expanded={open} aria-label="Details about {newest.length === 1 ? 'this note' : newest.length + ' notes'}" onclick={() => (open = !open)}>
        Details{newest.length > 1 ? ` (${newest.length} notes)` : ''}<Icon name={open ? 'chevron-down' : 'chevron-right'} size={12} />
      </button>
    </div>
    {#if open}
      <ul>
        {#each newest as notice (notice.stage + notice.message)}
          <li><b>{plain(notice.stage)}</b>: {notice.message}{#if notice.fix}<details class="more"><summary>Technical details</summary><code class="mono">{notice.fix}</code></details>{/if}</li>
        {/each}
      </ul>
    {/if}
  </div>
{/if}

<style>
  ul { display: flex; flex-direction: column; gap: var(--s-3); margin: 0; padding: 0; list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  b { color: var(--c-text); font-weight: 500; }
  code { display: block; margin-top: var(--s-2); overflow-wrap: anywhere; }
</style>
