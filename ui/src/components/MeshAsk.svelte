<script lang="ts">
  // Asked once for each paired device: is it your own, and may it open the projects here (ADR 0027). Nothing is shared
  // until it is answered. The switch starts on for an own device and off for somebody else's.
  import { app } from '../lib/app.svelte';
  import type { MeshPair, Sharing } from '../lib/types';

  let { pair, onsaid, onlater }: { pair: MeshPair; onsaid?: (now: Sharing) => void; onlater?: () => void } = $props();
  const uid = $props.id();
  let own = $state<boolean | null>(null);
  let allow = $state(false);
  let busy = $state(false);
  function choose(mine: boolean) { own = mine; allow = mine; }
  async function save() {
    if (own === null || busy) return;
    busy = true;
    try {
      const now = await app.here.sayPair(pair.id, { own, allow });
      onsaid?.(now);
      await app.mesh.refresh(app.here);
      app.toast('ok', allow ? `${pair.name} may open the projects here` : `${pair.name} cannot open the projects here`);
    } catch (e) { app.error(e, 'Could not save that'); } finally { busy = false; }
  }
</script>

<section class="ask" aria-labelledby="{uid}-h" data-testid="mesh-ask">
  <h2 id="{uid}-h">Is {pair.name} your own device?</h2>
  <div class="seg who" role="group" aria-labelledby="{uid}-h">
    <button type="button" aria-pressed={own === true} onclick={() => choose(true)}>Yes, it is mine</button>
    <button type="button" aria-pressed={own === false} onclick={() => choose(false)}>No, somebody else’s</button>
  </div>
  {#if own !== null}
    <div class="opt">
      <span id="{uid}-l">{pair.name} may open the projects on this device</span>
      <button type="button" class="switch" role="switch" aria-checked={allow} aria-labelledby="{uid}-l" aria-describedby="{uid}-a" onclick={() => (allow = !allow)}></button>
    </div>
    <p id="{uid}-a">{allow ? 'It can see, play, change and run every project here, and add footage. It cannot delete anything or reach your settings, your accounts and your other files.' : 'It sees none of your projects.'}{own ? ' It joins your mesh: your own devices get to know each other by themselves, and your AI services work on projects opened from them. Any of your devices can add and remove devices for all of them.' : allow ? ' Your AI services stay off for it; local models work.' : ''}</p>
  {:else}
    <p>Devices of a mesh can open each other’s projects. Nothing is shared until you say so here.</p>
  {/if}
  <div class="acts">
    {#if own !== null}<button type="button" class="btn primary" disabled={busy} onclick={save}>Save</button>{/if}
    <button type="button" class="btn ghost" onclick={() => { app.mesh.later = [...app.mesh.later, pair.id]; onlater?.(); }}>Later</button>
    <span class="where">You can change this in Hardware.</span>
  </div>
</section>

<style>
  .ask { display: grid; justify-items: start; gap: var(--s-4); max-width: 640px; margin: 0 0 var(--s-6); padding: var(--s-5) var(--s-6); border: 1px solid var(--c-line-strong); border-radius: var(--r-md); background: var(--c-surface); }
  h2 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; overflow-wrap: anywhere; }
  p { margin: 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .opt { display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); width: 100%; min-height: var(--h-md, 32px); font-weight: 500; }
  .opt span { min-width: 0; overflow-wrap: anywhere; }
  .opt .switch { flex: none; }
  .acts { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); }
  .where { color: var(--c-muted); font-size: var(--fs-sm); }
  @media (pointer: coarse) { .who > button { min-height: var(--h-touch); } }
</style>
