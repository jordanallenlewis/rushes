// A recording looked at in the page itself, so that its picture and length stand there before the file has arrived.
// Nothing is sent for it. A format this browser does not play gives nothing; the server's own picture comes later.
export interface FirstLook { duration: number | null; width: number | null; height: number | null; still: string | null }

const WAIT_MS = 6000;

export function firstLook(file: File): Promise<FirstLook | null> {
  if (typeof document === 'undefined' || !URL.createObjectURL || /\.mxf$/i.test(file.name)) return Promise.resolve(null);
  return new Promise((done) => {
    const sound = file.type.startsWith('audio/');
    const el = document.createElement(sound ? 'audio' : 'video') as HTMLVideoElement;
    let url = '';
    try { url = URL.createObjectURL(file); } catch { return done(null); }
    let over = false;
    let seen: FirstLook | null = null;
    const end = () => {
      if (over) return;
      over = true;
      clearTimeout(timer);
      el.removeAttribute('src'); el.load();
      URL.revokeObjectURL(url);
      done(seen);
    };
    const timer = setTimeout(end, WAIT_MS);
    el.muted = true; el.playsInline = true; el.preload = 'auto';
    el.onerror = end;
    el.onloadedmetadata = () => {
      const length = Number.isFinite(el.duration) ? el.duration : null;
      seen = { duration: length, width: el.videoWidth || null, height: el.videoHeight || null, still: null };
      if (!seen.width) return end();
      el.currentTime = Math.min((length ?? 0) * 0.1, 5) || 0.01;
    };
    el.onseeked = () => {
      try {
        const k = Math.min(1, 960 / Math.max(el.videoWidth, el.videoHeight));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(el.videoWidth * k); canvas.height = Math.round(el.videoHeight * k);
        canvas.getContext('2d')!.drawImage(el, 0, 0, canvas.width, canvas.height);
        canvas.toBlob((b) => { if (seen && b) seen.still = URL.createObjectURL(b); end(); }, 'image/jpeg', 0.85);
      } catch { end(); }
    };
    el.src = url;
  });
}
