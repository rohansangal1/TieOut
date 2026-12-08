"""The three product queries, run on a built graph in memory (no database needed).

    lineage(graph, node)     where does this number come from? (upstream inputs)
    ripple(graph, node)      what does this number affect? (downstream cells, documents, emails,
                             decisions, trades, across roles)
    unapproved_trades(graph) trades with no decision behind them

`neo4j_store.py` has the same three in Cypher for the database. Tests check both give the same answers.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any


class Index:
    def __init__(self, graph: dict):
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.out: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        self.inn: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for e in graph["edges"]:
            self.out[e["src"]][e["rel"]].append(e["dst"])
            self.inn[e["dst"]][e["rel"]].append(e["src"])

    def walk(self, start: str, rel: str, direction: str) -> list[str]:
        side = self.out if direction == "out" else self.inn
        seen, order, q = {start}, [], deque([start])
        while q:
            for nxt in side[q.popleft()].get(rel, []):
                if nxt not in seen:
                    seen.add(nxt)
                    order.append(nxt)
                    q.append(nxt)
        return order

    def brief(self, nid: str) -> dict[str, Any]:
        n = self.nodes.get(nid, {"id": nid, "label": "?"})
        keep = ("id", "label", "name", "value", "formula", "path", "subject", "date", "side", "action", "ticker")
        return {k: n[k] for k in keep if k in n}


def _need(ix: Index, nid: str) -> None:
    if nid not in ix.nodes:
        raise KeyError(f"no node {nid!r} in the graph (cell ids look like cell:TICKER:v3:Valuation!C16)")


def lineage(graph: dict | Index, node: str) -> dict[str, Any]:
    """Inputs at the end of every DEPENDS_ON chain from `node`, and how many cells lie in between."""
    ix = graph if isinstance(graph, Index) else Index(graph)
    _need(ix, node)
    # walk through Range nodes (a whole column read by SUMIF($A:$A, ...)) but do not count them as cells,
    # and an empty column is not an input
    up = [n for n in ix.walk(node, "DEPENDS_ON", "out") if ix.nodes.get(n, {}).get("label") != "Range"]
    sources = [n for n in up if not ix.out[n].get("DEPENDS_ON")]
    return {
        "node": ix.brief(node),
        "inputs": [ix.brief(n) for n in sources],
        "cells_in_between": len(up) - len(sources),
    }


def ripple(graph: dict | Index, node: str) -> dict[str, Any]:
    """Everything downstream of `node`: dependent cells, then whatever cites them, and the trades that followed."""
    ix = graph if isinstance(graph, Index) else Index(graph)
    _need(ix, node)
    # Range nodes (a whole column read by SUMIF($A:$A, ...)) sit between cells; walk through them
    cells = [node] + [n for n in ix.walk(node, "DEPENDS_ON", "in") if ix.nodes.get(n, {}).get("label") != "Range"]
    citers: dict[str, set[str]] = defaultdict(set)
    for c in cells:
        for src in ix.inn[c].get("CITES", []):
            citers[src].add(c)
    by_label: dict[str, list] = defaultdict(list)
    for src, via in sorted(citers.items()):
        by_label[ix.nodes.get(src, {}).get("label", "?")].append({**ix.brief(src), "cites": sorted(via)})
    # decisions justified by this cell's model version, and trades those decisions resulted in
    version = None
    if node.startswith("cell:"):
        t, v = node.split(":")[1:3]
        version = f"wbv:{t}:{v}"
    decisions = sorted(
        {d["id"] for d in by_label.get("Decision", [])}
        | set(ix.inn[version].get("JUSTIFIED_BY", []) if version else [])
    )
    trades = sorted({t for d in decisions for t in ix.out[d].get("RESULTED_IN", [])})
    return {
        "node": ix.brief(node),
        "downstream_cells": len(cells) - 1,
        "key_cells": [
            ix.brief(c)
            for c in cells[1:]
            if (ix.nodes.get(c, {}).get("name") or "")
            .lower()
            .startswith(("target price", "upside", "equity value", "enterprise value"))
        ],
        "documents": by_label.get("Document", []),
        "emails": by_label.get("Email", []),
        "decisions": [ix.brief(d) for d in decisions],
        "trades": [ix.brief(t) for t in trades],
    }


def unapproved_trades(graph: dict | Index) -> list[dict[str, Any]]:
    ix = graph if isinstance(graph, Index) else Index(graph)
    return [
        ix.brief(n["id"])
        for n in sorted(ix.nodes.values(), key=lambda n: n["id"])
        if n["label"] == "Trade" and not ix.inn[n["id"]].get("RESULTED_IN")
    ]
