<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  // The AI services as rows, for the first run and the settings page. "No AI" is a row like the others.
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { AiServices, AiTestResult } from '../lib/types';
  import { SENDS_TEXT, serviceGroups, testText, type ServiceRow } from '../lib/aiServices';
  import { AGENTS_DOCS_URL, profileName } from '../lib/home';
  import JobChoice from './JobChoice.svelte';
  import EmptyState from './EmptyState.svelte';
  import Icon from './Icon.svelte';

  // `setup`: the first run, where the choice is for every profile, the next step tests it, and what is not ready stays behind a disclosure.
  // `profile`: the choice for this one, saved in its file. Without it, it is for every profile that names none.
  let { setup = false, profile, current = $bindable(null), onchange }: { setup?: boolean; profile?: string; current?: string | null; onchange?: (now: AiServices) => void } = $props();
  let data = $state<AiServices | null>(null); let failed = $state(false); let loading = $state(false);
  const whose = $derived(profile ? 'This taste only' : 'All tastes');
  let open = $state<string | null>(null); let copied = $state<string | null>(null);
  let testing = $state<string | null>(null); let results = $state<Record<string, AiTestResult>>({});
  let saving = $state(false); let said = $state(''); let models = $state<Record<string, string>>({});
  const groups = $derived(data ? serviceGroups(data) : null);
  const shown = $derived(groups?.models.filter((r) => !setup || r.tone !== 'off') ?? []);
  const later = $derived(groups?.models.filter((r) => setup && r.tone === 'off') ?? []);
  const dom = (id: string) => id.replace(/[^A-Za-z0-9_-]/g, '-');
  $effect(() => { current = groups?.current.name ?? null; });

  async function load() {
    loading = true;
    try { data = await app.client.aiServices(profile); failed = false; results = {}; onchange?.(data); } catch (e) { failed = true; app.error(e, 'Could not list the AI services'); } finally { loading = false; }
  }
  onMount(() => { void load(); });

  let signing = $state<string | null>(null);
  async function signin(r: ServiceRow, device = false) {
    if (signing || !r.step.signin) return;
    signing = r.id;
    open = null;
    try {
      await app.client.aiSignin(r.step.signin, device);
      await load();
      if (groups?.agents.find((a) => a.id === r.id)?.step.kind === 'signin') open = r.id;
    } catch (e) {
      open = r.id;
      app.error(e, `Could not sign in with ${r.name}`);
    } finally { signing = null; }
  }

  async function test(r: ServiceRow) {
    if (!r.test || testing) return;
    testing = r.id;
    try { results = { ...results, [r.id]: await app.client.aiTest(r.test, profile) }; } catch (e) { app.error(e, `Could not test ${r.name}`); } finally { testing = null; }
  }
  /** Save the choice where it belongs, and say when it reaches other profiles. */
  async function save(service: string, model?: string) {
    if (!profile) return void (await app.client.aiChoose(service, model));
    const { off_too: off = [] } = await app.client.aiChooseFor(profile, service, model);
    if (off.length) app.toast('info', `AI is now off for ${off.map(profileName).join(', ')} too`, `Built on ${profileName(profile)}. A choice of its own wins.`);
  }
  async function choose(r: ServiceRow) {
    if (!r.step.choose || saving) return;
    saving = true;
    try {
      await save(r.step.choose, r.step.kind === 'model' ? (models[r.id] ?? '').trim() : undefined);
      open = null; said = r.id === 'none' ? 'AI is off.' : `${r.name} is now in use.`;
      await load();
      document.getElementById(`name-${dom(r.id)}`)?.focus(); // the pressed button is gone: stay on its row
    } catch (e) { app.error(e, `Could not use ${r.name}`); } finally { saving = false; }
  }
  /** In the settings a model service has a switch: on is "in use", and turning the one in use off is "No AI". */
  const switched = (r: ServiceRow) => !setup && (r.id === 'local' || r.id.startsWith('provider:'));
  const canFlip = (r: ServiceRow) => !saving && (data?.own === false || !!data?.can_choose) && (r.step.kind === 'choose' || r.step.kind === 'model' || r.step.kind === 'test');
  function fixedWhy(r: ServiceRow): string {
    if (data?.own !== false && !data?.can_choose) return data?.own ? `The taste ${profileName(data.profile)} names its own AI service.` : 'This version of Rushes takes the choice from the taste.';
    return `${r.state}: ${r.step.label.toLowerCase()} first.`;
  }
  async function flip(r: ServiceRow) {
    if (!canFlip(r)) return;
    if (r.step.kind === 'model') return void toggle(r);
    if (r.step.kind === 'choose') return void choose(r);
    saving = true; // the one in use: off is "No AI"
    try {
      await save('none');
      said = 'AI is off. Every step uses its own rules.';
      await load();
    } catch (e) { app.error(e, 'Could not turn AI off'); } finally { saving = false; }
  }
  /** Take this profile's own choice out again. */
  async function follow() {
    if (saving) return;
    saving = true;
    try { await save('inherit'); said = 'Removed this taste’s choice.'; await load(); } catch (e) { app.error(e, 'Could not change the choice'); } finally { saving = false; }
  }
  async function toggle(r: ServiceRow) {
    open = open === r.id ? null : r.id;
    if (open && r.step.kind === 'model') { await tick(); document.getElementById(`model-${dom(r.id)}`)?.focus(); }
  }
  function failure(r: ServiceRow, res: AiTestResult): string {
    const text = testText(res);
    return r.id === 'local' ? `${text.replace(/\.$/, '')}. Check that the server is running, then test again.` : text;
  }
  async function copy(r: ServiceRow) {
    const text = r.step.copy ?? '';
    try { await navigator.clipboard.writeText(text); copied = r.id; setTimeout(() => (copied = null), 1600); } catch { const el = document.getElementById(`copy-${dom(r.id)}`); if (el) getSelection()?.selectAllChildren(el); app.toast('info', 'Text selected: press Ctrl+C or Cmd+C to copy it'); }
  }
