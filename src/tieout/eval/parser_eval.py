"""Score the parser against synthetic answer keys.

Metrics per workbook, then summed:
  edges      precision and recall of DEPENDS_ON edges (src cell -> referenced cell or external link)
  cells      share of answer-key cells the parser found
  values     recalculated formula values that match the answer key (relative tolerance 1e-6)
  identity   ticker and version correctly inferred from the (messy) file name
  duplicates byte-identical copies detected
  speed      cells parsed per second
"""

from __future__ import annotations

import gzip
import json
import math
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.parser.workbook import parse_path, parse_workbook

TOL = 1e-6


def _local(node_id: str) -> str:
    """'cell:NWAP:v3:Valuation!C16' -> 'Valuation!C16'; external ids pass through."""
    return node_id.split(":", 3)[3] if node_id.startswith("cell:") else node_id


def _truth_by_version(graph: dict) -> tuple[dict, dict]:
    edges: dict[str, set] = defaultdict(set)
    cells: dict[str, dict] = defaultdict(dict)
    for n in graph["nodes"]:
        if n["label"] == "Cell":
            _, t, v, ref = n["id"].split(":", 3)
            cells[f"wbv:{t}:{v}"][ref] = n
    for e in graph["edges"]:
        if e["rel"] == "DEPENDS_ON":
            _, t, v, _ = e["src"].split(":", 3)
            edges[f"wbv:{t}:{v}"].add((_local(e["src"]), _local(e["dst"])))
    return edges, cells


def _downstream_of_external(edges: set) -> set:
    users = defaultdict(set)
    for s, d in edges:
        users[d].add(s)
    out, stack = set(), [d for _, d in edges if d.startswith("external:")]
    while stack:
        for s in users[stack.pop()]:
            if s not in out:
                out.add(s)
                stack.append(s)
    return out


def score_workbook(
    parsed: dict, truth_edges: set, truth_cells: dict, wbv: str, check_identity: bool = True
) -> dict[str, Any]:
    p_edges = {(s, d) for s, d in parsed.get("edges", [])}
    tp = len(p_edges & truth_edges)
    p_cells = {cid for cid, c in parsed.get("cells", {}).items() if "text" not in c}
    blocked_by_link = _downstream_of_external(truth_edges)
    values = {"match": 0, "mismatch": 0, "unknown_expected": 0, "unknown_unexpected": 0}
    mismatches = []
    for ref, node in truth_cells.items():
        if node.get("kind") != "formula" or "'[" in (node.get("formula") or ""):
            continue
        pc = parsed.get("cells", {}).get(ref, {})
        if pc.get("status") != "ok":
            values["unknown_expected" if ref in blocked_by_link else "unknown_unexpected"] += 1
            continue
        got, want = pc.get("computed"), node.get("value")
        if isinstance(got, (int, float)) and math.isclose(float(got), want, rel_tol=TOL, abs_tol=TOL):
            values["match"] += 1
        else:
            values["mismatch"] += 1
            mismatches.append({"cell": ref, "parser": got, "truth": want})
    _, ticker, v = wbv.split(":")
    ident = parsed.get("identity", {})
    return {
        "file": parsed["file"],
        "wbv": wbv,
        "edges": {
            "truth": len(truth_edges),
            "parsed": len(p_edges),
            "true_positive": tp,
            "missed": sorted(truth_edges - p_edges)[:20],
            "extra": sorted(p_edges - truth_edges)[:20],
        },
        "cells": {"truth": len(truth_cells), "found": len(set(truth_cells) & p_cells)},
        "values": values,
        "value_mismatches": mismatches[:20],
        "identity_ok": (ident.get("ticker") == ticker and ident.get("version") == int(v[1:]))
        if check_identity
        else None,
        "seconds": parsed.get("stats", {}).get("seconds", 0.0),
        "parsed_cells": parsed.get("stats", {}).get("cells", 0),
        "error": parsed.get("error"),
    }


