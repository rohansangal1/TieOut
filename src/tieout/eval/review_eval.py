"""Score a reviewer's findings against planted bugs and deliberate mess.

A finding matches a bug when it points at the same place:
  model bugs     same workbook file and the same Sheet!Cell
  document bugs  same document file
  trade bugs     same trade id
The suspected type must also be compatible (an "inconsistent_formula" finding is
compatible with wrong_reference and sign_error, which look alike to a rule).
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.eval.stats import wilson
from tieout.review.rules import Finding, findings_json, review_firm

COMPATIBLE = {
    "inconsistent_formula": {"wrong_reference", "sign_error"},
    "document_model_mismatch": {"memo_model_mismatch", "stale_number_in_document"},
}


def _bug_key(bug: dict) -> tuple:
    if bug["artifact"] == "model":
        return ("model", Path(bug["file"]).name, f"{bug['sheet']}!{bug['cell']}")
    if bug["artifact"] == "trade":
        return ("trade", bug["node"].split(":")[1])
    return ("document", bug["file"])


def _finding_key(f: Finding) -> tuple:
    if f.trade_id:
        return ("trade", str(f.trade_id))
    if f.cell:
        return ("model", Path(f.file).name, f.cell)
    return ("document", f.file)


def _compatible(finding_type: str, bug_type: str) -> bool:
    return finding_type == bug_type or bug_type in COMPATIBLE.get(finding_type, set())


def score_firm(firm: Path) -> dict[str, Any]:
    firm = Path(firm)
    started = time.perf_counter()
    findings = review_firm(firm)  # product code: never sees the answer key
    seconds = time.perf_counter() - started
    ak = firm / "answer_key"
    bugs = json.loads((ak / "bugs.json").read_text())
    mess = json.loads((ak / "mess.json").read_text())
    by_key = defaultdict(list)
    for f in findings:
        by_key[_finding_key(f)].append(f)
    caught, typed, missed = [], [], []
    used = set()
    for b in bugs:
        hits = by_key.get(_bug_key(b), [])
        if hits:
            caught.append(b["type"])
            used.add(_bug_key(b))
            if any(_compatible(h.type, b["type"]) for h in hits):
                typed.append(b["type"])
        else:
            missed.append({"id": b["id"], "type": b["type"], "file": b.get("file"), "cell": b.get("cell")})
    mess_keys = {("model", Path(m["file"]).name, m["cell"]) for m in mess if m.get("cell")}
    unmatched = [f for f in findings if _finding_key(f) not in used]
    on_mess = [f for f in unmatched if _finding_key(f) in mess_keys]
    return {
        "firm": str(firm),
        "bugs": [b["type"] for b in bugs],
        "caught": caught,
        "caught_with_right_type": typed,
        "missed": missed,
        "findings": len(findings),
        "false_alarms": findings_json(unmatched),
        "flagged_mess": len(on_mess),
        "seconds": round(seconds, 2),
    }


def summarize(results: list[dict]) -> dict[str, Any]:
    planted, caught, typed = defaultdict(int), defaultdict(int), defaultdict(int)
    findings = false_alarms = mess = 0
    for r in results:
        for t in r["bugs"]:
            planted[t] += 1
        for t in r["caught"]:
            caught[t] += 1
        for t in r["caught_with_right_type"]:
            typed[t] += 1
        findings += r["findings"]
        false_alarms += len(r["false_alarms"])
        mess += r["flagged_mess"]
    total_planted, total_caught = sum(planted.values()), sum(caught.values())
    per_type = {
        t: {
            "caught": caught[t],
            "planted": planted[t],
            "recall": round(caught[t] / planted[t], 4),
            "recall_95ci": wilson(caught[t], planted[t]),
            "right_type": typed[t],
        }
        for t in sorted(planted)
    }
    return {
        "firms": len(results),
        "bugs_planted": total_planted,
        "bugs_caught": total_caught,
        "recall": round(total_caught / total_planted, 4) if total_planted else None,
        "recall_95ci": wilson(total_caught, total_planted),
        "findings": findings,
        "precision": round((findings - false_alarms) / findings, 4) if findings else None,
        "false_alarms": false_alarms,
        "false_alarms_per_firm": round(false_alarms / len(results), 2) if results else None,
        "mess_flagged": mess,
        "per_type": per_type,
    }


def run(
    firm: Path | None = None, benchmark: Path | None = None, split: str = "dev", report: Path | None = None
) -> dict[str, Any]:
    started = time.perf_counter()
    if benchmark:
        index = json.loads((Path(benchmark) / "index.json").read_text())
        if split not in index["splits"]:
            raise SystemExit(f"split {split!r} not in {benchmark}/index.json")
        results = [score_firm(Path(benchmark) / f) for f in index["splits"][split]["firms"]]
        label = f"benchmark:{split}"
    elif firm:
        results = [score_firm(firm)]
        label = f"firm:{firm}"
    else:
        raise SystemExit("give --firm or --benchmark (with --split)")
    summary = summarize(results)
    summary["label"] = label
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))
    return summary
