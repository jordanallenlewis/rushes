<script lang="ts">
  // Keep the conversation mounted below the selection, even when browsing checks or history.
  import type { Snippet } from 'svelte';
  import { INSPECTOR, shell, type InspectorTab } from '../lib/shell.svelte';

  let { questions = 0, label = 'Inspector', fallback = 'agent', decisions, item, agent, history }: { questions?: number; label?: string; fallback?: InspectorTab; decisions?: Snippet; item?: Snippet; agent: Snippet; history?: Snippet } = $props();
  const split = $derived(!!(decisions || item));
  const tabs = $derived<{ id: InspectorTab; label: string }[]>([
    ...(decisions ? [{ id: 'decisions' as const, label: 'To check (' + ((shell.slots.checks ?? 0) + questions) + ')' }] : []),
    ...(item ? [{ id: 'item' as const, label: 'Selection' }] : []),
    ...(!split ? [{ id: 'agent' as const, label: 'Conversation' }] : []),
    ...(history ? [{ id: 'history' as const, label: 'History' }] : []),
  ]);
  const tab = $derived.by(() => {
    const want = shell.tab(undefined, fallback);
    return tabs.some(x => x.id === want) ? want : tabs[0].id;
  });
  let inspector: HTMLElement;
  $effect(() => {
    void tab;
    inspector.scrollTop = 0;
    const pane = inspector.querySelector('.pane');
    if (pane) pane.scrollTop = 0;
  });
  let drag = $state<{ x: number; w: number } | null>(null);

  function down(e: PointerEvent) {
    drag = { x: e.clientX, w: shell.inspectorWidth };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }
  function move(e: PointerEvent) {
    if (drag) shell.setWidth(drag.w + (drag.x - e.clientX));
  }
  function key(e: KeyboardEvent) {
    const step = e.shiftKey ? 40 : 10;
    if (e.key === 'ArrowLeft') shell.setWidth(shell.inspectorWidth + step);
    else if (e.key === 'ArrowRight') shell.setWidth(shell.inspectorWidth - step);
    else if (e.key === 'Home') shell.setWidth(INSPECTOR.max);
    else if (e.key === 'End') shell.setWidth(INSPECTOR.min);
    else return;
    e.preventDefault();
  }
  function tabKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    const row = (e.currentTarget as HTMLElement).parentElement;
    const at = tabs.findIndex((x) => x.id === tab) + (e.key === 'ArrowRight' ? 1 : -1);
    shell.setTab(tabs[(at + tabs.length) % tabs.length].id);
    requestAnimationFrame(() => row?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus());
  }
</script>

<aside bind:this={inspector} class="inspector" class:dragging={!!drag} aria-label={label} style:--inspector-w="{shell.inspectorWidth}px">
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <div class="edge" role="separator" aria-orientation="vertical" aria-label="Width of the inspector" aria-valuemin={INSPECTOR.min} aria-valuemax={INSPECTOR.max} aria-valuenow={shell.inspectorWidth} tabindex="0" onpointerdown={down} onpointermove={move} onpointerup={() => (drag = null)} onpointercancel={() => (drag = null)} ondblclick={() => shell.setWidth(INSPECTOR.base)} onkeydown={key}></div>
  {#if tabs.length > 1}
    <div class="tabs">
      <div class="seg" role="tablist" aria-label={label}>
        {#each tabs as x (x.id)}
          <button role="tab" id="insp-tab-{x.id}" aria-selected={tab === x.id} aria-controls="insp-pane" tabindex={tab === x.id ? 0 : -1} onclick={() => shell.setTab(x.id)} onkeydown={tabKey}>{x.label}</button>
        {/each}
      </div>
    </div>
  {/if}
  {#if tab !== 'agent'}<div class="pane" id="insp-pane" role={tabs.length > 1 ? 'tabpanel' : undefined} aria-labelledby={tabs.length > 1 ? `insp-tab-${tab}` : undefined}>
    {#if tab === 'decisions' && decisions}{@render decisions()}{:else if tab === 'item' && item}{@render item()}{:else if tab === 'history' && history}{@render history()}{/if}
  </div>{/if}
  <div class="conversation" class:split hidden={!split && tab !== 'agent'}>{@render agent()}</div>
</aside>

<style>
  .conversation:not([hidden]) { display: flex; flex-direction: column; min-height: 0; flex: 1; }
  .conversation.split { flex: 0 0 40%; border-top: 1px solid var(--c-line); }
  @media (max-width: 600px) {
    .inspector { border-radius: var(--r-lg) var(--r-lg) 0 0; overflow: auto; }
    .conversation.split { flex-basis: 280px; }
    .inspector .pane { flex: 1 0 260px; }
    .inspector .tabs { position: sticky; top: 0; z-index: 2; background: var(--c-surface); padding: 0 var(--s-3); height: 46px; }
  }
  .inspector { position: relative; flex: none; display: flex; flex-direction: column; width: min(38vw, var(--inspector-w)); min-width: 0; min-height: 0; border-left: 1px solid var(--c-line); background: var(--c-surface); }
  .edge { position: absolute; z-index: 5; top: 0; bottom: 0; left: -4px; width: 8px; cursor: col-resize; touch-action: none; }
  .edge::after { content: ''; position: absolute; top: 0; bottom: 0; left: 3px; width: 2px; background: transparent; transition: background var(--m-fast) var(--ease); }
  .edge:hover::after, .edge:focus-visible::after, .dragging .edge::after { background: var(--c-line-strong); }
  .edge:focus-visible { outline: none; }
  .edge:focus-visible::after { background: var(--c-focus); }
  .tabs { flex: none; display: flex; align-items: center; height: var(--w-toolbar); padding: 0 var(--s-5); border-bottom: 1px solid var(--c-line); }
  .tabs .seg { width: 100%; }
  .tabs .seg button { position: relative; flex: 1; padding-inline: var(--s-2); }
  /* a 24 px tab in a 44 px row is pressed on 40 px */
  .tabs .seg button::before { content: ''; position: absolute; inset: -8px 0; }
  .pane { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: auto; }
  @media (pointer: coarse) { .edge { display: none; } .tabs { height: auto; padding-top: var(--s-4); padding-bottom: var(--s-4); } }
</style>
