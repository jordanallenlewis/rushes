<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { AiServices, AiTestResult, ProfileRow } from '../lib/types';
  import { SENDS_TEXT, serviceGroups, testText, type ServiceRow } from '../lib/aiServices';
  import { AGENTS_DOCS_URL, profileName } from '../lib/home';
  import AppHeader from '../components/AppHeader.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';

  let data = $state<AiServices | null>(null); let failed = $state(false); let loading = $state(false);
  let profile = $state('talking-head'); let profiles = $state<ProfileRow[]>([]);
  let open = $state<string | null>(null); let copied = $state<string | null>(null);
  let testing = $state<string | null>(null); let results = $state<Record<string, AiTestResult>>({});
  const groups = $derived(data ? serviceGroups(data) : null);
  const dom = (id: string) => id.replace(/[^A-Za-z0-9_-]/g, '-');

  async function load() {
    loading = true;
    try { data = await app.client.aiServices(profile); failed = false; results = {}; } catch (e) { failed = true; app.error(e, 'Could not list the AI services'); } finally { loading = false; }
  }
  onMount(() => { void load(); app.client.profiles().then((p) => (profiles = p)).catch(() => undefined); });
  $effect(() => { document.title = 'AI services · Rushes'; });

  async function test(r: ServiceRow) {
    if (!r.test || testing) return;
    testing = r.id;
    try { results = { ...results, [r.id]: await app.client.aiTest(r.test, profile) }; } catch (e) { app.error(e, `Could not test ${r.name}`); } finally { testing = null; }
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
      <div class="head"><h3 id="name-{k}">{r.name}</h3><span class="badge {r.tone}">{r.state}</span></div>
      <p class="detail">{r.detail}</p>
      <p class="sends"><Icon name="send" size={12} />{SENDS_TEXT[r.sends]}</p>
    </div>
    <div class="act">
      {#if r.step.kind === 'test'}
        <button class="btn" disabled={!!testing} aria-label="Test {r.name}" onclick={() => test(r)}>{testing === r.id ? 'Testing…' : 'Test'}</button>
      {:else if r.step.kind !== 'none'}
        <button class="btn" aria-expanded={open === r.id} aria-controls="step-{k}" aria-label="{r.step.label}: {r.name}" onclick={() => (open = open === r.id ? null : r.id)}>{r.step.label}<Icon name="chevron-down" size={14} /></button>
      {/if}
    </div>
    {#if open === r.id && r.step.kind !== 'test'}
      <div class="step" id="step-{k}">
        <p>{r.step.text}</p>
        {#if r.step.copy}<div class="copy"><pre id="copy-{k}" class="mono">{r.step.copy}</pre><button class="btn sm" aria-label="Copy for {r.name}" onclick={() => copy(r)}><Icon name={copied === r.id ? 'check' : 'copy'} size={14} />{copied === r.id ? 'Copied' : 'Copy'}</button></div>{/if}
        {#if r.id.startsWith('agent:') && r.step.kind === 'use'}<p><a href={AGENTS_DOCS_URL} target="_blank" rel="noopener noreferrer">Driving Rushes from an agent</a></p>{/if}
        {#if r.test && r.step.kind === 'use'}<button class="btn sm" disabled={!!testing} aria-label="Test {r.name}" onclick={() => test(r)}>{testing === r.id ? 'Testing…' : 'Test'}</button>{/if}
      </div>
    {/if}
    <p class="result" class:bad={res && !res.ok} role="status" aria-live="polite">{res ? testText(res) : ''}</p>
  </li>
{/snippet}

<AppHeader current="ai" />
<main class="ai">
  <div class="intro">
    <div><h1>AI services</h1><p>Rushes works without AI. A service you turn on gets only what its row says.</p></div>
    <div class="top-actions">
      {#if profiles.length}<label class="pick">Profile <select value={profile} onchange={(e) => { profile = e.currentTarget.value; void load(); }}>{#each profiles as p (p.name)}<option value={p.name}>{profileName(p.name)}</option>{/each}</select></label>{/if}
      <button class="btn" disabled={loading} onclick={load}><Icon name="rerun" size={14} />Check again</button>
    </div>
  </div>
  {#if data === null && !failed}
    <div class="panel skeleton tall" aria-busy="true"></div>
  {:else if failed && data === null}
    <EmptyState icon="warn" title="Could not list the AI services"><button class="btn" onclick={load}>Try again</button></EmptyState>
  {:else if groups && data}
    <section class="current panel" aria-labelledby="current-title">
      <p class="label" id="current-title">In use for {profileName(data.profile)}</p>
      <p class="now"><strong>{groups.current.name}</strong>{#if groups.current.id !== 'none'}<span class="dim">{' · '}{groups.current.detail}</span>{/if}</p>
      <p class="sends"><Icon name="send" size={12} />{SENDS_TEXT[groups.current.sends]}</p>
    </section>
    <section aria-labelledby="models-title">
      <h2 id="models-title">Models Rushes can ask</h2>
      <p class="hint">Change the choice in the profile's <span class="mono">[llm]</span> section. Rushes never asks for a key or a password.</p>
      <ul class="rows panel">{#each groups.models as r (r.id)}{@render row(r)}{/each}</ul>
    </section>
    <section aria-labelledby="agents-title">
      <h2 id="agents-title">Agent programs</h2>
      <p class="hint">Programs on this computer that can drive Rushes. Rushes lists them; it never reads their login.</p>
      {#if groups.agents.length}<ul class="rows panel">{#each groups.agents as r (r.id)}{@render row(r)}{/each}</ul>{:else}<p class="hint">None found on PATH.</p>{/if}
      {#if groups.missing.length}
        <details class="missing"><summary>Not installed <span class="count num">{groups.missing.length}</span></summary><ul class="rows panel">{#each groups.missing as r (r.id)}{@render row(r)}{/each}</ul></details>
      {/if}
    </section>
  {/if}
</main>

<style>
  .ai { flex: 1; overflow: auto; padding: var(--s-24) var(--s-32) var(--s-48); }
  .ai > * { max-width: 880px; margin-left: auto; margin-right: auto; }
  .intro { display: flex; align-items: end; justify-content: space-between; gap: var(--s-16); margin-bottom: var(--s-24); }
  .intro h1 { font-size: var(--fs-2xl); }
  .intro p, .hint, .detail { color: var(--c-muted); }
  .top-actions { display: flex; gap: var(--s-8); align-items: center; flex-wrap: wrap; }
  .pick { display: inline-flex; align-items: center; gap: var(--s-8); color: var(--c-muted); }
  .pick select { min-height: 36px; border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-raised); color: var(--c-text); padding: 0 var(--s-8); }
  .tall { height: 240px; }
  .current { padding: var(--s-16) var(--s-24); margin-bottom: var(--s-32); }
  .now { font-size: var(--fs-lg); margin: var(--s-4) 0; overflow-wrap: anywhere; }
  section h2 { font-size: var(--fs-lg); }
  .dim { color: var(--c-muted); }
  .intro h1 + p { margin-top: var(--s-4); }
  .hint { margin: var(--s-4) 0 var(--s-16); }
  section + section { margin-top: var(--s-32); }
  .rows { list-style: none; margin: 0; padding: 0; }
  .row { display: grid; grid-template-columns: 1fr auto; gap: var(--s-4) var(--s-16); padding: var(--s-16); }
  .row + .row { border-top: 1px solid var(--c-line); }
  .head { display: flex; align-items: center; gap: var(--s-8); flex-wrap: wrap; }
  .head h3 { font-size: var(--fs-md); }
  .detail { overflow-wrap: anywhere; }
  .sends { display: inline-flex; align-items: center; gap: var(--s-4); margin-top: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); }
  .act { align-self: center; }
  .step, .result { grid-column: 1 / -1; }
  .step { display: grid; gap: var(--s-8); padding: var(--s-16); border-radius: var(--r-md); background: var(--c-raised); }
  .step a { color: var(--c-text); }
  .copy { display: flex; align-items: start; gap: var(--s-8); }
  .copy pre { flex: 1; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--fs-sm); }
  .step > .btn { justify-self: start; }
  .result { color: var(--c-success); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .result:empty { display: none; }
  .result.bad { color: var(--c-danger); }
  .badge, .count { border: 1px solid var(--c-line); border-radius: var(--r-pill); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); padding: 2px var(--s-8); }
  .badge.on { color: var(--c-success); }.badge.warn { color: var(--c-warning); }
  .missing { margin-top: var(--s-16); color: var(--c-muted); }
  .missing summary::after { content: '▾'; }
  .missing[open] summary::after { content: '▴'; }
  .act .btn[aria-expanded='true'] :global(svg) { transform: rotate(180deg); }
  .missing summary { display: inline-flex; align-items: center; gap: var(--s-8); cursor: pointer; margin-bottom: var(--s-8); }
  @media (max-width: 600px) { .ai { padding: var(--s-16); }.intro { align-items: stretch; flex-direction: column; }.row { grid-template-columns: 1fr; }.act .btn { width: 100%; } }
</style>
