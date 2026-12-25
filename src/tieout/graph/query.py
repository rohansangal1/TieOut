"""The product queries, run on a built graph in memory (no database needed).

    lineage(graph, node)     where does this number come from? (upstream inputs)
    ripple(graph, node)      what does this number affect? (downstream cells, documents, emails,
                             decisions, trades, across roles)
    unapproved_trades(graph) trades with no decision behind them
    why_held(graph, ticker)  why do we own this? (decisions, memos, model version, trades)

`neo4j_store.py` has the first three in Cypher for the database. An opt-in test checks both give the same answers.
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
        keep = (
            *("id", "label", "name", "value", "formula", "path", "subject", "date", "quarter", "file_name"),
            *("side", "action", "rationale", "ticker", "shares", "price", "weight", "market_value"),
        )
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
    """Everything downstream of `node`: dependent cells, then whatever cites them, and the trades that followed.

    A decision counts only if it quotes `node` or a cell that depends on it. Being based on the same model
    version is not enough: most cells of a model have no effect on the number the decision was made on.
    """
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
    decisions = [d["id"] for d in by_label.get("Decision", [])]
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


def _output_cell(ix: Index, version: str, label: str, decision: str | None) -> dict[str, Any] | None:
    """The cell of a model version whose row label starts with `label`. If several do (an abandoned
    copy of the model on another tab), the one the decision quotes, or else the one on the only sheet the
    decision quotes: a number behind a broken link cannot be quoted, but its neighbours can. None if that does
    not settle it, since a wrong cell is worse than none."""
    prefix = version.replace("wbv:", "cell:", 1) + ":"
    hits = [
        n["id"]
        for n in ix.nodes.values()
        if n["label"] == "Cell" and n["id"].startswith(prefix) and (n.get("name") or "").lower().startswith(label)
    ]
    if len(hits) > 1 and decision:
        quoted = [c for c in ix.out[decision].get("CITES", []) if c.startswith(prefix)]
        sheets = {ix.nodes[c]["sheet"] for c in quoted}
        hits = [h for h in hits if h in quoted] or [h for h in hits if sheets == {ix.nodes[h]["sheet"]}]
    return ix.brief(hits[0]) if len(hits) == 1 else None


def why_held(graph: dict | Index, ticker: str, quarter: str | None = None) -> dict[str, Any]:
    """The recorded reasons for a position: how it was opened, the latest decision, and what that relied on.

    `quarter` defaults to the latest one with any positions. The history goes back to the start of this
    holding only: a position that was sold and bought again starts at the second purchase. Anything the
    files do not record is None or an empty list, never filled in.
    """
    ix = graph if isinstance(graph, Index) else Index(graph)
    company = f"company:{ticker}"
    _need(ix, company)
    held: dict[str, str] = {}  # quarter -> position id, for this company
    quarters = set()
    for n in ix.nodes.values():
        if n["label"] == "Position" and n.get("quarter"):
            quarters.add(n["quarter"])
            if company in ix.out[n["id"]].get("IN_COMPANY", []):
                held[n["quarter"]] = n["id"]
    quarter = quarter or max(quarters, default=None)
    if quarter not in held:
        return {
            "company": ix.brief(company),
            "quarter": quarter,
            "held": False,
            "last_held": max((q for q in held if quarter and q < quarter), default=None),
        }
    spell = [quarter]
    for q in sorted((q for q in quarters if q < quarter), reverse=True):
        if q not in held:
            break
        spell.insert(0, q)
    decided = {
        n["quarter"]: n["id"]
        for n in ix.nodes.values()
        if n["label"] == "Decision" and n.get("ticker") == ticker and n.get("quarter") in spell
    }
    latest = decided[max(decided)] if decided else None
    models = ix.out[latest].get("JUSTIFIED_BY", []) if latest else []
    version = models[0] if len(models) == 1 else None
    memos = [
        n
        for n in (ix.nodes[d] for d in ix.inn[company].get("ABOUT", []))
        if n.get("kind") == "memo" and n.get("quarter") in spell
    ]
    trades = sorted(
        {t for q in spell for t in ix.inn[held[q]].get("CHANGES", [])},
        key=lambda t: (ix.nodes[t].get("date") or "", len(t), t),
    )
    return {
        "company": ix.brief(company),
        "quarter": quarter,
        "held": True,
        "held_since": spell[0],
        "position": ix.brief(held[quarter]),
        "opening_decision": ix.brief(decided[spell[0]]) if spell[0] in decided else None,
        "latest_decision": ix.brief(latest) if latest else None,
        "memos": [ix.brief(n["id"]) for n in sorted(memos, key=lambda n: (n["quarter"], n["id"]))],
        "model_version": ix.brief(version) if version else None,
        "target_price": _output_cell(ix, version, "target price", latest) if version else None,
        "upside": _output_cell(ix, version, "upside", latest) if version else None,
        "trades": [ix.brief(t) for t in trades],
        "unapproved_trades": [t for t in trades if not ix.inn[t].get("RESULTED_IN")],
    }
