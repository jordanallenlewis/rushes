<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  import { app } from '../lib/app.svelte';
  import { amount } from '../lib/localModels';
  import { tools } from '../lib/tools.svelte';
  import { updates } from '../lib/updates.svelte';
  import type { Plugin } from '../lib/types';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import Icon from './Icon.svelte';
  import InstallStatus from './InstallStatus.svelte';
  import PluginPlayback, { Playback } from './PluginPlayback.svelte';
  import PluginSample from './PluginSample.svelte';

  type Inventory = Awaited<ReturnType<typeof app.client.plugins>>;
  const systems: Record<string, string> = {
    'linux-x64': 'Linux x64', 'win-x64': 'Windows x64', 'darwin-arm64': 'Mac with Apple silicon',
  };
  const playback = new Playback();
  let { onupdates, oninventory }: { onupdates?: () => void; oninventory?: (data: Inventory) => void } = $props();
  let inventory = $state.raw<Inventory>();
  let failed = $state(false);
  let changing = $state(false);
  let removing = $state.raw<Plugin>();
  let request = 0;
  const busy = $derived(changing || tools.busy);

  // A job may finish in Setup or on a storyboard while this page is reading the previous inventory.
  async function load() {
    const mine = ++request;
    failed = false;
    try {
      const data = await app.client.plugins();
      if (mine === request) {
        inventory = data;
        oninventory?.(data);
      }
    } catch { if (mine === request) failed = true; }
  }
  $effect(() => { void tools.revision; void load(); });
  $effect(() => {
    if (busy || failed || !inventory?.plugins.some(p => p.busy)) return;
    const timer = setTimeout(load, 5000);
    return () => clearTimeout(timer);
  });

  async function change(p: Plugin, action: 'remove' | 'keep' | 'disconnect' | 'reset') {
    removing = undefined;
    changing = true;
    try {
      await app.client.changePlugin(p.id, action);
      await load();
      app.toast('ok', action === 'reset' ? `Rushes can suggest ${p.name} in future videos.` : action === 'remove' ? `${p.name} removed.` : action === 'disconnect' ? 'Your copy is disconnected. Its files are still here.' : 'Your copy is connected.');
    } catch (e) { app.error(e, `Could not change ${p.name}`); }
    finally { changing = false; }
  }

  function impact(p: Plugin) {
    const kept = p.projects.length ? `Approved choices in ${p.projects.join(', ')} will need this plugin again.` : 'No projects use this copy.';
    return `Removing the Rushes copy frees ${amount(p.installed_bytes)}. ${kept} Shared files stay here, including ${p.shared.join(', ')}.`;
  }
</script>

