<script lang="ts">
  import { fmtTime } from '../lib/runModel';
  import type { KeptWords } from '../lib/types';

  let { kept, seek }: { kept: KeptWords; seek: (t: number) => void } = $props();
</script>

<button class="proof" onclick={() => seek(kept.out0)}>
  Kept “{kept.text}” <span>at <span class="num">{fmtTime(kept.out0, true)}</span></span>
</button>

<style>
  .proof { align-self: start; padding: var(--s-2) 0; border: 0; background: none; color: var(--c-text); font: inherit; text-align: left; overflow-wrap: anywhere; cursor: pointer; }
  .proof > span { white-space: nowrap; }
  .num { text-decoration: underline; text-underline-offset: 3px; }
  .proof:hover { text-decoration: underline; text-underline-offset: 3px; }
  @media (pointer: coarse) { .proof { min-height: var(--h-touch); } }
</style>
