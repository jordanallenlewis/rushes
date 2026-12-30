import { products } from './logos';

// The same closed list as rushes.plugin_catalogue.JOBS. A saved decision may name only one of these.
const ids = ['graphics/cinetic', 'graphics/hyperframes', 'graphics/bloodshot'] as const;
export const pluginNames: ReadonlyMap<string, string> = new Map(ids.map(id => [id, products[id].name]));

export function layerOrder(order: unknown): string {
  return typeof order === 'string' && /^[123]{3}$/.test(order)
    ? `Front to back · ${order.split('').join(', ')}` : 'Three layers in 3D';
}
