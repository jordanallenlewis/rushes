<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { amount } from '../../lib/localModels';
  import { playInView } from '../../lib/playInView';
  import type { PluginPlan } from '../../lib/setupPlugins';
  import Icon from '../Icon.svelte';
  import ProductLogo from '../ProductLogo.svelte';

  let { plan, onchange, disabled, summary = false }: {
    plan: PluginPlan; onchange: (ids: string[]) => void; disabled: boolean; summary?: boolean;
  } = $props();
  let playing = $state<Record<string, boolean>>({});
  let requested = $state<Record<string, boolean | undefined>>({});
  let failed = $state<Record<string, boolean>>({});
  const uid = $props.id();
</script>

{#if !summary}
<!-- The reviewed clips use the same landscape for before/after comparisons in Settings.
     In setup, key out the purple sky and hills to show the actual lettering and lit rings
     on their own. Keep the timed words in the full HyperFrames scene. -->
<svg width="0" height="0" aria-hidden="true">
  <filter id="setup-lettering" color-interpolation-filters="sRGB">
    <feColorMatrix values="1 0 0 0 0
                           0 1 0 0 0
                           0 0 1 0 0
                           0 3 0 0 -1.6" />
  </filter>
  <filter id="setup-rings" color-interpolation-filters="sRGB">
    <feColorMatrix values="1 0 0 0 0
                           0 1 0 0 0
                           0 0 1 0 0
                          -14 34 -12.5 0 -0.35" />
  </filter>
</svg>
{/if}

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
        <div class="picture">
          <div class="clip">
            {#if failed[p.id]}
              <img src={app.client.pluginSample(p.id, 'webp')} alt={p.description} />
            {:else}
              <video muted loop playsinline preload="none" use:playInView={requested[p.id]}
                src={app.client.pluginSample(p.id, 'webm')} poster={app.client.pluginSample(p.id, 'webp')}
                aria-label={p.description} onplaying={() => playing[p.id] = true} onpause={() => playing[p.id] = false}
                onerror={() => failed[p.id] = true}></video>
            {/if}
          </div>
          {#if !failed[p.id]}
            <button class="toggle" aria-label="{playing[p.id] ? 'Pause' : 'Play'} the {p.name} example"
              onclick={() => requested[p.id] = !playing[p.id]}>
              <Icon name={playing[p.id] ? 'pause' : 'play'} size={15} />
            </button>
          {/if}
        </div>
      {/if}
      <label class="options">
        <span class="label-row">
          <input type="checkbox" aria-label={p.name} disabled={!!blocked || disabled} {checked}
            aria-describedby={summary ? undefined : uid + p.id}
            onchange={e => onchange(e.currentTarget.checked ? [...plan.ids, p.id] : plan.ids.filter(id => id !== p.id))} />
          <ProductLogo id={p.id} size={summary ? 16 : 20} />
          <strong>{p.name}</strong>
          {#if !summary}<span class="size">{p.ready ? 'Installed' : p.installable ? amount(p.download_bytes) : 'Unavailable'}</span>{/if}
        </span>
        {#if !summary}
          <span class="description" id={uid + p.id}>{p.description}</span>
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
    <p class="total" role="status">
      <strong>{plan.ids.length === 0 ? 'Built-in tools only' : plan.ids.length === 1 ? '1 plugin selected' : plan.ids.length + ' plugins selected'}</strong>
      <span>{plan.bytes ? amount(plan.bytes) + ' to download' : 'No download needed'}</span>
    </p>
  {/if}
</div>

<style>
  svg { position: absolute; }
  .examples { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-6); }
  .examples > p { grid-column: 1 / -1; }
  article { overflow: hidden; display: flex; flex-direction: column; border-radius: var(--r-lg); border: 1px solid var(--c-line); background: var(--c-surface); }
  article.checked { border-color: var(--c-line-strong); }
  article:focus-within { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .picture { position: relative; aspect-ratio: 16 / 9; overflow: hidden; }
  .clip, img, video { display: block; width: 100%; height: 100%; outline: none; }
  [data-plugin="graphics/cinetic"] .picture {
    background: linear-gradient(125deg, color-mix(in oklch, var(--c-here) 32%, var(--c-surface)), var(--c-bg));
  }
  [data-plugin="graphics/cinetic"] :is(img, video) {
    filter: url('#setup-lettering');
    clip-path: inset(31% 0 23%);
  }
  [data-plugin="graphics/bloodshot"] .picture {
    background: radial-gradient(ellipse at 45% 30%, var(--c-text), color-mix(in oklch, var(--c-you) 28%, var(--c-line-strong)));
  }
  [data-plugin="graphics/bloodshot"] .clip { filter: drop-shadow(0 8px 10px var(--c-smoke)); }
  [data-plugin="graphics/bloodshot"] :is(img, video) {
    filter: url('#setup-rings');
    clip-path: polygon(10% 0, 70% 0, 70% 30%, 85% 47%, 85% 100%, 10% 100%);
  }
  .toggle {
    position: absolute; bottom: var(--s-4); left: var(--s-4); display: grid; place-items: center;
    width: var(--h-md); height: var(--h-md); color: var(--c-on-media); background: var(--c-media-scrim); border: 0; border-radius: 50%;
  }
  .toggle:hover { background: var(--c-bg); }
  .options { display: flex; flex-direction: column; flex: 1; gap: var(--s-4); padding: var(--s-6); color: var(--c-muted); line-height: 1.45; }
  .description { flex: 1; text-wrap: pretty; }
  .options:has(input:enabled) { cursor: pointer; }
  .options:has(input:enabled):hover { background: var(--c-hover); }
  .label-row { display: flex; align-items: center; gap: var(--s-4); white-space: nowrap; }
  input { margin: 0; width: 18px; height: 18px; flex: none; accent-color: var(--c-accent); cursor: inherit; }
  strong { color: var(--c-text); }
  .label-row strong { margin-right: auto; font-size: var(--fs-xl); }
  .size, .version, .terms, .reason { font-size: var(--fs-sm); }
  .reason { color: var(--c-text); }
  .total { display: flex; justify-content: center; align-items: center; gap: var(--s-6); color: var(--c-muted); margin-top: var(--s-8); }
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
    .summary .label-row { display: grid; grid-template-columns: auto auto; justify-items: center; font-size: var(--fs-micro); padding-block: var(--s-3); }
    .summary .label-row :global(img) { grid-area: 1 / 1 / 2 / 3; }
  }
  @container (max-width: 276px) {
    .summary .examples { flex-direction: column; align-items: flex-start; }
    .summary .label-row { display: flex; }
  }
  @media (max-width: 985px) {
    .plugins:not(.summary) { display: flex; flex-direction: column; }
    .plugins:not(.summary) .examples { grid-template-columns: minmax(0, 1fr); max-width: 460px; margin-inline: auto; }
    .toggle { height: var(--h-touch); width: var(--h-touch); }
    .total { order: -1; gap: var(--s-5); margin: 0 0 var(--s-6); font-size: var(--fs-sm); }
  }
</style>
