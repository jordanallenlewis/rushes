<script lang="ts">
  // Show a web page on one part (#1102): its address, the real page, the part of it to go to, the line to mark and the
  // word it lands on. Nothing in the storyboard changes until "Show it". What is chosen here is cut on the server.
  import { onMount, tick } from 'svelte';
  import { ApiError } from '../lib/api';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { upTo, fitArea, lay, laidOver, nameOf, pageAt, wordsToStart, type PageOffer, type WebPage } from '../lib/storyboard';
  import Icon from './Icon.svelte';

  let { b, id, offer, row = null, onclose }: { b: BoardSession; id: string; offer?: PageOffer; /** The picture of the part whose page is changed. */ row?: number | null; onclose: () => void } = $props();
  const beat = $derived(b.beats.get(id)!);
  const part = $derived(b.now!.parts.find((p) => p.id === id)!);
  const can = $derived(b.answer!.pages!.can);
  // svelte-ignore state_referenced_locally
  const old = row === null ? null : laidOver(beat, part)[row]?.seen ?? null;
  const words = $derived(wordsToStart(beat, part, b.answer!.words[id], old));
  // svelte-ignore state_referenced_locally
  const shot = old ? b.answer!.pages!.shots[old.file ?? ''] ?? null : null;

  // svelte-ignore state_referenced_locally
  let address = $state(shot?.address ?? offer?.address ?? '');
  // svelte-ignore state_referenced_locally
  let look = $state<'dark' | 'light'>(shot?.look ?? (document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'));
  let page = $state.raw<WebPage | null>(null);
  let area = $state.raw<number[]>([0, 0, 1, 1]);
  let line = $state<number | null>(null);
  // svelte-ignore state_referenced_locally
  let start = $state(old ? old.start?.t ?? part.t0 : nearest(offer?.t ?? words[0]?.t ?? 0));
  let busy = $state<'open' | 'cut' | null>(null);
  let failed = $state<{ say: string; way: string } | null>(null);
  let find = $state('');
  let dialog: HTMLDialogElement, view = $state<HTMLElement>(), files: HTMLInputElement;
  let gone = false;
  /** The address the page that shows was asked for with. */
  // svelte-ignore state_referenced_locally
  let opened = shot?.address ?? '';

  const rows = $derived(page ? page.lines.map((x, k) => ({ ...x, k })) : []);
  const found = $derived(find.trim() ? rows.filter((x) => x.text.toLowerCase().includes(find.trim().toLowerCase())).slice(0, 30) : []);
  const closer = $derived(page ? page.frame[0] / area[2] : 1);
  const on = $derived(words.find((w) => w.t === start));
  const fits = $derived(on ? pageAt(beat, part, { file: '', address: '', title: '', day: '', look, kind: 'page', from: { id: '', area: [], line: null }, sharp: true }, on, row) !== null : false);
  const share = (v: number, all: number) => `${(v / all) * 100}%`;

  function nearest(t: number): number {
    return words.reduce((best, w) => (Math.abs(w.t - t) < Math.abs(best - t) ? w.t : best), words[0]?.t ?? 0);
  }
  onMount(() => {
    dialog.showModal();
    if (shot) void open(shot.from.id);
    else if (offer && can.ok && !offer.heard) void open();
    return () => { gone = true; };
  });

  const say = (e: unknown) => (e instanceof ApiError && e.status !== 0 ? { say: e.message, way: e.fix ?? '' } : { say: 'Rushes is not reachable.', way: '' });
  /** `other`: something else than the page that shows was asked for. When that fails, the one that shows is not what is meant any more. */
  async function got(ask: Promise<WebPage>, other = true) {
    busy = 'open';
    failed = null;
    try {
      const next = await ask;
      if (gone) return;
      page = next;
      look = next.look;
      find = '';
      const same = shot && shot.from.id === next.id && (shot.from.sent ?? '') === (next.sent ?? '') ? shot.from : null;
      line = same?.line ?? null;
      area = same?.area ?? next.area;
      await tick();
      show(false);
    } catch (e) {
      if (gone) return;
      failed = say(e);
      if (other) page = null;
      else if (page) look = page.look;
    }
    busy = null;
  }
  async function open(kept?: string) {
    if (busy) return;
    if (kept) {
      await got(b.client.pageOpen(b.take, b.profile, { page: kept }));
      if (page || !can.ok || !address) return;
    }
    if (!address.trim()) return;
    const other = address.trim() !== opened;
    opened = address.trim();
    await got(b.client.pageOpen(b.take, b.profile, { address, look }), other);
  }
  function turn(to: 'dark' | 'light') {
    if (look === to) return;
    look = to;
    if (page?.kind === 'page') void open();
  }
  function screenshot(e: Event) {
    const f = (e.currentTarget as HTMLInputElement).files?.[0];
    opened = '';
    if (f) void got(b.client.pageOwn(b.take, b.profile, f, address.trim(), look));
    files.value = '';
  }

  /** Bring the chosen part into view. */
  function show(smooth = true) {
    if (!view || !page) return;
    const k = view.clientWidth / page.width;
    view.scrollTo({ top: (area[1] + area[3] / 2) * k - view.clientHeight / 2, behavior: smooth ? 'smooth' : 'instant' });
  }
  function mark(k: number, scroll = false) {
    if (line === k) { line = null; return; }
    line = k;
    area = page!.lines[k].area;
    if (scroll) show();
  }
  /** Another part of the page. A marked line that is no longer in it is not marked any more. */
  function move(cx: number, cy: number, w = area[2]) {
    area = fitArea(page!, cx, cy, w);
    const at = line === null ? null : page!.lines[line].box;
    if (at && (at[0] < area[0] - 1 || at[1] < area[1] - 1 || at[0] + at[2] > area[0] + area[2] + 1 || at[1] + at[3] > area[1] + area[3] + 1)) line = null;
  }
  const middle = () => [area[0] + area[2] / 2, area[1] + area[3] / 2] as const;
  const zoom = (by: number) => { const [x, y] = middle(); move(x, y, area[2] / by); };

  let from: { x: number; y: number; cx: number; cy: number; moved: boolean } | null = null;
  const where = (e: PointerEvent) => { const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); const k = page!.width / r.width; return [(e.clientX - r.left) * k, (e.clientY - r.top) * k] as const; };
  function down(e: PointerEvent) {
    if (e.button !== 0) return;
    const [x, y] = where(e), [cx, cy] = middle();
    const inside = x >= area[0] && x <= area[0] + area[2] && y >= area[1] && y <= area[1] + area[3];
    from = { x, y, cx, cy, moved: false };
    // a finger outside the part scrolls the page; on the part, and with a mouse, it moves the part
    if (e.pointerType !== 'touch' || inside) (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }
  function drag(e: PointerEvent) {
    if (!from || !(e.currentTarget as HTMLElement).hasPointerCapture(e.pointerId)) return;
    const [x, y] = where(e);
    if (!from.moved && Math.hypot(x - from.x, y - from.y) < page!.width / 160) return;
    from.moved = true;
    move(from.cx + x - from.x, from.cy + y - from.y);
  }
  function up(e: PointerEvent) {
    const was = from;
    from = null;
    if (!was || was.moved) return;
    const [x, y] = where(e);
    const hit = page!.lines.findIndex(({ box: [a, c, w, h] }) => x >= a - 4 && x <= a + w + 4 && y >= c - 3 && y <= c + h + 3);
    if (hit >= 0) mark(hit);
    else move(x, y);
  }
  function keys(e: KeyboardEvent) {
    const step = area[2] / 12, [x, y] = middle();
    const to = { ArrowLeft: [x - step, y], ArrowRight: [x + step, y], ArrowUp: [x, y - step], ArrowDown: [x, y + step] }[e.key];
    if (to) move(to[0], to[1]);
    else if (e.key === '+' || e.key === '=') zoom(1.15);
    else if (e.key === '-') zoom(1 / 1.15);
    else return;
    e.preventDefault();
    show(false);
  }

  async function take() {
    if (!page || !on || busy || !fits) return;
    const chosen = on;
    busy = 'cut';
    failed = null;
    try {
      const cut = await b.client.pageShot(b.take, b.profile, page.id, area, line);
      if (gone) return;
      const current = row === null ? null : laidOver(beat, part)[row]?.seen;
      const rows = pageAt(beat, part, cut, chosen, row);
      if (!rows || current?.file !== old?.file || current?.start?.t !== old?.start?.t) {
        failed = { say: 'The pictures changed while the page was open, so nothing was replaced.', way: '' };
        busy = null;
        return;
      }
      b.edit(`Shows the page “${upTo(cut.title, 60)}” on “${nameOf(beat)}”`, lay(id, rows));
      onclose();
      void b.again();
    } catch (e) {
      if (!gone) failed = say(e);
    }
    busy = null;
  }
</script>

<dialog bind:this={dialog} class="dialog" aria-labelledby="page-title" onclose={onclose} onkeydown={(e) => e.stopPropagation()}>
  <header><h2 id="page-title">Show a page</h2><button class="btn ghost icon" aria-label="Close" onclick={onclose}><Icon name="x" /></button></header>
  <form class="ask" onsubmit={(e) => { e.preventDefault(); void open(); }}>
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" type="text" inputmode="url" autocomplete="off" spellcheck="false" autofocus aria-label="Address of the page" placeholder="Paste the address of the page" bind:value={address} />
    <div class="seg" role="group" aria-label="The look of the page">
      <button type="button" aria-pressed={look === 'dark'} disabled={!!busy} onclick={() => turn('dark')}>Dark</button><button type="button" aria-pressed={look === 'light'} disabled={!!busy} onclick={() => turn('light')}>Light</button>
    </div>
    <button class="btn" class:primary={!page} disabled={!!busy || !address.trim() || !can.ok}>Open the page</button>
  </form>
  {#if offer?.heard && !page}<p class="muted">Rushes heard this address. Check how it is spelled before you open it.</p>{/if}
  {#if failed || (!can.ok && !page)}
    {@const said = failed ?? { say: can.why, way: can.fix }}
    <p class="problem" role="alert"><Icon name="flag" size={14} /><span>{said.say} {said.way}</span></p>
  {/if}
  <input bind:this={files} class="file" type="file" accept="image/png,image/jpeg,image/webp" tabindex="-1" aria-hidden="true" onchange={screenshot} />

  {#if busy === 'open'}
    <div class="wait" role="status">Opening the page</div>
  {:else if page}
    <div class="body">
      <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
      <div class="view" bind:this={view} tabindex="0" role="group" aria-label="The page. Arrow keys move the part that is shown, plus and minus make it smaller or larger" onkeydown={keys}>
        <!-- svelte-ignore a11y_no_static_element_interactions -->
        <div class="sheet" style:aspect-ratio="{page.width} / {page.height}" onpointerdown={down} onpointermove={drag} onpointerup={up} onpointercancel={() => (from = null)}>
          <img src={b.client.pagePicture(b.take, page.id)} alt="The page {page.title}" draggable="false" />
          <div class="part" data-testid="page-part" style:left={share(area[0], page.width)} style:top={share(area[1], page.height)} style:width={share(area[2], page.width)} style:height={share(area[3], page.height)}></div>
          {#if line !== null}{@const [x, y, w, h] = page.lines[line].box}<div class="mark" data-testid="page-mark" style:left={share(x, page.width)} style:top={share(y, page.height)} style:width={share(w, page.width)} style:height={share(h, page.height)}></div>{/if}
        </div>
      </div>
      <div class="side">
        <p><b>{page.title}</b><br /><span class="muted">{page.kind === 'page' ? `Opened on ${page.day}` : page.address ? 'Your screenshot' : `Added on ${page.day}`}{#if page.notices}. A cookie notice was taken off the picture; nothing was accepted{/if}{#if page.missing}. Some pictures of the page did not arrive{/if}</span></p>
        {#if page.note}<p class="muted">{page.note}</p>{/if}
        {#if page.notice_left}<p class="muted">A cookie notice may still be in the picture. Choose a part without it, or use a screenshot of your own.</p>{/if}
        {#if page.cut_off}<p class="muted">The page is longer than Rushes keeps, or scrolls in a box of its own: its end is missing here.</p>{/if}
        <div class="line" role="group" aria-label="How much of the page shows"><span>Part</span>
          <button class="btn" disabled={closer >= page.zoom - 0.01} onclick={() => zoom(1.25)}>Closer</button>
          <button class="btn" disabled={closer <= 1.01} onclick={() => zoom(0.8)}>Wider</button></div>
        {#if rows.length}
          <label class="find"><span>Line to mark</span>
            <input class="input" type="search" placeholder="Click a line, or type its words" bind:value={find} /></label>
          {#if found.length}
            <ul aria-label="Lines of the page">{#each found as x (x.k)}<li><button aria-pressed={line === x.k} onclick={() => mark(x.k, true)}>{x.text}</button></li>{/each}</ul>
          {:else if find.trim()}<p class="muted">No line says that.</p>
          {:else if line !== null}<p class="marked"><span>{page.lines[line].text}</span><button class="btn sm ghost" onclick={() => (line = null)}>Mark nothing</button></p>{/if}
        {/if}
        <label class="find"><span>Shows when this is said</span>
          <select class="input" disabled={!!busy} bind:value={start}>{#each words as w, k (w.t)}<option value={w.t}>{w.word ? words.slice(k, k + 4).map((x) => x.word).join(' ') : 'From the start'}</option>{/each}</select></label>
        {#if page.kind === 'screenshot' && area[2] < page.size[0] * 0.98}<p class="muted">This part has fewer points than the video, so it will look soft. Show more of it, or use a larger screenshot.</p>{/if}
        {#if !fits}<p class="muted">Choose another word so each picture has time to show.</p>{/if}
      </div>
    </div>
  {:else if !failed && can.ok}
    <p class="muted">Rushes opens the page once, without signing in, and keeps its picture and the date in the project.</p>
  {/if}
  <footer>
    <button class="btn ghost" disabled={!!busy} onclick={() => files.click()}><Icon name="upload" size={14} />Use my own screenshot</button>
    <span></span>
    <button class="btn" onclick={onclose}>Cancel</button>
    <button class="btn primary" disabled={!page || !!busy || !fits} onclick={() => void take()}>{busy === 'cut' ? 'Making the picture' : 'Show it'}</button>
  </footer>
</dialog>

<style>
  dialog { display: flex; flex-direction: column; gap: var(--s-6); width: min(1080px, calc(100vw - 2 * var(--s-8))); max-height: calc(100dvh - 2 * var(--s-8)); margin: auto; padding: var(--s-8); border: 0; color: var(--c-text); overflow: hidden; font-size: var(--fs-md); line-height: var(--lh-md); }
  dialog::backdrop { background: var(--c-smoke); }
  header, footer { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); }
  footer { flex-wrap: wrap; }
  footer span { flex: 1; }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); }
  .input { border-color: var(--c-line); background: var(--c-bg); }
  .ask { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); }
  .ask .input { flex: 1 1 260px; min-width: 0; height: var(--h-md); }
  .file { display: none; }
  .problem { display: flex; gap: var(--s-4); }
  .problem :global(svg) { flex: none; margin-top: var(--s-1); color: var(--c-warning); }
  .wait { display: grid; place-items: center; min-height: 240px; color: var(--c-muted); }
  .body { display: grid; grid-template-columns: minmax(0, 1fr) 280px; gap: var(--s-8); min-height: 0; }
  .view { position: relative; min-height: 0; max-height: 62dvh; overflow: auto; border-radius: var(--r-md); background: var(--c-bg); overscroll-behavior: contain; }
  .sheet { position: relative; width: 100%; overflow: hidden; cursor: pointer; user-select: none; touch-action: pan-y; }
  .sheet img { display: block; width: 100%; height: 100%; outline: 0; }
  .part { position: absolute; border-radius: var(--r-xs); box-shadow: 0 0 0 2px var(--c-text), 0 0 0 200vmax var(--c-smoke); cursor: grab; touch-action: none; }
  .mark { position: absolute; border-radius: var(--r-xs); background: color-mix(in srgb, var(--c-focus) 42%, transparent); pointer-events: none; }
  .side { display: flex; flex-direction: column; gap: var(--s-6); min-width: 0; min-height: 0; overflow-y: auto; padding: 2px; }
  .side p { overflow-wrap: anywhere; }
  .line { display: grid; grid-template-columns: 56px 1fr 1fr; align-items: center; gap: var(--s-2); }
  .line span, .find span { color: var(--c-muted); }
  .find { display: flex; flex-direction: column; gap: var(--s-2); }
  .find .input { width: 100%; height: var(--h-md); }
  ul { max-height: 180px; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
  li button { width: 100%; padding: var(--s-2); border: 0; border-radius: var(--r-sm); background: none; color: inherit; font: inherit; text-align: left; }
  li button:hover, li button[aria-pressed='true'] { background: var(--c-hover); }
  .marked { display: flex; flex-direction: column; align-items: start; gap: var(--s-2); }
  .marked span { display: -webkit-box; overflow: hidden; line-clamp: 3; -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
  @media (max-width: 760px) {
    dialog { width: 100vw; max-width: none; height: 100dvh; max-height: none; padding: var(--s-6); border-radius: 0; overflow-y: auto; }
    .body { display: flex; flex: none; flex-direction: column; }
    .view { flex: none; max-height: 46dvh; }
    .side { min-height: auto; overflow: visible; }
    footer { margin-top: auto; }
    footer span { display: none; }
    footer .btn { flex: 1 1 40%; justify-content: center; }
    footer .btn.ghost { flex-basis: 100%; }
  }
  @media (pointer: coarse) { .btn, .input, li button { min-height: var(--h-touch); } .find .input, .ask .input { height: var(--h-touch); } }
</style>
