<script lang="ts">
  // One notice on screen, in any of its three weights. CSS transitions move it, so a card that is still arriving can turn
  // round, and a new neighbour pushes it from wherever it is. A swipe to the right, the cross, Escape or Delete close it.
  import { onMount, untrack } from 'svelte';
  import { howFar, life, spoken, swiped, type Notice } from '../lib/noticeModel';
  import { notices } from '../lib/notices.svelte';
  import Icon from './Icon.svelte';

  let { n, y, held, slim = false, most = Infinity, onheight, onleft }: { n: Notice; y: number; held: boolean; /** one line, where a page has no room for a card */ slim?: boolean; most?: number; onheight: (id: number, h: number, slim: boolean) => void; onleft: (id: number) => void } = $props();
  let el: HTMLElement;
  let here = $state(false);
  let drag = $state(0);
  let dragging = $state(false);
  let height = $state(0);
  const low = $derived(!slim && height > most);
  const short = $derived(n.title ?? n.text);
  const at = $derived(n.progress ? howFar(n.progress) : null);
  const icon = $derived(n.weight === 'progress' ? 'download' : n.tone === 'ok' ? 'check' : n.tone === 'error' ? 'warn' : null);

  /** The height it wants, also where there is less room and it scrolls. */
  const tall = () => (low ? el.scrollHeight : el.offsetHeight);
  const say = () => { height = tall(); onheight(n.id, height, slim); };
  onMount(() => {
    say(); // forces the first layout too, so the arrival below is a transition
    here = true;
  });
  $effect(() => {
    void slim;
    untrack(say);
    if (typeof ResizeObserver !== 'function') return;
    const seen = new ResizeObserver(() => say());
    seen.observe(el);
    const what = el.querySelector('.what');
    if (what) seen.observe(what); // it grows inside a card that is held low
    return () => seen.disconnect();
  });

  // the time it has left runs only while nobody points at it, is in it, or could not see it
  let left = 0;
  let for_ = -1;
  $effect(() => {
    const ms = life(n, slim);
    if (ms === null || n.leaving) return;
    if (for_ !== n.at) { for_ = n.at; left = ms; }
    if (held || dragging) return;
    const from = performance.now();
    const covered = () => !!document.fullscreenElement || !!document.querySelector('[aria-modal="true"], dialog[open]');
    let timer = setTimeout(function up() {
      if (document.hidden || covered()) { timer = setTimeout(up, 1000); return; }
      onleft(n.id);
      notices.dismiss(n.id, 'time');
    }, left);
    return () => { clearTimeout(timer); left = Math.max(1500, left - (performance.now() - from)); };
  });

  function close(by: 'person' = 'person') { onleft(n.id); notices.dismiss(n.id, by); }
  function keys(e: KeyboardEvent) {
    if (e.key !== 'Escape' && e.key !== 'Delete' && e.key !== 'Backspace') return;
    e.preventDefault();
    e.stopPropagation();
    close();
  }
  let x0 = 0; let t0 = 0; let y0 = 0;
  function down(e: PointerEvent) {
    if (e.button || (e.target as Element).closest('button, a')) return;
    x0 = e.clientX; y0 = e.clientY; t0 = performance.now();
    dragging = true;
    el.setPointerCapture?.(e.pointerId);
  }
  function move(e: PointerEvent) {
    if (!dragging) return;
    const dx = e.clientX - x0;
    if (!drag && Math.abs(dx) < 4 && Math.abs(e.clientY - y0) < 4) return;
    drag = dx > 0 ? dx : -Math.sqrt(-dx) * 2; // the other way it gives a little and holds
  }
  function up() {
    if (!dragging) return;
    dragging = false;
    if (swiped(drag, drag / Math.max(1, performance.now() - t0))) close(); else drag = 0;
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_no_noninteractive_tabindex -->
<!-- the stack says it aloud (NoticeStack), so the card itself is no live region -->
<div
  class="notice {n.tone} {n.weight}" class:here class:leaving={n.leaving} class:dragging class:low class:slim bind:this={el}
  role={n.tone === 'error' ? 'alert' : 'status'} aria-live="off" aria-label={n.title ?? undefined} tabindex="-1"
  data-notice={n.key ?? n.id} style="--y:{y}px;--drag:{drag}px" style:max-height={low ? `${most}px` : undefined} inert={n.leaving}
  onkeydown={keys} onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}
