"""Fuzzy filter and folder tree for the item list: port of static/js/tree.js."""

from __future__ import annotations

from dataclasses import dataclass, field


def _min_span(token: str, path: str, start: int) -> int | None:
    """Smallest window path[s..e] (s >= start) containing token as a subsequence."""
    best = None
    s = path.find(token[0], start)
    while s != -1:
        e = s
        for ch in token[1:]:
            e = path.find(ch, e + 1)
            if e == -1:
                return best
        span = e - s + 1
        if best is None or span < best:
            best = span
        s = path.find(token[0], s + 1)
    return best


def fuzzy_score(query: str, path: str) -> int | None:
    p = path.lower()
    last_seg = p.rfind("/") + 1
    score = 0
    for t in query.lower().split():
        in_last = _min_span(t, p, last_seg)
        if in_last is not None:
            score += in_last - len(t)
            continue
        anywhere = _min_span(t, p, 0)
        if anywhere is None:
            return None
        score += anywhere - len(t) + 5
    return score


def filter_items(items: list[dict], query: str) -> list[dict]:
    if not query.strip():
        return sorted(items, key=lambda i: i["path"])
    scored = []
    for item in items:
        s = fuzzy_score(query, item["path"])
        if s is not None:
            scored.append((s, item["path"], item))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [item for _, _, item in scored]


@dataclass
class Node:
    name: str
    path: str
    children: dict[str, Node] = field(default_factory=dict)
    item: dict | None = None


def build_tree(items: list[dict]) -> Node:
    root = Node("", "")
    for item in sorted(items, key=lambda i: i["path"]):
        node = root
        for seg in item["path"].split("/"):
            if seg not in node.children:
                node.children[seg] = Node(seg, f"{node.path}/{seg}" if node.path else seg)
            node = node.children[seg]
        node.item = item
    return root
