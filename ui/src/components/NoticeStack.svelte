<script lang="ts">
  // The cards on screen, the newest on top: under the toolbar at the right, below the bell they come from. Where a page
  // has its main controls there (Keep and Reject in Review), they stand in the free part nearest to it (noticePlace.ts).
  // A phone shows one at a time. Dialogs and menus are drawn over them.
  import { onMount, tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { choose, type Box, type Place, type Strip } from '../lib/noticePlace';
  import { fits, MAX_SHOWN, places, spoken, type Notice } from '../lib/noticeModel';
  import { notices, watchPlayback } from '../lib/notices.svelte';
  import { shell } from '../lib/shell.svelte';
  import NoticeCard from './NoticeCard.svelte';

  const GAP = 8;
  const EDGE = 12;
  /** What a card never lies on: the main controls of every page. */
  const HARD = '.status-strip, .stage, video, canvas, img, .preview, button, [role="button"], .sidebar a, .btn, input, select, textarea, .tl, .ctrl, .phone-bar, .select-bar, .phone-actions, .inspector .tabs, .pair, .dec.current .acts, .conversation .acts, .conversation form, .btn.primary, [data-command^="run."], [data-command^="review."], [data-command="board.play"], [data-command="board.approve"]';
  /** Left free as well while there is another place: the answers of the other rows, what each project offers, and what a setting is changed with. */
  const SOFT = '.dec:not(.current) .acts, article .actions, .set-row > :last-child';
  let root = $state<HTMLElement>();
  let heights = $state<Record<number, number>>({});
  let place = $state.raw<Place>({ left: 0, width: 360, top: 52, room: Infinity });
  let over = $state(false);
  let inside = $state(false);
  const cards = $derived(notices.cards);
  const at = $derived(places(cards, heights, GAP));
  const height = $derived(cards.reduce((h, c) => (c.leaving ? h : Math.max(h, at[c.id] + (heights[c.id] ?? 0))), 0));

  /** What of an element can be seen: the panes it scrolls in cut it off. */
  function seen(el: Element): Box | null {
    const r = el.getBoundingClientRect();
    const box = { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
    // the decision a person is reading belongs to its two buttons
    if (el.matches('.pair')) box.top = el.closest('.item')?.getBoundingClientRect().top ?? box.top;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (getComputedStyle(p).overflowY === 'visible') continue;
      const c = p.getBoundingClientRect();
      box.top = Math.max(box.top, c.top); box.bottom = Math.min(box.bottom, c.bottom);
      box.left = Math.max(box.left, c.left); box.right = Math.min(box.right, c.right);
    }
    return box.right > box.left && box.bottom > box.top ? box : null;
  }
  const boxes = (what: string): Box[] => [...document.querySelectorAll(what)].filter((el) => !el.closest('.notices, .toolbar, [role="dialog"], [role="menu"]')).map(seen).filter((b) => b !== null);

  let stands = $state(false);
  /** Find the place. `afresh`: the page changed, so the cards need not stay where they are. */
  function measure(afresh = false) {
    const first = cards.find((c) => !c.leaving);
    if (!first) { if (!cards.length) stands = false; return; }
    const need = heights[first.id];
    if (!need) return;
    const bar = document.querySelector('.toolbar')?.getBoundingClientRect();
    const top = bar?.height ? Math.round(bar.bottom) + GAP : 52;
    const bottom = innerHeight - GAP;
    const right = document.documentElement.clientWidth - EDGE;
    const strip = (from: number, to: number): Strip => ({ left: Math.round(from), right: Math.round(to), top, bottom });
    const wide = shell.phone ? strip(EDGE, right) : strip(Math.max(EDGE, right - 360), right);
    const strips: Strip[] = [wide];
    const pane = shell.phone ? undefined : document.querySelector('.inspector')?.getBoundingClientRect();
    // beside a right-hand pane there are two more: the free part of the pane, and next to it
    if (pane?.width) strips.splice(0, 1, { ...wide, corner: true }, strip(pane.left + GAP, right), strip(Math.max(EDGE, pane.left - EDGE - 360), pane.left - EDGE), wide);
    const side = document.querySelector('.sidebar')?.getBoundingClientRect();
    if (side && side.width > 200) strips.push(strip(side.left + GAP, side.right - GAP));
    const next = choose(strips, boxes(HARD), boxes(SOFT), need, GAP, stands && !afresh ? place : null);
    // A taller card scrolls inside the gap. If even one line will not fit, it stays in Notices.
    stands = !!next && next.room >= Math.min(need, 64);
    if (next && (next.left !== place.left || next.top !== place.top || next.width !== place.width || next.room !== place.room)) place = next;
  }
  // when a card comes or grows
  $effect(() => { void cards; void heights; untrack(() => measure()); });
  // when the page under it is another one
  $effect(() => { void app.route; void shell.phone; void tick().then(() => measure(true)); });
  // and while cards are up, what a page moves under them: a button that comes there sends them away, but not from under the pointer
  const up = $derived(cards.length > 0);
  $effect(() => {
    if (!up) return;
    const look = setInterval(() => { if (!over && !inside && !document.hidden) measure(); }, 250);
    return () => clearInterval(look);
  });
  $effect(() => { notices.setRoom(shell.phone ? 1 : Math.min(MAX_SHOWN, fits(cards, heights, GAP, place.room) + (cards.length < MAX_SHOWN && height + 96 < place.room ? 1 : 0))); });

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
    if (first && stands && !root?.contains(document.activeElement)) { before = document.activeElement as HTMLElement | null; card(first)?.focus(); }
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
    return watchPlayback();
  });
</script>

<svelte:window onresize={() => measure(true)} />

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section
  class="notices" style:visibility={stands ? 'visible' : 'hidden'} aria-label="Notices" bind:this={root} style="left:{place.left}px;top:{place.top}px;width:{place.width}px;height:{Math.min(height, place.room)}px"
  onpointerenter={() => (over = true)} onpointerleave={() => (over = false)}
  onfocusin={() => (inside = true)} onfocusout={(e) => (inside = !!root?.contains(e.relatedTarget as Node | null))} onkeydown={arrows}
>
  {#each cards as n (n.id)}<NoticeCard {n} y={at[n.id] ?? 0} held={over || inside} most={place.room} onheight={setHeight} onleft={left} />{/each}
</section>
<div class="sr-only" aria-live="polite" data-testid="notices-said">{polite}</div>
<div class="sr-only" aria-live="assertive" data-testid="notices-said-now">{now}</div>

<style>
  .notices { position: fixed; overflow: clip; z-index: 39; pointer-events: none; }
</style>
