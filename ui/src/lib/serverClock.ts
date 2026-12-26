// The time as the server has it, in seconds. The studio is also used from a phone or another computer, whose clock may be
// minutes off, and everything a run says carries the server's time. Each answer names it (the Date header, whole seconds).
const NOTICED_S = 2; // below this it is the rounding and the way of the answer
let ahead = 0;

export function hearClock(date: string | null | undefined, now = Date.now()): void {
  const at = date ? Date.parse(date) : NaN;
  if (Number.isNaN(at)) return;
  const off = (at + 500 - now) / 1000;
  // a step only when it is a real one, so that times on the screen do not tremble
  if (Math.abs(off - ahead) > NOTICED_S) ahead = Math.abs(off) > NOTICED_S ? off : 0;
}
export const serverNow = (): number => Date.now() / 1000 + ahead;
