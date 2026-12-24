<script lang="ts">
  // The cards on screen: under the toolbar at the right, below the bell they come from, the newest on top. There the
  // timeline and the transport stay free. A phone shows one at a time. Dialogs and menus are drawn over them.
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { fits, MAX_SHOWN, places, spoken, type Notice } from '../lib/noticeModel';
  import { notices, watchPlayback } from '../lib/notices.svelte';
  import { shell } from '../lib/shell.svelte';
  import NoticeCard from './NoticeCard.svelte';

  const GAP = 8;
  /** What a card may never lie on. */
  const CLEAR = '.tl, .ctrl, .phone-bar, .select-bar';
  let root = $state<HTMLElement>();
  let heights = $state<Record<number, number>>({});
  let top = $state(52);
  let limit = $state(Infinity);
  let over = $state(false);
  let inside = $state(false);
  const cards = $derived(notices.cards);
  const at = $derived(places(cards, heights, GAP));
  const height = $derived(cards.reduce((h, c) => (c.leaving ? h : Math.max(h, at[c.id] + (heights[c.id] ?? 0))), 0));

  function measure() {
    const bar = document.querySelector('.toolbar')?.getBoundingClientRect();
    top = bar && bar.height ? Math.round(bar.bottom) + GAP : 52;
    const mine = root?.getBoundingClientRect();
    limit = Infinity;
    if (!mine || !mine.width) return;
    for (const el of document.querySelectorAll(CLEAR)) {
      const r = el.getBoundingClientRect();
      if (r.width && r.height && r.right > mine.left && r.left < mine.right && r.top > top) limit = Math.min(limit, r.top - top - GAP);
    }
  }
  // measured when a card comes and when the page under it changes
  $effect(() => { void app.route; void cards.length; void shell.phone; void tick().then(measure); });
  $effect(() => { notices.setRoom(shell.phone ? 1 : Math.min(MAX_SHOWN, limit === Infinity ? MAX_SHOWN : fits(cards, heights, GAP, limit) + (cards.length < MAX_SHOWN && height + 96 < limit ? 1 : 0))); });

  // said once per notice and state, errors at once
  let polite = $state('');
  let now = $state('');
  let said: Record<number, string> = {};
  let hush: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    for (const c of cards) {
      const mark = `${c.at}/${c.weight}/${c.tone}/${c.weight === 'progress' ? c.title : c.text}`;
      if (c.leaving || said[c.id] === mark) continue;
      said[c.id] = mark;
      if (c.tone === 'error') now = spoken(c); else polite = spoken(c);
      // said is said: it does not stay behind for somebody who reads through the page
      clearTimeout(hush);
      hush = setTimeout(() => { polite = now = ''; }, 5000);
    }
  });

  const setHeight = (id: number, h: number) => { if (heights[id] !== h) heights = { ...heights, [id]: h }; };
  // the keyboard goes on to the next card, or back to where it was
  let before: HTMLElement | null = null;
  function left(id: number) {
    if (!root?.contains(document.activeElement)) return;
    const next = cards.find((c) => c.id !== id && !c.leaving);
    if (next) card(next)?.focus(); else if (before?.isConnected) before.focus(); else (document.activeElement as HTMLElement).blur();
  }
  const card = (n: Notice) => root?.querySelector<HTMLElement>(`[data-notice="${CSS.escape(String(n.key ?? n.id))}"]`);
  // the shortcut: to the newest card, or to the list when none is on screen
  let asked = notices.jump;
  $effect(() => {
    const j = notices.jump;
    if (j === asked) return;
    asked = j;
    const first = cards.find((c) => !c.leaving);
    if (first && !root?.contains(document.activeElement)) { before = document.activeElement as HTMLElement | null; card(first)?.focus(); }
    else notices.show();
  });
  function arrows(e: KeyboardEvent) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const all = [...(root?.querySelectorAll<HTMLElement>('.notice:not(.leaving)') ?? [])];
    const i = all.findIndex((c) => c.contains(document.activeElement));
    if (i < 0) return;
    e.preventDefault(); e.stopPropagation();
    all[(i + (e.key === 'ArrowDown' ? 1 : -1) + all.length) % all.length]?.focus();
  }

  onMount(() => {
    const stop = watchPlayback();
    measure();
    return stop;
  });
</script>

<svelte:window onresize={measure} />

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section
  class="notices" aria-label="Notices" bind:this={root} style="top:{top}px;height:{height}px"
  onpointerenter={() => (over = true)} onpointerleave={() => (over = false)}
  onfocusin={() => (inside = true)} onfocusout={(e) => (inside = !!root?.contains(e.relatedTarget as Node | null))} onkeydown={arrows}
>
  {#each cards as n (n.id)}<NoticeCard {n} y={at[n.id] ?? 0} held={over || inside} onheight={setHeight} onleft={left} />{/each}
</section>
<div class="sr-only" aria-live="polite" data-testid="notices-said">{polite}</div>
<div class="sr-only" aria-live="assertive" data-testid="notices-said-now">{now}</div>

<style>
  .notices { position: fixed; z-index: 39; right: var(--s-5); width: min(360px, calc(100vw - 2 * var(--s-5))); pointer-events: none; }
  @media (max-width: 600px) { .notices { right: max(var(--s-4), env(safe-area-inset-right)); left: max(var(--s-4), env(safe-area-inset-left)); width: auto; } }
</style>