>
  {#if icon}<span class="mark"><Icon name={icon} size={16} /></span>{/if}
  {#if slim}
    <button class="line" title={spoken(n)} aria-label="{short} Open the list of notices" onclick={() => notices.show(true)}><span>{short}</span></button>
    {#if n.main && n.weight !== 'progress'}<button class="btn sm" onclick={() => { onleft(n.id); notices.answer(n.id); }}>{n.main.label}</button>{/if}
  {:else}
  <div class="what">
    {#if n.title}<p class="title">{n.title}</p>{/if}
    <p class="text">{n.text}{#if n.times > 1}<span class="times">{' '}({n.times} times)</span>{/if}</p>
    {#if n.fix}<p class="fix">{n.fix}</p>{/if}
    {#if n.progress}
      <div class="bar" class:unknown={at === null} role="progressbar" aria-label={n.title ?? n.text} aria-valuemin={0} aria-valuemax={100} aria-valuenow={at === null ? undefined : Math.round(at * 100)} aria-valuetext={n.progress.text || undefined}><i style="transform:scaleX({at ?? 1})"></i></div>
      {#if n.progress.text}<p class="fix num">{n.progress.text}</p>{/if}
    {/if}
    {#if n.link}<a class="link" href={n.link.href} target="_blank" rel="noopener noreferrer">{n.link.label}<Icon name="external" size={12} /></a>{/if}
    {#if n.main || (n.later && n.weight !== 'note')}
      <div class="acts">
        {#if n.main}<button class="btn" class:primary={n.weight === 'card'} onclick={() => { onleft(n.id); notices.answer(n.id); }}>{n.main.label}</button>{/if}
        {#if n.later}<button class="btn" class:ghost={!!n.main} onclick={() => close()}>{n.later.label}</button>{/if}
      </div>
    {/if}
  </div>
  {/if}
  <button class="btn ghost icon sm close" aria-label={n.weight === 'progress' ? 'Hide' : 'Dismiss'} title={n.weight === 'progress' ? 'Hide. It goes on, and the bell has it' : 'Dismiss'} onclick={() => close()}><Icon name="x" size={14} /></button>
</div>

<style>
  .notice {
    position: absolute; top: 0; right: 0; display: flex; align-items: flex-start; gap: var(--s-4); width: 100%; padding: var(--s-5) var(--s-4) var(--s-5) var(--s-6);
    border-radius: var(--r-md); background: var(--c-raised); box-shadow: var(--e-pop); color: var(--c-text);
    /* it comes from the side by no more than what is free beside it */
    --travel: var(--s-5);
    pointer-events: auto; touch-action: pan-y; outline: none;
    transform: translate3d(calc(var(--drag) + var(--travel)), var(--y), 0); opacity: 0;
    transition: transform var(--m-panel) var(--ease-panel), opacity var(--m-fast) var(--ease);
  }
  .notice.low { overflow: hidden auto; overscroll-behavior: contain; }
  .notice.here { transform: translate3d(var(--drag), var(--y), 0); opacity: 1; }
  .notice.leaving { z-index: -1; transform: translate3d(calc(var(--drag) + var(--travel)), var(--y), 0); opacity: 0; transition: transform var(--m-exit) var(--ease-exit), opacity var(--m-exit) var(--ease-exit); }
  .notice.dragging { transition: none; cursor: grabbing; }
  /* one line: what it says, its action where there is room, and the cross */
  .notice.slim { align-items: center; gap: var(--s-3); --travel: 0px; height: var(--h-md); padding: 0 var(--s-2) 0 var(--s-5); container-type: inline-size; }
  .slim .mark { margin-top: 0; }
  .line { flex: 1; min-width: 0; height: 100%; padding: 0; border: 0; background: transparent; color: var(--c-text); overflow: hidden; text-align: left; }
  .line span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .slim .btn { flex: none; margin: 0; }
  @container (max-width: 259px) { .slim .btn:not(.close) { display: none; } }
  .notice:focus-visible { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .mark { flex: none; display: grid; margin-top: 1px; color: var(--c-muted); }
  .ok .mark { color: var(--c-success); }
  .error .mark { color: var(--c-danger); }
  .what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .title { font-weight: 600; text-wrap: balance; }
  .title + .text { margin-top: var(--s-1); color: var(--c-muted); }
  .text { text-wrap: pretty; }
  .times { color: var(--c-muted); }
  .fix { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .num { font-variant-numeric: tabular-nums; }
  .link { display: inline-flex; align-items: center; min-height: 24px; gap: var(--s-2); margin-top: var(--s-2); color: var(--c-text); font-size: var(--fs-sm); text-underline-offset: 3px; }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-5); }
  .acts .btn { height: var(--h-md); }
  .note .acts { margin-top: var(--s-4); }
  .note .acts .btn { height: var(--h-sm); }
  .close { position: relative; flex: none; margin-top: -3px; color: var(--c-muted); }
  /* the cross is small and its target is not */
  .close::after { content: ''; position: absolute; inset: -10px; }
  .bar { height: 4px; margin-top: var(--s-4); border-radius: var(--r-xs); background: var(--c-line); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--c-text); transform-origin: left; transition: transform var(--m-progress) linear; }
  .bar.unknown i { opacity: 0.35; }
  @media (pointer: coarse) {
    .close { margin: calc(-1 * var(--s-4)) calc(-1 * var(--s-3)) 0 0; }
    .close::after { content: none; }
    .notice.slim { height: var(--h-touch); padding-right: 0; }
    .slim .close { margin: 0; }
    /* a narrow place on a phone: two short lines instead of half of one */
    .line span { display: -webkit-box; font-size: var(--fs-sm); line-height: var(--lh-sm); white-space: normal; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
    .link { min-height: var(--h-touch); margin-top: 0; }
    .acts .btn, .note .acts .btn { height: var(--h-touch); }
  }
  /* less motion: no travel, a short fade only */
  @media (prefers-reduced-motion: reduce) { .notice, .notice.leaving { transform: translate3d(0, var(--y), 0); } }
  :global(:root[data-motion='reduce']) .notice, :global(:root[data-motion='reduce']) .notice.leaving { transform: translate3d(0, var(--y), 0); }
</style>
