<script lang="ts" module>
  // 16 px stroke icons, drawn for this UI (no icon library).
  export const PATHS: Record<string, string> = {
    play: 'M5.5 3.2v9.6a.7.7 0 0 0 1.07.6l7.4-4.8a.7.7 0 0 0 0-1.2l-7.4-4.8a.7.7 0 0 0-1.07.6z',
    pause: 'M5 3v10M11 3v10',
    stop: 'M4 4h8v8H4z',
    bell: 'M8 2a4 4 0 0 0-4 4c0 3.4-1.2 4.6-1.5 5.2h11C13.2 10.6 12 9.4 12 6a4 4 0 0 0-4-4zM6.6 13.4a1.6 1.6 0 0 0 2.8 0',
    check: 'M3.5 8.5l3 3 6-7',
    x: 'M4 4l8 8M12 4l-8 8',
    globe: 'M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM2 8h12M8 2c2 1.8 2.8 3.8 2.8 6S10 12.2 8 14c-2-1.8-2.8-3.8-2.8-6S6 3.8 8 2z',
    file: 'M3.5 2h5L12.5 6v8h-9zM8.5 2v4h4',
    folder: 'M2 4.5A1.5 1.5 0 0 1 3.5 3h3L8 4.5h4.5A1.5 1.5 0 0 1 14 6v5.5a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 11.5z',
    note: 'M3 3h10v7l-3 3H3zM10 13v-3h3',
    rerun: 'M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3',
    chip: 'M4.5 4.5h7v7h-7zM6.5 2v2.5M9.5 2v2.5M6.5 11.5V14M9.5 11.5V14M2 6.5h2.5M2 9.5h2.5M11.5 6.5H14M11.5 9.5H14',
    cloud: 'M4.5 12.5h7a3 3 0 0 0 .4-6 4 4 0 0 0-7.6 1A2.5 2.5 0 0 0 4.5 12.5z',
    back: 'M10 3.5L5.5 8l4.5 4.5',
    next: 'M6 3.5L10.5 8 6 12.5',
    up: 'M3.5 10L8 5.5l4.5 4.5',
    upload: 'M8 10V2.5M4.5 6L8 2.5 11.5 6M3 9.5v3h10v-3',
    down: 'M3.5 6L8 10.5 12.5 6',
    updown: 'M5 5.5L8 2.5l3 3M5 10.5l3 3 3-3M8 3v10',
    undo: 'M5.5 4L3 6.5 5.5 9M3 6.5h6.5a3.5 3.5 0 0 1 0 7H7',
    redo: 'M10.5 4L13 6.5 10.5 9M13 6.5H6.5a3.5 3.5 0 0 0 0 7H9',
    spark: 'M8 2v3M8 11v3M2 8h3M11 8h3M4 4l2 2M10 10l2 2M12 4l-2 2M6 10l-2 2',
    keyboard: 'M2 4.5h12v7H2zM4.5 7h1M7.5 7h1M10.5 7h1M5 9.5h6',
    film: 'M2.5 3h11v10h-11zM2.5 6h11M2.5 10h11M5.5 3v10M10.5 3v10',
    split: 'M8 2v12M3 4h10v8H3z',
    bot: 'M4 5.5h8v6.5H4zM8 3v2.5M6 8.5h.01M10 8.5h.01M2.5 8v2M13.5 8v2',
    send: 'M2.5 8L13.5 3l-3.5 10.5-2-4.5z',
    dot: 'M8 8h.01',
    'dot-lg': 'M8 4.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z',
    warn: 'M8 2.5l6 10.5H2zM8 6.5v3M8 11.5h.01',
    trash: 'M2.5 4.5h11M6 4.5V3h4v1.5M4 4.5l.7 8.5h6.6l.7-8.5M6.8 7v4M9.2 7v4',
    pencil: 'M10.5 2.5l3 3-8 8H2.5v-3zM9 4l3 3',
    eye: 'M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8zM8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4z',
    'eye-off': 'M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8zM8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM2.5 13.5l11-11',
    copy: 'M5.5 5.5h7v8h-7zM3.5 10.5v-8h7',
    sound: 'M2.5 6.5H5L8 4v8L5 9.5H2.5zM10.5 6a3 3 0 0 1 0 4M12 4.2a5.4 5.4 0 0 1 0 7.6',
    'sound-off': 'M2.5 6.5H5L8 4v8L5 9.5H2.5zM10.5 6.5l3 3M13.5 6.5l-3 3',
    expand: 'M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3',
    sliders: 'M3 4.5h10M3 11.5h10M6 3v3M10 10v3',
    gauge: 'M2.5 11a5.5 5.5 0 1 1 11 0M8 11l2.5-3.5',
    question: 'M6 6a2 2 0 1 1 2.8 1.8c-.5.3-.8.7-.8 1.2v.5M8 12h.01',
    octagon: 'M5 1.8h6l3.2 3.2v6L11 14.2H5L1.8 11V5zM8 5v4M8 11.5h.01',
    person: 'M8 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM3.5 14v-1.2A4.5 4.5 0 0 1 8 8.5a4.5 4.5 0 0 1 4.5 4.3V14',
    more: 'M3 8h.01M8 8h.01M13 8h.01',
    'chevron-down': 'M4 6l4 4 4-4',
    plus: 'M8 3v10M3 8h10',
    search: 'M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10zM10.6 10.6L14 14',
    command: 'M5.5 5.5h5v5h-5zM5.5 5.5V4A1.5 1.5 0 1 0 4 5.5zM10.5 5.5H12A1.5 1.5 0 1 0 10.5 4zM10.5 10.5V12a1.5 1.5 0 1 0 1.5-1.5zM5.5 10.5H4A1.5 1.5 0 1 0 5.5 12z',
    sidebar: 'M2.5 3h11v10h-11zM6 3v10',
    inspector: 'M2.5 3h11v10h-11zM10 3v10',
    home: 'M2.5 7.5L8 3l5.5 4.5V13h-11zM6.5 13V9.5h3V13',
    settings: 'M8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM8 1.8v1.7M8 12.5v1.7M1.8 8h1.7M12.5 8h1.7M3.6 3.6l1.2 1.2M11.2 11.2l1.2 1.2M12.4 3.6l-1.2 1.2M4.8 11.2l-1.2 1.2',
    sun: 'M8 10.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1',
    moon: 'M13 9.5A5.5 5.5 0 0 1 6.5 3 5.5 5.5 0 1 0 13 9.5z',
    monitor: 'M2 3h12v8H2zM6 13.5h4M8 11v2.5',
    contrast: 'M8 13.5a5.5 5.5 0 1 0 0-11 5.5 5.5 0 0 0 0 11zM8 2.5v11M8 5l3.8 0M8 8h5.4M8 11h3.8',
    list: 'M5.5 4h8M5.5 8h8M5.5 12h8M2.5 4h.01M2.5 8h.01M2.5 12h.01',
    grid: 'M2.5 2.5h4.5v4.5H2.5zM9 2.5h4.5v4.5H9zM2.5 9h4.5v4.5H2.5zM9 9h4.5v4.5H9z',
    link: 'M6.5 9.5l3-3M7 4.5l1-1a2.5 2.5 0 0 1 3.5 3.5l-1 1M9 11.5l-1 1A2.5 2.5 0 0 1 4.5 9l1-1',
    external: 'M9 3h4v4M13 3L7.5 8.5M11 9.5V13H3V5h3.5',
    lock: 'M4 7.5h8V13H4zM5.5 7.5V5.5a2.5 2.5 0 0 1 5 0v2',
    clock: 'M8 13.5a5.5 5.5 0 1 0 0-11 5.5 5.5 0 0 0 0 11zM8 5v3l2 1.5',
    tasks: 'M2.5 4h7M2.5 8h11M2.5 12h4.5M12 3.5l1 1 1.5-2',
    profile: 'M3 4.5h10M3 8h10M3 11.5h10M5.5 3v3M10.5 6.5v3M7 10v3',
    'chevron-right': 'M6 4l4 4-4 4',
    'chevron-left': 'M10 4L6 8l4 4',
    download: 'M8 2.5V10M4.5 6.5L8 10l3.5-3.5M3 12.5h10',
    image: 'M2.5 3h11v10h-11zM2.5 10.5l3-3 2.5 2.5 2-2 3.5 3.5M10.5 6h.01',
    text: 'M3 4h10M3 7h10M3 10h7M3 13h4',
    star: 'M8 1.8l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z',
    bookmark: 'M4 2.5h8v11L8 10.6 4 13.5z',
    flag: 'M3.5 14V2.5M3.5 3h8l-1.5 2.5L11.5 8h-8',
  };
</script>

<script lang="ts">
  let { name, size = 16, label }: { name: keyof typeof PATHS | string; size?: number; label?: string } = $props();
  const filled = $derived(name === 'play' || name === 'stop' || name === 'dot-lg');
</script>

<svg
  width={size}
  height={size}
  viewBox="0 0 16 16"
  fill={filled ? 'currentColor' : 'none'}
  stroke={filled ? 'none' : 'currentColor'}
  stroke-width="1.5"
  stroke-linecap="round"
  stroke-linejoin="round"
  role={label ? 'img' : undefined}
  aria-label={label}
  aria-hidden={label ? undefined : true}
  style="flex:none"
>
  <path d={PATHS[name] ?? ''} />
</svg>
