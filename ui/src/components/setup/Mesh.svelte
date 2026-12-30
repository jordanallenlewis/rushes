<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import type { PairedWorker, Sharing } from '../../lib/types';
  import AddWorker from '../AddWorker.svelte';
  import FirewallStep from '../FirewallStep.svelte';
  import Icon from '../Icon.svelte';

  let { address, workers = $bindable([]), adding = $bindable(false), refresh }: {
    address?: string | null; workers: PairedWorker[]; adding: boolean; refresh: () => void;
  } = $props();
  let busy = $state(false);
  let problem = $state('');
  let message = $state('');
  let sharing = $state.raw<Sharing>();
  let ask = $state('');
  let add = $state<HTMLButtonElement>();
  let name = $state('');
  let rename = $state('');
  let version = 0;
  const firewall = $derived(sharing?.firewall);
  const incoming = $derived(sharing?.on || !!sharing?.waiting);
  async function run(action: () => Promise<void>) {
    if (busy) return;
    ++version;
    busy = true;
    message = problem = '';
    try { await action(); }
    catch (e) { problem = e instanceof Error ? e.message : 'Could not reach this computer. Try again.'; }
    finally { busy = false; }
  }
  async function load() {
    const mine = ++version;
    try {
      const data = await app.client.workers();
      if (mine === version) { workers = data.workers; sharing = data.sharing; problem = ''; }
    } catch { if (mine === version) problem = 'Could not read the device list. You can still edit here.'; }
  }
  onMount(() => {
    void load();
    const timer = setInterval(() => {
      if (!busy && !adding && sharing?.on) void load();
    }, 3000);
    return () => { clearInterval(timer); ++version; };
  });
  async function paired(worker: PairedWorker, all: PairedWorker[], state?: Sharing) {
    adding = false;
    workers = all;
    sharing = state ?? sharing;
    message = worker.both ? 'Paired in both directions.' : 'This computer can use the other one.';
    refresh();
    await tick();
    add?.focus();
  }
  function share(on: boolean, id?: string) {
    void run(async () => { sharing = await app.client.setSharing(on, id); });
  }
</script>

<div class="mesh">
  <div class="line"><strong>Pair another computer</strong><button class="btn sm" bind:this={add} onclick={() => adding = true}><Icon name="plus" />Add device</button></div>
  <p>Turn on sharing there to get a code. Editing there may copy a whole recording.</p>
  {#each workers as w (w.id)}
    <details>
      <summary>{w.name || w.machine || 'Other computer'} · {w.state === 'ok' ? 'Available' : w.state === 'busy' ? 'Busy' : w.state === 'update' ? 'Update needed' : w.state === 'missing' ? 'Offline' : 'Off'}</summary>
      <p>{w.why || (w.both ? 'Paired both ways.' : 'One way only.')} Idle copies expire after three days. {w.update ? `Update ${w.update}.` : ''}</p>
      {#each w.devices as d (d.backend)}
        <div class="line">
          {d.name || d.backend}
          {#if w.source !== 'environment'}
            <button class="switch" role="switch" aria-checked={d.on} aria-label={'Use ' + (d.name || d.backend)} disabled={busy}
              onclick={() => run(async () => { workers = (await app.client.setWorkerDevice(w.id, d.backend, !d.on)).workers; refresh(); })}></button>
          {/if}
        </div>
      {/each}
      <div class="line">
        <button class="btn sm" disabled={busy} onclick={() => run(async () => {
          const result = await app.client.workerTest(w.id);
          message = result.message;
          workers = workers.map(x => x.id === w.id ? result.worker : x);
        })}>Test connection</button>
        {#if rename === w.id}
          <input class="input" aria-label="Computer name" maxlength="60" bind:value={name} />
          <button class="btn sm" disabled={busy} onclick={() => run(async () => {
            await app.client.renameComputer(w.id, name); rename = ''; await load();
          })}>Save name</button>
        {:else}
          <button class="btn ghost sm" onclick={() => { rename = w.id; name = w.name; }}>Rename</button>
        {/if}
        {#if w.source === 'paired'}
          {#if ask === w.id}
            <button class="btn sm" disabled={busy} onclick={() => run(async () => {
              workers = (await app.client.removeWorker(w.id)).workers; ask = ''; refresh();
            })}>Confirm removal</button>
            <button class="btn ghost sm" onclick={() => ask = ''}>Cancel</button>
          {:else}
            <button class="btn ghost sm" onclick={() => ask = w.id}>Remove</button>
          {/if}
        {/if}
      </div>
    </details>
  {/each}
  {#if app.caps.sharing && sharing}
    <div class="line">
      Let others edit on this computer
      <button class="switch" role="switch" aria-label="Let others edit on this computer" aria-checked={!!incoming} disabled={busy} onclick={() => share(!incoming)}></button>
    </div>
    {#if firewall?.state && firewall.state !== 'open' && !firewall.reached}
      <FirewallStep {firewall} asking={busy} />
      <button class="btn sm" disabled={busy} onclick={() => share(true, firewall?.state === 'ask' ? firewall.id : undefined)}>{firewall.state === 'ask' ? 'Allow on this network' : 'Try again'}</button>
    {/if}
    {#if incoming}
      <p>Idle copies expire after three days. The limit is 20 GB or a quarter of free space, whichever is smaller.</p>
      <p>Sharing resumes when the app starts. {sharing.address ?? ''}</p>
      <div class="line">
        {#if sharing.code}<strong class="mono">{sharing.code} · {sharing.code_s} s</strong>{/if}
        <button class="btn sm" disabled={busy} onclick={() => run(async () => { sharing = await app.client.showSharingCode(); })}>Show a code</button>
      </div>
      {#each sharing.asks ?? [] as pair (pair.id)}
        <p>{pair.name} wants to use this computer. Check the number {pair.number}.</p>
        {#each [false, true] as allow}
          <button class="btn sm" disabled={busy} onclick={() => run(async () => { sharing = await app.client.answerPair(pair.id, allow); })}>{allow ? 'Allow' : 'Decline'}</button>
        {/each}
      {/each}
    {/if}
    {#if sharing.copies?.files}
      <p>{sharing.copies.about}</p>
      <button class="btn sm" disabled={busy} onclick={() => run(async () => { const cleared = await app.client.clearCopies(); sharing = cleared; message = cleared.cleared.said; })}>Clear copies</button>
    {/if}
    {#if sharing.error}<p role="alert">{sharing.error}</p>{/if}
  {/if}
  {#if message}<p role="status">{message}</p>{/if}
  {#if problem}<p role="alert">{problem}</p><button class="btn sm" onclick={load}>Try again</button>{/if}
</div>
{#if adding}
  <AddWorker setup ownAddress={address} onadded={paired} onclose={() => adding = false} />
{/if}

<style>
  .mesh { display: grid; gap: var(--s-3); margin-top: var(--s-5); padding: var(--s-6) var(--s-7); background: var(--c-surface); border-radius: var(--r-lg); }
  .line { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--s-3); min-height: var(--h-sm); }
  p { color: var(--c-muted); font-size: var(--fs-sm); }
  details { border-block-start: 1px solid var(--c-line); padding-block: var(--s-3); }
  summary { cursor: pointer; }
  .input { max-width: 100%; }
  [role="alert"] { color: var(--c-warning); }
</style>
