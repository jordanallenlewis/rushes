// Keep the message itself as the source of truth, including for queued turns and pasted text.
// Match rushes.style_mentions: a separate #name, or #"My style" for a name with spaces.
const PROJECT = /^(?:please )?(?:use|apply|switch to|change (?:the )?style to|(?:(?:use|apply|switch|make|cut|edit|style|restyle) )?(?:for |to |on )?(?:the |this |my )?(?:whole |entire )?(?:project|video|edit)(?: to)?)?[.!]*$/i;

export function storyboardTitle(text: string) {
  return text.trim().match(/^(?:change (?:the )?title to|title:|call it)\s+(.+)$/i)?.[1];
}

export function styleIn(text: string, caret?: number) {
  if (storyboardTitle(text)) return null;
  for (const match of text.matchAll(/(?<!\S)#(?:"([^"\n]+)"|([^\s,!?;:()“”"。？！]*))/gu)) {
    const start = match.index;
    const end = start + match[0].replace(/\.+$/, '').length;
    if (caret !== undefined && (caret <= start || caret > end)) continue;
    const name = match[1] ?? match[2].replace(/\.+$/, '');
    const before = text.slice(0, start).replace(/\b(?:in(?: the style of)?|with|using)\s+$/i, '').trimEnd();
    let after = text.slice(end).trimStart();
    if (!before) after = after.replace(/^[,:]+\s*/, '');
    const without = (before + (before && after && !/^[,.!?]/.test(after) ? ' ' : '') + after).trim();
    const whole = PROJECT.test(without.replace(/\s+/g, ' '));
    return { start, end, name, without, whole };
  }
  return null;
}
