// Copy a secret and clear the clipboard later, unless something newer was copied.

let generation = 0;

export async function copyWithClear(text, seconds, { clipboard, setTimeout, clearTimeout }) {
  await clipboard.writeText(text); // rejects if the browser refuses
  const mine = ++generation;
  const id = setTimeout(async () => {
    if (mine !== generation) return;
    try {
      await clipboard.writeText("");
    } catch {
      // Page may not have focus; nothing more we can do from a web page.
    }
  }, seconds * 1000);
  return () => clearTimeout(id);
}
