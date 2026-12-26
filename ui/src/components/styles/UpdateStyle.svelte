<script lang="ts">
  // One of your profiles that builds on this style: which version it has, what a newer one changes, and the way back.
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { codeOf, sayChanges, sayLabel, trouble } from '../../lib/styleWords';
  import type { StyleUpdate } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import ChangeRows from './ChangeRows.svelte';
  let { profile, version, newest, offline = false, onchanged }: { profile: string; version: number; newest: number; offline?: boolean; onchanged: () => Promise<void> } = $props();
  let plan = $state.raw<StyleUpdate | null>(null); let busy = $state(false); let said = $state(''); let bad = $state('');
  const back = $derived(hub.state?.back?.[profile]);
  const own = $derived(Object.keys(plan?.yours ?? {}));
  // what of yours stays is said below, not among what changes
  const news = $derived(sayChanges((plan?.changes ?? []).filter((c) => !c.yours_wins)));
  async function act(what: () => Promise<void>) { busy = true; bad = ''; try { await what(); } catch (e) { const t = trouble(e); bad = `${t.title}. ${t.text}`; } finally { busy = false; } }
  let box = $state<HTMLElement>(); let since = $state(0);
  const look = () => act(async () => { since = 0; plan = await app.client.styleUpdate(profile); requestAnimationFrame(() => box?.scrollIntoView({ block: 'nearest' })); });
  $effect(() => { if (hub.showUpdate === profile && newest > version && !offline) { hub.showUpdate = ''; void look(); } });
  /** Exactly the version whose changes are shown. When there is another one since, nothing is changed: its changes are shown, and somebody is asked again. */
  const update = () => act(async () => {
    const seen = plan?.to; if (!seen) return;
    try { const d = await app.client.styleUpdate(profile, seen); plan = null; since = 0; await onchanged(); said = d.to ? `Updated to version ${d.to}.` : `It has version ${seen} already.`; } catch (e) {
      if (codeOf(e) !== 'changed') throw e;
      const now = await app.client.styleUpdate(profile); plan = now.to ? now : null; since = now.to ?? 0; await onchanged();
      if (!now.to) said = 'Nothing was changed: the newer version was taken back.';
    }
  });
  const undo = () => act(async () => { const d = await app.client.styleBack(profile); await onchanged(); said = `Back to version ${d.version}. Your own changes stayed.`; });
</script>

<section class="have" bind:this={box} data-testid="style-yours" aria-label="Your copy: {profile}">
  <p><Icon name="check" size={14} /><span>You have it as <a href="#/profiles/{encodeURIComponent(profile)}">{profile}</a>, version {version}.</span></p>
  <div role="status">{#if said}<p>{said}</p>{/if}{#if since && plan}<p>Version {since} came out meanwhile, so nothing was changed. These are its changes.</p>{/if}{#if bad}<p class="bad">{bad}</p>{/if}</div>
  {#if plan?.changes}
    <h3>What version {plan.to} changes</h3>
    {#if news.length}<ChangeRows rows={news} first={4} />{:else}<p class="quiet">Nothing you would see in your videos.</p>{/if}
    <p class="quiet">{own.length ? `Your own changes stay: ${own.map((k) => sayLabel(k, plan?.changes?.find((c) => c.key === k)?.label ?? k)).join(', ')}.` : 'You changed nothing yourself.'} You can go back with one click.</p>
    <div class="row"><button class="btn lg" disabled={busy} onclick={update}>{busy ? 'Updating…' : `Update ${profile}`}</button><button class="btn ghost" onclick={() => (plan = null)}>Not now</button></div>
  {:else if newest > version && !offline}
    <div class="row"><button class="btn" disabled={busy} onclick={look}>Version {newest} is out: see what changes</button></div>
  {/if}
  {#if back && !plan}<div class="row"><button class="btn" disabled={busy} onclick={undo}><Icon name="undo" size={14} />Back to version {back}</button></div>{/if}
</section>

<style>
  .have { display: grid; gap: var(--s-4); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); overflow-wrap: anywhere; }
  .have > p:first-child { display: flex; align-items: start; gap: var(--s-3); }
  .have > p:first-child :global(svg) { margin-top: 2px; }
  .have > [role='status']:empty { display: none; }
  h3 { font-size: var(--fs-md); }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); }
  .row { display: flex; flex-wrap: wrap; gap: var(--s-4); }
</style>
