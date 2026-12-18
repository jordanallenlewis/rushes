import { describe, expect, it } from 'vitest';
import { describeAutonomy } from '../../src/lib/autonomy-text';
import { runRequestFor } from '../../src/lib/autonomy.svelte';
describe('autonomy copy', () => {
  it('resolves guided against the profile', () => { expect(describeAutonomy('guided', false).stops).toEqual([]); expect(describeAutonomy('guided', true).stops).toEqual(['cut', 'look', 'package']); });
  it('keeps run request mapping', () => { expect(runRequestFor('p', 'hands-off')).toEqual({ profile: 'p', no_signoff: true }); expect(runRequestFor('p', 'hands-on')).toEqual({ profile: 'p', signoff: true }); });
});
