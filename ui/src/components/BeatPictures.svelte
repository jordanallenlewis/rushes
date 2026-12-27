<script lang="ts">
  // The pictures over one part: each can be changed, moved, shown longer or removed on its own. Below them the pictures
  // Rushes offers, from the style or new in the footage folder. Nothing changes until one is taken.
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { addPicture, chosenByHand, fileName, holdPicture, inTime, laidOver, lay, nameOf, partShown, seconds, shiftPicture, speakerStays, startPicture, swapPicture, wordsToStart, type Offer, type PageOffer, type PictureFile, type Seen } from '../lib/storyboard';
  import { app } from '../lib/app.svelte';
  import Icon from './Icon.svelte';
  import PagePicker from './PagePicker.svelte';
  import MakePicture from './MakePicture.svelte';

  let { b, id }: { b: BoardSession; id: string } = $props();
  const beat = $derived(b.beats.get(id)!);
  const part = $derived(b.now!.parts.find((p) => p.id === id)!);
  const said = $derived(b.answer!.words[id]);
  const files = $derived(b.answer!.pictures ?? []);
  const rows = $derived(laidOver(beat, part, files));
  const mine = $derived(b.offers.filter((o) => o.part === id));
  const loose = $derived(b.offers.filter((o) => o.part === null));
  const pages = $derived(b.answer!.pages);
  const named = $derived((pages?.offers ?? []).filter((o) => o.part === id && !Object.hasOwn(b.entries, `offers/${o.id}`)));
  /** The page being chosen: a new one, one that was offered, or the picture whose part is changed. */
  let paging = $state.raw<{ offer?: PageOffer; row?: number } | null>(null);
  const own = $derived(chosenByHand(beat, part, said, files, b.entries));
  let open = $state<number | null>(null);
  /** Which picture is being chosen: the number of one that is replaced, or a new one. */
  let choosing = $state<number | 'new' | null>(null);
  const makes = $derived(app.caps.storyboard_pictures === true);
  let making = $state(false);
  const shown = $derived(id); // the same part after a change is no other part: what is open stays open
  $effect(() => { void shown; open = choosing = paging = null; });

  const called = (file?: string) => `“${fileName(file ?? '')}”`;
  const rate = (file: string) => {
    const f = b.answer!.files[file];
    return f?.source_fps ?? f?.fps;
  };
  const still = (file: string, from = 0) => {
    const f = b.answer!.files[file];
    const fps = rate(file);
    const at = fps ? Math.max(0, Math.min(from, f.duration - 0.5 / fps)) : 0;
    return f && (f.kind === 'still' || f.light[Math.min(f.light.length - 1, Math.floor(at / 30))]) ? b.media.still(f.key, at) : null;
  };
  /** `k`: which picture it is about, `was`: which one it was before; then the part of the clip follows the words. */
  function change(say: string, to: Seen[] | null, k?: number, was?: number) {
    if (to && k !== undefined) to = inTime(beat, part, said, files, to, k, was);
    if (to) b.edit(`${say} on “${nameOf(beat)}”`, lay(id, to));
  }
  function choose(f: PictureFile) {
    const k = choosing;
    choosing = null;
    if (k === 'new') change(`Added ${called(f.file)}`, addPicture(beat, part, said, f), rows.length);
    else if (k !== null) change(`${called(f.file)} instead of ${called(rows[k].seen.file)}`, swapPicture(beat, part, k, f, said), k);
  }
  function remove(k: number) {
    open = null;
    change(`Removed ${called(rows[k].seen.file)}`, rows.filter((_, i) => i !== k).map((x) => x.seen));
  }
  function speaker(k: number, layout: 'screen+cam' | 'screen') {
    if (speakerStays(rows[k].seen, files) === (layout === 'screen+cam')) return;
    change(layout === 'screen' ? `Hid the speaker during ${called(rows[k].seen.file)}` : `Kept the speaker in front of ${called(rows[k].seen.file)}`, rows.map((x, i) => (i === k ? { ...x.seen, layout } : x.seen)));
  }
  const here = (o: Offer) => addPicture(beat, part, said, { file: o.file, kind: o.kind, seconds: o.hold, of: '' });
  const fits = (o: Offer) => (o.part ? o.set.length > 0 : here(o) !== null);
  function take(o: Offer) {
    if (o.part) b.edit(`Added ${called(o.file)} on “${nameOf(beat)}”`, Object.fromEntries(o.set.map((c) => [c.entry, 'to' in c ? c.to : undefined])));
    else change(`Added ${called(o.file)}`, here(o), rows.length);
  }
  const leave = (o: Offer) => b.edit(`Left ${called(o.file)} out`, { [`offers/${o.id}`]: { left: true } });
  const spare = $derived(files.some((f) => addPicture(beat, part, said, f) !== null));