<div class="lede">
  <span>Plugins give Rushes more ways to draw a scene. You can finish a video without them.</span>
  {#if inventory?.plugins.some(p => p.sample)}<PluginPlayback {playback} />{/if}
</div>
{#if failed}
  <p role="alert">Rushes could not check the plugins on this computer.</p>
  <button class="btn" onclick={load}>Try again</button>
{:else if !inventory}
  <p role="status">Checking plugins on this computer…</p>
{:else}
  {#if !inventory.owner}<p class="muted">Only the owner can change plugins on this computer.</p>{/if}
  <InstallStatus owner={inventory.owner} />
  {#each inventory.plugins as p (p.id)}
    {@const update = updates.offers.find(o => o.id === p.id)}
    <section aria-label={p.name} data-plugin={p.id}>
      <div class="sample">
        {#if p.sample}
          <PluginSample plugin={p} group={playback} />
          {#if p.sample_version && p.sample_version !== p.version}
            <p class="muted">Example made with {p.name} {p.sample_version}.</p>
          {/if}
        {:else}
          <p class="muted">Example unavailable</p>
        {/if}
      </div>
      <div class="info">
        <header>
          <h3><ProductLogo id={p.id} size={24} label={p.name} /></h3>
          <span class="muted">{p.version}</span>
          {#if p.ready}<span class="ready"><Icon name="check" size={14} />Ready</span>{/if}
        </header>
        <p>{p.description}</p>
        <p class="muted">On this computer · {p.licence} · No fee</p>
        {#if p.installed_bytes || p.installable}
          <p class="muted">
            {#if p.installable && p.download_bytes}About {amount(p.download_bytes)} to download · {/if}
            {p.installed_bytes ? `${amount(p.installed_bytes)} installed` : `About ${amount(p.installed_estimate_bytes)} after installation`}
          </p>
        {/if}
        {#if p.reason}<p>{p.reason}</p>{/if}
        {#if p.personal}
          <p class="muted">{p.disconnected ? 'Your copy is disconnected.' : 'Your copy stays in its own folder.'} The storyboard only suggests verified copies.</p>
        {/if}
        {#if p.busy}<p class="muted">Wait for the current job to finish before changing this plugin.</p>{/if}
        {#if inventory.owner}
          {#if p.hidden}
            <p>Suggestions are off for future videos.</p>
            <button class="btn" disabled={changing} onclick={() => change(p, 'reset')}>Suggest {p.name} again</button>
          {/if}
          <div class="actions">
            {#if update || (p.state === 'update' && p.installed_version !== p.version)}
              {#if onupdates}<button class="btn" onclick={onupdates}>Review update</button>
              {:else}<a class="btn" href="#/settings/updates"><Icon name="download" size={14} />Update{update?.version ? ` to ${update.version}` : ''}</a>{/if}
            {:else if p.installable}
              <button class="btn" disabled={busy || p.busy} onclick={() => tools.installPlugin(p.id)}>
                <Icon name="download" size={14} />
                {p.state === 'unverified' ? 'Install a verified copy' : p.state === 'update' ? 'Reinstall' : 'Install'}
              </button>
            {/if}
            {#if p.personal}
              {#if !p.kept || p.disconnected}<button class="btn" disabled={busy || p.busy} onclick={() => change(p, 'keep')}>{p.disconnected ? 'Reconnect my copy' : 'Keep my copy'}</button>{/if}
              {#if !p.disconnected}<button class="btn ghost" disabled={busy || p.busy} onclick={() => change(p, 'disconnect')}>Disconnect my copy</button>{/if}
            {/if}
            {#if p.managed}<button class="btn" disabled={busy || p.busy} onclick={() => removing = p}>Remove</button>{/if}
          </div>
        {/if}
        <details>
          <summary>Requirements and licence</summary>
          <p>{p.systems.map(s => systems[s] ?? s).join(', ')} · {p.mem_gb} GB of memory · {amount(p.temp_bytes)} of temporary space</p>
          <p>{p.backends?.includes('gpu') ? 'This plugin can use a tested graphics card.' : 'This plugin runs on the processor without a graphics card.'}</p>
          <p>Uses {p.dependencies.join(', ')}.</p>
          {#if p.installed_version}<p>Installed version {p.installed_version}</p>{/if}
          <p>{p.terms}</p>
        </details>
      </div>
    </section>
  {/each}
{/if}

{#if removing}
  <ConfirmDialog title="Remove {removing.name}?" message={impact(removing)} confirmLabel="Remove plugin" cancelLabel="Keep it" destructive
    onconfirm={() => change(removing!, 'remove')} oncancel={() => removing = undefined} />
{/if}

<style>
  .lede { display: flex; align-items: center; gap: var(--s-3); margin: calc(-1 * var(--s-3)) 0 var(--s-3); color: var(--c-muted); text-wrap: pretty; }
  section { display: grid; grid-template-columns: 224px minmax(0, 1fr); gap: var(--s-6); padding-block: var(--s-6); }
  section + section { border-top: 1px solid var(--c-line); }
  .lede :global(button) { flex: none; }
  .sample { align-self: start; overflow: hidden; border-radius: var(--r-md); }
  .info { min-width: 0; overflow-wrap: anywhere; }
  header, .actions, .ready { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); }
  h3 { display: flex; align-items: center; gap: var(--s-3); white-space: nowrap; font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .ready { margin-left: auto; gap: var(--s-1); color: var(--c-success); }
  .muted, details { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  p, details { margin-top: var(--s-2); }
  .muted + .muted { margin-top: var(--s-1); }
  .actions:not(:empty) { margin-top: var(--s-4); }
  summary { width: fit-content; cursor: pointer; padding-block: var(--s-2); }
  summary:hover { color: var(--c-text); }
  @media (max-width: 1000px) { section { grid-template-columns: minmax(0, 1fr); gap: var(--s-3); } }
  @media (max-width: 600px) { .actions .btn { min-height: var(--h-touch); } }
</style>
