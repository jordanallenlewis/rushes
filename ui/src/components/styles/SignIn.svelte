<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import Icon from '../Icon.svelte';
  import ToAccount from './ToAccount.svelte';

  let { why, plain = false, aside = false, first = false, dismiss }: {
    why: string; plain?: boolean; aside?: boolean; first?: boolean; dismiss?: () => void;
  } = $props();
  const s = $derived(hub.state?.signin);
  const waiting = $derived(hub.signing && !hub.starting && s?.state === 'waiting');
  const asked = $derived(hub.signing && !hub.starting && s?.state === 'confirm');
  const uid = $props.id();
  let copied = $state(false); let box = $state<HTMLElement>(); let busy = $state(false);
  async function copy() {
    try { await navigator.clipboard.writeText(s?.code ?? ''); copied = true; setTimeout(() => (copied = false), 1600); }
    catch { app.toast('info', 'Select the code to copy it.'); }
  }
  async function next() {
    await tick();
    if (document.activeElement === document.body || box?.contains(document.activeElement)) box?.querySelector<HTMLElement>('.go')?.focus();
  }
  async function start(method: 'browser' | 'code' = 'browser', session = false) {
    await hub.signIn(method, session, true);
    await next();
  }
  async function answer(yes: boolean) {
    busy = true;
    await hub.answer(yes);
    busy = false;
    if (!hub.signedIn) await next();
  }
  async function cancel() {
    if (hub.signing) await hub.cancelSignIn();
    if (dismiss) dismiss(); else await next();
  }
  onMount(() => { if (first) requestAnimationFrame(() => box?.querySelector<HTMLElement>('.go')?.focus()); });
  // Enter must never confirm an account just because the question replaced the waiting controls.
  $effect.pre(() => {
    void waiting; void asked; void hub.starting;
    if (box?.contains(document.activeElement)) void next();
  });
</script>

<section class="signin" class:plain aria-label="Sign in" bind:this={box}>
  {#if hub.elsewhere}
    <p>{hub.elsewhereWhy}</p>
  {:else if hub.signedIn && !hub.handle}
    <p>Choose a public name on {hub.site} before you post.</p>
    <div class="row"><ToAccount /><button class="btn" onclick={() => hub.look()}>Check again</button></div>
  {:else if asked}
    <p class="who go" tabindex="-1" role="alert"><b>{s?.label || s?.handle}</b>. Is this you?</p>
    <p class="quiet">Choose No if you do not recognise this account.</p>
    <div class="row">
      <button class="btn" disabled={busy} onclick={() => answer(true)}>Yes, this is me</button>
      <button class="btn" disabled={busy} onclick={() => answer(false)}>No</button>
    </div>
  {:else if waiting && s && s.method !== 'browser'}
    <p id={uid}>On another device, enter this code on {hub.site}. Check that both screens match before you allow access.</p>
    <div class="row">
      <span class="code mono" role="group" data-testid="signin-code" aria-label="Your code: {[...s.code].join(' ')}">{s.code}</span>
      <button class="btn icon ghost" aria-label={copied ? 'Copied' : 'Copy the code'} onclick={copy}><Icon name={copied ? 'check' : 'copy'} /></button>
    </div>
    <div class="row">
      <a class="btn go" href={s.link} target="_blank" rel="noopener noreferrer" aria-describedby={uid}>{hub.site}/hub/device<Icon name="external" size={14} /></a>
      <button class="btn ghost" onclick={cancel}>Cancel</button>
    </div>
    <p class="quiet" role="status">{s.offline ? `${hub.site} does not answer right now. Rushes will keep trying.` : 'Never enter a code someone sent you.'}</p>
  {:else if waiting || hub.starting}
    <p class="wait" role="status"><i class="dot" aria-hidden="true"></i>{hub.starting ? 'Opening your browser…' : 'Waiting for your browser…'}</p>
    <p class="quiet">Confirm your account on {hub.site}. Rushes will bring you back here.</p>
    <div class="row">
      {#if !hub.starting}
        <button class="btn go" onclick={() => start('browser', s?.session_only)}>Open again<Icon name="external" size={14} /></button>
        <button class="btn" onclick={() => start('code', s?.session_only)}>Use another device</button>
      {/if}
      <button class="btn ghost" class:go={hub.starting} onclick={cancel}>Cancel</button>
    </div>
  {:else}
    {#if why}<p>{why}</p>{/if}
    {#if hub.state?.store_locked && !hub.locked}<p class="quiet">Your saved sign-in is locked. Unlock the credential store or choose a temporary sign-in.</p>{/if}
    {#if hub.signNote}<p class="quiet" role="status">{hub.signNote}</p>{/if}
    {#if hub.signProblem}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{hub.signProblem}</span></p>{/if}
    <div class="row">
      {#if hub.locked || hub.state?.store_locked}
        <button class="btn go" onclick={() => start()}>Unlock</button>
        <button class="btn" onclick={() => start('browser', true)}>This session only</button>
      {:else}
        <button class="btn go" class:lg={!plain} class:primary={!aside} disabled={hub.signing} onclick={() => start()}>{hub.signProblem ? 'Start again' : 'Sign in'}<Icon name="external" size={14} /></button>
        {#if hub.signProblem}<button class="btn" onclick={() => start('code')}>Use another device</button>{/if}
      {/if}
      {#if dismiss}<button class="btn ghost" onclick={cancel}>Keep editing</button>{/if}
    </div>
    {#if hub.locked || hub.state?.store_locked}<p class="quiet">Rushes forgets a temporary sign-in when you quit.</p>
    {:else if !aside}<p class="quiet">Opens {hub.site} in your browser. Your videos stay here.</p>{/if}
  {/if}
</section>

<style>
  .signin { display: grid; grid-template-columns: minmax(0, 1fr); justify-items: start; gap: var(--s-5); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); overflow-wrap: anywhere; }
  .signin.plain { padding: 0; background: none; }
  .row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); max-width: 100%; }
  .row .btn { max-width: 100%; white-space: normal; height: auto; min-height: var(--h-md); }
  .code { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: 600; letter-spacing: 0.04em; user-select: all; }
  .who { font-size: var(--fs-lg); line-height: var(--lh-lg); } .who b { font-weight: var(--fw-lg); } .who:focus { outline: none; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .wait { display: flex; gap: var(--s-4); align-items: center; font-weight: 550; }
  .wait .dot { flex: none; background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  .bad { display: flex; gap: var(--s-3); color: var(--c-danger); }
  .bad :global(svg) { flex: none; margin-top: 2px; }
  @media (pointer: coarse) { .row .btn { min-height: var(--h-touch); } }
</style>
