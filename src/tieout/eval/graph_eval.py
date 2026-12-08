"""Score the product's knowledge graph against the answer key's graph.json. Evaluation code.

Nodes are matched by id, except Documents, which are matched by path (the product names them from
file names). Edges are matched by (source, relationship, target) after that mapping. Labels and
relationships the product does not build yet are listed as "not attempted" rather than scored as zero,
and product extensions (Cell IN_SHEET Sheet) are left out of the comparison. Concepts (Concept nodes,
PART_OF, Concept IN_SHEET Sheet) cannot be matched by id, because the product names them from the file;
they are scored by their cells in `tieout eval concepts` (eval/concept_eval.py) and listed here as
"scored elsewhere".

Read with care: the workbook layer is exact by construction (it is the parser, already scored).
The interesting rows are the inferred ones: CITES, ABOUT, AUTHORED_BY, JUSTIFIED_BY.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.eval.stats import wilson
from tieout.graph.build import build_graph

NOT_BUILT_LABELS = {"DataSource", "Firm"}
NOT_BUILT_RELS = {"SOURCED_FROM", "MADE_BY"}
ELSEWHERE_LABELS = {"Concept"}  # scored by `tieout eval concepts`
ELSEWHERE_RELS = {"PART_OF"}
PRODUCT_ONLY = {("Cell", "IN_SHEET"), ("Concept", "IN_SHEET"), ("Range", "IN_SHEET"), ("Range", "DEPENDS_ON")}
# Product node labels the truth has no counterpart for. A Range node (a whole column read by
# SUMIF($A:$A, ...)) sits between a cell and the cells it reads; the truth links them directly.
PRODUCT_ONLY_LABELS = {"Range"}


def _doc_map(graph: dict) -> dict[str, str]:
    return {n["id"]: f"doc@{n['path']}" for n in graph["nodes"] if n["label"] == "Document" and n.get("path")}


def _norm(
    graph: dict, skip: frozenset | set = frozenset()
) -> tuple[dict[str, set[str]], dict[str, set[tuple[str, str]]], dict[str, str]]:
    dm = _doc_map(graph)
    label_of = {n["id"]: n["label"] for n in graph["nodes"]}
    nodes: dict[str, set[str]] = defaultdict(set)
    for n in graph["nodes"]:
        if n["label"] not in PRODUCT_ONLY_LABELS:
            nodes[n["label"]].add(dm.get(n["id"], n["id"]))
    # what each Range node reads: an edge into a Range is scored as edges to those cells
    members: dict[str, list[str]] = defaultdict(list)
    for e in graph["edges"]:
        if e["rel"] == "DEPENDS_ON" and label_of.get(e["src"]) in PRODUCT_ONLY_LABELS:
            members[e["src"]].append(e["dst"])
    edges: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for e in graph["edges"]:
        if (label_of.get(e["src"]), e["rel"]) in skip:
            continue
        src = dm.get(e["src"], e["src"])
        if label_of.get(e["dst"]) in PRODUCT_ONLY_LABELS:
            edges[e["rel"]].update((src, dm.get(m, m)) for m in members[e["dst"]])
            continue
        edges[e["rel"]].add((src, dm.get(e["dst"], e["dst"])))
    return nodes, edges, label_of


def compare(product: dict, truth: dict) -> dict[str, Any]:
    pn, pe, _ = _norm(product, PRODUCT_ONLY)  # product extensions are dropped from the product side only
    tn, te, _ = _norm(truth)
    out: dict[str, Any] = {
        "nodes": {},
        "edges": {},
        "not_attempted": {},
        "scored_elsewhere": {},
        "examples_missed": {},
        "examples_extra": {},
    }
    for label in sorted(set(pn) | set(tn)):
        if label in ELSEWHERE_LABELS:
            out["scored_elsewhere"][label] = len(tn[label])
            continue
        if label in NOT_BUILT_LABELS:
            out["not_attempted"][label] = len(tn[label])
            continue
        hit = len(pn[label] & tn[label])
        out["nodes"][label] = {"truth": len(tn[label]), "product": len(pn[label]), "matched": hit}
    for rel in sorted(set(pe) | set(te)):
        if rel in ELSEWHERE_RELS:
            out["scored_elsewhere"][rel] = len(te[rel])
            continue
        if rel in NOT_BUILT_RELS:
            out["not_attempted"][rel] = len(te[rel])
            continue
        truth_e = te[rel]
        if rel == "IN_SHEET":  # truth only has Concept -> Sheet; concept ids differ, so scored elsewhere
            out["scored_elsewhere"]["IN_SHEET (Concept)"] = len(te[rel])
            continue
        hit = pe[rel] & truth_e
        out["edges"][rel] = {"truth": len(truth_e), "product": len(pe[rel]), "matched": len(hit)}
        missed, extra = sorted(truth_e - pe[rel]), sorted(pe[rel] - truth_e)
        if missed:
            out["examples_missed"][rel] = missed[:3]
        if extra:
            out["examples_extra"][rel] = extra[:3]
    return out


def _rates(rows: dict[str, dict]) -> dict[str, dict]:
    res = {}
    for k, r in rows.items():
        res[k] = {
            **r,
            "recall": round(r["matched"] / r["truth"], 4) if r["truth"] else None,
            "precision": round(r["matched"] / r["product"], 4) if r["product"] else None,
            "recall_95ci": wilson(r["matched"], r["truth"]),
        }
    return res


def summarize(results: list[dict]) -> dict[str, Any]:
    tot: dict[str, dict[str, dict[str, int]]] = {
        "nodes": defaultdict(lambda: defaultdict(int)),
        "edges": defaultdict(lambda: defaultdict(int)),
    }
    not_attempted: dict[str, int] = defaultdict(int)
    elsewhere: dict[str, int] = defaultdict(int)
    for r in results:
        for part in ("nodes", "edges"):
            for k, v in r[part].items():
                for m in ("truth", "product", "matched"):
                    tot[part][k][m] += v[m]
        for k, v in r["not_attempted"].items():
            not_attempted[k] += v
        for k, v in r.get("scored_elsewhere", {}).items():
            elsewhere[k] += v
    return {
        "firms": len(results),
        "nodes": _rates({k: dict(v) for k, v in tot["nodes"].items()}),
        "edges": _rates({k: dict(v) for k, v in tot["edges"].items()}),
        "not_attempted": dict(not_attempted),
        "scored_elsewhere": dict(elsewhere),
    }


def score_firm(firm: Path) -> dict[str, Any]:
    product = build_graph(firm)  # product code: never sees the answer key
    truth = json.loads((Path(firm) / "answer_key" / "graph.json").read_text())
    return {"firm": str(firm), **compare(product, truth), "notes": product["notes"]}


def run(
    firm: Path | None = None, benchmark: Path | None = None, split: str = "dev", report: Path | None = None
) -> dict:
    if benchmark:
        index = json.loads((Path(benchmark) / "index.json").read_text())
        if split not in index["splits"]:
            raise SystemExit(f"split {split!r} not in {benchmark}/index.json")
        results = [score_firm(Path(benchmark) / f) for f in index["splits"][split]["firms"]]
        label = f"benchmark:{split}"
    elif firm:
        results, label = [score_firm(firm)], f"firm:{firm}"
    else:
        raise SystemExit("give --firm or --benchmark (with --split)")
    summary = summarize(results)
    summary["label"] = label
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))
    return summary
