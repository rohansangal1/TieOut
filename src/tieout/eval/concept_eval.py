"""Score concept grouping against the answer key's concepts. Evaluation code (may read answer_key/).

The product's concept ids cannot match the key's (the key uses slugs like `revenue_build`, the
product only sees the file), so concepts are compared by their cells:

- Pair precision and recall. Take every pair of cells on the same sheet. Recall: of the pairs the key
  puts in one concept, the share the product also puts together. Precision: of the pairs the product
  puts together, the share the key agrees with. Splitting a concept in two hurts recall; merging two
  hurts precision.
- Concepts recovered: key concepts whose cells match a product group exactly, or nearly (Jaccard
  overlap of at least 0.8, i.e. a cell or two off).
- Names: for each key concept, the best-overlapping product group's name is shown next to the key's
  name. "Shares a word" is a rough check (does "Revenue, reported" share a word with "Revenue
  build"?). Treat it as a hint and read the examples.

Read with care: every synthetic model has the same layout, so a good score here says the method
works on this layout, not on every fund's models. Real files have no labels for concepts at all.
"""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter, defaultdict
from math import comb
from pathlib import Path
from typing import Any

from tieout.graph.concepts import group_concepts, name_concepts_with_llm
from tieout.parser.workbook import parse_path, parse_workbook

NEAR = 0.8
_WORD = re.compile(r"[a-z]{3,}")
_STOP = {"and", "the", "for", "of", "value", "values"}


def _words(name: str) -> set[str]:
    return {w.rstrip("s") for w in _WORD.findall(name.lower())} - _STOP


def compare(product: list[dict], truth: list[dict]) -> dict[str, Any]:
    """Compare two groupings of one workbook version, each a list of {"name", "cells"}."""
    t_of = {c: i for i, t in enumerate(truth) for c in t["cells"]}
    p_of = {c: i for i, p in enumerate(product) for c in p["cells"]}
    common = set(t_of) & set(p_of)
    both: Counter = Counter((t_of[c], p_of[c]) for c in common)
    t_size: Counter = Counter(t_of[c] for c in common)
    p_size: Counter = Counter(p_of[c] for c in common)
    tp = sum(comb(n, 2) for n in both.values())
    t_pairs = sum(comb(n, 2) for n in t_size.values())
    p_pairs = sum(comb(n, 2) for n in p_size.values())
    exact = near = name_hits = 0
    examples = []
    p_sets = [set(p["cells"]) for p in product]
    for t in truth:
        ts = set(t["cells"])
        best_j, best = 0.0, None
        for i, ps in enumerate(p_sets):
            inter = len(ts & ps)
            if inter:
                j = inter / len(ts | ps)
                if j > best_j:
                    best_j, best = j, i
        exact += best_j == 1.0
        near += best_j >= NEAR
        p_name = product[best]["name"] if best is not None else None
        shared = bool(p_name and _words(p_name) & _words(t["name"]))
        name_hits += shared
        examples.append({"key": t["name"], "product": p_name, "overlap": round(best_j, 3), "shares_a_word": shared})
    return {
        "cells_compared": len(common),
        "cells_only_in_key": len(set(t_of) - set(p_of)),
        "pairs": {"true": tp, "key": t_pairs, "product": p_pairs},
        "concepts": {"key": len(truth), "product": len(product), "exact": exact, "near": near, "name_word": name_hits},
        "examples": examples,
    }


def _truth_by_file(firm: Path) -> dict[str, list[dict]]:
    g = json.loads((firm / "answer_key" / "graph.json").read_text())
    file_of = {n["id"].split(":", 1)[1]: n["file_name"] for n in g["nodes"] if n["label"] == "WorkbookVersion"}
    out: dict[str, list[dict]] = defaultdict(list)
    for n in g["nodes"]:
        if n["label"] == "Concept":
            _, ticker, v, _ = n["id"].split(":", 3)
            out[file_of[f"{ticker}:{v}"]].append({"name": n["name"], "cells": list(n["cells"])})
    return out


