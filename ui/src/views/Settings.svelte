<script lang="ts">
  // One page for what the first run asked, the hardware and the AI service, and for light or dark. A change is saved at once.
  import { tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { Hardware, HardwareChoice as Choice } from '../lib/types';
  import { choiceBody, currentChoice, holderText } from '../lib/setup';
  import AiChoice from '../components/AiChoice.svelte';
  import Toolbar from '../components/Toolbar.svelte';
  import Appearance from '../components/Appearance.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import HardwareChoice from '../components/HardwareChoice.svelte';
  import Icon from '../components/Icon.svelte';

  let hw = $state<Hardware | null>(null); let choice = $state<Choice>({ gpu: true, worker: false, reserve: 'run' });
  let failed = $state(false); let said = $state(''); let busy = $state(false); let started = false; let saving = false; let again = false;
  $effect(() => { document.title = `${app.caps.setup ? 'Settings' : 'AI services'} · Rushes`; });
  $effect(() => { if (app.caps.setup && !started) { started = true; void load(); } }); // capabilities arrive after the page
  // #/ai goes to the AI part, once what is above and in it has its height
  let ai = $state<string | null>(null); let jumped = location.hash !== '#/ai';
  $effect(() => { if (!jumped && ai && (hw || failed || !app.caps.setup)) { jumped = true; void tick().then(() => document.getElementById('ai')?.scrollIntoView()); } });

  async function load() {
    try { hw = await app.client.hardware(); choice = currentChoice(hw); failed = false; } catch (e) { failed = true; app.error(e, 'Could not look at this computer’s hardware'); }
  }
  /** The controls stay enabled, so the keyboard focus stays where it is; a change made meanwhile is saved after. */
  async function save() {
    if (!hw) return;
    if (saving) { again = true; return; }
    saving = true; said = '';
    do {
      again = false;
      try { hw = await app.client.chooseHardware(choiceBody(hw, choice)); said = 'Saved. It applies to the next run.'; } catch (e) { said = ''; app.error(e, 'Could not save the hardware choice'); }
    } while (again);
    saving = false; choice = currentChoice(hw);
  }
  async function release() {
    busy = true; said = '';
    try {
      const r = await app.client.releaseHardware();
      said = r.kept.length ? `Still reserved until it ends: ${r.kept.map(holderText).join(', ')}.` : 'Released. Nothing was stopped.';
      await load();
    } catch (e) { app.error(e, 'Could not release the GPU'); } finally { busy = false; }
  }
  const reserved = $derived(!hw ? '' : hw.reserved.run ? `The GPU is reserved now by ${holderText(hw.reserved.run)}.` : hw.reserved.studio ? 'The GPU is reserved now for the open studio.' : '');
</script>

<Toolbar crumbs={[{ label: app.caps.setup ? 'Settings' : 'AI services' }]} />
<main class="settings">
  <div class="intro">
    <div><h1>{app.caps.setup ? 'Settings' : 'AI services'}</h1><p class="dim">{app.caps.setup ? 'What Rushes uses on this computer, for every project.' : 'Rushes works without AI. A service you turn on gets only what its row says.'}</p></div>
    {#if app.caps.setup}<a class="btn ghost again" href="#/setup">Run the setup again</a>{/if}
  </div>
  <section aria-labelledby="appearance-title">
    <h2 id="appearance-title">Appearance</h2>
    <Appearance />
  </section>
  {#if app.caps.setup}
    <section aria-labelledby="hardware-title">
      <div class="bar"><h2 id="hardware-title">Hardware</h2><p class="said" role="status" aria-live="polite">{#if said}<Icon name="check" size={14} /><span>{said}</span>{/if}</p></div>
      {#if hw}
        {#if reserved}<div class="reserved panel"><p>{reserved}</p><button class="btn" disabled={busy} onclick={release}>Release the GPU</button><p class="dim">Releasing does not stop a run. Other Rushes runs may then use the GPU at the same time.</p></div>{/if}
        <HardwareChoice {hw} bind:choice onchange={save} more />
      {:else if failed}
        <EmptyState icon="warn" title="Could not look at the hardware"><button class="btn" onclick={load}>Try again</button></EmptyState>
      {:else}<div class="panel skeleton tall" aria-busy="true"></div>{/if}
    </section>
  {/if}
  <section id="ai" aria-labelledby="ai-title">
    {#if app.caps.setup}<h2 id="ai-title">AI services</h2><p class="dim about">Rushes works without AI. A service you turn on gets only what its row says.</p>{:else}<h2 id="ai-title" class="sr-only">Services</h2>{/if}
    <AiChoice bind:current={ai} />
  </section>
</main>

<style>
  .settings { position: relative; flex: 1; overflow: auto; padding: var(--s-8) var(--s-9) var(--s-11); }
  .settings > * { max-width: 880px; margin-left: auto; margin-right: auto; }
  .intro { display: flex; align-items: end; justify-content: space-between; gap: var(--s-6); margin-bottom: var(--s-9); }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); }
  .again { text-decoration: none; margin-right: -14px; }
  #ai { scroll-margin-top: var(--s-8); }
  .bar { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 0 var(--s-6); margin-bottom: var(--s-6); }
  .bar h2 { margin-bottom: 0; }
  h1 + p { margin-top: var(--s-2); }
  h2 { font-size: var(--fs-xl); margin-bottom: var(--s-6); }
  h2:has(+ .about) { margin-bottom: var(--s-2); }
  .about { margin-bottom: var(--s-6); }
  .dim { color: var(--c-muted); }
  section + section { margin-top: var(--s-11); }
  .tall { height: 240px; }
  .reserved { display: grid; grid-template-columns: 1fr auto; gap: var(--s-2) var(--s-6); align-items: center; margin-bottom: var(--s-6); padding: var(--s-6) var(--s-8); }
  .reserved p { overflow-wrap: anywhere; }
  .reserved .btn { grid-area: 1 / 2 / 3 / 3; }
  .said { display: flex; align-items: center; gap: var(--s-2); color: var(--c-success); }
  @media (max-width: 600px) { .settings { padding: var(--s-6); }.intro { align-items: start; flex-direction: column; gap: var(--s-2); margin-bottom: var(--s-6); }.again { margin: 0 0 0 -14px; }.reserved { grid-template-columns: 1fr; padding: var(--s-6); }.reserved .btn { grid-area: auto; order: 1; justify-self: start; margin-top: var(--s-4); } }
</style>
