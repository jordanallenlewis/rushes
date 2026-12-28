<script lang="ts">
  // The shape and the length, as pictures: the person's own recording in the frame it would get, and a bar that shows
  // how much of it stays.
  import { SHAPES, type LengthChoice, type Shape } from '../../lib/start';
  let { still, shape, length, lengths, told, mine, over, cutAway = 0, onshape, onlength }: { still: string | null; shape: Shape; length: number; lengths: LengthChoice[]; /** Which of them were read from the person's own words. */ told: { shape: boolean; length: boolean }; /** Picked by the person, not only likely: only that is in the accent. */ mine: { shape: boolean; length: boolean }; /** The words say something else than the pick. */ over: { shape: boolean; length: boolean }; /** The share of an upright recording (in %) that the wide shape loses. */ cutAway?: number; onshape: (s: Shape) => void; onlength: (s: number) => void } = $props();
  // the button is gone when it was pressed: the choice it made has the focus then
  function upright(e: MouseEvent & { currentTarget: HTMLElement }) { e.currentTarget.closest('.two')?.querySelector<HTMLInputElement>('input[value="upright"]')?.focus(); onshape('upright'); }
</script>

<div class="two">
  <fieldset><legend>Shape{#if told.shape}<small>from your words</small>{:else if over.shape}<small>your pick, not your words</small>{/if}</legend>
    <div class="options">
      {#each SHAPES as s (s.id)}
        <label class="option"><input type="radio" name="shape" value={s.id} class:mine={mine.shape} checked={shape === s.id} onchange={() => onshape(s.id)} />
          <span class="face"><span class="pic" aria-hidden="true"><i class={s.id}>{#if still}<img src={still} alt="" />{/if}</i></span><span class="words"><b>{s.label}</b><small>{s.says}</small></span></span></label>
      {/each}
    </div>
  </fieldset>
  {#if cutAway}<p class="cut" role="status" data-testid="cut-away"><span>Your recording is upright. A wide video cuts off about {cutAway}% of the picture, at the top and bottom.</span><button type="button" class="btn sm" onclick={upright}>Make it upright</button></p>{/if}
  <fieldset><legend>Length{#if !told.length && !over.length}<small>about</small>{/if}{#if told.length}<small>from your words</small>{:else if over.length}<small>your pick, not your words</small>{/if}</legend>
    <div class="options lengths">
      {#each lengths as l (l.id)}
        <label class="option"><input type="radio" name="length" value={l.id} class:mine={mine.length} checked={length === l.id} onchange={() => onlength(l.id)} />
          <span class="face"><span class="pic bar" aria-hidden="true"><i style:width="{l.share * 100}%"></i></span><span class="words"><b>{l.label}</b><small>{l.says}</small></span></span></label>
      {/each}
    </div>
  </fieldset>
</div>

<style>
  .two { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: var(--s-6); }
  .cut { grid-row: 2; grid-column: 1 / -1; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); margin: calc(var(--s-4) - var(--s-6)) 0 0; }
  fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
  legend { display: flex; align-items: baseline; gap: var(--s-4); margin-bottom: var(--s-4); padding: 0; font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: 600; }
  legend small { color: var(--c-muted); font-size: var(--fs-sm); font-weight: 450; }
  .options { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s-4); }
  .lengths { grid-template-columns: repeat(4, minmax(0, 1fr)); } /* room for all four, so that nothing moves when the recording's length is known */
  .option { position: relative; display: block; min-width: 0; cursor: pointer; }
  input { position: absolute; opacity: 0; inset: 0; width: 100%; height: 100%; margin: 0; cursor: pointer; }
  .face { display: flex; flex-direction: column; gap: var(--s-4); height: 100%; padding: var(--s-4); border-radius: var(--r-md); background: var(--c-raised); box-shadow: inset 0 0 0 1px transparent; transition: box-shadow var(--m-fast) var(--ease), background-color var(--m-fast) var(--ease); }
  .option:hover .face { background: var(--c-hover); }
  input:checked + .face { box-shadow: inset 0 0 0 2px var(--c-text); }
  input.mine:checked + .face { box-shadow: inset 0 0 0 2px var(--c-you); }
  input:focus-visible + .face { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .pic { display: grid; place-items: center; height: 64px; border-radius: var(--r-sm); background: var(--c-bg); }
  .pic i { display: block; overflow: hidden; border-radius: var(--r-xs); background: var(--c-line-strong); }
  .wide { width: min(92px, 100%); aspect-ratio: 16 / 9; } .upright { width: 32px; height: 56px; }
  img { display: block; width: 100%; height: 100%; object-fit: cover; }
  .bar { place-items: center start; padding: 0 var(--s-4); }
  .bar { background: linear-gradient(var(--c-line), var(--c-line)) center / calc(100% - 16px) 8px no-repeat, var(--c-bg); }
  .bar i { height: 8px; min-width: 4px; background: var(--c-text); }
  .words { display: flex; flex-direction: column; min-width: 0; min-height: calc(var(--lh-md) + 2 * var(--lh-sm)); }
  b { font-weight: 550; } .words small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  @media (max-width: 1099px) { .two { grid-template-columns: minmax(0, 1fr); gap: var(--s-7); } .cut { grid-row: auto; margin-top: calc(var(--s-4) - var(--s-7)); } }
</style>
