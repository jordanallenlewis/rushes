// The same closed list as rushes.plugin_catalogue.JOBS. A saved decision may name only one of these.
export const pluginNames: ReadonlyMap<string, string> = new Map([
  ['graphics/cinetic', 'Cinetic'],
  ['graphics/hyperframes', 'HyperFrames'],
  ['graphics/bloodshot', 'Bloodshot'],
]);

export function layerOrder(order: unknown): string {
  return typeof order === 'string' && /^[123]{3}$/.test(order)
    ? `Front to back · ${order.split('').join(', ')}` : 'Three layers in 3D';
}
