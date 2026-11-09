"""Ground-truth graph in the schema of docs/graph-schema.md."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[dict[str, Any]] = []
        self._rev: dict[str, list[tuple[str, str]]] = defaultdict(list)  # dst -> [(rel, src)]

    def node(self, node_id: str, node_label: str, **props: Any) -> str:
        if node_id not in self.nodes:
            self.nodes[node_id] = {"id": node_id, "label": node_label, **props}
        else:
            self.nodes[node_id].update(props)
        return node_id

    def edge(self, src: str, rel: str, dst: str, **props: Any) -> None:
        self.edges.append({"src": src, "rel": rel, "dst": dst, **props})
        self._rev[dst].append((rel, src))

    def downstream(self, start: str, rels: tuple[str, ...] = ("DEPENDS_ON", "CITES")) -> set[str]:
        """Every node that (transitively) depends on or cites `start`."""
        seen: set[str] = set()
        stack = [start]
        while stack:
            cur = stack.pop()
            for rel, src in self._rev.get(cur, []):
                if rel in rels and src not in seen:
                    seen.add(src)
                    stack.append(src)
        return seen

    def sources_of(self, dst: str, rel: str) -> list[str]:
        return [s for r, s in self._rev.get(dst, []) if r == rel]

    def write(self, path: Path) -> None:
        payload = {
            "schema": "docs/graph-schema.md",
            "counts": {
                "nodes": len(self.nodes),
                "edges": len(self.edges),
                "by_label": _count(n["label"] for n in self.nodes.values()),
                "by_rel": _count(e["rel"] for e in self.edges),
            },
            "nodes": list(self.nodes.values()),
            "edges": self.edges,
        }
        path.write_text(json.dumps(payload, indent=1, default=_round))


def _count(items) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for i in items:
        out[i] += 1
    return dict(sorted(out.items()))


def _round(x):
    if isinstance(x, float):
        return round(x, 6)
    raise TypeError(type(x))
