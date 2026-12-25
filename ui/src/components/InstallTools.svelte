<script lang="ts">
  // One button that installs every first-choice tool this computer can run. What it gets, with size and licence, is
  // listed before the button does anything.
  import { app } from '../lib/app.svelte';
  import { installTools } from '../lib/installTools';

  let plan = $state<Awaited<ReturnType<typeof app.client.setupTools>> | null>(null);
  let asked = $state(false); let busy = $state(false); let failed = $state(false);
  let result = $state<{ ok: boolean; text: string; reason: string } | null>(null);
  let closed = false;
  $effect(() => () => { closed = true; });

  async function ask() {
    asked = true; failed = false;
    try { plan = await app.client.setupTools(); } catch { failed = true; }
  }
  async function install() {
    if (busy) return;
    busy = true; result = null;
    try { result = await installTools(app.client, () => closed); if (result) plan = await app.client.setupTools().catch(() => plan); }
    catch (e) { app.error(e, 'Could not check the installation'); }
    finally { busy = false; }
  }
</script>

{#if app.caps.setup}
  <div class="install">
    {#if !asked}<button class="btn sm" onclick={ask}>Install missing tools…</button>
    {:else if failed}<p>The list of tools could not be loaded.</p><button class="btn sm" onclick={ask}>Try again</button>
    {:else if !plan}<p role="status">Looking for the tools…</p>
    {:else}
      {#if plan.items.length}
        <ul>{#each plan.items as item (item.id)}<li><b>{item.name}</b> <span>{item.size}, {item.licence}</span></li>{/each}</ul>
        <button class="btn sm" disabled={busy} onclick={install}>{busy ? 'Installing…' : `Install ${plan.items.length === 1 ? 'it' : `these ${plan.items.length}`}`}</button>
      {:else if !result}<p>Everything that can be installed from here is there.</p>{/if}
      {#each plan.guides as guide (guide)}<p>{guide}</p>{/each}
    {/if}
    <div role="status">{#if result}<p>{result.text}{result.ok ? ' Repeat the edit to use them.' : ''}</p>{#if result.reason}<p class="why">{result.reason}</p>{/if}{/if}</div>
  </div>
{/if}

<style>
  .install { display: grid; justify-items: start; gap: var(--s-3); min-width: 0; font-size: var(--fs-sm); color: var(--c-muted); }
  p { margin: 0; overflow-wrap: anywhere; }
  ul { display: grid; gap: var(--s-2); margin: 0; padding: 0; list-style: none; }
  b { color: var(--c-text); font-weight: 550; }
</style>
