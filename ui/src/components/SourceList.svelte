<script lang="ts">
  import type { Source } from '../lib/types';
  import { ROLE_LABEL, resolution } from '../lib/sources';
  import { fmtTime } from '../lib/runModel';

  // Each file of a take with its role (camera, screen, program...), resolution and length.
  let { sources, compact = false }: { sources: Source[]; compact?: boolean } = $props();
</script>

<ul class="src" class:compact aria-label="Sources">
  {#each sources as s (s.file)}
    <li data-role={s.role}>
      {#if s.role !== 'main' || s.from !== 'name'}<span class="role {s.role}">{s.role === 'main' ? 'Main video' : ROLE_LABEL[s.role]}</span>{/if}
      <span class="file" title={s.file}>{s.file.split('/').pop()}</span>
      {#if resolution(s)}<span class="meta num">{resolution(s)}</span>{/if}
      {#if s.offset}<span class="meta mono num" title="Synced to the main recording">{s.offset > 0 ? '+' : ''}{s.offset.toFixed(2)} s</span>{/if}
      {#if s.duration}<span class="meta mono num">{fmtTime(s.duration)}</span>{/if}
    </li>
  {/each}
</ul>

<style>
  .src { container-type: inline-size; list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
  li { display: flex; align-items: center; gap: 8px; min-width: 0; font-size: var(--fs-sm); }
  .compact li { font-size: var(--fs-sm); gap: 6px; }
  .role { flex: none; font-size: var(--fs-sm); font-weight: 600; padding: 1px 7px; border-radius: var(--r-xs); color: var(--c-muted); background: var(--c-raised); }
  .role.cam, .role.screen, .role.program, .role.audio { color: var(--c-muted); background: var(--c-raised); }
  .file { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: var(--one-line); color: var(--c-text); }
  /* large text: the name goes on as many lines as it needs */
  @container (max-width: 16em) { li { flex-wrap: wrap; } .file { flex: 1 0 100%; overflow-wrap: anywhere; white-space: normal; } }
  .meta { flex: none; color: var(--c-faint); }
</style>
