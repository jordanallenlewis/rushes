<script lang="ts">
  // The person, as small as an icon: the first letter of the handle. The site gives an app no name and no picture.
  let { handle, size = 16 }: { handle: string; size?: number } = $props();
</script>

<span class="mark" class:big={size > 20} style:width="{size}px" style:height="{size}px" data-letter={handle.slice(0, 1).toUpperCase()} aria-hidden="true"></span>

<style>
  .mark { flex: none; display: inline-grid; place-items: center; border-radius: 50%; background: var(--c-text); color: var(--c-bg); font-size: var(--fs-micro); line-height: 1; font-weight: 650; user-select: none; }
  /* a picture, not text: the name stands beside it */
  .mark::before { content: attr(data-letter); }
  .big { font-size: var(--fs-lg); }
</style>
