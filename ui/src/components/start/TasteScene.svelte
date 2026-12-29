<script lang="ts">
  import type { StyleFacts } from '../../lib/types';
  import room from '../../tastes/room.webp';
  import graph from '../../tastes/graph.webp';
  import swing from '../../tastes/swing.webp';
  import title from '../../tastes/title.webp';
  import crowd from '../../tastes/crowd.webp';
  import sheet from '../../tastes/months.webp';
  import pottery from '../../tastes/pottery.webp';
  import coast from '../../tastes/coast.webp';
  import train from '../../tastes/train.webp';
  import dusk from '../../tastes/dusk.webp';

  let { name, picture, facts }: { name: string; picture: string | null; facts: StyleFacts } = $props();
  const uid = $props.id();
  const camera = $derived(facts['camoverlay.style']);
  const soft = $derived(facts['bokeh.enabled'] === true);
  const shot = $derived.by(() => {
    if (soft && !camera) return facts['captions.burn'] ? train : pottery;
    if (/screen|lesson/.test(name)) return sheet;
    if (/news|explain/.test(name)) return graph;
    if (/game|action/.test(name)) return crowd;
    if (/product|hand/.test(name)) return pottery;
    if (/podcast|two-person/.test(name)) return room;
    if (/talk/.test(name)) return picture || room;
    if (/vlog|travel/.test(name)) return coast;
    if (/short/.test(name)) return swing;
    if (/voice|essay/.test(name)) return train;
    if (camera) return facts['captions.burn'] ? coast : dusk;
    if (facts['captions.box']) return title;
    if (facts['captions.highlight'] === 'spoken') return swing;
    return picture || dusk;
  });
</script>

<!-- All shots share this coordinate system. The pottery outline follows the CC0 still. -->
<defs>
  <clipPath id="{uid}-pot"><path d="M34 133 Q10 103 46 65 L50 55 Q44 52 53 44 L54 28 Q68 24 86 28 L88 44 Q96 48 91 55 L101 74 L116 75 L119 72 Q144 66 181 72 L187 77 L184 88 L195 83 L200 65 Q225 58 251 65 L257 81 Q302 130 263 144 Q220 155 186 143 Q156 154 116 145 L104 135 Q72 145 34 133Z" /></clipPath>
  <clipPath id="{uid}-card"><rect x="166" y="81" width="142" height="87" rx="12" /></clipPath>
  {#if soft}<filter id="{uid}-blur"><feGaussianBlur stdDeviation="7" /></filter>{/if}
</defs>
<image href={shot} width="320" height="180" preserveAspectRatio="xMidYMid slice" filter={soft && !camera ? `url(#${uid}-blur)` : undefined} />
{#if (soft && !camera) || camera === 'cutout'}
  <image href={pottery} width="320" height="180" clip-path="url(#{uid}-pot)" transform={soft && !camera ? undefined : 'translate(137 87) scale(.58)'} />
{:else if camera}
  <image href={picture || pottery} x="166" y="81" width="142" height="87" clip-path="url(#{uid}-card)" preserveAspectRatio="xMidYMid slice" />
{/if}
