import { beforeEach, describe, expect, it } from 'vitest';
import { capsSeen, drawn, rememberCaps, rememberRow, rowSeen } from '../../src/lib/capsSeen';
import type { Capabilities } from '../../src/lib/types';

const caps = (over: Partial<Capabilities>): Capabilities => ({ feedback: false, draft: false, open_folder: false, signoff: false, new_take: false, upload: false, example: false, source_media: false, ...over });

describe('what the server could do last time', () => {
  beforeEach(() => {
    localStorage.clear();
    for (const c of document.cookie.split('; ')) document.cookie = `${c.split('=')[0]}=; path=/; max-age=0`;
  });

  it('nothing is drawn early in a browser that never asked', () => {
    expect(capsSeen()).toEqual([]);
    expect(drawn('new_take', caps({}), false, capsSeen())).toBe(false);
  });

  it('keeps only the names the first paint depends on, and only those that were on', () => {
    rememberCaps(caps({ new_take: true, setup: true, upload: true, telemetry: false }));
    expect(capsSeen()).toEqual(['new_take', 'setup']);
    expect(localStorage.getItem('rushes.caps.seen')).toBe('["new_take","setup"]');
  });

  it('draws from what was seen until the answer is here, then from the answer alone', () => {
    rememberCaps(caps({ new_take: true }));
    const seen = capsSeen();
    expect(drawn('new_take', caps({}), false, seen)).toBe(true);
    expect(drawn('setup', caps({}), false, seen)).toBe(false);
    // an older server answers: the row goes, whatever was seen before
    expect(drawn('new_take', caps({}), true, seen)).toBe(false);
    expect(drawn('setup', caps({ setup: true }), true, seen)).toBe(true);
  });

  it('a server that can do less is remembered as that', () => {
    rememberCaps(caps({ new_take: true, setup: true }));
    rememberCaps(caps({}));
    expect(capsSeen()).toEqual([]);
  });

  it('a row is noted by its name, and forgotten when it was not shown', () => {
    expect(rowSeen('account')).toBe(false);
    rememberRow('account', true);
    rememberRow('other', true);
    expect(rowSeen('account')).toBe(true);
    rememberRow('account', false);
    expect(rowSeen('account')).toBe(false);
    expect(rowSeen('other')).toBe(true);
    localStorage.setItem('rushes.rows.seen', '"account"');
    document.cookie = 'rushes_rows_seen=; path=/; max-age=0';
    expect(rowSeen('account')).toBe(false);
  });

  it('a damaged note is read as nothing', () => {
    localStorage.setItem('rushes.caps.seen', '{"new_take":true}');
    expect(capsSeen()).toEqual([]);
  });
});
