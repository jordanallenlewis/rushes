<script lang="ts">
  // Sign-off in the toolbar: one button that says how far it is ("Signed 1/3"), and a popover with a row per group
  // (Cut, Look, Package). A row has its state, an optional note and a Sign button.
  import { app } from '../lib/app.svelte';
  import { popIn, popOut } from '../lib/motion';
  import type { SignoffGroup, SignoffStatus } from '../lib/types';
  import { signoffView } from '../lib/reviewModel';
  import { stepInSentence, stepLower } from '../lib/stepNames';
  import Icon from './Icon.svelte';
  import { closeOnLeave } from '../lib/focusTrap';

  let { take, profile, status, onchange, readOnly = false }: { take: string; profile: string; status: SignoffStatus | null; onchange: (s: SignoffStatus) => void; readOnly?: boolean } = $props();
  let open = $state(false);
  let notes = $state<Record<string, string>>({});
  let busy = $state<string | null>(null);
  let wrap = $state<HTMLDivElement>();
  let button = $state<HTMLButtonElement>();

  const names: Record<string, string> = { cut: 'Cut', look: 'Look', package: 'Package' };
  const signed = $derived(status?.groups.filter((g) => g.state === 'signed').length ?? 0);
  const stale = $derived(status?.groups.some((g) => g.state === 'stale') ?? false);
  function detail(g: SignoffGroup): string {
    const v = signoffView(g);
    if (v === 'signed') return 'signed';
    if (v === 'stale') return `stale${g.changed.length ? ` · ${g.changed.map(stepLower).join(', ')}` : ''}`;
    return g.missing.length ? `missing · needs ${stepInSentence(g.missing[g.missing.length - 1])} first` : 'not signed';
  }
  const why = (g: SignoffGroup) => (g.can_sign ? `Covers ${g.stages.map(stepLower).join(', ')}` : g.missing.length ? `Run up to ${stepInSentence(g.missing[g.missing.length - 1])} first` : 'Sign the groups before it first');
  async function sign(g: SignoffGroup) {
    if (busy || !g.can_sign || readOnly) return;
    busy = g.group;
    try {
      onchange(await app.client.sign(take, profile, g.group, notes[g.group] ?? g.note ?? ''));
      app.toast('ok', `${names[g.group]} signed off`);
    } catch (e) {
      app.error(e, `Could not sign ${g.group}`);
    } finally {
      busy = null;
    }
  }
  function close(focus = true) {
    open = false;
    if (focus) button?.focus();
  }
  function outside(e: PointerEvent) {
    if (open && wrap && !wrap.contains(e.target as Node)) close(false);
  }
  // Escape closes it from wherever the focus is
  function escape(e: KeyboardEvent) {
    if (!open || e.key !== 'Escape') return;
    e.stopPropagation();
    close();
  }
</script>

<svelte:window onpointerdown={outside} onkeydowncapture={escape} />

<div class="so" bind:this={wrap} use:closeOnLeave={() => close(false)}>
  <button class="btn ghost" bind:this={button} disabled={!status} aria-haspopup="dialog" aria-expanded={open} title="Sign off the cut, the look and the package" onclick={() => (open = !open)}>
    {#if status}{#if stale}<i class="dot stale"></i>{/if}Signed <span class="num">{signed}/{status.groups.length}</span>{:else}Sign-off{/if}<Icon name="chevron-down" size={12} />
  </button>
  {#if open && status}
    <div class="pop popover" role="dialog" aria-label="Sign-off" tabindex="-1" {@attach (el) => (el as HTMLElement).focus()} in:popIn out:popOut>
      {#each status.groups as g (g.group)}
        {@const v = signoffView(g)}
        <div class="row" role="group" aria-label="Sign off {names[g.group]}" data-group={g.group} data-state={v}>
          <i class="dot {v}"></i>
          <span class="copy" title={why(g)}><b>{names[g.group]}</b><small>{detail(g)}</small></span>
          <input class="input" placeholder="Note (optional)" aria-label="Note for {names[g.group]}" disabled={!g.can_sign} value={notes[g.group] ?? g.note ?? ''} oninput={(e) => (notes = { ...notes, [g.group]: e.currentTarget.value })} onkeydown={(e) => { if (e.key === 'Enter' && g.can_sign) void sign(g); }} />
          <button class="btn sm" disabled={!g.can_sign || readOnly} aria-busy={busy === g.group} title={readOnly ? 'Read-only: the profile of this run is not installed here' : g.can_sign ? '' : why(g)} onclick={() => sign(g)}>{v === 'signed' ? 'Sign again' : 'Sign'}</button>
        </div>
      {/each}
    </div>
  {/if}
</div>

<style>
  .so { position: relative; }
  .pop { position: absolute; z-index: 50; top: calc(100% + var(--s-3)); right: 0; width: 27.5rem; max-width: calc(100vw - var(--s-6)); padding: var(--s-3); animation: none; outline: none; }
  .row { display: grid; grid-template-columns: 8px 132px minmax(0, 1fr) auto; align-items: center; gap: var(--s-4); min-height: 44px; padding: 0 var(--s-3); border-radius: var(--r-sm); }
  .copy { display: flex; flex-direction: column; min-width: 0; }
  .copy b { font-weight: 550; }
  .copy small { overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: var(--one-line); }
  .row[data-state='stale'] small { color: var(--c-warning); }
  .dot.signed { background: var(--c-success); }
  .dot.stale { background: transparent; box-shadow: inset 0 0 0 2px var(--c-warning); }
  .dot.missing { background: transparent; box-shadow: inset 0 0 0 1.5px var(--c-faint); }
  .input { height: var(--h-sm); min-width: 0; background: var(--c-hover); }
  @media (pointer: coarse) {
    .row { gap: var(--s-4); padding: var(--s-2) var(--s-3); }
    .input { height: var(--h-touch); }
  }
  @media (max-width: 37.5em) {
    .pop { position: fixed; top: calc(var(--w-toolbar) + var(--s-3)); right: var(--s-4); left: var(--s-4); width: auto; max-width: none; }
    .row { grid-template-columns: 8px minmax(0, 1fr) auto; }
    .row .input { grid-column: 2 / -1; grid-row: 2; }
  }
</style>
