import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import Signoff from '../../../src/components/Signoff.svelte';
import type { SignoffStatus } from '../../../src/lib/types';

const status = {
  groups: [
    { group: 'cut', stages: ['cut'], state: 'signed', can_sign: true, missing: [], changed: [], note: null },
    { group: 'look', stages: ['skin', 'bokeh'], state: 'stale', can_sign: true, missing: [], changed: ['bokeh'], note: null },
    { group: 'package', stages: ['render'], state: 'unsigned', can_sign: false, missing: ['render'], changed: [], note: null },
  ],
} as unknown as SignoffStatus;

describe('Signoff', () => {
  it('says how far the sign-off is, and lists a row per group with its state', async () => {
    render(Signoff, { take: 't', profile: 'p', status, onchange: () => {} });
    const button = screen.getByRole('button', { name: /^Signed 1\/3/ });
    expect(screen.queryByRole('dialog')).toBeNull();
    await fireEvent.click(button);
    const rows = [...screen.getByRole('dialog', { name: 'Sign-off' }).querySelectorAll<HTMLElement>('[data-group]')];
    expect(rows.map((r) => r.dataset.state)).toEqual(['signed', 'stale', 'missing']);
    expect(rows[1].textContent).toContain('blur');
    expect(rows[2].textContent).toContain('needs the render first');
    // a group that cannot be signed yet has its button and its note off
    expect(rows[2].querySelector('button')?.disabled).toBe(true);
    expect(rows[0].querySelector('button')?.textContent).toBe('Sign again');
    expect(rows[1].querySelector('button')?.textContent).toBe('Sign');
  });
  it('is off while the sign-offs load', () => {
    render(Signoff, { take: 't', profile: 'p', status: null, onchange: () => {} });
    expect((screen.getByRole('button', { name: /Sign-off/ }) as HTMLButtonElement).disabled).toBe(true);
  });
});
