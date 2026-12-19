<script lang="ts">
  // The first run: hardware, AI, a short check, then footage. Every step has a working default and can be skipped.
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { Hardware, HardwareChoice as Choice, SetupCheck } from '../lib/types';
  import { SETUP_STEPS, choiceBody, currentChoice, estimateText, hasGpu, type SetupStep } from '../lib/setup';
  import AiChoice from '../components/AiChoice.svelte';
  import AppHeader from '../components/AppHeader.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import HardwareChoice from '../components/HardwareChoice.svelte';
  import Icon from '../components/Icon.svelte';

  let step = $state<SetupStep>('hardware'); let title = $state<HTMLHeadingElement | null>(null); let go = $state<HTMLButtonElement | null>(null);
  let hw = $state<Hardware | null>(null); let choice = $state<Choice>({ gpu: true, worker: false, reserve: 'run' }); let failed = $state(false);
  let ai = $state<string | null>(null); let busy = $state(false); let check = $state<SetupCheck | null>(null);
  const at = $derived(SETUP_STEPS.findIndex((s) => s.id === step));
  const cpuOnly = $derived(hw !== null && !hasGpu(hw) && !hw.worker); // nothing to choose
  const estimate = $derived(check ? estimateText(check) : null);
  $effect(() => { document.title = `Set up: ${SETUP_STEPS[at].label} · Rushes`; });

  $effect(() => { void ai; check = null; }); // a result is about the service chosen then
  async function load() {
    failed = false;
    try { hw = await app.client.hardware(); choice = currentChoice(hw); } catch (e) { failed = true; app.error(e, 'Could not look at this computer’s hardware'); }
  }
  onMount(() => { void load(); });
  async function show(next: SetupStep) { step = next; await tick(); title?.focus(); }
  function next() { void show(SETUP_STEPS[Math.min(at + 1, SETUP_STEPS.length - 1)].id); }
  async function saveHardware() {
    if (!hw || busy) return;
    busy = true;
    try { hw = await app.client.chooseHardware(choiceBody(hw, choice)); choice = currentChoice(hw); check = null; next(); } catch (e) { app.error(e, 'Could not save the hardware choice'); } finally { busy = false; }
  }
  async function runCheck() {
    if (busy) return;
    busy = true;
    try { check = await app.client.setupCheck(); } catch (e) { app.error(e, 'The check did not run'); } finally { busy = false; }
    await tick();
    if (step === 'check') go?.focus(); // the pressed button is gone or was disabled
  }
  /** Leaving the setup, finished or skipped, ends the first run. Not being able to note that must not hold anyone up. */
  async function leave(to: () => void) {
    await app.client.setupDone().catch(() => undefined);
    to();
  }
  const addFootage = () => leave(() => app.go({ view: 'new', take: null }));
  const projects = () => leave(() => app.go({ view: 'takes', take: null }));
  async function tryExample() {
    busy = true;
    try { const r = await app.client.example(); await leave(() => app.go({ view: 'new', take: r.take })); } catch (e) { app.error(e, 'Could not add the example'); } finally { busy = false; }
  }
  const STATE = { ok: { icon: 'check', text: 'Worked' }, failed: { icon: 'warn', text: 'Did not work' }, skipped: { icon: 'dot-lg', text: 'Not tested' } } as const;
</script>

