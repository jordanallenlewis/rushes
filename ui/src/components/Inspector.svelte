<script lang="ts">
  // The inspector: the right-hand pane of a project, 320 px (280 to 420 by dragging its edge, or with the arrow keys on
  // it). Two tabs: Item is what is selected in the view, Agent is what the agent did and asks.
  import type { Snippet } from 'svelte';
  import { INSPECTOR, shell, type InspectorTab } from '../lib/shell.svelte';

  let { label = 'Inspector', fallback = 'agent', item, agent }: { label?: string; fallback?: InspectorTab; item?: Snippet; agent: Snippet } = $props();
  const tab = $derived(item ? shell.tab(undefined, fallback) : 'agent');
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
    const tabs = (e.currentTarget as HTMLElement).parentElement;
    shell.setTab(tab === 'item' ? 'agent' : 'item');
    requestAnimationFrame(() => tabs?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus());
  }
</script>

<aside class="inspector" class:dragging={!!drag} aria-label={label} style:--inspector-w="{shell.inspectorWidth}px">
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <div class="edge" role="separator" aria-orientation="vertical" aria-label="Width of the inspector" aria-valuemin={INSPECTOR.min} aria-valuemax={INSPECTOR.max} aria-valuenow={shell.inspectorWidth} tabindex="0" onpointerdown={down} onpointermove={move} onpointerup={() => (drag = null)} onpointercancel={() => (drag = null)} ondblclick={() => shell.setWidth(INSPECTOR.base)} onkeydown={key}></div>
  {#if item}
    <div class="tabs">
      <div class="seg" role="tablist" aria-label={label}>
        <button role="tab" id="insp-tab-item" aria-selected={tab === 'item'} aria-controls="insp-pane" tabindex={tab === 'item' ? 0 : -1} onclick={() => shell.setTab('item')} onkeydown={tabKey}>Item</button>
        <button role="tab" id="insp-tab-agent" aria-selected={tab === 'agent'} aria-controls="insp-pane" tabindex={tab === 'agent' ? 0 : -1} onclick={() => shell.setTab('agent')} onkeydown={tabKey}>Agent</button>
      </div>
    </div>
  {/if}
  <div class="pane" id="insp-pane" role={item ? 'tabpanel' : undefined} aria-labelledby={item ? `insp-tab-${tab}` : undefined}>
    {#if tab === 'item' && item}{@render item()}{/if}
    <div class="conversation" hidden={tab !== 'agent'}>{@render agent()}</div>
  </div>
</aside>

<style>
  .conversation:not([hidden]) { display: contents; }
  .inspector { position: relative; flex: none; display: flex; flex-direction: column; width: var(--inspector-w); min-width: 0; min-height: 0; border-left: 1px solid var(--c-line); background: var(--c-surface); }
  .edge { position: absolute; z-index: 5; top: 0; bottom: 0; left: -4px; width: 8px; cursor: col-resize; touch-action: none; }
  .edge::after { content: ''; position: absolute; top: 0; bottom: 0; left: 3px; width: 2px; background: transparent; transition: background var(--m-fast) var(--ease); }
  .edge:hover::after, .edge:focus-visible::after, .dragging .edge::after { background: var(--c-line-strong); }
  .edge:focus-visible { outline: none; }
  .edge:focus-visible::after { background: var(--c-accent); }
  .tabs { flex: none; display: flex; align-items: center; height: var(--w-toolbar); padding: 0 var(--s-5); border-bottom: 1px solid var(--c-line); }
  .tabs .seg { width: 100%; }
  .tabs .seg button { flex: 1; }
  .pane { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
  @media (pointer: coarse) { .edge { display: none; } .tabs { height: auto; padding-top: var(--s-4); padding-bottom: var(--s-4); } }
</style>
