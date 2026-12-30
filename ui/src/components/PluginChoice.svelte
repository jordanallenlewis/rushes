<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  // The server supplies only eligible choices. A download changes availability, never the storyboard.
  import { untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { amount } from '../lib/localModels';
  import { layerOrder } from '../lib/plugins';
  import { tools } from '../lib/tools.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { pluginName, type PluginChoice } from '../lib/storyboard';
  import InstallStatus from './InstallStatus.svelte';
  import PluginSample from './PluginSample.svelte';
  import PluginResult from './PluginResult.svelte';

  let { b, id, readOnly, onundo }: {
    b: BoardSession; id: string; readOnly: boolean; onundo?: (op: string) => void;
  } = $props();
  const key = $derived(`beats/${id}/plugin`);
  const offer = $derived(b.answer?.plugins?.[id]);
  const result = $derived(b.answer?.plugin_results?.[id]);
  const owner = $derived(b.answer?.plugin_owner === true);
  const taste = $derived(b.answer?.plugin_taste);
  const choice = $derived(b.entries[key] as PluginChoice | undefined);
  const accepted = $derived(choice?.decision === 'use' && choice.id === offer?.id && offer?.accepted !== false);
  // Reset in Plugins restores future suggestions, including a fresh look at this video.
  const refused = $derived(choice && choice.decision !== 'use' &&
    !(offer && b.settled && (choice.id !== offer.id || choice.decision === 'always')) ? choice.decision : null);
  const activeOp = $derived([...b.operations].reverse().find(r => !b.state.undone.includes(r.op) && 'set' in r && r.set.some(c => c.entry === key))?.op);
  const mayChoose = $derived(owner && !readOnly);
  const editable = $derived(mayChoose && !b.busy && b.settled);
  const camera = $derived(offer ? b.poster(id) : null);
  const subject = $derived(offer?.params.title ? `“${offer.params.title}”` : offer?.template === 'orbit/clean' ? '3D orbit' : 'Three layers in 3D');
  const scopes = {
    scene: ['Just this scene', 'Hide this suggestion for this part.'],
    video: ['For this video', 'Hide this plugin throughout this video.'],
    always: ['Always', 'Hide this plugin here and in future videos. Reset it in Plugins.'],
  } as const;
  const ids = Object.keys(scopes) as (keyof typeof scopes)[];
  let choosing = $state(false);
  let allowing = $state(false);
  let fallback = $state(false);
  let broken = $state(false);
  let retry = $state(0);
  let loaded = $state(false);
  const preview = $derived(owner && offer && !result && accepted && offer.ready && (offer.accepted || b.settled)
    ? b.client.pluginPreview(b.take, b.profile, id, [offer.version, offer.files_sha256, choice?.offer_sha256, b.answer?.rev, retry].join('-'))
    : '');
  $effect(() => { void preview; broken = loaded = false; });
  let seen = tools.revision;
  $effect(() => {
    if (seen !== tools.revision) {
      seen = tools.revision;
      untrack(() => { if (tools.plugin && !tools.failed) void b.again(); });
    }
  });

  function decide(decision: PluginChoice['decision']) {
    if (!editable || !offer || (decision === 'use' && !offer.ready)) return;
    choosing = false;
    const pick: PluginChoice = { id: offer.id, decision, fallback: decision === 'use' && fallback ? 'recording' : 'stop' };
    fallback = false;
    const say = decision === 'use' ? `Use ${offer.name} for this part` : `Keep the recording instead of ${offer.name}. ${scopes[decision][0]}`;
    b.edit(say, { [key]: pick });
  }

  async function allow() {
    if (!editable || allowing || !accepted || !offer?.ready || !taste || taste.allow.includes(offer.id)) return;
    allowing = true;
    try {
      const { id, name } = offer;
      await b.client.allowPlugin(id, b.profile);
      await b.again();
      app.toast('ok', `${name} is allowed in this taste.`);
    } catch (e) { app.error(e, 'Could not change this taste'); }
    finally { allowing = false; }
  }
</script>

{#if result && !result.used}
  <section aria-label="Stopped drawing">
    <p role="status"><strong>The edit stopped.</strong> {result.why}</p>
    <p>You can retry the edit or keep the recording for this part.</p>
  </section>
{:else if result}
  <section aria-label="Plugin in the finished video">
    <PluginResult {result} />
  </section>
{/if}
{#if refused && choice}
  <section aria-label="Plugin choice">
    <p>Keeping the recording. You hid <strong><ProductLogo id={choice.id} size={18} inline />{pluginName(choice.id)}</strong> for {refused === 'scene' ? 'this scene' : refused === 'video' ? 'this video' : 'this video and future videos'}.</p>
    {#if activeOp && mayChoose}<button class="btn sm" disabled={!editable} onclick={() => onundo ? onundo(activeOp!) : b.undo(activeOp)}>Undo this choice</button>{/if}
  </section>
{:else if offer && (!result?.used || !accepted || !offer.ready) && (accepted || offer.ready || offer.installable)}
  <section aria-label="{offer.name} for this part">
    <p class="offer"><strong><ProductLogo id={offer.id} size={18} inline label={offer.name} /></strong> <span>{offer.version}{offer.licence ? ` · ${offer.licence}` : ''} · This computer · No estimate yet</span></p>
    <p>{offer.reason}</p>
    {#if offer.params.order && offer.params.order !== '123'}<p>{layerOrder(offer.params.order)}</p>{/if}
    <div class="stills">
      {#if camera}
        <figure><img src={camera.src} style:filter={camera.filter} alt="This part of the recording" /><figcaption>Recording</figcaption></figure>
      {/if}
      {#if !accepted}
        <figure>
          {#key offer.id}<PluginSample plugin={offer} />{/key}
          <figcaption>{offer.description ?? 'Example'}</figcaption>
        </figure>
      {:else if preview}
        <figure>
          {#if broken}
            <p role="status">The preview did not load.</p>
            <button class="btn sm" onclick={() => retry++}>Retry</button>
          {:else}
            <div class="composite">
              {#if camera}<img src={camera.src} style:filter={camera.filter} alt="" />{/if}
              <img src={preview} alt="{offer.name} drawing of {subject}" onload={() => loaded = true} onerror={() => broken = true} />
            </div>
            <figcaption>{loaded ? subject : 'Drawing…'}</figcaption>
          {/if}
        </figure>
      {/if}
    </div>
    {#if accepted}
      <p>{offer.ready ? 'Selected for this part.' : 'This plugin is missing.'} {choice?.fallback === 'recording' ? 'If drawing fails, keep the recording.' : 'If drawing fails, stop the edit.'}</p>
    {:else}
      {#if offer.alternative !== 'Keep the recording.' || !mayChoose}<p>{offer.alternative}</p>{/if}
    {/if}
    {#if !owner}
      <p>Choose and preview plugins on the computer running Rushes.</p>
    {:else if mayChoose}
      {#if offer.installable && !offer.ready}
        <button class="btn" disabled={tools.busy || !editable} onclick={() => tools.installPlugin(offer.id)}>
          Install here{offer.download_bytes ? ` · ${amount(offer.download_bytes)}` : ''}
        </button>
      {/if}
      {#if !accepted && offer.ready}
        <label><input type="checkbox" bind:checked={fallback} disabled={!editable} /> Keep the recording if drawing fails</label>
      {/if}
      <div class="actions">
        {#if !accepted && offer.ready}<button class="btn" disabled={!editable} onclick={() => decide('use')}>Use {offer.name}</button>{/if}
        <button class="btn" disabled={!editable} onclick={() => decide('scene')}>Keep the recording</button>
      </div>
      {#if accepted && offer.ready && taste && !taste.allow.includes(offer.id)}
        <p class="taste">Allow {offer.name} for other videos that use this taste. You still choose where to use it.</p>
        <button class="btn ghost sm" disabled={!editable || allowing} onclick={allow}>Allow in this taste</button>
      {/if}
      {#if !accepted}
        <button class="btn ghost sm" aria-expanded={choosing} disabled={!editable} onclick={() => choosing = !choosing}>Don’t suggest {offer.name} again…</button>
        {#if choosing}
          <div class="scopes" role="group" aria-label="Hide suggestions for {offer.name}">
            {#each ids as scope (scope)}
              <button class="btn" disabled={!editable} onclick={() => decide(scope)}>
                {scopes[scope][0]}<small>{scopes[scope][1]}</small>
              </button>
            {/each}
          </div>
        {/if}
      {/if}
    {/if}
  </section>
{/if}
{#if offer && mayChoose && !refused}
  <InstallStatus {owner} forPlugin={offer.id} />
{/if}

<style>
  section { display: flex; flex-direction: column; gap: var(--s-3); align-items: flex-start; min-width: 0; padding-block: var(--s-4); border-block: 1px solid var(--c-line); font-size: var(--fs-md); line-height: var(--lh-md); overflow-wrap: anywhere; }
  span, small, figcaption, .taste { color: var(--c-muted); font-size: var(--fs-sm); font-weight: 400; line-height: var(--lh-sm); }
  strong { white-space: nowrap; }
  .offer { display: grid; gap: var(--s-1); }
  .stills { display: flex; gap: var(--s-3); width: 100%; }
  .stills:empty { display: none; }
  figure { flex: 1; min-width: 0; margin: 0; }
  img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: contain; border-radius: var(--r-sm); background: var(--c-raised); }
  .composite { display: grid; }
  .composite img { grid-area: 1 / 1; min-width: 0; }
  .composite img + img { background: transparent; z-index: 1; }
  figcaption { margin-top: var(--s-1); }
  label, .actions { display: flex; align-items: center; gap: var(--s-2); }
  .actions { flex-wrap: wrap; }
  .scopes { display: grid; gap: var(--s-2); width: 100%; }
  .btn { max-width: 100%; white-space: normal; height: auto; min-height: var(--h-sm); padding-block: var(--s-2); }
  .scopes .btn { display: grid; justify-content: start; gap: var(--s-1); text-align: left; padding-block: var(--s-3); }
  @media (pointer: coarse) { .btn, label { min-height: var(--h-touch); } }
</style>
