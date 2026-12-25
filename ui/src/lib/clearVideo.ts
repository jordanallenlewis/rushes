// Whether this browser shows what is under a see-through video. The layers of the planned edit are VP9 with alpha, which
// Safari plays without the alpha: the picture under a card would be black. One tiny clear clip, drawn once, tells.
import type { LivePlan } from './livePlan';

// 16 x 16, 0.4 s, wholly transparent; made with ffmpeg (libvpx-vp9, yuva420p)
const CLEAR = 'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAIKEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHGTbuMU6uEElTDZ1OsggEQTbuMU6uEHFO7a1OsggH07AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmoCrXsYMPQkBNgIRMYXZmV0GETGF2ZkSJiEB5AAAAAAAAFlSua8WuAQAAAAAAADzXgQFzxYgAAAAAAAAAAZyBACK1nIN1bmSIgQCGhVZfVlA5g4EBI+ODhAvrwgDgjbCBELqBEJqBAlPAgQESVMNn1HNz0WPAi2PFiAAAAAAAAAABZ8icRaOHRU5DT0RFUkSHj0xhdmMgbGlidnB4LXZwOWfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDAuNDAwMDAwMDAwAB9DtnVAheeBAKDMoaWBAAAAgkmDQgAA8AD2ADgkHBlOAAAwYAAAEL/G8//8F///8igAdaGipqDugQGlm4JJg0IAAPAA9gA4JBwZTgAAMGAAABC//9PgAKCyoZOBAMgAhgBAkhwAXgAAAyAAAEJAdaGWppTugQGlj4YAQJIcAF4AAAMgAABCQPuC/zgcU7trkbuPs4EAt4r3gQHxggFp8IED';
let asked: Promise<boolean> | null = null;

/** False once it is known that see-through video does not work here; what cannot be told counts as working. */
export function clearVideoPlays(): Promise<boolean> {
  return (asked ??= new Promise<boolean>((tell) => {
    const url = URL.createObjectURL(new Blob([Uint8Array.from(atob(CLEAR), (c) => c.charCodeAt(0))], { type: 'video/webm' }));
    const video = document.createElement('video');
    const done = (plays: boolean) => { clearTimeout(late); video.removeAttribute('src'); URL.revokeObjectURL(url); tell(plays); };
    const late = setTimeout(() => done(true), 5000);
    video.muted = video.playsInline = true;
    video.preload = 'auto';
    video.onerror = () => done(false);
    video.onloadeddata = () => {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 16;
      const pen = canvas.getContext('2d');
      if (!pen) return done(true);
      pen.drawImage(video, 0, 0);
      done(pen.getImageData(8, 8, 1, 1).data[3] < 128);
    };
    video.src = url;
  }));
}

/** The plan with a still picture in the place of every see-through clip. */
export function withStills(plan: LivePlan): LivePlan {
  if (!plan.layers.some((l) => l.clear !== undefined)) return plan;
  return { ...plan, layers: plan.layers.map((l) => (l.clear === undefined ? l : { ...l, file: undefined, still: l.clear || undefined, ready: false })) };
}
export const STILLS_SAY = 'Moving graphics stand still in this browser. The finished video has them moving.';