</script>

{#snippet thumb(file: string, kind: string | undefined, from = 0)}
  {@const url = still(file, from + 1)}
  <span class="thumb">{#if url}<img src={url} alt="" />{:else}<Icon name={kind === 'still' ? 'image' : 'film'} />{/if}</span>
{/snippet}
{#snippet ends(file: string, first: number, last: number, years: [number, number] | null)}
  <span class="ends" data-testid="part-shown">
    {#each [first, last] as at, i (i)}
      {@const url = still(file, at)}
      <span class="thumb">{#if url}<img src={url} alt="{i ? 'Last' : 'First'} picture{years ? `, ${years[i]}` : ''}" />{:else}<Icon name="film" />{/if}</span>
    {/each}
  </span>
{/snippet}
{#snippet chooser()}
  <ul class="choose" aria-label="Your pictures">
    {#each files.filter((f) => typeof choosing !== 'number' || f.file !== rows[choosing]?.seen.file) as f (f.file)}
      <li><button onclick={() => choose(f)}>{@render thumb(f.file, f.kind)}<span class="text"><b>{fileName(f.file)}</b><small>{f.kind === 'still' ? 'Photo' : seconds(f.seconds)}{f.of === 'the style' ? ', from your style' : f.of === 'found footage' ? ', found footage' : f.of === 'made here' ? ', made here' : ''}</small></span></button></li>
    {/each}
  </ul>
{/snippet}
{#snippet offers(title: string, list: Offer[])}
  {#if list.length}
    <section class="offers" aria-label={title}>
      <h3>{title}</h3>
      {#each list as o (o.id)}
        <div class="offer">
          {@render thumb(o.file, o.kind, o.from)}
          <div class="text"><b>{fileName(o.file)}</b>
            <small>{#if o.word}When “{o.word}” is said, {seconds(o.seconds)}{:else}{o.kind === 'still' ? 'Photo' : seconds(o.hold)}{/if}{#if o.instead}. Takes the place of {called(o.instead)}{/if}{#if !fits(o)}. There is no time left for it on this part{/if}</small></div>
          <div class="do">
            {#if fits(o)}<button class="btn sm" aria-label="Show {fileName(o.file)}" disabled={!b.settled} onclick={() => take(o)}>{o.part ? 'Show it' : 'Show it here'}</button>{/if}
            <button class="btn sm ghost" aria-label="Leave out {fileName(o.file)}" disabled={!b.settled} onclick={() => leave(o)}>Leave it out</button>
          </div>
        </div>
      {/each}
    </section>
  {/if}
{/snippet}

<div class="pictures" data-testid="pictures">
  {#each rows as { seen, at, end }, k (k)}
    {@const fps = rate(seen.file ?? '')}
    {@const shows = partShown(rows[k], files, fps)}
    {@const stays = speakerStays(seen, files)}
    <div class="one">
      <button class="row" aria-expanded={open === k} onclick={() => { open = open === k ? null : k; choosing = null; }}>
        {#if shows && fps}{@render ends(seen.file ?? '', shows.first, shows.last, shows.years)}{:else}{@render thumb(seen.file ?? '', seen.kind, seen.from)}{/if}
        <span class="text"><b>{seen.shows?.replace(/\.$/, '') ?? fileName(seen.file ?? '')}</b>
          <small>{seen.start?.word && at > 0 ? `From “${seen.start.word}” on` : seen.runs_on ? 'Runs on from the part before' : 'From the start'}, {end - at < 0.2 ? 'no time to show it' : seconds(end - at)}{#if shows?.years}. Shows {shows.years[0] === shows.years[1] ? shows.years[0] : `${shows.years[0]} to ${shows.years[1]}`}{/if}{#if b.answer!.speaker && !stays}. The speaker is hidden{/if}</small>
          {#if end - at > (seen.hold ?? Infinity) + 0.001}
            <small>This picture stays up until the next one starts so the speaker does not flash between them.</small>
          {/if}
          {#if shows && !fps}
            <small>The last picture is unavailable until the clip’s frame rate is known.</small>
          {:else if shows?.years && !said?.times?.length && !seen.runs_on && seen.placed !== 'hand' && !seen.from}
            <small>The words give no clear date, so the clip keeps its start.</small>
          {/if}
        </span>
        <Icon name={open === k ? 'chevron-down' : 'chevron-right'} size={14} />
      </button>
      {#if open === k}
        {@const earlier = startPicture(beat, part, said, k, -1)}
        {@const later = startPicture(beat, part, said, k, 1)}
        {@const shorter = holdPicture(beat, part, files, k, -0.5)}
        {@const longer = holdPicture(beat, part, files, k, 0.5, said)}
        {@const back = shiftPicture(beat, part, files, k, -1)}
        {@const on = shiftPicture(beat, part, files, k, 1)}
        <div class="edit">
          <div class="line" role="group" aria-label="When it starts"><span>Starts</span>
            <button class="btn" disabled={!earlier} title="One word earlier" onclick={() => change(`Started ${called(seen.file)} earlier`, earlier, k, k)}>Earlier</button>
            <button class="btn" disabled={!later} title="One word later" onclick={() => change(`Started ${called(seen.file)} later`, later, k, k)}>Later</button></div>
          <div class="line" role="group" aria-label="How long it shows"><span>Shows</span>
            <button class="btn" disabled={!shorter} title="Half a second less" onclick={() => change(`Showed ${called(seen.file)} shorter`, shorter, k, k)}>Shorter</button>
            <button class="btn" disabled={!longer} title="Half a second more" onclick={() => change(`Showed ${called(seen.file)} longer`, longer, k, k)}>Longer</button></div>
          {#if back || on}
            <div class="line" role="group" aria-label="Part of the clip"><span>Clip</span>
              <button class="btn" disabled={!back} title="An earlier part of the clip" onclick={() => change(`An earlier part of ${called(seen.file)}`, back)}>Earlier part</button>
              <button class="btn" disabled={!on} title="A later part of the clip" onclick={() => change(`A later part of ${called(seen.file)}`, on)}>Later part</button></div>
          {/if}
          {#if b.answer!.speaker}
            <div class="line" role="group" aria-label="The speaker over this picture"><span>Speaker</span>
              <button class="btn" aria-pressed={stays} onclick={() => speaker(k, 'screen+cam')}>In front</button>
              <button class="btn" aria-pressed={!stays} onclick={() => speaker(k, 'screen')}>Hidden</button></div>
          {/if}
          <div class="line"><span></span>
            <button class="btn" aria-expanded={choosing === k} disabled={!files.length} onclick={() => (choosing = choosing === k ? null : k)}>Change picture</button>
            <button class="btn" onclick={() => remove(k)}>Remove</button></div>
          {#if pages?.shots[seen.file ?? '']}<div class="line one-wide"><span></span><button class="btn" onclick={() => (paging = { row: k })}>Change the part of the page</button></div>{/if}
          {#if choosing === k}{@render chooser()}{/if}
        </div>
      {/if}
    </div>
  {/each}
  {@render offers('From your style', mine.filter((o) => o.of === 'style'))}
  {@render offers('New in your footage', [...mine.filter((o) => o.of === 'folder'), ...loose])}
  {#if named.length}
    <section class="offers" aria-label="Pages you name">
      <h3>Pages you name</h3>
      {#each named as o (o.id)}
        <div class="offer">
          <span class="thumb"><Icon name="globe" /></span>
          <div class="text"><b title={o.address}>{o.name}</b><small>When “{o.word}” is said: {o.why}</small></div>
          <div class="do">
            <button class="btn sm" aria-label="Look at {o.name}" disabled={!b.settled} onclick={() => (paging = { offer: o })}>Look at it</button>
            <button class="btn sm ghost" aria-label="Leave out {o.name}" disabled={!b.settled} onclick={() => b.edit(`Left the page “${o.name}” out`, { [`offers/${o.id}`]: { left: true } })}>Leave it out</button>
          </div>
        </div>
      {/each}
    </section>
  {/if}
  {#if spare || own || pages || makes}
    <div class="end">
      {#if pages && wordsToStart(beat, part, said).length}<button class="btn sm ghost" onclick={() => (paging = {})}><Icon name="globe" size={14} />Show a page</button>{/if}
      {#if spare}<button class="btn sm ghost" aria-expanded={choosing === 'new'} onclick={() => { choosing = choosing === 'new' ? null : 'new'; open = null; }}><Icon name="plus" size={14} />Add a picture</button>{/if}
      {#if makes}<button class="btn sm ghost" aria-expanded={making} onclick={() => { making = !making; choosing = open = null; }}><Icon name="spark" size={14} />Make a picture</button>{/if}
      {#if own}<button class="btn sm ghost" onclick={() => b.edit(`First pictures again on “${nameOf(beat)}”`, { [`beats/${id}/seen`]: undefined })}>As first proposed</button>{/if}
    </div>
    {#if choosing === 'new'}{@render chooser()}{/if}
  {/if}
  {#if makes}<MakePicture {b} {id} bind:open={making} />{/if}
</div>
{#if paging && pages}<PagePicker {b} {id} offer={paging.offer} row={paging.row} onclose={() => (paging = null)} />{/if}

<style>
  .pictures { display: flex; flex-direction: column; gap: var(--s-2); font-size: var(--fs-md); line-height: var(--lh-md); font-weight: var(--fw-md); }
  .row, .choose button { display: flex; align-items: center; gap: var(--s-4); width: 100%; padding: var(--s-2); border: 0; border-radius: var(--r-sm); background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
  .row { margin-inline: calc(-1 * var(--s-2)); width: calc(100% + 2 * var(--s-2)); }
  .row:hover, .choose button:hover { background: var(--c-raised); }
  .row > :global(svg) { flex: none; color: var(--c-faint); }
  .thumb { flex: none; display: grid; place-items: center; width: 64px; aspect-ratio: 16 / 9; overflow: hidden; border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-faint); }
  .thumb img { width: 100%; height: 100%; object-fit: cover; }
  .ends { flex: none; display: flex; gap: 2px; }
  .ends .thumb:first-child { border-radius: var(--r-sm) 0 0 var(--r-sm); }
  .ends .thumb:last-child { border-radius: 0 var(--r-sm) var(--r-sm) 0; }
  .btn[aria-pressed='true'] { box-shadow: inset 0 0 0 1px var(--c-text); }
  .text { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .text b { overflow: hidden; text-overflow: ellipsis; font-weight: var(--fw-md); }
  small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .edit { display: flex; flex-direction: column; gap: var(--s-2); padding: var(--s-2) 0 var(--s-5); }
  .line { display: grid; grid-template-columns: 56px 1fr 1fr; align-items: center; gap: var(--s-2); min-height: var(--h-md); }
  .line.one-wide { grid-template-columns: 56px 1fr; }
  .line span { color: var(--c-muted); }
  .choose button { padding-inline: 0; }
  .choose { display: flex; flex-direction: column; max-height: 260px; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
  .offers { display: flex; flex-direction: column; gap: var(--s-4); margin-top: var(--s-4); padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-md); }
  h3 { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); font-weight: var(--fw-md); }
  .offer { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); }
  .do { display: flex; gap: var(--s-2); width: 100%; padding-left: calc(64px + var(--s-4)); }
  .end { display: flex; flex-wrap: wrap; gap: var(--s-2); margin-left: calc(-1 * var(--s-3)); }
  @media (pointer: coarse) { .row, .choose button { min-height: var(--h-touch); } }
</style>
