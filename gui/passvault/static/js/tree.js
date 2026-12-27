// Fuzzy filter and folder tree for the item list (DOM-free).

function minSpan(token, path, from) {
  // Smallest window path[s..e] (s >= from) containing token as a subsequence.
  let best = null;
  for (let s = path.indexOf(token[0], from); s !== -1; s = path.indexOf(token[0], s + 1)) {
    let i = 1, e = s;
    while (i < token.length) {
      e = path.indexOf(token[i], e + 1);
      if (e === -1) return best;
      i++;
    }
    const span = e - s + 1;
    if (best === null || span < best) best = span;
  }
  return best;
}

export function fuzzyScore(query, path) {
  const tokens = query.toLowerCase().split(/\s+/).filter(Boolean);
  const p = path.toLowerCase();
  const lastSeg = p.lastIndexOf("/") + 1;
  let score = 0;
  for (const t of tokens) {
    const inLast = minSpan(t, p, lastSeg);
    if (inLast !== null) {
      score += inLast - t.length;
      continue;
    }
    const any = minSpan(t, p, 0);
    if (any === null) return null;
    score += any - t.length + 5;
  }
  return score;
}

const byPath = (a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0);

export function filterItems(items, query) {
  if (!query.trim()) return [...items].sort(byPath);
  const scored = [];
  for (const item of items) {
    const s = fuzzyScore(query, item.path);
    if (s !== null) scored.push([s, item]);
  }
  scored.sort((a, b) => a[0] - b[0] || byPath(a[1], b[1]));
  return scored.map(([, item]) => item);
}

export function buildTree(items) {
  const root = { name: "", path: "", children: new Map(), item: null };
  for (const item of [...items].sort(byPath)) {
    let node = root;
    for (const seg of item.path.split("/")) {
      if (!node.children.has(seg)) {
        const path = node.path ? node.path + "/" + seg : seg;
        node.children.set(seg, { name: seg, path, children: new Map(), item: null });
      }
      node = node.children.get(seg);
    }
    node.item = item;
  }
  return root;
}
