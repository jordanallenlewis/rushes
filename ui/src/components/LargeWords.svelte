<script lang="ts">
  // The words of one part that stand as large type (#1047): what they say, their size, lines, place and time, or off.
  import Icon from './Icon.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { changeBlock, linesOf, toggleBreak, typeEntries, type TypeBlock, type TypeEdit } from '../lib/boardType';
  import { upTo } from '../lib/storyboard';

  let { b, id }: { b: BoardSession; id: string } = $props();
  const style = $derived(b.answer?.type);
  const blocks = $derived(b.answer?.words[id]?.type ?? []);
  const off = $derived(typeEntries(b.entries, id).filter(([, , e]) => e.off));
  let open = $state<number | null>(null);
  const NUDGE = 0.04;
  const near = (x: number, y: number) => Math.abs(x - y) <= 0.15;
  /** What is set now: the change on its way before the block it leads to. */
  const own = (g: TypeBlock): TypeEdit => typeEntries(b.entries, id).find(([, t]) => near(t, g.t))?.[2] ?? {};
  const short = (text: string) => (text.length > 40 ? `${upTo(text, 40).replace(/\s+\S*$/, '')}…` : text);
  function change(g: TypeBlock, say: string, to: TypeEdit): void {
    b.edit(`${say} “${short(g.text)}”`, changeBlock(b.entries, id, g, to));
  }
  function write(g: TypeBlock, text: string): void {
    const said = text.replace(/\s+/g, ' ').trim();
    if (said && said !== g.text) change(g, 'Rewrote', { text: upTo(said, 160) });
  }
  function resize(g: TypeBlock, by: number): void {
    change(g, by > 1 ? 'Made larger:' : 'Made smaller:', { size: Math.round(Math.min(2, Math.max(0.4, (own(g).size ?? 1) * by)) * 100) / 100, place: g.place });
  }
  function move(g: TypeBlock, x: number, y: number): void {
    const [cx, cy] = own(g).place ?? g.place;
    const at = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 1000) / 1000;
    change(g, 'Moved', { place: [at(cx + x * NUDGE), at(cy + y * NUDGE)] });
  }
  const shift = (g: TypeBlock, by: number) => change(g, by > 0 ? 'Later:' : 'Earlier:', { shift: Math.round(((own(g).shift ?? 0) + by) * 10) / 10 });
  const heard = (t: number) => {
    const words = b.answer?.words[id]?.words ?? [];
    const from = Math.max(0, words.findIndex((w) => near(w[1], t)));
    return short(words.slice(from, from + (own({ t } as TypeBlock).words ?? 4)).map((w) => w[0]).join(' '));
  };
</script>

{#if style}
  <div><dt>Large words</dt>
    <dd>
      {#if style.problem}<p class="muted">{style.problem}</p>
      {:else if style.making && !blocks.length}<p class="muted">Finding a place for them</p>
      {:else if !blocks.length && !off.length}<p class="muted">None here. The captions show what is said.</p>{/if}
      {#each blocks as g, n (g.t)}
        <div class="block" class:open={open === n}>
          <button class="row" aria-expanded={open === n} onclick={() => (open = open === n ? null : n)}><span>{g.text}</span><Icon name={open === n ? 'chevron-down' : 'chevron-right'} size={14} /></button>
          {#if open === n}
            <div class="edit">
              <label><span>Text</span><input type="text" value={g.text} maxlength="160" onchange={(e) => write(g, e.currentTarget.value)} /></label>
              <div class="line"><span>Lines</span>
                <p class="words">{#each linesOf(g) as line, l (l)}{#each line as word, w (w)}{@const at = g.lines.slice(0, l).reduce((s, k) => s + k, 0) + w}{#if at}<button class="break" class:on={w === 0} aria-label={w === 0 ? `Join the lines before “${word}”` : `Start a new line at “${word}”`} title={w === 0 ? 'Join the lines' : 'New line here'} onclick={() => change(g, 'Lines of', { lines: toggleBreak(g.lines, at) })}></button>{/if}<button class="word" class:big={g.big === at} aria-pressed={g.big === at} title={g.big === at ? 'All words the same size' : 'Make this the big word'} onclick={() => change(g, 'Big word in', { big: g.big === at ? -1 : at })}>{word}</button>{/each}{/each}</p></div>
              <div class="line" role="group" aria-label="Size"><span>Size</span><button class="btn" onclick={() => resize(g, 1 / 1.1)}>Smaller</button><button class="btn" onclick={() => resize(g, 1.1)}>Larger</button></div>
              <div class="line" role="group" aria-label="Place"><span>Place</span>
                {#each [['Left', -1, 0], ['Right', 1, 0], ['Up', 0, -1], ['Down', 0, 1]] as const as [label, x, y] (label)}<button class="btn" onclick={() => move(g, x, y)}>{label}</button>{/each}</div>
              <div class="line" role="group" aria-label="Time"><span>Time</span><button class="btn" onclick={() => shift(g, -0.1)}>Earlier</button><button class="btn" onclick={() => shift(g, 0.1)}>Later</button></div>
              <div class="line"><span></span>
                {#if g.edit}<button class="btn" onclick={() => change(g, 'Back to the first version:', { text: undefined, words: undefined, big: undefined, lines: undefined, size: undefined, place: undefined, shift: undefined })}>As proposed</button>{/if}
                <button class="btn" onclick={() => { open = null; change(g, 'Captions instead of', { off: true }); }}>Captions instead</button></div>
            </div>
          {/if}
        </div>
      {/each}
      {#each off as [entry, t, e] (entry)}
        <p class="gone"><span class="muted">{heard(t)}</span><button class="btn sm" onclick={() => b.edit(`Large again: “${heard(t)}”`, changeBlock(b.entries, id, { t, n: e.words ?? 4 }, { off: undefined }))}>Large again</button></p>
      {/each}
    </dd></div>
{/if}

<style>
  dt { margin-bottom: var(--s-1); color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  dd { display: flex; flex-direction: column; gap: var(--s-2); margin: 0; }
  .row, .word, .break { border: 0; background: none; color: inherit; font: inherit; cursor: pointer; }
  .row { display: flex; justify-content: space-between; border-radius: var(--r-sm); align-items: center; gap: var(--s-4); width: 100%; padding: var(--s-2) 0; text-align: left; font-size: var(--fs-lg); line-height: var(--lh-xl); }
  .row :global(svg) { flex: none; color: var(--c-faint); }
  .edit { display: flex; flex-direction: column; gap: var(--s-3); padding: var(--s-2) 0 var(--s-5); }
  .edit label, .line { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); }
  .edit label > span, .line > span { flex: 0 0 48px; color: var(--c-muted); }
  .edit input { flex: 1; min-width: 0; height: var(--h-md); }
  .line .btn { flex: 1 0 auto; }
  .words { flex: 1; display: flex; flex-wrap: wrap; align-items: center; }
  .word { padding: var(--s-1); border-radius: var(--r-sm); }
  .word.big { font-weight: 650; text-decoration: underline; text-underline-offset: 3px; }
  .word:hover, .break:hover { background: var(--c-line); }
  .break { width: 14px; height: 24px; padding: 0; border-radius: var(--r-sm); position: relative; }
  .break.on::after { content: ''; position: absolute; inset: 4px 6px; background: var(--c-muted); }
  .gone { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); }
</style>
