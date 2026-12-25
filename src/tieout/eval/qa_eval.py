"""Score Q&A against the question set. Evaluation code.

Facts only so far (no model): each question comes with the plan a perfect reader would make of it, and this
checks what code does from there: does it reach the right outcome and the right node, and does the fact pack
hold everything the key expects? Scores for planning and wording need a model and come later.

Email and document links are inferred, so they are counted apart from the rest (docs/qa-design.md).
"""

from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tieout.eval.qa_questions import WRITTEN, build
from tieout.qa.facts import QAPack, build_pack
from tieout.qa.firm import Firm
from tieout.qa.resolve import Plan

INFERRED = ("documents", "emails")
IGNORED = ("hold_rule_pct", "upside_value", "memo")  # numbers and a possible gap, checked separately below


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
    return a == b


def score_question(q: dict[str, Any], pack: QAPack) -> dict[str, Any]:
    """Problems with one fact pack; an empty list means it has everything the key expects."""
    want, facts = q["expected"], q["expected"]["facts"]
    problems: list[str] = []
    if pack.outcome != want["outcome"]:
        problems.append(f"outcome {pack.outcome}, expected {want['outcome']}")
    if want["subject"] != pack.subject and want["outcome"] not in ("not_in_files", "unsupported", "ask"):
        problems.append(f"subject {pack.subject}, expected {want['subject']}")
    if want["options"] and {o["id"] for o in pack.options} != set(want["options"]):
        problems.append(f"options {[o['id'] for o in pack.options]}")
    have = {f.node for f in pack.facts} | {f.source for f in pack.facts}
    missing_links = []
    for kind, expected in facts.items():
        if kind in IGNORED or expected is None:
            continue
        refs = expected if isinstance(expected, list) else [expected]
        # a decision fact names the committee note as its source; that does not count as listing the document
        listed = {f.source for f in pack.of("document")} if kind == "documents" else have
        gone = [r for r in refs if r not in listed]
        if kind in INFERRED:
            missing_links += gone
        elif gone:
            problems.append(f"missing {kind}: {gone[:3]}")
    gone = [r for r in want["must_cite"] if r not in have and r not in facts.get("documents", [])]
    if gone:
        problems.append(f"missing from must_cite: {gone[:3]}")
    if want["outcome"] == "answered" and want["value"] is not None:
        if not pack.of("subject") or not _close(pack.of("subject")[0].value, want["value"]):
            problems.append("wrong main value")
    if q["about"]["type"] == "why_held" and want["outcome"] == "answered":
        memos = [f.source for f in pack.of("memo")]
        if memos != ([facts["memo"]] if facts["memo"] else []):
            problems.append(f"memos {memos}, expected {facts['memo']}")
        up = pack.of("upside")
        if not up or not _close(up[0].value, facts["upside_value"]):
            problems.append("wrong upside")
        rule = pack.of("hold_rule")
        if not rule or not _close(rule[0].value * 100, facts["hold_rule_pct"]):
            problems.append("wrong hold rule")
    if q["about"]["type"] == "impact" and pack.of("subject"):
        counts = [f.value for f in pack.of("count")]
        if counts != [want.get("downstream_cells", 0)]:
            problems.append(f"downstream cells {counts}")
    if q["about"]["type"] == "approval":
        counts = [f.value for f in pack.of("count")]
        if len(counts) != 2 or counts[1] != len(facts["unapproved_trades"]):
            problems.append(f"trade counts {counts}")
    # facts the key does not support would let the wording claim too much
    for role, kinds in (("decision", ["decisions"]), ("trade", ["trades"]), ("unapproved", ["unapproved_trades"])):
        known = {r for k in kinds for r in facts.get(k, [])}
        if q["about"]["type"] == "impact" and role != "unapproved" or q["about"]["type"] == "approval":
            extra = {f.node for f in pack.of(role)} - known
            if extra:
                problems.append(f"extra {role}: {sorted(extra)[:3]}")
    links = sum(len(facts.get(k, [])) for k in INFERRED)
    return {"problems": problems, "links": links, "missing_links": missing_links}


def _links(rows: Iterable[dict[str, Any]]) -> list[int]:
    rows = list(rows)
    return [sum(r["links"] - len(r["missing_links"]) for r in rows), sum(r["links"] for r in rows)]


def run(
    benchmark: Path,
    split: str = "dev",
    max_firms: int | None = None,
    written: Path = WRITTEN,
    bank: Path | None = None,
    report: Path | None = None,
) -> dict[str, Any]:
    questions = build(benchmark, split, written, bank)
    names = list(dict.fromkeys(q["firm"] for q in questions))[:max_firms]
    rows, seconds = [], 0.0
    for name in names:
        started = time.perf_counter()
        firm = Firm(Path(benchmark) / name)
        for q in (q for q in questions if q["firm"] == name):
            pack = build_pack(firm, Plan(**q["plan"]))
            rows.append({**q, **score_question(q, pack), "pack": pack.to_dict()})
        seconds += time.perf_counter() - started
    table: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        by = f"{r['by']}, held out" if r.get("held_out") else r["by"]
        for key in ("all", r["group"], f"by {by}"):
            table[key][0] += not r["problems"]
            table[key][1] += 1
    sizes = sorted(len(json.dumps(r["pack"]["facts"])) for r in rows)
    summary = {
        "questions": len(rows),
        "firms": len(names),
        "facts_complete": dict(table),
        "links_found": _links(r for r in rows if not r.get("held_out")),
        "links_found_held_out": _links(r for r in rows if r.get("held_out")),
        "with_warnings": sum(bool(r["pack"]["warnings"]) for r in rows),
        "facts_chars_median_max": [sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "seconds_per_firm": round(seconds / max(1, len(names)), 2),
        "failed": [
            {k: r[k] for k in ("id", "firm", "text", "problems")}
            for r in rows
            if r["problems"] and not r.get("held_out")
        ],
    }
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1, default=str))
    return summary
