<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  import type { HubAction, HubStatus } from '../lib/localModels';
  import Icon from './Icon.svelte';

  let { status, sending, send }: {
    status: HubStatus; sending: boolean; send: (command: HubAction) => Promise<void>;
  } = $props();
  let remember = $state(false);
  const local = $derived(status.computer === 'local');
  const save = $derived(remember && local && !!status.store_available);

  function paste(form: HTMLFormElement) {
    // Never keep credentials in reactive state or in the field after submission.
    const field = form.querySelector('input')!;
    const token = field.value.trim();
    field.value = '';
    if (token && local && status.id && !sending) void send({ action: 'token', token, id: status.id, save });
  }
</script>

{#if local && status.id}
  {@const id = status.id}
  <div class="signin">
    {#if status.signed_in}
      <button class="btn primary" disabled={sending} onclick={() => send({ action: 'saved', id })}>Use my saved sign-in</button>
    {/if}
    {#if status.browser}
      <button class="btn primary" disabled={sending} onclick={() => send({ action: 'browser', id, save })}><ProductLogo id="huggingface" size={18} />Sign in with Hugging Face<Icon name="external" size={14} /></button>
      <button class="btn" disabled={sending} onclick={() => send({ action: 'device', id })}>Sign in from another browser for this download</button>
    {/if}
    <div class="paste">
      <h4>Paste a token</h4>
      <p>Give it read access to this model only.
        <a href="https://huggingface.co/settings/tokens/new?tokenType=fineGrained" target="_blank" rel="noopener noreferrer">Create a token on Hugging Face <Icon name="external" size={13} /></a>
      </p>
      <form autocomplete="off" onsubmit={e => { e.preventDefault(); paste(e.currentTarget); }}>
        <input class="input" type="password" aria-label="Hugging Face access token" placeholder="Access token" required
          autocomplete="off" autocapitalize="off" spellcheck="false" disabled={sending} />
        <button class="btn primary" disabled={sending}>Use token</button>
      </form>
    </div>
    <button class="btn" disabled={sending} onclick={() => send({ action: 'local', id, save })}><ProductLogo id="huggingface" size={18} />Use my local Hugging Face sign-in</button>
    {#if status.store_available}
      <label><input type="checkbox" bind:checked={remember} disabled={sending} />Save a new sign-in securely on this computer</label>
    {:else}
      <p class="muted">Secure storage is unavailable on this computer.</p>
    {/if}
    <p class="muted t-sm">Unless saved, a new sign-in lasts only until this download ends. It stays on this computer.</p>
  </div>
{:else if status.id && status.computer && status.where && status.browser}
  {@const id = status.id}
  <div class="signin">
    <h4>Allow sign-in on {status.where} for this download?</h4>
    <p>Only {status.where} will receive access. It will forget the sign-in when this download ends.</p>
    <button class="btn primary" disabled={sending} onclick={() => send({ action: 'device', id })}>Allow sign-in on {status.where}</button>
  </div>
{:else}
  <p>Open Local models on {status.where || 'the other computer'} to sign in there.</p>
{/if}

<style>
  .signin, .paste { display: grid; gap: var(--s-3); }
  .paste { padding: var(--s-4); border-radius: var(--r-md); background: var(--c-surface); }
  form, label { display: flex; align-items: center; gap: var(--s-3); }
  form { flex-wrap: wrap; }
  .input { background: var(--c-bg); border-color: var(--c-line); flex: 1 1 185px; min-width: 0; }
  .btn { height: auto; min-height: var(--h-md); white-space: normal; }
</style>