def score_firm(firm: Path, namer=None) -> dict[str, Any]:
    firm = Path(firm)
    truth = _truth_by_file(firm)
    versions, named_by, errors = [], Counter(), []
    for p in parse_path(firm / "models"):  # product code: never sees the answer key
        if p.get("error") or p["file"] not in truth:
            continue  # duplicates and unparseable files have no concepts in the key
        groups = group_concepts(p)
        if namer:
            groups, err = namer(groups, p["cells"])
            if err:
                errors.append(err)
        named_by.update(g["named_by"] for g in groups)
        versions.append({"file": p["file"], **compare(groups, truth[p["file"]])})
    return {"firm": str(firm), "versions": versions, "named_by": dict(named_by), "naming_errors": errors}


def score_stress(folder: Path, namer=None) -> dict[str, Any]:
    """The large multi-tab models from `tieout synth --scale large` (one answer-key graph per model)."""
    folder = Path(folder)
    manifest = json.loads((folder / "answer_key" / "manifest.json").read_text())
    versions, named_by, errors = [], Counter(), []
    for m in manifest["models"]:
        with gzip.open(folder / m["answer_key"], "rt") as f:
            g = json.load(f)
        truth = [{"name": n["name"], "cells": list(n["cells"])} for n in g["nodes"] if n["label"] == "Concept"]
        p = parse_workbook(folder / m["file"])
        groups = group_concepts(p)
        if namer:
            groups, err = namer(groups, p["cells"])
            if err:
                errors.append(err)
        named_by.update(x["named_by"] for x in groups)
        versions.append({"file": m["file"], **compare(groups, truth)})
    return {"firm": str(folder), "versions": versions, "named_by": dict(named_by), "naming_errors": errors}


def summarize(results: list[dict]) -> dict[str, Any]:
    tot: Counter = Counter()
    named_by: Counter = Counter()
    errors = 0
    for r in results:
        named_by.update(r["named_by"])
        errors += len(r["naming_errors"])
        for v in r["versions"]:
            tot["versions"] += 1
            for k, n in v["pairs"].items():
                tot[f"pairs_{k}"] += n
            for k, n in v["concepts"].items():
                tot[f"concepts_{k}"] += n
            tot["cells_only_in_key"] += v["cells_only_in_key"]

    def rate(a: str, b: str) -> float:
        return round(tot[a] / tot[b], 4) if tot[b] else 0.0

    precision, recall = rate("pairs_true", "pairs_product"), rate("pairs_true", "pairs_key")
    first = results[0]["versions"][0]["examples"] if results and results[0]["versions"] else []
    return {
        "firms": len(results),
        "versions": tot["versions"],
        "pair_precision": precision,
        "pair_recall": recall,
        "pair_f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0,
        "concepts_in_key": tot["concepts_key"],
        "concepts_found": tot["concepts_product"],
        "recovered_exactly": rate("concepts_exact", "concepts_key"),
        "recovered_nearly": rate("concepts_near", "concepts_key"),
        "names_share_a_word": rate("concepts_name_word", "concepts_key"),
        "cells_missing": tot["cells_only_in_key"],
        "named_by": dict(named_by),
        "naming_errors": errors,
        "examples": first,
    }


def run(
    firm: Path | None = None,
    benchmark: Path | None = None,
    split: str = "dev",
    report: Path | None = None,
    namer=None,
    stress: Path | None = None,
) -> dict:
    if stress:
        results = [score_stress(stress, namer)]
        summary = summarize(results)
        summary["label"] = f"stress:{stress}"
        if report:
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))
        return summary
    if benchmark:
        index = json.loads((Path(benchmark) / "index.json").read_text())
        if split not in index["splits"]:
            raise SystemExit(f"split {split!r} not in {benchmark}/index.json")
        firms = [Path(benchmark) / f for f in index["splits"][split]["firms"]]
        label = f"benchmark:{split}"
    elif firm:
        firms, label = [Path(firm)], f"firm:{firm}"
    else:
        raise SystemExit("give --firm or --benchmark (with --split)")
    results = [score_firm(f, namer) for f in firms]
    summary = summarize(results)
    summary["label"] = label
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))
    return summary


def llm_namer(client: Any, model: str, max_tokens: int):
    return lambda groups, cells: name_concepts_with_llm(groups, cells, client, model, max_tokens)
