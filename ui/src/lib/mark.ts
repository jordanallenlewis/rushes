// What tells one file from another of the same name: its size, its day, and pieces of what is in it. An upload goes on only
// with the very file it was begun with. No crypto here: a page that is not on this computer and not on https has none.
const EDGE = 128 * 1024, PIECE = 4096, PIECES = 16;

export async function markOf(file: File): Promise<string> {
  const { size } = file;
  const parts: Blob[] = size <= 2 * EDGE + PIECE * PIECES ? [file] : [
    file.slice(0, EDGE),
    ...Array.from({ length: PIECES }, (_, k) => { const at = EDGE + Math.floor(((size - 2 * EDGE - PIECE) * k) / (PIECES - 1)); return file.slice(at, at + PIECE); }),
    file.slice(size - EDGE)];
  let a = 0xdeadbeef ^ (size >>> 0), b = 0x41c6ce57 ^ Math.floor(size / 2 ** 32);
  const eat = (n: number) => { a = Math.imul(a ^ n, 2654435761); a = (a << 13) | (a >>> 19); b = Math.imul(b ^ n, 1597334677); b = (b << 15) | (b >>> 17); };
  for (const x of String(file.lastModified)) eat(x.charCodeAt(0));
  for (const n of new Uint8Array(await bytesOf(new Blob(parts)))) eat(n);
  const hex = (n: number) => (Math.imul(n ^ (n >>> 16), 2246822507) >>> 0).toString(16).padStart(8, '0');
  return hex(a) + hex(b);
}
const bytesOf = (b: Blob): Promise<ArrayBuffer> => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result as ArrayBuffer); r.onerror = () => no(r.error); r.readAsArrayBuffer(b); });
