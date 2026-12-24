<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { sentence } from '../lib/conversation';
</script>

<div class="toasts" aria-live="polite">
  {#each app.toasts as t (t.id)}
    <div class="toast enter {t.kind}" role={t.kind === 'error' ? 'alert' : 'status'}>
      <div>
        <p>{t.text}</p>
        {#if t.fix}<p class="fix">{sentence(t.fix)}</p>{/if}
      </div>
      {#if t.action}{@const action = t.action}<button class="btn sm action" onclick={() => { app.dismiss(t.id); action.run(); }}>{action.label}</button>{/if}
      <button class="btn ghost icon sm" aria-label="Dismiss" onclick={() => app.dismiss(t.id)}>&#x2715;</button>
    </div>
  {/each}
</div>

<style>
  .toasts { position: fixed; right: 20px; bottom: 20px; display: flex; flex-direction: column; gap: 10px; z-index: 60; max-width: 440px; }
  .toast { display: flex; gap: 10px; align-items: flex-start; padding: 12px 12px 12px 16px; border-radius: var(--r-md); background: var(--c-raised); border: 1px solid var(--c-line); box-shadow: var(--e-dialog); }
  .toast.ok { border-color: var(--c-success); }
  .toast.error { border-color: var(--c-danger); }
  .toast > div { flex: 1; min-width: 0; }
  .action { flex: none; }
  @media (max-width: 600px) { .toasts { right: var(--s-5); left: var(--s-5); bottom: calc(var(--h-touch) + var(--s-8) + env(safe-area-inset-bottom)); max-width: none; } }
  .fix { color: var(--c-muted); font-size: var(--fs-sm); margin-top: 4px; }
</style>
