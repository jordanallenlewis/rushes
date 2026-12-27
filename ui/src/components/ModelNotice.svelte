<script lang="ts">
  // The local model: that it is loading, with the seconds; and after a run which parts were made without it, with one
  // button that makes only those again.
  import type { RunView } from '../lib/runModel';
  import type { Status } from '../lib/types';
  import { fmtSecs, withoutModel } from '../lib/runModel';
  import { whileVisible } from '../lib/whileVisible';

  let { run, status, live, onrepeat }: { run: RunView; status: Status | null; live: boolean; onrepeat?: () => void } = $props();
  let now = $state(Date.now() / 1000);
  const loading = $derived(live && !run.ended && run.model?.state === 'loading' ? run.model : null);
  const missed = $derived(live ? null : withoutModel(status?.stages));
  const secs = $derived(loading ? Math.max(0, Math.floor(now - loading.since)) : 0);
  $effect(() => {
    if (!loading) return;
    now = Date.now() / 1000;
    return whileVisible(() => (now = Date.now() / 1000), 1000);
  });
</script>

{#if loading}
  <p class="model" data-testid="model-loading"><span role="status">The local model is loading.</span> <span class="num">{secs < 60 ? `${secs} s` : fmtSecs(secs)}</span></p>
{:else if missed}
  <div class="model" data-testid="without-model">
    <p>{missed}</p>
    {#if onrepeat}<button class="btn sm" onclick={onrepeat}>Repeat these with the model</button>{/if}
  </div>
{/if}

<style>
  .model { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3) var(--s-4); margin: var(--s-4) 0 0; color: var(--c-muted); font-size: var(--fs-sm); }
  p { margin: 0; }
  div > p { flex: 1 1 24ch; }
</style>