def evaluate_firm(firm: Path) -> dict[str, Any]:
    firm = Path(firm)
    ak = firm / "answer_key"
    graph = json.loads((ak / "graph.json").read_text())
    manifest = json.loads((ak / "manifest.json").read_text())
    mess = json.loads((ak / "mess.json").read_text())
    truth_edges, truth_cells = _truth_by_version(graph)
    parsed = {p["file"]: p for p in parse_path(firm / "models")}
    rows = []
    for rel_path, wbv in manifest["files"].items():
        name = Path(rel_path).name
        rows.append(score_workbook(parsed[name], truth_edges[wbv], truth_cells[wbv], wbv))
    expected_dups = {Path(m["file"]).name for m in mess if m["type"] == "duplicate_file"}
    found_dups = {name for name, p in parsed.items() if p.get("duplicate_of")}
    return {
        "firm": str(firm),
        "workbooks": rows,
        "duplicates": {
            "expected": len(expected_dups),
            "found": len(found_dups & expected_dups),
            "false": len(found_dups - expected_dups),
        },
    }


def evaluate_stress(folder: Path) -> dict[str, Any]:
    folder = Path(folder)
    summary = json.loads((folder / "answer_key" / "manifest.json").read_text())
    rows = []
    for m in summary["models"]:
        with gzip.open(folder / m["answer_key"], "rt", encoding="utf-8") as f:
            graph = json.load(f)
        truth_edges, truth_cells = _truth_by_version(graph)
        wbv = next(iter(truth_cells))
        parsed = parse_workbook(folder / m["file"])
        rows.append(score_workbook(parsed, truth_edges[wbv], truth_cells[wbv], wbv, check_identity=False))
    return {"firm": str(folder), "workbooks": rows, "duplicates": {"expected": 0, "found": 0, "false": 0}}


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    tot = defaultdict(float)
    for r in results:
        for w in r["workbooks"]:
            tot["edge_truth"] += w["edges"]["truth"]
            tot["edge_parsed"] += w["edges"]["parsed"]
            tot["edge_tp"] += w["edges"]["true_positive"]
            tot["cell_truth"] += w["cells"]["truth"]
            tot["cell_found"] += w["cells"]["found"]
            for k, v in w["values"].items():
                tot[f"val_{k}"] += v
            if w["identity_ok"] is not None:
                tot["identity_checked"] += 1
                tot["identity_ok"] += w["identity_ok"]
            tot["workbooks"] += 1
            tot["seconds"] += w["seconds"]
            tot["parsed_cells"] += w["parsed_cells"]
            tot["errors"] += bool(w["error"])
        for k, v in r["duplicates"].items():
            tot[f"dup_{k}"] += v
    scored_values = tot["val_match"] + tot["val_mismatch"] + tot["val_unknown_unexpected"]

    def ratio(a, b):
        return round(a / b, 4) if b else None

    return {
        "firms": len(results),
        "workbooks": int(tot["workbooks"]),
        "parse_errors": int(tot["errors"]),
        "edge_precision": ratio(tot["edge_tp"], tot["edge_parsed"]),
        "edge_recall": ratio(tot["edge_tp"], tot["edge_truth"]),
        "cell_coverage": ratio(tot["cell_found"], tot["cell_truth"]),
        "value_accuracy": ratio(tot["val_match"], scored_values),
        "values_unknown_expected": int(tot["val_unknown_expected"]),
        "values_unknown_unexpected": int(tot["val_unknown_unexpected"]),
        "identity_accuracy": ratio(tot["identity_ok"], tot["identity_checked"]),
        "duplicates_found": f"{int(tot['dup_found'])}/{int(tot['dup_expected'])} (false: {int(tot['dup_false'])})",
        "cells_per_second": int(tot["parsed_cells"] / tot["seconds"]) if tot["seconds"] else None,
    }


def run(
    firm: Path | None = None,
    benchmark: Path | None = None,
    split: str = "dev",
    stress: Path | None = None,
    report: Path | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    if stress:
        results = [evaluate_stress(stress)]
        label = f"stress:{stress}"
    elif benchmark:
        index = json.loads((Path(benchmark) / "index.json").read_text())
        if split not in index["splits"]:
            raise SystemExit(f"split {split!r} not in {benchmark}/index.json")
        results = [evaluate_firm(Path(benchmark) / f) for f in index["splits"][split]["firms"]]
        label = f"benchmark:{split}"
    elif firm:
        results = [evaluate_firm(firm)]
        label = f"firm:{firm}"
    else:
        raise SystemExit("give --firm, --benchmark (with --split) or --stress")
    summary = summarize(results)
    summary["label"] = label
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))
    return summary
