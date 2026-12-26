<script lang="ts">
  // The cards on screen, the newest on top: under the toolbar at the right, below the bell they come from. Where a page
  // has its controls there (Keep and Reject in Review), they stand in the free part nearest to it (noticePlace.ts); where
  // nothing is free a card is one line, and at last only in the bell. A phone shows one at a time. Dialogs and menus are
  // drawn over them.
  import { tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { spot, type Box, type Place, type Strip } from '../lib/noticePlace';
  import { fits, MAX_SHOWN, places, spoken, type Notice } from '../lib/noticeModel';
  import { notices } from '../lib/notices.svelte';
  import { focusHome } from '../lib/focusKeep';
  import { shell } from '../lib/shell.svelte';
  import { scale } from '../lib/tokens';
  import NoticeCard from './NoticeCard.svelte';

  const GAP = 8;
  const EDGE = 12;
  const USUAL = 130;
  /** What a card never lies on: every control, picture and player, and the parts that say what is happening. */
  const HARD = 'button, a[href], input, select, textarea, summary, [role="tab"], [role="slider"], [role="switch"], [role="separator"], video, canvas, img, .stage, .frame, .tl, .ctrl, .transport, .status-strip, .run-line, .phone-bar, .select-bar, .statusbar, .pair, .conversation form';
  /** The rows of a list, with the pictures in them: a card may lie on those when nothing else is free, never on their buttons. */
  const ROW = '.dec .body, .orow, .prow .pick, [role="option"]';
  /** What nobody reads or presses for a moment: the toolbar without its buttons. */
  const TITLE = '.toolbar .crumb .c, .toolbar .untitled, .toolbar .status-pill';
  let root = $state<HTMLElement>();
  let heights = $state<Record<number, number>>({});
  /** Null until there is a place: nothing is drawn before it is known where. */
  let at_ = $state.raw<{ place: Place; slim: boolean } | null>(null);
  const place = $derived(at_?.place ?? { left: 0, width: 360, top: 52, room: Infinity });
  const slim = $derived(at_?.slim ?? false);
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
  const boxes = (what: string, but = ''): Box[] => [...document.querySelectorAll(what)]
    .filter((el) => !el.closest('.notices, [role="dialog"], [role="menu"], .skip') && !(but && el.closest(but)) && el.checkVisibility({ visibilityProperty: true })).map(seen).filter((b) => b !== null);

  let stands = false;
  /** How high each card is as a whole: one that is a line now says only the line's height. */
  let whole: Record<number, number> = {};
  /** Find the place. `afresh`: the page changed, so the cards need not stay where they are, nor as small. */
  function measure(afresh = false) {
    const first = cards.find((c) => !c.leaving);
    if (!first) { if (!cards.length) { stands = false; at_ = null; whole = {}; } return; }
    if (!whole[first.id]) {
      // a new card is measured as a whole first; its height comes a moment later
      if (slim) at_ = null;
      return;
    }
    const line = coarse.matches ? scale.height.touch : scale.height.md;
    const bar = document.querySelector('.toolbar');
    const b = bar?.getBoundingClientRect();
    const top = b?.height ? Math.round(b.bottom) + GAP : 52;
    const bottom = innerHeight - GAP;
    const right = document.documentElement.clientWidth - EDGE;
    const strip = (from: number, to: number): Strip => ({ left: Math.round(from), right: Math.round(to), top, bottom });
    const wide = shell.phone ? strip(EDGE, right) : strip(Math.max(EDGE, right - 360), right);
    const card: Strip[] = [wide];
    const pane = shell.phone ? undefined : document.querySelector('.inspector')?.getBoundingClientRect();
    // beside a right-hand pane there are two more: the free part of the pane, and next to it
    if (pane?.width) card.splice(0, 1, { ...wide, corner: true }, strip(pane.left + GAP, right), strip(Math.max(EDGE, pane.left - EDGE - 360), pane.left - EDGE), wide);
    // one line: in the free part of the toolbar, then at the edges of the page, narrower where it has to be
    const hard = boxes(HARD, ROW);
    const title = boxes(TITLE);
    const row = b?.height ? free(b, hard, line) : [];
    const narrow = shell.phone ? [280, 220] : [280];
    const lines = [...(b?.height ? free(b, [...hard, ...title], line).filter((s) => s.right - s.left >= 240) : []), ...card, ...narrow.flatMap((w) => [strip(right - w, right), ...(shell.phone ? [strip(EDGE, EDGE + w)] : [])])];
    const next = spot(
      { card, line: lines, title: row.filter((s) => s.right - s.left >= 150), hard, rows: boxes(ROW) },
      { card: whole[first.id], line, gap: GAP, slim: slim && !afresh, answer: first.topic === 'app', now: stands && !afresh ? place : null },
    );
    if (!next) { stands = false; at_ = null; notices.putAside(first.id); return; }
    stands = true;
    const p = next.place;
    if (!at_ || next.slim !== slim || p.left !== place.left || p.top !== place.top || p.width !== place.width || p.room !== place.room) at_ = next;
  }
  /** The free parts of the toolbar's first row, the one beside the bell first, just high enough for one line. */
  function free(bar: DOMRect, blocks: Box[], line: number): Strip[] {
    const bell = document.querySelector('.toolbar .bell')?.getBoundingClientRect();
    if (!bell) return [];
    const mid = (bell.top + bell.bottom) / 2;
    const top = Math.max(0, Math.round(mid - line / 2));
    const inRow = blocks.filter((x) => x.top < top + line && x.bottom > top && x.right > bar.left && x.left < bar.right).sort((a, c) => a.left - c.left);
    const out: Strip[] = [];
    let x = bar.left + GAP;
    for (const k of [...inRow, { left: bar.right }]) {
      const end = k.left - GAP;
      if (end - x > 0) out.push({ left: Math.round(Math.max(x, end - 360)), right: Math.round(end), top, bottom: top + line, gap: 0 });
      if ('right' in k) x = Math.max(x, k.right + GAP);
    }
    return out.reverse();
  }
  const coarse = matchMedia('(pointer: coarse)');
  // when a card comes or grows
  $effect(() => { void cards; void heights; untrack(() => measure()); });
  // when the page under it is another one
  $effect(() => { void app.route; void shell.phone; void tick().then(() => measure(true)); });
  // and while cards are up, what a page moves under them: a button that comes there sends them away, but not from under the pointer
  const up = $derived(cards.length > 0);
  $effect(() => {
    if (!up) return;
    const again = () => { if (!over && !inside && !document.hidden) measure(); };
    // at once when something comes, goes or changes, once per picture; the clock is for what only moves
    let due = 0;
    const seen = new MutationObserver(() => { due ||= requestAnimationFrame(() => { due = 0; again(); }); });
    seen.observe(document.querySelector('.toolbar')?.parentElement ?? document.body, { childList: true, subtree: true });
    const look = setInterval(again, 250);
    return () => { seen.disconnect(); cancelAnimationFrame(due); clearInterval(look); };
  });
  // how many stand under each other: a card that was not drawn yet is taken for one of the usual height, and once its own
  // height is known it does not come and go
  $effect(() => {
    const waiting = notices.list.filter((n) => n.live);
    const high = Object.fromEntries(waiting.map((n) => [n.id, heights[n.id] ?? USUAL]));
    notices.setRoom(shell.phone || slim ? 1 : Math.min(MAX_SHOWN, fits(waiting, high, GAP, place.room)));
  });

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

  const setHeight = (id: number, h: number, line: boolean) => { if (!line) whole[id] = h; if (heights[id] !== h) heights = { ...heights, [id]: h }; };
  // the keyboard goes on to the next card, or back to where it was
  let before: HTMLElement | null = null;
  function left(id: number) {
    if (!root?.contains(document.activeElement)) return;
    const next = cards.find((c) => c.id !== id && !c.leaving);
    if (next) card(next)?.focus(); else if (before?.isConnected) before.focus(); else focusHome();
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
</script>

<svelte:window onresize={() => measure(true)} />

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section
  class="notices" aria-label="Notices" bind:this={root} style="left:{place.left}px;top:{place.top}px;width:{place.width}px;height:{height}px" class:unplaced={!at_}
  onpointerenter={() => (over = true)} onpointerleave={() => (over = false)}
  onfocusin={() => (inside = true)} onfocusout={(e) => (inside = !!root?.contains(e.relatedTarget as Node | null))} onkeydown={arrows}
>
  {#each cards as n (n.id)}<NoticeCard {n} y={at[n.id] ?? 0} held={over || inside} {slim} most={place.room} onheight={setHeight} onleft={left} />{/each}
</section>
<div class="sr-only" aria-live="polite" data-testid="notices-said">{polite}</div>
<div class="sr-only" aria-live="assertive" data-testid="notices-said-now">{now}</div>

<style>
  .notices { position: fixed; z-index: 39; pointer-events: none; }
  .unplaced { visibility: hidden; }
</style>