<AppHeader current="setup" />
{#snippet leaveButton()}<button class="btn ghost leave" onclick={projects}>Skip the setup</button>{/snippet}

<main class="setup">
<div class="col">
  <nav aria-label="Setup steps">
    <ol>
      {#each SETUP_STEPS as s, i (s.id)}
        <li class:done={i < at} aria-current={s.id === step ? 'step' : undefined}><button onclick={() => show(s.id)}><span class="n num">{i + 1}</span><span class="l">{s.label}</span></button></li>
      {/each}
    </ol>
  </nav>

  {#if step === 'hardware'}
    <h1 tabindex="-1" bind:this={title}>{cpuOnly ? 'Rushes will use this computer’s CPU' : 'Choose the hardware Rushes may use'}</h1>
    <p class="lede">{cpuOnly ? 'No GPU that Rushes can use was found. Rushes works on the CPU alone; it takes longer.' : 'Keep this selection or change it. You can change it later in Settings.'}</p>
    {#if hw}
      <HardwareChoice {hw} bind:choice />
      <div class="actions"><button class="btn primary" disabled={busy} onclick={saveHardware}>Continue</button>{#if !cpuOnly}<button class="btn ghost" onclick={next}>Skip this step</button>{/if}{@render leaveButton()}</div>
    {:else if failed}
      <EmptyState icon="warn" title="Could not look at the hardware"><button class="btn" onclick={load}>Try again</button></EmptyState>
      <div class="actions"><button class="btn ghost" onclick={next}>Skip this step</button>{@render leaveButton()}</div>
    {:else}
      <div class="panel skeleton tall" aria-busy="true" aria-label="Looking at this computer's hardware"></div>
    {/if}
  {:else if step === 'ai'}
    <h1 tabindex="-1" bind:this={title}>Choose an AI service, or none</h1>
    <p class="lede">Rushes edits without AI. A service can suggest titles, chapters and cuts; Rushes still checks every suggestion.</p>
    <h2 class="sr-only">Services</h2>
    <AiChoice setup bind:current={ai} />
    <div class="actions"><button class="btn primary" onclick={next}>{ai ? `Continue with ${ai}` : 'Continue'}</button>{@render leaveButton()}</div>
  {:else if step === 'check'}
    <h1 tabindex="-1" bind:this={title}>Check that it works</h1>
    <p class="lede">A short test of your choices. It uses a test picture, not your footage.</p>
    <div aria-live="polite" aria-busy={busy}>
      {#if check}
        <ul class="rows panel">
          {#each check.rows as r (r.what)}
            <li data-check={r.state}><span class="mark"><Icon name={STATE[r.state].icon} size={16} /><span class="sr-only">{STATE[r.state].text}:</span></span><div><p><strong>{r.what}</strong><span class="dim">{' · '}{r.where}</span></p><p class="dim">{r.text.replace(/`([^`]+)`/g, '“$1”')}</p></div></li>
          {/each}
        </ul>
        {#if estimate}<p class="note">{estimate}</p>{/if}
        {#if !check.ok}<p class="note">Something did not work. You can continue now and come back to it later.</p>{/if}
      {:else if busy}<p class="note">Testing. This can take a minute or two on a slow computer.</p>{/if}
    </div>
    <div class="actions">
      {#if check}<button class="btn primary" bind:this={go} disabled={busy} onclick={next}>Continue</button><button class="btn ghost" disabled={busy} onclick={runCheck}>{busy ? 'Testing…' : 'Test again'}</button>
      {:else}<button class="btn primary" disabled={busy} onclick={runCheck}>{busy ? 'Testing…' : 'Run the test'}</button><button class="btn ghost" onclick={next}>Skip this step</button>{/if}
      {@render leaveButton()}
    </div>
  {:else}
    <h1 tabindex="-1" bind:this={title}>Add your footage</h1>
    <p class="lede">Start with one recording. Rushes makes a first edit and shows every decision, so you can change it.</p>
    <div class="actions">
      {#if app.caps.new_take}<button class="btn primary" onclick={addFootage}><Icon name="plus" />Add footage</button>{:else}<button class="btn primary" onclick={projects}>Go to projects</button>{/if}
      {#if app.caps.example}<button class="btn" disabled={busy} onclick={tryExample}>Try the example</button>{/if}
    </div>
    <p class="note">You can change your choices any time in <a href="#/settings" onclick={(e) => { e.preventDefault(); void leave(() => app.go({ view: 'settings', take: null })); }}>Settings</a>.</p>
  {/if}
</div>
</main>

<style>
  .setup { position: relative; flex: 1; overflow: auto; padding: var(--s-32) var(--s-32) var(--s-48); }
  .col { max-width: 720px; margin-left: auto; margin-right: auto; }
  ol { list-style: none; margin: 0 0 var(--s-32); padding: 0; display: flex; gap: var(--s-8); }
  ol li { flex: 1; }
  ol button { width: 100%; display: flex; align-items: center; gap: var(--s-8); padding: var(--s-8) 0; border: 0; border-top: 2px solid var(--c-line); background: none; color: var(--c-muted); cursor: pointer; }
  li.done button { border-color: var(--c-line-strong); }
  li[aria-current] button { border-color: var(--c-accent); color: var(--c-text); font-weight: 600; }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); outline: none; }
  .lede { margin-top: var(--s-8); margin-bottom: var(--s-24); color: var(--c-muted); font-size: var(--fs-lg); line-height: var(--lh-lg); }
  .actions { display: flex; align-items: center; gap: var(--s-8); flex-wrap: wrap; margin-top: var(--s-24); }
  .tall { height: 240px; }
  .rows { list-style: none; margin: 0; padding: 0; }
  .rows li { display: flex; gap: var(--s-16); padding: var(--s-16) var(--s-24); }
  .rows li + li { border-top: 1px solid var(--c-line); }
  .rows p { overflow-wrap: anywhere; }
  .mark { flex: none; margin-top: 3px; color: var(--c-muted); }
  [data-check='ok'] .mark { color: var(--c-success); }[data-check='failed'] .mark { color: var(--c-danger); }
  .dim, .note { color: var(--c-muted); }
  .note { margin-top: var(--s-16); }
  .note a { color: var(--c-text); }
  .leave { margin: 0 -14px 0 auto; color: var(--c-muted); }
  @media (max-width: 600px) { .setup { padding: var(--s-16); }ol { margin-bottom: var(--s-24); }.actions .btn { flex: 1; }.actions .leave { flex: 1 0 100%; margin: 0; }.n { display: none; }.rows li { padding: var(--s-16); }.l { font-size: var(--fs-sm); } }
</style>
