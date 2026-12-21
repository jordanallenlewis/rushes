<script lang="ts">
  // The final check in the inspector (#132): one line that says whether the video is there and how many checks need
  // a look, then one short row per check with a plain name. A row opens on tap to the server's sentence, the numbers
  // and the frame it is about; the finished video stays one tap away.
  import { checkName, type Failure } from '../lib/runState';
  import { seek } from '../lib/seek.svelte';
  import type { FailedCheck } from '../lib/types';
  import Icon from './Icon.svelte';
  let { failure, master = false, onwatch }: { failure: Failure; master?: boolean; onwatch?: () => void } = $props();

  const byId = $derived(new Map((failure.checks ?? []).map((check) => [check.id, check])));
  const failed = $derived(failure.gates.filter((gate) => gate.kind === 'failed').length);
  const need = $derived(`${failed} ${failed === 1 ? 'check needs' : 'checks need'} a look`);
  const summary = $derived(master ? `The video is ready, ${need}` : need.charAt(0).toUpperCase() + need.slice(1));
  const plain = (name: string) => { const text = checkName(name); return text.charAt(0).toUpperCase() + text.slice(1); };
  const num = (v: number | number[]) => (Array.isArray(v) ? v.map(fmt).join('–') : fmt(v));
  function fmt(v: number): string { return Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(3))); }
  function numbers(check: FailedCheck): string {
    if (check.value == null) return '';
    return check.limit == null ? `Measured ${num(check.value)}` : `Measured ${num(check.value)}, limit ${num(check.limit)}`;
  }
  function clock(t: number): string { const s = Math.max(0, Math.floor(t)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }
</script>

<section class="panel final" aria-label="Final check">
  <h2>Final check</h2>
  {#if failed}<p class="summary">{summary}</p>{/if}
  {#if master && onwatch}<button class="btn sm watch" onclick={onwatch}><Icon name="play" size={14} />Watch the video</button>{/if}
  <ul>
    {#each failure.gates as gate (gate.name)}
      {@const check = byId.get(gate.name)}
      <li class={gate.kind}>
        {#if check}
          <details>
            <summary><Icon name={gate.kind === 'failed' ? 'octagon' : 'warn'} /><span class="name">{plain(gate.name)}</span><b class="state">{gate.kind === 'failed' ? 'failed' : 'warning'}</b></summary>
            <div class="more">
              <p>{check.sentence}</p>
              {#if numbers(check)}<p class="num">{numbers(check)}</p>{/if}
              {#if check.time != null}<button class="btn sm" onclick={() => seek.request(check.time!)}>Show the frame at {clock(check.time)}</button>{/if}
              <code class="mono">{gate.name}</code>
            </div>
          </details>
        {:else}
          <div class="row"><Icon name={gate.kind === 'failed' ? 'octagon' : 'warn'} /><span class="name">{plain(gate.name)}</span><b class="state">{gate.kind === 'failed' ? 'failed' : 'warning'}</b></div>
        {/if}
      </li>
    {/each}
  </ul>
  {#if failure.passed}<details class="passed"><summary><Icon name="check" />{failure.passed} others passed</summary></details>{/if}
</section>

<style>
  .final { padding: var(--s-6); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); }
  .summary { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-md); line-height: var(--lh-md); }
  .watch { margin-top: var(--s-4); }
  ul { list-style: none; margin: var(--s-4) 0 0; padding: 0; }
  li { min-width: 0; }
  li.failed { color: var(--c-danger); }
  li.warn { color: var(--c-warning); }
  summary, .row { display: flex; align-items: center; gap: var(--s-4); min-height: 40px; cursor: default; }
  summary { cursor: pointer; }
  li .name { flex: 1; min-width: 0; color: var(--c-text); overflow-wrap: anywhere; }
  li .state { color: inherit; font-size: var(--fs-sm); font-weight: 600; }
  .more { display: grid; gap: var(--s-3); justify-items: start; padding: 0 0 var(--s-4) calc(16px + var(--s-4)); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .more p { overflow-wrap: anywhere; }
  code { color: var(--c-faint); font-size: var(--fs-sm); }
  .passed { margin-top: var(--s-4); color: var(--c-success); }
  @media (pointer: coarse) { summary, .row { min-height: 44px; } }
</style>
