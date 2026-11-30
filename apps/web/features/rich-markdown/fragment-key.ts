/** Semantic fragment keys are data, never author-controlled global DOM ids. */
export function fragmentSlug(label: string) {
  return label
    .normalize("NFC")
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}\s_-]/gu, "")
    .replace(/\s+/g, "-");
}
export function uniqueFragment(base: string, used: Set<string>) {
  let key = base,
    i = 0;
  while (used.has(key)) key = `${base}-${++i}`;
  used.add(key);
  return key;
}
export function validFragment(s: string) {
  return (
    s.length > 0 &&
    s.length <= 512 &&
    !Array.from(s).some(
      (c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127 || /\s/u.test(c),
    )
  );
}

export function noteFragment(index: number, label: string) {
  return `cr-document-note-${index}-${label}`;
}
