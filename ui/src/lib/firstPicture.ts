// The picture a player shows before it is played. A video that fades up from black starts on a black frame, which looks
// like a video that failed to load. Then this finds the first frame of the opening that can be seen. It is only shown
// until somebody plays or moves: from there on the player shows exactly what is in the video.

/** Seconds into the video that are looked at, in order. */
export const LOOK = [0, 0.25, 0.5, 0.75, 1, 1.5, 2, 3];
const DARK = 24; // mean light (0 to 255) under which an opening frame counts as black
const NEAR = 0.7; // a frame this near the lightest one has finished fading up

/** The time to show, or null when the first frame is fine as it is (or nothing lighter follows). */
export function firstGood(samples: { t: number; light: number }[]): number | null {
  if (!samples.length || samples[0].light >= DARK) return null;
  const most = Math.max(...samples.map((s) => s.light));
  const hit = samples.find((s) => s.light >= most * NEAR);
  return hit && hit !== samples[0] && hit.light > samples[0].light + 4 ? hit.t : null;
}

const once = (video: HTMLVideoElement, name: string) =>
  new Promise<void>((ok, no) => {
    const timer = setTimeout(no, 15_000);
    video.addEventListener(name, () => { clearTimeout(timer); ok(); }, { once: true });
    video.addEventListener('error', () => { clearTimeout(timer); no(); }, { once: true });
  });

/** That frame of `src` as a picture, looking from `from` seconds on; null when there is no need for one, or no way. */
export async function firstPicture(src: string, from = 0, stopped = () => false): Promise<string | null> {
  const video = document.createElement('video');
  try {
    video.muted = true;
    video.preload = 'auto';
    const ready = once(video, 'loadeddata');
    video.src = src;
    await ready;
    const small = document.createElement('canvas');
    small.width = 32;
    small.height = 18;
    const ctx = small.getContext('2d', { willReadFrequently: true });
    if (!ctx) return null;
    const go = async (t: number) => {
      const there = once(video, 'seeked');
      video.currentTime = from + t;
      await there;
    };
    const samples: { t: number; light: number }[] = [];
    for (const t of LOOK) {
      if (stopped() || from + t >= video.duration) break;
      await go(t);
      ctx.drawImage(video, 0, 0, small.width, small.height);
      const px = ctx.getImageData(0, 0, small.width, small.height).data;
      let sum = 0;
      for (let i = 0; i < px.length; i += 4) sum += 0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2];
      samples.push({ t, light: sum / (px.length / 4) });
      if (samples.length === 1 && samples[0].light >= DARK) return null;
    }
    const t = firstGood(samples);
    if (t === null || stopped()) return null;
    await go(t);
    const full = document.createElement('canvas');
    full.width = video.videoWidth;
    full.height = video.videoHeight;
    full.getContext('2d')?.drawImage(video, 0, 0);
    return full.toDataURL('image/jpeg', 0.9);
  } catch {
    return null; // the browser cannot play it, or it went away: the player says so itself
  } finally {
    video.removeAttribute('src');
    video.load();
  }
}