</script>

{#snippet row(r: ServiceRow)}
  {@const k = dom(r.id)}{@const res = results[r.id]}
  <li class="row" data-service={r.id} data-state={r.tone} aria-labelledby="name-{k}">
    <div class="main">
      <div class="head"><svelte:element this={setup ? 'h3' : 'h2'} id="name-{k}" class="named" tabindex={-1}><ProductLogo id={r.product} />{r.name}</svelte:element>{#if r.tone !== 'ready' || r.id.startsWith('agent:')}<span class="badge {r.tone}">{r.state}</span>{/if}</div>
      <p class="detail">{r.detail}</p>
      <p class="sends"><Icon name="lock" size={12} />{SENDS_TEXT[r.sends]}</p>
    </div>
    <div class="act">
      {#if r.step.installer}
        <a class="btn" href={r.step.installer} target="_blank" rel="noopener noreferrer" aria-label="Install: {r.name}">Install</a>
      {:else if r.step.signin}
        <button class="btn" disabled={!!signing} aria-label="Sign in: {r.name}" onclick={() => signin(r)}>{signing === r.id ? 'Signing in…' : 'Sign in'}</button>
        {#if r.step.device}
          <button class="btn ghost" disabled={!!signing} aria-label="Device sign-in: {r.name}" onclick={() => signin(r, true)}>Device sign-in</button>
        {/if}
      {:else if setup}
        {#if r.step.kind === 'choose'}
          <button class="btn" disabled={saving} aria-label="{r.step.label}: {r.name}" onclick={() => choose(r)}>{r.step.label}</button>
        {:else if r.step.kind !== 'none' && r.step.kind !== 'test'}
          <button class="btn" aria-expanded={open === r.id} aria-controls="step-{k}" aria-label="{r.step.label}: {r.name}" onclick={() => toggle(r)}>{r.step.label}<Icon name="chevron-down" size={14} /></button>
        {/if}
      {:else}
        {#if r.test && r.step.kind !== 'use'}<button class="btn sm ghost" disabled={!!testing} aria-label="Test {r.name}" onclick={() => test(r)}>{testing === r.id ? 'Testing…' : 'Test'}</button>{/if}
        {#if !switched(r) && r.step.kind === 'choose'}
          <button class="btn sm" disabled={saving} aria-label="{r.step.label}: {r.name}" onclick={() => choose(r)}>{r.step.label}</button>
        {:else if r.step.kind !== 'none' && r.step.kind !== 'test' && r.step.kind !== 'choose' && !(switched(r) && r.step.kind === 'model')}
          <button class="btn sm ghost" aria-expanded={open === r.id} aria-controls="step-{k}" aria-label="{r.step.label}: {r.name}" onclick={() => toggle(r)}>{r.step.label}<Icon name="chevron-down" size={14} /></button>
        {/if}
        {#if switched(r)}
          <small class="whose" id="whose-{k}">{whose}</small>
          <button class="switch" role="switch" aria-describedby="whose-{k}" aria-checked={r.tone === 'on'} aria-label="Use {r.name}" aria-disabled={!canFlip(r)} aria-expanded={r.step.kind === 'model' ? open === r.id : undefined} aria-controls={r.step.kind === 'model' ? `step-${k}` : undefined} title={canFlip(r) ? undefined : fixedWhy(r)} onclick={() => flip(r)}></button>
        {/if}
      {/if}
    </div>
    {#if open === r.id && r.step.kind !== 'test'}
      <div class="step" id="step-{k}">
        <p>{r.step.text}</p>
        {#if r.step.kind === 'model'}
          <form class="copy" onsubmit={(e) => { e.preventDefault(); void choose(r); }}>
            <label class="model">Model name <input class="input" id="model-{k}" type="text" autocomplete="off" spellcheck="false" maxlength="200" bind:value={models[r.id]} /></label>
            <button class="btn" type="submit" disabled={saving || !(models[r.id] ?? '').trim()}>Use {r.name}</button>
          </form>
        {/if}
        {#if r.step.kind === 'use' && r.step.choose}
          <button class="btn sm" disabled={saving} onclick={() => choose(r)}>Use {r.name} for text steps</button>
        {/if}
        {#if r.step.copy}<div class="copy"><pre id="copy-{k}" class="mono">{r.step.copy}</pre><button class="btn sm" aria-label="Copy for {r.name}" onclick={() => copy(r)}><Icon name={copied === r.id ? 'check' : 'copy'} size={14} />{copied === r.id ? 'Copied' : 'Copy'}</button></div>{/if}
        {#if r.id.startsWith('agent:') && r.step.kind === 'use'}<p><a href={AGENTS_DOCS_URL} target="_blank" rel="noopener noreferrer">Driving Rushes from an agent</a></p>{/if}
        {#if r.test && r.step.kind === 'use'}<button class="btn sm" disabled={!!testing} aria-label="Test {r.name}" onclick={() => test(r)}>{testing === r.id ? 'Testing…' : 'Test'}</button>{/if}
      </div>
    {/if}
    <p class="result" class:bad={res && !res.ok} role="status" aria-live="polite">{#if testing === r.id && r.id === 'local'}The model may be waking up. Waiting up to three minutes…{:else if res && !res.ok}<Icon name="warn" size={14} /><span>{failure(r, res)}</span>{:else if res}{testText(res)}{/if}</p>
  </li>
{/snippet}

{#snippet agents(g: NonNullable<typeof groups>)}
  <p class="hint">These programs run on the computer running Rushes. Rushes never reads their login.</p>
  {#if g.agents.length}<ul class="rows" class:panel={setup} class:flat={!setup}>{#each g.agents as r (r.id)}{@render row(r)}{/each}</ul>{:else}<p class="hint">None found on PATH.</p>{/if}
  {#if g.missing.length}
    <details class="missing"><summary>Not installed <span class="count num">{g.missing.length}</span></summary><ul class="rows" class:panel={setup} class:flat={!setup}>{#each g.missing as r (r.id)}{@render row(r)}{/each}</ul></details>
  {/if}
{/snippet}

<p class="sr-only" role="status" aria-live="polite">{said}</p>
{#if data === null && !failed}
  <div class="panel skeleton tall" aria-busy="true"></div>
{:else if failed && data === null}
  <EmptyState icon="warn" title="Could not list the AI services"><button class="btn" onclick={load}>Try again</button></EmptyState>
{:else if groups && data}
  {#if !setup}
    {#if !profile && data.routing && data.own === false}
      {#key data}<JobChoice routing={data.routing} reload={load} />{/key}
    {/if}
    <section class="current set-row" aria-labelledby="current-title">
      <div class="set-what">
        <span id="current-title">In use for {profile ? profileName(profile) : 'all tastes'}</span>
        {#if data.routing?.mode && !data.none.in_use}
          <small class="now">Job choices are active. Choosing a single service below replaces them.</small>
        {:else}<small class="now"><strong><ProductLogo id={groups.current.product} size={16} inline />{groups.current.name}</strong>{#if groups.current.id !== 'none'}{' · '}{groups.current.detail}{/if}{' · '}{SENDS_TEXT[groups.current.sends]}</small>{/if}
      </div>
      {#if !profile}<a class="btn" href="#/profiles" title="A taste can have a choice of its own">Choose for one taste</a>
      {:else if data.here}<button class="btn" disabled={saving} title="Take this taste’s own choice out again" onclick={follow}>Follow the settings</button>{/if}
    </section>
    <div class="bar"><svelte:element this={setup ? 'h3' : 'h2'} class="group">Models Rushes can ask</svelte:element><button class="btn ghost" disabled={loading} onclick={load}><Icon name="rerun" size={14} />Check again</button></div>
    <p class="hint">{#if profile && data.can_choose}{data.here ? 'Saved in this taste.' : `It follows ${data.own ? 'the taste this one builds on' : 'the choice for all tastes'}.`} Tastes based on this one also inherit No AI unless they have their own choice. A running edit keeps its original choice.{:else if data.own}The taste {profileName(data.profile)} names its own AI service, so change it in its <span class="mono">[llm]</span> section.{:else}The choice is for all tastes that have none of their own.{/if} Rushes never asks for a key or a password.</p>
  {/if}
  <ul class="rows" class:panel={setup} class:flat={!setup}>{#each shown as r (r.id)}{@render row(r)}{/each}</ul>
  {#if setup}
    <details class="missing"><summary>Other services and agent programs</summary>
      {#if later.length}<ul class="rows panel">{#each later as r (r.id)}{@render row(r)}{/each}</ul>{/if}
      <svelte:element this={setup ? 'h3' : 'h2'} class="group">Agent programs</svelte:element>
      {@render agents(groups)}
      <button class="btn" disabled={loading} onclick={load}><Icon name="rerun" size={14} />Check again</button>
    </details>
  {:else}
    <svelte:element this={setup ? 'h3' : 'h2'} class="group" id="agents-title">Agent programs</svelte:element>
    {@render agents(groups)}
  {/if}
{/if}

<style>
  .hint, .detail, .dim { color: var(--c-muted); }
  .bar { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); margin-top: var(--s-8); }
  .bar .btn { margin-right: -14px; }
  .model { flex: 1; display: grid; gap: var(--s-2); color: var(--c-muted); }
  .tall { height: 240px; }
  .current { flex-wrap: wrap; margin-bottom: var(--s-6); border-bottom: 1px solid var(--c-line); }
  .now { overflow-wrap: anywhere; }
  .now strong { color: var(--c-text); font-weight: 550; }
  .group { font-size: var(--fs-md); margin-top: var(--s-8); color: var(--c-text); }
  .bar .group { margin-top: 0; }
  .hint { margin: var(--s-2) 0 var(--s-5); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .rows { list-style: none; margin: 0; padding: 0; }
  .row { display: grid; grid-template-columns: 1fr auto; gap: var(--s-2) var(--s-6); padding: var(--s-6) var(--s-8); }
  .row + .row { border-top: 1px solid var(--c-line); }
  /* the settings: rows without a frame, 44 px, the switch at the end */
  .flat .row { min-height: var(--h-touch); padding: var(--s-3) 0; }
  .flat .detail { font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .flat .act { display: flex; align-items: center; gap: var(--s-4); }
  .flat .sends { margin-top: 0; }
  .whose { color: var(--c-muted); font-size: var(--fs-sm); white-space: nowrap; }
  .head { display: flex; align-items: center; gap: var(--s-4); flex-wrap: wrap; }
  .head .named { display: flex; align-items: center; gap: var(--s-3); font-size: var(--fs-md); }
  .detail { overflow-wrap: anywhere; }
  .sends { display: inline-flex; align-items: center; gap: var(--s-2); margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .act { align-self: center; }
  .step, .result { grid-column: 1 / -1; }
  .step { display: grid; gap: var(--s-4); padding: var(--s-6); border-radius: var(--r-sm); background: var(--c-raised); }
  .step a { color: var(--c-text); }
  .copy { display: flex; align-items: end; gap: var(--s-4); flex-wrap: wrap; }
  .copy pre { flex: 1; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--fs-sm); }
  .step > .btn { justify-self: start; }
  .result { color: var(--c-success); overflow-wrap: anywhere; }
  .result:empty { display: none; }
  .result.bad { display: flex; align-items: start; gap: var(--s-4); color: var(--c-danger); }
  .result :global(svg) { flex: none; margin-top: 3px; }
  .badge, .count { border: 1px solid var(--c-line); border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); padding: 2px var(--s-4); }
  .badge.on { color: var(--c-success); }.badge.warn { color: var(--c-warning); }
  .missing { margin-top: var(--s-6); color: var(--c-muted); }
  .missing summary::after { content: '▾'; }
  .missing[open] > summary::after { content: '▴'; }
  .act .btn[aria-expanded='true'] :global(svg) { transform: rotate(180deg); }
  .missing > .btn { margin-top: var(--s-6); }
  .missing summary { display: inline-flex; align-items: center; gap: var(--s-4); margin-bottom: var(--s-4); }
  @media (pointer: coarse) { .missing summary { min-height: 44px; } }
  @media (max-width: 600px) { .row { grid-template-columns: 1fr; padding: var(--s-6); }.act { justify-self: start; margin-top: var(--s-2); }}
</style>
