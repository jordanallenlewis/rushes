<script lang="ts">
  // Signing in happens in the browser, on the site itself: here are the code and the way there. No password is typed here.
  import { onMount, tick } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import Icon from '../Icon.svelte';
  let { why, plain = false, aside = false, first = false }: { why: string; plain?: boolean; /** Beside something that matters more: no main button. */ aside?: boolean; /** The person asked for it just now: the keyboard starts here. */ first?: boolean } = $props();
  const s = $derived(hub.state?.signin); const waiting = $derived(hub.signing && s?.state === 'waiting'); const asked = $derived(hub.signing && s?.state === 'confirm');
  let copied = $state(false); let box = $state<HTMLElement>();
  async function copy() { try { await navigator.clipboard.writeText(s?.code ?? ''); copied = true; setTimeout(() => (copied = false), 1600); } catch { app.toast('info', 'Select the code to copy it.'); } }
  /** The pressed button is gone, so the keyboard goes to what comes next. */
  const next = async () => { await tick(); box?.querySelector<HTMLElement>('.go')?.focus(); };
  async function start() { await hub.signIn(); await next(); }
  let busy = $state(false);
  async function answer(yes: boolean) { busy = true; await hub.answer(yes); busy = false; if (!hub.handle) await next(); }
  async function cancel() { await hub.cancelSignIn(); await next(); }
  onMount(() => { if (first) requestAnimationFrame(() => box?.querySelector<HTMLElement>('.go')?.focus()); });
  // a code that ran out takes its buttons away too: whoever stood on one goes on from the way to a new code
  let was = false;
  $effect.pre(() => { const now = waiting; if (was && !now && box?.contains(document.activeElement)) void next(); was = now; });
</script>

<section class="signin" class:plain aria-label="Sign in" bind:this={box}>
  {#if hub.elsewhere}
    <p>{hub.elsewhereWhy}</p>
  {:else if asked}
    <p class="who go" tabindex="-1" role="alert">Signed in as <b>{s?.handle}</b>. Is this you?</p>
    <p class="quiet">Nothing is saved yet. If you do not know this account, choose No: somebody else may have confirmed the code.</p>
    <div class="row"><button class="btn" class:lg={!plain} disabled={busy} onclick={() => answer(true)}>Yes, this is me</button><button class="btn" class:lg={!plain} disabled={busy} onclick={() => answer(false)}>No</button></div>
  {:else if waiting && s}
    <p id="si-how">Open {hub.site} and check that it shows this code. Then choose Allow there.</p>
    <div class="row">
      <span class="code mono" role="group" data-testid="signin-code" aria-label="Your code: {[...s.code].join(' ')}">{s.code}</span>
      <button class="btn icon ghost" aria-label={copied ? 'Copied' : 'Copy the code'} onclick={copy}><Icon name={copied ? 'check' : 'copy'} /></button>
    </div>
    <div class="row">
      <a class="btn go" class:primary={!aside} href={s.link} target="_blank" rel="noopener noreferrer" aria-describedby="si-how">Open {hub.site}<Icon name="external" size={14} /></a>
      <button class="btn ghost" onclick={cancel}>Cancel</button>
    </div>
    <p class="quiet wait" role="status"><i class="dot" class:still={s.offline} aria-hidden="true"></i>{s.offline ? `${hub.site} does not answer right now. Rushes keeps asking until the code runs out.` : 'Waiting for your answer there. Rushes goes on by itself.'}</p>
  {:else}
    <p>{why}</p>
    {#if hub.signNote}<p class="quiet" role="status">{hub.signNote}</p>{/if}
    {#if hub.signProblem}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{hub.signProblem}</span></p>{/if}
    <div class="row"><button class="btn go" class:lg={!plain} class:primary={plain && !aside} aria-disabled={hub.signing} onclick={start}>{hub.signing ? 'Getting a code…' : hub.signProblem ? 'Get a new code' : 'Sign in'}</button></div>
    <p class="quiet">You sign in or make an account on {hub.site}, in your browser. Rushes never sees your password.{#if !plain}{' '}Looking and getting styles need no account.{/if}</p>
  {/if}
</section>

<style>
  .signin { display: grid; justify-items: start; gap: var(--s-5); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  .signin.plain { padding: 0; background: none; }
  .row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .code { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: 600; letter-spacing: 0.04em; user-select: all; }
  .who { font-size: var(--fs-lg); line-height: var(--lh-lg); overflow-wrap: anywhere; } .who b { font-weight: var(--fw-lg); } .who:focus { outline: none; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .wait { display: flex; align-items: baseline; gap: var(--s-4); }
  .wait .dot { background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  .wait .dot.still { background: transparent; box-shadow: inset 0 0 0 2px var(--c-warning); animation: none; }
  .bad { display: flex; gap: var(--s-3); color: var(--c-danger); }
  .bad :global(svg) { flex: none; margin-top: 2px; }
</style>
