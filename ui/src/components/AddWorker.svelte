<script lang="ts">
  // Add a worker (a GPU in another computer) by its address: test it, then add it. A server that cannot take the
  // address from the studio gets the setting to copy instead.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { workerUrl } from '../lib/hardware';
  import { WORKERS_DOCS_URL } from '../lib/home';
  import type { Hardware, HardwareWorker, WorkerTest } from '../lib/types';
  import Icon from './Icon.svelte';

  let { current = null, onclose, onadded }: { current?: HardwareWorker | null; onclose: () => void; onadded: (hw: Hardware) => void } = $props();
  let value = $state(''); let testing = $state(false); let adding = $state(false);
  let result = $state<WorkerTest | null>(null); let problem = $state(''); let copied = $state(false);
  let dialog: HTMLDivElement; let input: HTMLInputElement;
  const url = $derived(workerUrl(value));
  const setting = $derived(`RUSHES_REMOTE_URL=${url || 'http://computer:8477'}`);

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    input.focus();
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });

  async function test() {
    if (!url || testing) return;
    testing = true; problem = ''; result = null;
    try { result = await app.client.workerTest(url); } catch (e) { problem = e instanceof Error ? e.message : 'The test could not be asked for.'; } finally { testing = false; }
  }
  async function add(e: SubmitEvent) {
    e.preventDefault();
    if (!url || adding || !app.caps.workers) return;
    adding = true; problem = '';
    try { onadded(await app.client.addWorker(url)); } catch (err) { problem = err instanceof Error ? err.message : 'The worker could not be added.'; result = null; } finally { adding = false; }
  }
  async function copy() {
    try { await navigator.clipboard.writeText(setting); copied = true; setTimeout(() => (copied = false), 1600); } catch { app.toast('info', 'Select the line and press Ctrl+C or Cmd+C to copy it'); }
  }
  function keys(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key === 'Tab') {
      const items = [...dialog.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled])')];
      const at = items.indexOf(document.activeElement as HTMLElement);
      const next = e.shiftKey ? (at <= 0 ? items.length - 1 : at - 1) : at === items.length - 1 ? 0 : at + 1;
      items[next]?.focus();
      e.preventDefault();
      return;
    }
    // a key typed here is for this dialog, never a shortcut of the screen under it
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
  }
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="add dialog" bind:this={dialog} role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="aw-title" onkeydown={keys}>
  <form onsubmit={add} novalidate>
    <h2 id="aw-title">Add worker</h2>
    <p class="about">A worker is Rushes on another computer with a GPU. It gets the footage its models need.</p>
    <label class="field">
      <span class="label">Address</span>
      <input class="input mono" bind:this={input} bind:value type="text" inputmode="url" autocomplete="off" spellcheck="false" maxlength="300" placeholder="http://gpu-box.example:8477" aria-describedby="aw-result" oninput={() => { result = null; problem = ''; }} />
    </label>
    {#if app.caps.workers}
      {#if current}<p class="about">Rushes uses one worker. This one replaces {current.name || 'the worker in use'}.</p>{/if}
      <p id="aw-result" class="result" class:bad={!!problem || (result && !result.ok)} role="status" aria-live="polite">
        {#if testing}Asking the worker…
        {:else if problem}<Icon name="warn" size={14} /><span>{problem}</span>
        {:else if result?.ok}<Icon name="check" size={14} /><span>{result.name}{result.memory_gb ? `, ${result.memory_gb} GB` : ''}. {result.message}</span>
        {:else if result}<Icon name="warn" size={14} /><span>{result.message}</span>{/if}
      </p>
      <div class="actions">
        <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to start a worker</a>
        <button type="button" class="btn ghost" onclick={onclose}>Cancel</button>
        <button type="button" class="btn" disabled={!url || testing} onclick={test}>Test</button>
        <button type="submit" class="btn primary" disabled={!url || adding}>Add</button>
      </div>
    {:else}
      <p class="about" id="aw-result">This version of Rushes takes the address when the studio starts. Set this where you start Rushes, then start the studio again.</p>
      <div class="copy"><pre class="mono">{setting}</pre><button type="button" class="btn sm" onclick={copy}><Icon name={copied ? 'check' : 'copy'} size={14} />{copied ? 'Copied' : 'Copy'}</button></div>
      <div class="actions">
        <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to start a worker</a>
        <button type="button" class="btn" onclick={onclose}>Close</button>
      </div>
    {/if}
  </form>
</div>

<style>
  .scrim { z-index: 60; }
  .add { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; width: min(480px, calc(100vw - var(--s-8))); padding: var(--s-7); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .about { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .field { display: grid; gap: var(--s-2); margin-top: var(--s-6); }
  .field .input { width: 100%; border-color: var(--c-line-strong); }
  .result { display: flex; align-items: start; gap: var(--s-3); min-height: var(--lh-md); margin-top: var(--s-4); color: var(--c-success); overflow-wrap: anywhere; }
  .result.bad { color: var(--c-danger); }
  .result :global(svg) { flex: none; margin-top: 2px; }
  .copy { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-sm); background: var(--c-hover); }
  .copy pre { flex: 1; min-width: 0; margin: 0; font-size: var(--fs-sm); white-space: pre-wrap; overflow-wrap: anywhere; }
  .actions { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-6); }
  .actions a { margin-right: auto; color: var(--c-muted); font-size: var(--fs-sm); }
  .actions a:hover { color: var(--c-text); }
  @media (max-width: 600px) { .actions { flex-wrap: wrap; } .actions a { flex-basis: 100%; } }
</style>
