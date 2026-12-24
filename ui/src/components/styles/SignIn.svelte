<script lang="ts">
  // Signing in happens in the browser, on the site itself: here are the code and the way there. No password is typed here.
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import Icon from '../Icon.svelte';
  let { why }: { why: string } = $props();
  const s = $derived(hub.state?.signin); const waiting = $derived(hub.signing && s?.state === 'waiting');
  let copied = $state(false);
  async function copy() { try { await navigator.clipboard.writeText(s?.code ?? ''); copied = true; setTimeout(() => (copied = false), 1600); } catch { app.toast('info', 'Select the code to copy it.'); } }
</script>

<section class="signin" aria-label="Sign in" aria-live="polite">
  {#if waiting && s}
    <p>Open the site and check that it shows this code. Then confirm there.</p>
    <div class="row">
      <output class="code mono" data-testid="signin-code">{s.code}</output>
      <button class="btn icon ghost" aria-label={copied ? 'Copied' : 'Copy the code'} onclick={copy}><Icon name={copied ? 'check' : 'copy'} /></button>
    </div>
    <div class="row">
      <a class="btn primary" href={s.link} target="_blank" rel="noopener noreferrer">Open the site<Icon name="external" size={14} /></a>
      <button class="btn ghost" onclick={() => hub.cancelSignIn()}>Cancel</button>
    </div>
    <p class="quiet">Waiting for you to confirm. This page goes on by itself.</p>
  {:else}
    <p>{why}</p>
    {#if hub.signProblem}<p class="bad"><Icon name="warn" size={14} />{hub.signProblem}</p>{/if}
    <div class="row"><button class="btn lg" disabled={hub.signing} onclick={() => hub.signIn()}>{hub.signing ? 'Getting a code…' : hub.signProblem ? 'Get a new code' : 'Sign in'}</button><span class="quiet">Opens in your browser. No account is needed to look or to get styles.</span></div>
  {/if}
</section>

<style>
  .signin { display: grid; justify-items: start; gap: var(--s-5); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  .row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .code { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: 600; letter-spacing: 0.04em; user-select: all; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { display: flex; align-items: center; gap: var(--s-3); color: var(--c-danger); }
</style>
