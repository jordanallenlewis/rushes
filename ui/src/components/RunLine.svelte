<script lang="ts">
  // The one line under a project's toolbar, the same on all its pages (lib/runLine.ts makes the words): what is happening,
  // the one thing to do about it, and at the end whether everything is saved. Its height never changes, so nothing under
  // it ever moves; a longer text is cut, and read whole when it is pointed at.
  import { tick } from 'svelte';
  import type { SaveState } from '../lib/autosave.svelte';
  import type { Act, Line } from '../lib/runLine';
  import { shell } from '../lib/shell.svelte';
  import Icon from './Icon.svelte';

  let { line, save = 'idle', busy = false, plain = false, unsaved = '', onact, ontheirs }: {
    line: Line; save?: SaveState; busy?: boolean;
    /** the page has a more important button of its own: none here is the white one */
    plain?: boolean;
    /** why nothing here can be saved at all (an older server) */
    unsaved?: string;
    onact: (act: Act) => void; ontheirs?: () => void;
  } = $props();
  const ICON = { plain: null, going: null, ask: 'person', good: 'check', bad: 'warn' } as const;
  const SAVE: Partial<Record<SaveState, string>> = { saving: 'Saving…', saved: 'Saved', failed: 'Not saved. Trying again…', refused: 'Not saved', theirs: 'Not saved. Changed elsewhere' };
  /** Pause and Resume are one button that changes its word, so a second press never hits something else. */
  const keyOf = (a: Act) => (a.id === 'pause' || a.id === 'resume' ? 'hold' : a.id);
  let root = $state<HTMLElement>();
  // the button that was pressed can be gone with the next state: the keyboard stays on the line, not at the top of the page
  let held = false;
  $effect.pre(() => { void line; held = !!root?.contains(document.activeElement); });
  $effect(() => {
    void line;
    if (held) void tick().then(() => { if (!document.activeElement || document.activeElement === document.body) root?.focus({ preventScroll: true }); });
  });
</script>

<section class="run-line {line.tone}" data-line={line.id} aria-label="What is happening" tabindex="-1" bind:this={root}>
  {#if ICON[line.tone] && line.text}<Icon name={ICON[line.tone]!} size={14} />{:else if line.tone === 'going'}<i class="live" class:still={line.id === 'paused' || line.id === 'lost'} aria-hidden="true"></i>{/if}
  <p class="say" title={[line.text, line.more].filter(Boolean).join(' ')}><span class="text" role="status">{line.text}</span>{#if line.more}<span class="more num">{line.more}</span>{/if}</p>
  {#if line.acts.length}
    <div class="acts">
      {#each line.acts as a (keyOf(a))}
        <button class="btn sm" class:primary={a.main && !plain} class:ghost={a.id === 'close'} class:icon={a.id === 'close'} aria-disabled={busy || undefined} data-act={a.id} aria-label={a.id === 'close' ? 'Close' : a.label} onclick={() => { if (!busy) onact(a); }}>
          {#if a.id === 'close'}<Icon name="x" size={14} />{:else}{#if a.id === 'pause' || a.id === 'resume'}<Icon name={a.id === 'pause' ? 'pause' : 'play'} size={12} />{/if}{shell.phone ? (a.short ?? a.label) : a.label}{/if}
        </button>
      {/each}
    </div>
  {/if}
  <span class="save" class:bad={['failed', 'refused', 'theirs'].includes(save)} role="status" data-testid="save-state">{SAVE[save] ?? unsaved}{#if save === 'theirs' && ontheirs}{' '}<button class="btn sm" onclick={ontheirs}>Load theirs</button>{/if}</span>
  {#if line.bar !== null}<div class="meter" class:off={line.id === 'lost'} role="progressbar" aria-label="Edit progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(line.bar * 100)}><i style="transform:scaleX({line.bar})"></i></div>{/if}
</section>

<style>
  .run-line { position: relative; flex: none; display: flex; align-items: center; gap: var(--s-4); height: var(--w-runline); padding: 0 var(--s-5); border-bottom: 1px solid var(--c-line); background: var(--c-surface); color: var(--c-muted); outline: none; }
  .run-line > :global(svg) { flex: none; }
  .text { color: var(--c-text); }
  .good > :global(svg) { color: var(--c-success); }
  .bad > :global(svg) { color: var(--c-danger); }
  .live { flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--c-text); animation: pulse 1.6s var(--ease) infinite; }
  .live.still { background: var(--c-faint); animation: none; }
  .say { display: flex; align-items: baseline; gap: var(--s-4); min-width: 0; overflow: hidden; white-space: nowrap; }
  .text { flex: 0 1 auto; min-width: 0; overflow: hidden; font-weight: 550; text-overflow: ellipsis; }
  .more { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .acts { flex: none; display: flex; align-items: center; gap: var(--s-3); }
  .acts .primary { height: var(--h-xs); padding: 0 var(--s-5); }
  .save { flex: none; margin-left: auto; color: var(--c-faint); font-size: var(--fs-sm); white-space: nowrap; }
  .save.bad { color: var(--c-danger); }
  .meter { position: absolute; right: 0; bottom: -1px; left: 0; height: 2px; overflow: hidden; background: var(--c-line); }
  .meter i { display: block; height: 100%; background: var(--c-text); transform-origin: left; transition: transform var(--m-panel) var(--ease); }
  .meter.off i { background: var(--c-faint); }
  @media (pointer: coarse) {
    .run-line { height: var(--w-runline-touch); }
    .acts { gap: var(--s-4); }
    .acts .primary { height: var(--h-touch); }
  }
  /* a phone: the words take two lines beside the buttons, and what comes after them stands under them */
  @media (max-width: 600px) {
    .run-line { height: max(var(--w-runline-touch), 4.3em); /* larger text: room for the same two lines */ padding: 0 max(var(--s-5), env(safe-area-inset-right)) 0 max(var(--s-5), env(safe-area-inset-left)); }
    .say { flex: 1; display: block; white-space: normal; line-height: var(--lh-sm); }
    .text { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
    .more { display: block; font-size: var(--fs-sm); white-space: nowrap; }
    .say:has(+ .acts > :nth-child(2)) .more { display: none; }
    .save { margin-left: 0; max-width: 9em; white-space: normal; text-align: right; line-height: var(--lh-sm); }
    .acts .btn { min-height: var(--h-touch); height: auto; white-space: normal; line-height: var(--lh-sm); max-width: 40vw; padding: 0 var(--s-5); overflow: hidden; text-overflow: ellipsis; }
  }
</style>
