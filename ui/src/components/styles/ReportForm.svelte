<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { focusTrap } from '../../lib/focusTrap';
  import { hub } from '../../lib/hub.svelte';
  import { REASONS, trouble } from '../../lib/styleWords';
  import SignIn from './SignIn.svelte';
  import ToAccount from './ToAccount.svelte';
  let { style, version, what, onclose }: { style: string; /** The one on the page: what was wrong with it may be gone in the next. */ version?: number; what: { type?: 'comment' | 'rating'; id?: string; name: string }; onclose: () => void } = $props();
  let reason = $state(''); let note = $state(''); let busy = $state(false); let bad = $state(''); let you = $state(false);
  async function send(e: SubmitEvent) {
    e.preventDefault(); if (!reason || busy) return;
    busy = true; bad = ''; you = false;
    try { await app.client.styleReport(style, { reason, note: note.trim(), ...(what.type ? { type: what.type, id: what.id } : version ? { version } : {}) }); app.toast('ok', 'Reported. A person will look at it.'); onclose(); } catch (err) { const t = trouble(err); you = t.kind === 'you'; bad = `${t.title}. ${t.text}`; } finally { busy = false; }
  }
</script>

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="report dialog" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="rp-title" use:focusTrap={onclose}>
  <h2 id="rp-title">Report {what.name}</h2>
  {#if !hub.handle}
    <SignIn why="Sign in to report something. Your handle is seen only by the people who run the site." />
    <div class="acts"><button class="btn ghost" onclick={onclose}>Cancel</button></div>
  {:else}
    <form onsubmit={send}>
      <label><span>What is wrong?</span><select class="input" data-first bind:value={reason}><option value="" disabled>Choose a reason</option>{#each Object.entries(REASONS) as [id, label] (id)}<option value={id}>{label}</option>{/each}</select></label>
      <label><span>Anything that helps (optional)</span><textarea class="input" rows="3" maxlength="1000" bind:value={note}></textarea></label>
      <p class="quiet">Only the people who run the site read this. Nothing disappears by itself: a person decides.</p>
      {#if bad}<p class="bad" role="alert">{bad}</p>{#if you}<ToAccount />{/if}{/if}
      <div class="acts"><button type="button" class="btn ghost" onclick={onclose}>Cancel</button><button class="btn primary" disabled={!reason || busy}>{busy ? 'Sending…' : 'Report'}</button></div>
    </form>
  {/if}
</div>

<style>
  .scrim { z-index: 60; }
  .report { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; display: grid; gap: var(--s-6); width: min(480px, calc(100vw - var(--s-8))); max-height: calc(100dvh - var(--s-8)); overflow: auto; padding: var(--s-7); }
  form { display: grid; gap: var(--s-6); }
  label { display: grid; gap: var(--s-3); }
  .input { width: 100%; border-color: var(--c-line-strong); }
  textarea.input { height: auto; padding: var(--s-4); resize: vertical; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); }
  .acts { display: flex; justify-content: flex-end; gap: var(--s-4); }
</style>
