// Preferences this browser keeps for the studio (theme, autonomy). `rushes serve` picks a free port on each start, and
// localStorage belongs to one port, so a choice stored there alone is gone on the next start. Cookies are shared by
// every port of a host, so the cookie is the one that is read; localStorage holds choices made before this existed,
// and stands in where cookies are off. Values are plain words, never anything private: other local servers can see them.
const YEAR_S = 365 * 24 * 60 * 60;

const cookieName = (key: string) => key.replace(/[^a-z0-9]/gi, '_');

export function readPref(key: string): string | null {
  try {
    const name = `${cookieName(key)}=`;
    const hit = document.cookie.split('; ').find((c) => c.startsWith(name));
    if (hit) return decodeURIComponent(hit.slice(name.length));
  } catch {
    /* no cookies here */
  }
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // private mode
  }
}

export function writePref(key: string, value: string): void {
  try {
    document.cookie = `${cookieName(key)}=${encodeURIComponent(value)}; path=/; max-age=${YEAR_S}; samesite=lax`;
  } catch {
    /* no cookies here */
  }
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
}
