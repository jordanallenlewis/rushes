<script lang="ts">
  // Which services on the person's own computers an agent program may make pictures with (#1099). Nothing is allowed until
  // it is switched on here, one service at a time. What costs money or is elsewhere is not in the list: it needs a click.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { AgentService } from '../lib/types';

  const GUIDE = 'https://github.com/jordanallenlewis/rushes/blob/main/docs/how-to/make-pictures.md#in-a-terminal-and-with-an-agent';
  let rows = $state.raw<AgentService[] | null>(null);
  let failed = $state(false);
  let saving = $state(false);

  async function load() {
    failed = false;
    try { rows = await app.client.agentServices(); } catch { failed = true; }
  }
  onMount(() => { void load(); });
  async function allow(r: AgentService) {
    if (saving) return;
    saving = true;
    try { rows = await app.client.allowAgentService(r.key, !r.allowed); } catch (e) { app.error(e, 'Could not save the choice'); } finally { saving = false; }
  }
  const where = (r: AgentService) => [`On ${r.computer}`, r.address.replace(/^https?:\/\//, '')].filter(Boolean).join(', ');
  const used = (r: AgentService) => (r.styles.length ? ` Used by ${r.styles.join(', ')}.` : r.address ? ' No style uses it now.' : '');
</script>

<section aria-labelledby="ag-title">
  <h3 id="ag-title">Pictures made by your agent</h3>
  <p class="lede">An agent program can make clips and pictures for a storyboard only with the services you switch on here. One that may cost money, or is not on your own computers, always needs your click in the studio.</p>
  {#if failed}
    <p class="lede" role="alert">The list could not be read. <button class="btn sm" onclick={load}>Try again</button></p>
  {:else if rows?.length}
    <div class="set-rows">
      {#each rows as r, i (r.key)}
        <div class="set-row">
          <div class="set-what"><span id="ag-{i}">{r.name}</span><small id="ag-{i}-more">{where(r)}.{used(r)}</small></div>
          <button class="switch" role="switch" aria-labelledby="ag-{i}" aria-describedby="ag-{i}-more" aria-checked={r.allowed} aria-disabled={saving} onclick={() => allow(r)}></button>
        </div>
      {/each}
    </div>
  {:else if rows}
    <p class="lede">No service that makes pictures is set up on your computers. <a href={GUIDE} target="_blank" rel="noreferrer">How to set one up</a></p>
  {/if}
</section>

<style>
  section { margin-top: var(--s-8); }
  h3 { margin-bottom: var(--s-3); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .lede { margin-bottom: var(--s-3); color: var(--c-muted); }
  small { overflow-wrap: anywhere; }
</style>
