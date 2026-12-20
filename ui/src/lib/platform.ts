// What differs between the places the studio runs: a browser tab (`rushes serve`) and a native window, on macOS,
// Windows or Linux. Everything platform-specific goes through this module, so the UI itself stays shell-agnostic.

export type Os = 'mac' | 'windows' | 'linux';

export function detectOs(nav: Pick<Navigator, 'userAgent' | 'platform'> | undefined = typeof navigator === 'undefined' ? undefined : navigator): Os {
  const s = `${nav?.platform ?? ''} ${nav?.userAgent ?? ''}`;
  if (/mac|iphone|ipad/i.test(s)) return 'mac';
  return /win/i.test(s) ? 'windows' : 'linux';
}

export const os: Os = detectOs();
export const isMac = os === 'mac';
