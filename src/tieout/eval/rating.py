"""Blind rating: a person compares rule messages and AI comments without knowing which is which.

`make_sheet` samples findings that have an accepted AI comment, spread across rule types, and puts
the rule message and the AI comment in random order as A and B. Fact references ([F3]) are removed
so they don't give the AI away; the facts are listed so the rater can check accuracy. The key that
says which side is the AI goes in a separate file: don't open it until you have rated.

`score_sheet` reads the filled-in sheet and reports mean scores for each side, the paired
difference with a rough 95% interval, and how often the AI comment was preferred.

Read results with care: one rater, about 30 items, synthetic firms. AI comments are longer and
include a fix, which by itself can sway a rater. The sheet shows whether the direction is right,
not that the product is good.
"""

from __future__ import annotations

import csv
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.eval.stats import wilson

CRITERIA = ("accurate", "impact_clear", "actionable")
SCALE = "1 = poor, 5 = excellent"


def _strip(text: str) -> str:
    import re

    return re.sub(r"\s*\[F\d+(?:\s*,\s*F\d+)*\]", "", text)


def _ai_text(c: dict) -> str:
    return _strip(f"{c['title']}\n\n{c['explanation']}\n\n{c['impact']}\n\nFix: {c['fix']}")


def _rule_text(f: dict) -> str:
    return f"{f['type'].replace('_', ' ').capitalize()}\n\n{f['message']}"


def _facts_text(pack: dict) -> str:
    lines = []
    for fa in pack["facts"]:
        v = fa["value"]
        if isinstance(v, float):
            v = f"{v:.2%}" if fa["unit"] in ("pct", "pct_points") else f"{v:,.4g}" if abs(v) < 1e4 else f"{v:,.0f}"
        lines.append(f"{fa['text']}: {v}")
    return "\n".join(lines)


def _rows(report: Any) -> list[dict]:
    if isinstance(report, dict) and "firms" in report:
        return [{**r, "firm": f["firm"]} for f in report["firms"] for r in f["results"]]
    return list(report)  # a plain list of results, e.g. from `tieout review --ai --json`


def make_sheet(report_path: Path, out_dir: Path, n: int = 30, seed: int = 0) -> dict:
    from tieout.eval.rate_app import has_answers

    if has_answers(Path(out_dir) / "rating_sheet.csv"):
        raise SystemExit(f"{out_dir}/rating_sheet.csv already has ratings in it; choose another folder with --out")
    rng = random.Random(seed)
    rows = [r for r in _rows(json.loads(Path(report_path).read_text())) if r.get("comment")]
    by_rule: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_rule[r["finding"]["rule"]].append(r)
    for v in by_rule.values():
        rng.shuffle(v)
    picked: list[dict] = []
    while len(picked) < n and any(by_rule.values()):  # round-robin across rule types
        for rule in sorted(by_rule):
            if by_rule[rule] and len(picked) < n:
                picked.append(by_rule[rule].pop())
    rng.shuffle(picked)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = {}
    header = ["item", "where", "facts", "A", "B"]
    header += [f"{side}_{c}" for side in "AB" for c in CRITERIA] + ["preferred (A/B/tie)", "notes"]
    with open(out_dir / "rating_sheet.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for i, r in enumerate(picked, 1):
            f = r["finding"]
            ai_first = rng.random() < 0.5
            a, b = (_ai_text(r["comment"]), _rule_text(f)) if ai_first else (_rule_text(f), _ai_text(r["comment"]))
            where = " ".join(
                str(x)
                for x in (f.get("file"), f.get("cell") or "", f"trade {f['trade_id']}" if f.get("trade_id") else "")
                if x
            )
            w.writerow([i, where, _facts_text(r["pack"]), a, b] + [""] * (2 * len(CRITERIA) + 2))
            key[str(i)] = {"ai": "A" if ai_first else "B", "firm": r.get("firm"), "rule": f["rule"], "where": where}
    (out_dir / "rating_key.json").write_text(json.dumps(key, indent=1))
    (out_dir / "README.txt").write_text(
        "Blind rating sheet\n\n"
        "Easiest: run `tieout rate`, which shows one item at a time and saves as you click.\n"
        "Or open rating_sheet.csv in Excel. For each item, read the facts, then rate A and B on each\n"
        f"criterion ({SCALE}) and say which you prefer.\n"
        "  accurate      everything it says is true, given the facts\n"
        "  impact_clear  you understand what it does to the target, decision, documents or trades\n"
        "  actionable    you know what to do next\n\n"
        "Do not open rating_key.json until you have finished. Then run:\n"
        f"  tieout eval rating-score --sheet {out_dir}/rating_sheet.csv --key {out_dir}/rating_key.json\n"
    )
    return {"items": len(picked), "available": len(rows), "out": str(out_dir)}


def _num(x: str) -> float | None:
    try:
        v = float(str(x).strip())
    except ValueError:
        return None
    return v if 1 <= v <= 5 else None


def _mean_ci(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0
    half = 1.96 * sd / math.sqrt(len(xs)) if len(xs) > 1 else None
    return {
        "n": len(xs),
        "mean": round(m, 2),
        "ci95": [round(m - half, 2), round(m + half, 2)] if half is not None else None,
    }


def score_sheet(sheet: Path, key_path: Path) -> dict:
    key = json.loads(Path(key_path).read_text())
    with open(sheet, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    scores: dict[str, dict[str, list[float]]] = {"ai": defaultdict(list), "rule": defaultdict(list)}
    diffs: dict[str, list[float]] = defaultdict(list)
    prefer = {"ai": 0, "rule": 0, "tie": 0}
    rated = 0
    for row in rows:
        k = key.get(str(row["item"]).strip())
        if not k:
            continue
        ai, rule = k["ai"], "B" if k["ai"] == "A" else "A"
        any_score = False
        for c in CRITERIA:
            va, vr = _num(row.get(f"{ai}_{c}", "")), _num(row.get(f"{rule}_{c}", ""))
            if va is not None:
                scores["ai"][c].append(va)
                any_score = True
            if vr is not None:
                scores["rule"][c].append(vr)
            if va is not None and vr is not None:
                diffs[c].append(va - vr)
        p = str(row.get("preferred (A/B/tie)", "")).strip().upper()
        if p in ("A", "B"):
            prefer["ai" if p == ai else "rule"] += 1
        elif p == "TIE":
            prefer["tie"] += 1
        rated += int(any_score or p in ("A", "B", "TIE"))
    decided = prefer["ai"] + prefer["rule"]
    return {
        "items_rated": rated,
        "items_total": len(rows),
        "mean_score": {side: {c: _mean_ci(v[c]) for c in CRITERIA} for side, v in scores.items()},
        "ai_minus_rule": {c: _mean_ci(diffs[c]) for c in CRITERIA},
        "preferred": prefer,
        "ai_preferred_rate": round(prefer["ai"] / decided, 4) if decided else None,
        "ai_preferred_95ci": wilson(prefer["ai"], decided),
        "caveat": "One rater, small sample, synthetic firms; AI comments are longer and include a fix.",
    }
