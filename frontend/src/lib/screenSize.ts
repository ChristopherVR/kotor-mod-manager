/** "1280*800" or "1280 x 800" as "1280x800"; empty stays empty; null if unreadable. */
export function normalizeScreenSize(value: string): string | null {
  const text = value.trim();
  if (!text) return "";
  const m = /^(\d{3,5})\s*[x*\u00d7]\s*(\d{3,5})$/i.exec(text);
  return m ? `${Number(m[1])}x${Number(m[2])}` : null;
}
