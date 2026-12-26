<script lang="ts">
  // One recording on its way: its name, how much has arrived, the time left. The same row on the start page and in Tasks.
  import { fmtBytes } from '../../lib/home';
  import { leftText, uploads, type Upload } from '../../lib/uploads.svelte';
  let { u, onchoose }: { u: Upload; /** Opens the file picker, where there is one. */ onchoose?: () => void } = $props();
  const says = $derived(
    u.state === 'waiting' ? `${fmtBytes(u.size)}, waits for the one before it`
    : u.state === 'paused' ? `Paused at ${fmtBytes(u.sent)} of ${fmtBytes(u.size)}. It goes on by itself when Rushes can be reached.`
    : u.state === 'here' ? 'Already here'
    : u.state === 'failed' ? u.error
    : u.state === 'lost' ? 'It was not finished when the page closed. It goes on from there when you choose it again.'
    : u.state === 'elsewhere' ? 'Another window of this browser is sending it.'
    : u.state === 'done' ? fmtBytes(u.size)
    : [`${fmtBytes(u.sent)} of ${fmtBytes(u.size)}`, leftText(u.left)].filter(Boolean).join(', '));
  const on = $derived(u.state === 'waiting' || u.state === 'sending' || u.state === 'paused');
</script>

<div class="up" data-state={u.state} role={u.state === 'failed' ? 'alert' : undefined}>
  <div class="what"><span class="name" title={u.name}>{u.name}</span><small class="num" class:bad={u.state === 'failed'}>{says}</small></div>
  {#if on}<button class="btn sm ghost" aria-label="Cancel sending {u.name}" onclick={() => uploads.cancel(u.id)}>Cancel</button>
  {:else if u.state === 'failed'}<button class="btn sm" aria-label="Send {u.name} again" onclick={() => uploads.again(u.id)}>Try again</button><button class="btn sm ghost" aria-label="Remove {u.name} from this list" onclick={() => uploads.cancel(u.id)}>Remove</button>
  {:else if u.state === 'lost'}{#if onchoose}<button class="btn sm" onclick={onchoose}>Choose it again</button>{/if}<button class="btn sm ghost" aria-label="Remove {u.name} from this list" onclick={() => uploads.cancel(u.id)}>Remove</button>
  {:else if u.state === 'here'}<button class="btn sm ghost" aria-label="Close the line about {u.name}" onclick={() => uploads.cancel(u.id)}>OK</button>{/if}
  {#if on}<progress max={Math.max(1, u.size)} value={u.sent} aria-label="{u.name} on its way"></progress>{/if}
</div>

<style>
  .up { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: var(--s-2) var(--s-4); padding: var(--s-4) 0; }
  .what { display: flex; flex-direction: column; min-width: 0; }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  small.bad { color: var(--c-danger); }
  progress { grid-column: 1 / -1; appearance: none; width: 100%; height: 2px; border: 0; background: var(--c-line); }
  progress::-webkit-progress-bar { background: var(--c-line); }
  progress::-webkit-progress-value { background: var(--c-text); transition: width var(--m-base) var(--ease); }
  progress::-moz-progress-bar { background: var(--c-text); }
  .up[data-state='paused'] progress { opacity: 0.45; }
</style>
