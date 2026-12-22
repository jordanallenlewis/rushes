<script lang="ts">
  // Add a worker (Rushes on another computer of this network that shares itself): its address, then the code it shows
  // on its own screen. Pairing pins its certificate. A server that cannot pair gets the setting to copy instead.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { WORKERS_DOCS_URL } from '../lib/home';
  import type { PairedWorker } from '../lib/types';
  import Icon from './Icon.svelte';

  let { onclose, onadded }: { onclose: () => void; onadded: (worker: PairedWorker, all: PairedWorker[]) => void } = $props();
  let value = $state(''); let code = $state(''); let asking = $state(false); let pairing = $state(false);
  let asked = $state<string | null>(null); let problem = $state(''); let copied = $state(false);
  let dialog: HTMLDivElement; let input: HTMLInputElement; let codeInput = $state<HTMLInputElement>();
  const address = $derived(value.trim());
  const digits = $derived(code.replace(/\D/g, ''));
  const setting = $derived(`RUSHES_REMOTE_URL=${address ? (/^https?:\/\//.test(address) ? address : `http://${address}`) : 'http://computer:8477'}`);

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    input.focus();
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });

  /** The other computer shows a code now; the field for it comes next. */
  async function ask() {
    if (!address || asking) return;
    asking = true; problem = '';
    try { asked = (await app.client.pairStart(address)).address; code = ''; requestAnimationFrame(() => codeInput?.focus()); } catch (e) { problem = e instanceof Error ? e.message : 'The other computer could not be asked.'; asked = null; } finally { asking = false; }
  }
  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!app.caps.workers) return;
    if (!asked) { void ask(); return; }
    if (digits.length !== 6 || pairing) return;
    pairing = true; problem = '';
    try { const r = await app.client.pair(asked, digits); onadded(r.worker, r.workers); } catch (err) { problem = err instanceof Error ? err.message : 'The worker could not be paired.'; } finally { pairing = false; }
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
  <form onsubmit={submit} novalidate>
    <h2 id="aw-title">Add worker</h2>
    <p class="about">A worker is Rushes on another computer of this network with <b>Share this computer</b> on. It gets the footage its models need, over an encrypted connection.</p>
    <label class="field">
      <span class="label">Address</span>
      <input class="input mono" bind:this={input} bind:value type="text" inputmode="url" autocomplete="off" spellcheck="false" maxlength="300" placeholder="192.168.1.20" aria-describedby="aw-result" oninput={() => { asked = null; problem = ''; }} />
    </label>
    {#if app.caps.workers}
      {#if asked}
        <label class="field">
          <span class="label">Code shown on that computer</span>
          <input class="input mono code" bind:this={codeInput} bind:value={code} type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="123 456" aria-describedby="aw-result" oninput={() => (problem = '')} />
        </label>
      {/if}
      <p id="aw-result" class="result" class:bad={!!problem} role="status" aria-live="polite">
        {#if asking}Asking the other computer…
        {:else if pairing}Pairing…
        {:else if problem}<Icon name="warn" size={14} /><span>{problem}</span>
        {:else if asked}<span class="hint">It shows a 6-digit code for two minutes. Type it here.</span>{/if}
      </p>
      <div class="actions">
        <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to share a computer</a>
        <button type="button" class="btn ghost" onclick={onclose}>Cancel</button>
        {#if asked}
          <button type="button" class="btn" disabled={asking} onclick={ask}>New code</button>
          <button type="submit" class="btn primary" disabled={digits.length !== 6 || pairing}>Pair</button>
        {:else}
          <button type="submit" class="btn primary" disabled={!address || asking}>Show a code there</button>
        {/if}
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
