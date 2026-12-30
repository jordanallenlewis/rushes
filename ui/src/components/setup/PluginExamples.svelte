<script lang="ts">
  import { amount } from '../../lib/localModels';
  import { pluginSystems } from '../../lib/plugins';
  import type { PluginPlan } from '../../lib/setupPlugins';
  import PluginPlayback, { Playback } from '../PluginPlayback.svelte';
  import PluginSample from '../PluginSample.svelte';
  import ProductLogo from '../ProductLogo.svelte';

  const playback = new Playback();
  let { plan, onchange, disabled, summary = false }: {
    plan: PluginPlan; onchange: (ids: string[]) => void; disabled: boolean; summary?: boolean;
  } = $props();
  const uid = $props.id();
</script>

<div class:summary class="plugins" role="group" aria-label="Plugins for new projects">
  {#if summary}
    <div class="subtitle"><strong>Plugins for new projects</strong>
      <span>{plan.bytes ? amount(plan.bytes) : plan.ids.length ? 'Installed' : 'None selected'}</span>
    </div>
  {/if}
  <div class="examples">
  {#each plan.rows as { plugin: p, checked, blocked } (p.id)}
    <article data-plugin={p.id} class:checked>
      {#if !summary && p.sample}
        <PluginSample plugin={p} group={playback} />
      {/if}
      <label class="options">
        <span class="label-row">
          <input type="checkbox" aria-label={p.name} disabled={!!blocked || disabled} {checked}
            aria-describedby={summary ? undefined : uid + p.id}
            onchange={e => onchange(e.currentTarget.checked ? [...plan.ids, p.id] : plan.ids.filter(id => id !== p.id))} />
          {#if summary}
            <ProductLogo id={p.id} size={16} />
            <strong>{p.name}</strong>
          {:else}
            <strong><ProductLogo id={p.id} label={p.name} /></strong>
          {/if}
          {#if !summary}<span class="size">{p.ready ? 'Installed' : p.installable ? amount(p.download_bytes) : 'Unavailable'}</span>{/if}
        </span>
        {#if !summary}
          <span class="description" id={uid + p.id}>{p.description}</span>
          {#if p.systems?.length && p.id !== 'graphics/bloodshot'}
            <span class="terms">{pluginSystems(p)}</span>
          {/if}
          <span class="terms">{p.licence} · No fee</span>
          {#if blocked}<span class="reason">{blocked}</span>
          {:else if p.personal && !p.ready}<span class="reason">Install a verified copy alongside your own.</span>{/if}
          {#if p.sample && p.sample_version && p.sample_version !== p.version}
            <span class="version">Example made with {p.name} {p.sample_version}.</span>
          {/if}
        {/if}
      </label>
    </article>
  {:else}
    <p role="status">Rushes couldn’t check plugins. You can edit with the built-in tools.</p>
  {/each}
  </div>
  {#if !summary}
    <div class="total">
      <p role="status">
        <strong>{plan.ids.length === 0 ? 'Built-in tools only' : plan.ids.length === 1 ? '1 plugin selected' : plan.ids.length + ' plugins selected'}</strong>
        <span>{plan.bytes ? amount(plan.bytes) + ' to download' : 'No download needed'}</span>
      </p>
      {#if plan.rows.some(row => row.plugin.sample)}<PluginPlayback {playback} />{/if}
    </div>
  {/if}
</div>

<style>
  .examples { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-6); }
  .examples > p { grid-column: 1 / -1; }
  article { overflow: hidden; display: flex; flex-direction: column; border-radius: var(--r-lg); border: 1px solid var(--c-line); background: var(--c-surface); }
  article.checked { border-color: var(--c-line-strong); }
  article:focus-within { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .options { display: flex; flex-direction: column; flex: 1; gap: var(--s-4); padding: var(--s-6); color: var(--c-muted); line-height: 1.45; }
  .description { flex: 1; text-wrap: pretty; }
  .options:has(input:enabled) { cursor: pointer; }
  .options:has(input:enabled):hover { background: var(--c-hover); }
  .label-row { display: flex; align-items: center; gap: var(--s-4); min-height: 30px; white-space: nowrap; }
  input { margin: 0; width: 18px; height: 18px; flex: none; accent-color: var(--c-accent); cursor: inherit; }
  strong { color: var(--c-text); }
  .label-row strong { display: flex; align-items: center; gap: inherit; margin-right: auto; font-size: var(--fs-xl); }
  .size, .version, .terms, .reason { font-size: var(--fs-sm); }
  .reason { color: var(--c-text); }
  .total, .total p { display: flex; justify-content: center; align-items: center; gap: var(--s-6); color: var(--c-muted); }
  .total { margin-top: var(--s-7); flex-wrap: wrap; }
  .summary { margin-top: var(--s-6); font-size: var(--fs-sm); container-type: inline-size; }
  .subtitle { display: flex; justify-content: space-between; align-items: center; color: var(--c-muted); }
  .summary .examples { display: flex; justify-content: space-between; gap: var(--s-2); }
  .summary article { background: transparent; border: none; overflow: visible; }
  .summary .options { padding: 0; justify-content: center; min-height: var(--h-md); border-radius: var(--r-sm); }
  .summary .label-row { gap: var(--s-2); }
  .summary .label-row strong { font-size: inherit; font-weight: 500; }
  .summary input { width: 15px; height: 15px; }
  .summary input:disabled ~ strong { color: var(--c-muted); }
  @container (max-width: 380px) {
    .summary .label-row { display: grid; grid-template: 16px auto / auto auto; justify-items: center; font-size: var(--fs-micro); padding-block: var(--s-3); }
    .summary .label-row :global(img) { grid-area: 1 / 1 / 2 / 3; }
    .summary .label-row :is(input, strong) { grid-row: 2; }
  }
  @container (max-width: 276px) {
    .summary .examples { flex-direction: column; align-items: flex-start; }
    .summary .label-row { display: flex; }
  }
  @media (max-width: 985px) {
    .plugins:not(.summary) { display: flex; flex-direction: column; }
    .plugins:not(.summary) .examples { grid-template-columns: minmax(0, 1fr); max-width: 460px; margin-inline: auto; }
    .total { order: -1; gap: var(--s-2) var(--s-5); margin: 0 0 var(--s-6); font-size: var(--fs-sm); }
  }
</style>
