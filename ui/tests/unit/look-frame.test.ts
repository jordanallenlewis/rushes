import { describe, expect, it } from 'vitest';
import { cameraSettings, cameraChoices, chooseLook, type LookFrame } from '../../src/lib/lookFrame';

describe('comparing a camera with a built-in picture in picture', () => {
  const frame: LookFrame = { main: 'screen', cam: 'presenter', at: 1,
    settings: { 'picture.layout': 'pip', 'layout.enabled': true, 'camoverlay.enabled': true, 'camoverlay.style': 'rounded' } };
  it('offers only styles with the right source and mask', () => {
    expect(cameraChoices({ ...frame, mask: 'face', role: 'main' })).toEqual(['original', 'rounded', 'circle']);
    expect(cameraChoices({ ...frame, mask: 'face', role: 'cam' })).toEqual(['original', 'rounded', 'circle', 'cutout', 'blur']);
  });
  it('takes the camera off completely for Original and keeps presenter shots for blur', () => {
    expect(cameraSettings('original', true)).toMatchObject({ 'picture.layout': 'single', 'camoverlay.enabled': false, 'layout.enabled': false });
    expect(cameraSettings('blur', true)).toMatchObject({ 'picture.layout': 'single', 'camoverlay.enabled': false, 'layout.enabled': true, 'bokeh.enabled': true });
    expect(cameraSettings('original', false)).toEqual({ 'bokeh.enabled': false });
  });
  it('clears preset overrides together while keeping independent edits', () => {
    const earlier = [{ id: 'edit', label: 'Edit', profile: { 'camoverlay.style': 'circle', 'captions.size': 0.05 } }];
    const hidden = chooseLook(earlier, frame, 'camera', 'Original', cameraSettings('original', true));
    expect(hidden.at(-1)?.profile).toMatchObject({ 'picture.layout': 'single', 'layout.enabled': false });
    const back = chooseLook(hidden, frame, 'camera', 'Rounded', cameraSettings('rounded', true));
    expect(back.map(c => c.profile)).toEqual([{ 'captions.size': 0.05 }, { 'bokeh.enabled': false }]);
  });
});
