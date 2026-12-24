<script lang="ts">
  // Add a device of this network to the device mesh: its address, then the code read from its screen (opened there, never
  // from here). One code pairs both directions, so the dialog says so and holds this device's own switch before Pair.
  // When this device's firewall has a question, that comes first: nothing is paired until it is answered, or the person
  // goes on in one direction. Pairing pins both certificates. A server that cannot pair gets the setting to copy instead.
  import Readiness from './Readiness.svelte';
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { PAIRING_DOCS_URL, WORKERS_DOCS_URL } from '../lib/home';
  import type { NewPair, PairedWorker, Sharing } from '../lib/types';
  import FirewallStep from './FirewallStep.svelte';
  import Icon from './Icon.svelte';
  import MeshAsk from './MeshAsk.svelte';

  let { onclose, onadded, ownAddress }: { ownAddress?: string | null; onclose: () => void; onadded: (worker: PairedWorker, all: PairedWorker[], sharing?: Sharing) => void } = $props();
  let paired = $state<PairedWorker>();
  // the pair just made is the newest this owner has said nothing about
  let before: string[] = [];
  let said = $state(false);
  const question = $derived(paired ? app.mesh.ask.find((p) => !before.includes(p.id)) : undefined);
  let made = $state<NewPair>();
  let sharing = $state<Sharing | null>(null);
  let share = $state(false); // "Others may use this device", as it stands or as this owner sets it here
  let value = $state(''); let code = $state(''); let pairing = $state(false);
  let problem = $state(''); let copied = $state(false);
  let stopped = $state(false); // the firewall's question is open: nothing was paired
  let asking = $state(false); // the system shows its own question now, perhaps behind this window
  const firewall = $derived(sharing?.firewall);
  let dialog: HTMLDivElement; let input = $state<HTMLInputElement>();
  let codeInput = $state<HTMLInputElement>();
  let searching = $state(false);
  let results = $state<Awaited<ReturnType<typeof app.here.searchWorkers>> | null>(null);
  async function search() {
    if (searching || pairing) return;
    searching = true;
    results = null;
    try { results = await app.here.searchWorkers(); }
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
    // suggested to who never chose; an owner who switched it off is not asked again
    if (app.caps.sharing) app.here.sharing().then((s) => { sharing = s; share = s.on || !!s.waiting || !s.declined; }).catch(() => {});
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });

  /** The code is opened on the other device (Show a code there); this one only types it. `allow`: the person has read
   * what the system will ask. */
  function submit(e: SubmitEvent) { e.preventDefault(); void pair(); }
  async function pair(allow = false) {
    if (paired || !app.caps.workers || !address || self || digits.length !== 6 || pairing) return;
    pairing = true; problem = ''; asking = allow;
    before = app.mesh.ask.map((p) => p.id);
    try {
      const r = await app.here.pair(address, digits, share && !!sharing, allow);
      if (!r.worker) {
        sharing = r.sharing; stopped = true;
        await tick();
        dialog.focus();
        return;
      }
      stopped = false;
      paired = r.worker; made = r.pair; sharing = r.sharing ?? sharing;
      onadded(r.worker, r.workers, r.sharing);
      if (app.hereCaps.mesh_projects) void app.mesh.refresh(app.here);
      await tick();
      dialog.focus();
    } catch (err) {
      problem = err instanceof Error ? err.message : 'The device could not be paired.';
      stopped = false; // back to the address and the code
    } finally { pairing = asking = false; }
  }
  function oneWay() { share = false; void pair(); }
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
    <h2 id="aw-title">Add device</h2>
    {#if paired}
      <p class="about">Paired with {paired.name || paired.address}</p>
      {#if made}
        <p class="about" data-testid="pair-made">
          {#if !made.both}This device may use that one. It runs an older Rushes: once it is updated, choose <b>Use both ways</b> on this page.
          {:else if !sharing?.on}This device can use that one, but not the other way round until <b>Others may use this device</b> is on here, under Hardware.{#if sharing?.error} It is off now: {sharing.error}{/if}
          {:else if made.reached === false}This device can use that one, but not the other way round yet: that device gets no answer from this one.
          {:else if made.reached === null}This device can use that one. Whether that one reaches this device shows under Hardware.
          {:else}You may use each other.{/if}
        </p>
        {#if made.both && sharing?.on && made.reached === false}
          <div class="gap">
            {#if firewall?.state && firewall.state !== 'open'}<FirewallStep {firewall} />
            {:else}<p class="about">Check that both are on the same network and that no other security program here blocks Rushes.</p>{/if}
          </div>
        {/if}
      {/if}
      {#if question && !said}<div class="gap"><MeshAsk pair={question} onlater={() => (said = true)} onsaid={() => (said = true)} /></div>{/if}
      <Readiness id={paired.id} />
      <div class="actions end"><button type="button" class="btn" onclick={onclose}>Done</button></div>
    {:else if stopped && firewall}
      <div data-testid="pair-firewall">
        <p class="about"><b>Not paired yet.</b> For others to use this device, its firewall has to let them in first.</p>
        <div class="gap" role="status" aria-live="polite"><FirewallStep {firewall} {asking} /></div>
        <p class="about gap">Or <b>pair one way</b>: this device can use the other one, but not the other way round until it is allowed here, under Hardware.</p>
      </div>
      <div class="actions end">
        <button type="button" class="btn ghost" onclick={onclose}>Cancel</button>
        <button type="button" class="btn" disabled={pairing} onclick={oneWay}>Pair one way</button>
        <button type="button" class="btn primary" disabled={pairing} onclick={() => pair(firewall.state === 'ask')}>{firewall.state === 'ask' ? 'Continue' : 'Try again'}</button>
      </div>
    {:else}
    {#if app.caps.workers}
      <p class="about" id="aw-both"><b>Both devices may then use each other</b>, as part of your device mesh. Each can hand steps of its edits to the other, with the footage they need, over an encrypted connection. A device’s own edits come first there.</p>
    {:else}
      <p class="about">The other device runs Rushes too, on this network. It gets the footage its models need.</p>
    {/if}
    {#if app.caps.workers}
      <div class="field">
        <button class="btn" type="button" aria-disabled={searching} disabled={pairing} onclick={search}>Find devices</button>
        <span role="status">{searching ? 'Searching this network…' : results ? results.note || `Found ${results.workers.length}. Choose a device and check its address.` : ''}</span>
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
        <span class="label">Code shown on that device</span>
        <input class="input mono code" bind:this={codeInput} bind:value={code} type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="123 456" aria-describedby="aw-result" oninput={() => (problem = '')} />
      </label>
      {#if sharing}
        <div class="opt">
          <span id="aw-share">Others may use this device</span>
          <button type="button" class="switch" role="switch" aria-checked={share} aria-labelledby="aw-share" aria-describedby="aw-share-about" disabled={pairing || sharing.on} onclick={() => (share = !share)}></button>
        </div>
        <p class="note" id="aw-share-about">{sharing.on ? 'On now. You can switch it off under Hardware.' : share ? 'Pair switches this on: this device then listens on your network for devices paired with it.' : 'Off: this device uses the other one, and is listed there as not shared.'}</p>
      {/if}
      <p id="aw-result" class="result" class:bad={!!problem || self} role="status" aria-live="polite">
        {#if pairing}Pairing…
        {:else if self}<span>That’s this device. Enter the other device’s address.</span>
        {:else if problem}<Icon name="warn" size={14} /><span>{problem}</span>
        {:else}<span class="hint">On that device: Hardware, switch on Others may use this device, allow it if Rushes asks there, then <b>Show a code</b> (or <span class="mono">rushes worker share</span>). The code lasts two minutes.</span>{/if}
      </p>
      <div class="actions">
        <a href={PAIRING_DOCS_URL} target="_blank" rel="noopener noreferrer">How to share a device</a>
        <button type="button" class="btn ghost" onclick={onclose}>Cancel</button>
        <button type="submit" class="btn primary" disabled={!address || self || digits.length !== 6 || pairing}>Pair</button>
      </div>
    {:else}
      <p class="about" id="aw-result">This version of Rushes takes the address when the studio starts. Set this where you start Rushes, then start the studio again.</p>
      <div class="copy"><pre class="mono">{setting}</pre><button type="button" class="btn sm" onclick={copy}><Icon name={copied ? 'check' : 'copy'} size={14} />{copied ? 'Copied' : 'Copy'}</button></div>
      <div class="actions">
        <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to set up the other device</a>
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
  .opt { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); margin-top: var(--s-6); }
  .note { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .result :global(svg) { flex: none; margin-top: 2px; }
  .copy { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-sm); background: var(--c-hover); }
  .copy pre { flex: 1; min-width: 0; margin: 0; font-size: var(--fs-sm); white-space: pre-wrap; overflow-wrap: anywhere; }
  .actions { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-6); }
  .actions.end { justify-content: flex-end; }
  .gap { margin-top: var(--s-5); }
  .actions a { margin-right: auto; color: var(--c-muted); font-size: var(--fs-sm); }
  .actions a:hover { color: var(--c-text); }
  @media (max-width: 600px) { .actions { flex-wrap: wrap; } .actions a { flex-basis: 100%; } }
  @media (pointer: coarse) { .actions a { display: flex; align-items: center; min-height: var(--h-touch); } }
</style>
