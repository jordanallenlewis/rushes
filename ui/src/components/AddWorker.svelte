<script lang="ts">
  // Add a worker (Rushes on another computer of this network that shares itself): its address, then the code read
  // from its screen (opened there, never from here). Pairing pins its certificate. A server that cannot pair gets the setting to copy instead.
  import Readiness from './Readiness.svelte';
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { WORKERS_DOCS_URL } from '../lib/home';
  import type { PairedWorker } from '../lib/types';
  import Icon from './Icon.svelte';

  let { onclose, onadded, ownAddress }: { ownAddress?: string | null; onclose: () => void; onadded: (worker: PairedWorker, all: PairedWorker[]) => void } = $props();
  let paired = $state<PairedWorker>();
  let value = $state(''); let code = $state(''); let pairing = $state(false);
  let problem = $state(''); let copied = $state(false);
  let dialog: HTMLDivElement; let input = $state<HTMLInputElement>();
  let codeInput = $state<HTMLInputElement>();
  let searching = $state(false);
  let results = $state<Awaited<ReturnType<typeof app.client.searchWorkers>> | null>(null);
  async function search() {
    if (searching || pairing) return;
    searching = true;
    results = null;
    try { results = await app.client.searchWorkers(); }
    catch { results = { workers: [], note: 'Search unavailable. Type the address instead.' }; }
    finally { searching = false; }
  }
  function select(url: string) {
    value = url;
    code = problem = '';
    codeInput?.focus();
  }
  const address = $derived(value.trim());
  function host(text: string) {
    try { return new URL(text.includes('://') ? text : `https://${text}`).hostname; }
    catch { return ''; }
  }
  const self = $derived(!!address && (['localhost', '127.0.0.1', '[::1]'].includes(host(address)) || (!!ownAddress && host(ownAddress) === host(address))));
  const digits = $derived(code.replace(/\D/g, ''));
  const setting = $derived(`RUSHES_REMOTE_URL=${address ? (/^https?:\/\//.test(address) ? address : `http://${address}`) : 'http://computer:8477'}`);

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    input?.focus();
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });

  /** The code is opened on the other computer (Show a code there); this one only types it. */
  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (paired || !app.caps.workers || !address || self || digits.length !== 6 || pairing) return;
    pairing = true; problem = '';
    try {
      const r = await app.client.pair(address, digits);
      paired = r.worker;
      onadded(r.worker, r.workers);
      await tick();
      dialog.focus();
    } catch (err) { problem = err instanceof Error ? err.message : 'The worker could not be paired.'; } finally { pairing = false; }
  }
  async function copy() {
    try { await navigator.clipboard.writeText(setting); copied = true; setTimeout(() => (copied = false), 1600); } catch { app.toast('info', 'Select the line and press Ctrl+C or Cmd+C to copy it'); }
  }
  function keys(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key === 'Tab') {
      const items = [...dialog.querySelectorAll<HTMLElement>('a[href], summary, button:not([disabled]), input:not([disabled])')].filter(item => item.getClientRects().length);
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
  <form onsubmit={submit} novalidate>
    <h2 id="aw-title">Add worker</h2>
    {#if paired}
      <p class="about">Paired with {paired.name || paired.address}</p>
      <Readiness id={paired.id} />
      <button type="button" class="btn" onclick={onclose}>Done</button>
    {:else}
    <p class="about">A worker is Rushes on another computer of this network with <b>Share this computer</b> on. It gets the footage its models need, over an encrypted connection.</p>
    {#if app.caps.workers}
      <div class="field">
        <button class="btn" type="button" aria-disabled={searching} disabled={pairing} onclick={search}>Find computers</button>
        <span role="status">{searching ? 'Searching this network…' : results ? results.note || `Found ${results.workers.length}. Choose a computer and check its address.` : ''}</span>
        {#each results?.workers ?? [] as r (r.address)}
          <button class="btn found" type="button" disabled={pairing} onclick={() => select(r.address)}>
            {r.name} · {r.gpu} · {r.memory_gb ? r.memory_gb + ' GB' : 'memory unknown'} · Rushes {r.version} · {r.address}
          </button>
        {/each}
      </div>
    {/if}
    <label class="field">
      <span class="label">Address</span>
      <input class="input mono" bind:this={input} bind:value type="text" inputmode="url" autocomplete="off" spellcheck="false" maxlength="300" placeholder="gpu-box.local" aria-describedby="aw-result" oninput={() => (problem = '')} />
    </label>
    {#if app.caps.workers}
      <label class="field">
        <span class="label">Code shown on that computer</span>
        <input class="input mono code" bind:this={codeInput} bind:value={code} type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="123 456" aria-describedby="aw-result" oninput={() => (problem = '')} />
      </label>
      <p id="aw-result" class="result" class:bad={!!problem || self} role="status" aria-live="polite">
        {#if pairing}Pairing…
        {:else if self}<span>That’s this computer. Enter the other computer’s address.</span>
        {:else if problem}<Icon name="warn" size={14} /><span>{problem}</span>
        {:else}<span class="hint">On that computer: Hardware, Share this computer, <b>Show a code</b> (or <span class="mono">rushes worker share</span>). The code lasts two minutes.</span>{/if}
      </p>
      <div class="actions">
        <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to share a computer</a>
        <button type="button" class="btn ghost" onclick={onclose}>Cancel</button>
        <button type="submit" class="btn primary" disabled={!address || self || digits.length !== 6 || pairing}>Pair</button>
      </div>
    {:else}
      <p class="about" id="aw-result">This version of Rushes takes the address when the studio starts. Set this where you start Rushes, then start the studio again.</p>
      <div class="copy"><pre class="mono">{setting}</pre><button type="button" class="btn sm" onclick={copy}><Icon name={copied ? 'check' : 'copy'} size={14} />{copied ? 'Copied' : 'Copy'}</button></div>
      <div class="actions">
        <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to start a worker</a>
        <button type="button" class="btn" onclick={onclose}>Close</button>
      </div>
    {/if}
    {/if}
  </form>
</div>

<style>
  .scrim { z-index: 60; }
  .found { white-space: normal; height: auto; min-height: var(--h-md); overflow-wrap: anywhere; }
  .add { max-height: 95dvh; overflow: auto; position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; width: min(480px, calc(100vw - var(--s-8))); padding: var(--s-7); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .about { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .field { display: grid; gap: var(--s-2); margin-top: var(--s-6); }
  .field .input { width: 100%; border-color: var(--c-line-strong); }
  .result { display: flex; align-items: start; gap: var(--s-3); min-height: var(--lh-md); margin-top: var(--s-4); color: var(--c-success); overflow-wrap: anywhere; }
  .result.bad { color: var(--c-danger); }
  .result .hint { color: var(--c-muted); }
  .code { letter-spacing: 0.2em; }
  .result :global(svg) { flex: none; margin-top: 2px; }
  .copy { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-sm); background: var(--c-hover); }
  .copy pre { flex: 1; min-width: 0; margin: 0; font-size: var(--fs-sm); white-space: pre-wrap; overflow-wrap: anywhere; }
  .actions { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-6); }
  .actions a { margin-right: auto; color: var(--c-muted); font-size: var(--fs-sm); }
  .actions a:hover { color: var(--c-text); }
  @media (max-width: 600px) { .actions { flex-wrap: wrap; } .actions a { flex-basis: 100%; } }
</style>
