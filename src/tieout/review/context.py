"""Context packs: the facts an AI reviewer may use to explain one finding.

Product code: no network, never reads answer_key/. Code finds and computes every number here;
the model only chooses which facts matter and explains them. Each fact has an id (F1, F2, ...)
that a comment must cite, so a later check (citations.py) can verify every number mechanically.

Text copied from the fund's files (labels, cell comments, document lines, the rule message,
which quotes labels) is data, never instructions. It goes in `untrusted`, and fact descriptions
that include a label are truncated. Whoever renders a pack into a prompt must wrap both in
data tags.
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from tieout.parser.workbook import parse_path, recalculate
from tieout.review.diff import cell_value
from tieout.review.rules import Finding

# Outputs a reader cares about, found by row label. Real models will label these differently;
# this list matches common wording and is a known limitation.
KEY_OUTPUTS = [
    ("enterprise_value", r"^enterprise value"),
    ("equity_value", r"^equity value"),
    ("target_price", r"^target price"),
    ("upside", r"^upside"),
]
UPSTREAM_HOPS = 2
MAX_UPSTREAM = 8
MAX_TRADES = 5
MAX_LABEL = 80
MAX_SNIPPET = 300
SENSITIVITY = 0.01  # for inputs with no known correct value: effect of a 1% change
DOC_FOLDERS = ("memos", "investor_letters", "committee_notes")

# Units (tell the citation check how a value may be written):
#   usd 142.18 -> "$142.18" | pct 0.123 -> "12.3%" | pct_points 0.031 -> "3.1 points"
#   number | count | text (no numeric check)


@dataclass
class Fact:
    id: str
    text: str
    value: Any
    unit: str
    source: str


@dataclass
class ContextPack:
    finding: dict
    facts: list[Fact] = field(default_factory=list)
    untrusted: list[dict] = field(default_factory=list)
    ripple: dict = field(default_factory=dict)
    impact: dict = field(default_factory=dict)  # names -> fact ids, for ranking and checks
    notes: list[str] = field(default_factory=list)  # what code could not work out
    severity_floor: dict = field(default_factory=dict)  # {"severity", "reasons"}: the model may raise, not lower

    def add(self, text: str, value: Any, unit: str, source: str) -> str:
        fid = f"F{len(self.facts) + 1}"
        self.facts.append(Fact(fid, text, value, unit, source))
        return fid

    def add_untrusted(self, source: str, text: str) -> None:
        if text:
            self.untrusted.append({"source": source, "text": str(text)[:MAX_SNIPPET]})

    def fact(self, fid: str) -> Fact | None:
        return next((f for f in self.facts if f.id == fid), None)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------- helpers ----------------


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _label(cell: dict | None) -> str:
    return ((cell or {}).get("label") or "unlabelled")[:MAX_LABEL]


def _unit(cell: dict) -> str:
    fmt = cell.get("format") or ""
    if "%" in fmt:
        return "pct"
    if (
        "$" in fmt
        or re.search(r"\bUSD\)|price", cell.get("label") or "", re.I)
        and "USD m" not in (cell.get("label") or "")
    ):
        return "usd"
    return "number" if _num(cell_value(cell)) is not None else "text"


def _rc(addr: str) -> tuple[int, int]:
    m = re.match(r"\$?([A-Z]+)\$?(\d+)", addr)
    return int(m.group(2)), column_index_from_string(m.group(1))


def _deps(parsed: dict) -> dict[str, list[str]]:
    deps: dict[str, list[str]] = defaultdict(list)
    for src, dst in parsed.get("edges", []):
        deps[src].append(dst)
    return deps


def _users(parsed: dict) -> dict[str, list[str]]:
    users: dict[str, list[str]] = defaultdict(list)
    for src, dst in parsed.get("edges", []):
        users[dst].append(src)
    return users


def _walk(start: str, graph: dict[str, list[str]], hops: int | None = None) -> list[str]:
    """Breadth-first walk; returns cells in the order reached (start excluded)."""
    seen, order, frontier, depth = {start}, [], [start], 0
    while frontier and (hops is None or depth < hops):
        nxt = []
        for c in frontier:
            for d in graph.get(c, []):
                if d not in seen:
                    seen.add(d)
                    order.append(d)
                    nxt.append(d)
        frontier, depth = nxt, depth + 1
    return order


def key_outputs(parsed: dict) -> dict[str, str]:
    """Cell id of each key output in a workbook, found by row label."""
    found: dict[str, str] = {}
    for name, pattern in KEY_OUTPUTS:
        for cid, c in parsed["cells"].items():
            if "text" not in c and re.search(pattern, c.get("label") or "", re.I):
                found[name] = cid
                break
    return found


def _money(v: float) -> str:
    return f"${v:,.2f}"


# ---------------- the "what if fixed" change for each rule ----------------


def _extend_sum(formula: str, excluded: str) -> str | None:
    ex_row, ex_col = _rc(excluded.split("!", 1)[1])
    pat = re.compile(r"SUM\(\s*(\$?[A-Z]{1,3}\$?\d+):(\$?)([A-Z]{1,3})(\$?)(\d+)\s*\)", re.I)
    for m in pat.finditer(formula):
        r1, c1 = _rc(m.group(1))
        r2, c2 = int(m.group(5)), column_index_from_string(m.group(3))
        along_row = r1 == r2 == ex_row and c2 + 1 == ex_col
        along_col = c1 == c2 == ex_col and r2 + 1 == ex_row
        if along_row or along_col:
            end = f"{m.group(2)}{get_column_letter(ex_col)}{m.group(4)}{ex_row}"
            return formula[: m.start()] + f"SUM({m.group(1)}:{end})" + formula[m.end() :]
    return None


def proposed_fix(finding: Finding, parsed: dict) -> tuple[dict[str, dict], str] | None:
    """Cell overrides that undo what the rule suspects, with a plain description; None if unknown."""
    cid, ev = finding.cell, finding.evidence
    if not cid or cid not in parsed["cells"]:
        return None
    if finding.rule == "hardcode_over_formula":
        return {cid: {"formula": ev["old_formula"]}}, "restore the formula from the previous version"
    if finding.rule == "inconsistent_row_formula":
        sheet, addr = cid.split("!", 1)
        row, col = _rc(addr)
        left = f"{get_column_letter(col - 1)}{row}"
        formula = Translator(ev["left"], origin=left).translate_formula(addr)
        return {cid: {"formula": formula}}, f"copy the row's pattern from the neighbouring cell ({formula})"
    if finding.rule == "short_sum_range":
        formula = _extend_sum(ev["formula"], ev["excluded"])
        return ({cid: {"formula": formula}}, f"extend the sum to include {ev['excluded']}") if formula else None
    if finding.rule == "percent_outlier":
        v = _num(ev.get("value"))
        return ({cid: {"value": v / 100}}, "enter the number as a percentage (divide by 100)") if v else None
    return None


# ---------------- pack builders ----------------


class _Firm:
    """Everything about a firm folder that packs draw on, loaded once."""

    def __init__(self, firm: Path, parsed: list[dict] | None = None):
        self.root = Path(firm)
        self.parsed = parsed if parsed is not None else parse_path(self.root / "models")
        self.by_file = {p["file"]: p for p in self.parsed}
        self.trades = _read_csv(self.root / "portfolio" / "trades.csv")
        limits = self.root / "portfolio" / "risk_limits.json"
        self.limits = json.loads(limits.read_text()) if limits.exists() else {}
        self.docs: list[tuple[str, str]] = []
        for folder in DOC_FOLDERS:
            d = self.root / "documents" / folder
            for f in sorted(d.glob("*.md")) if d.exists() else []:
                self.docs.append((str(f.relative_to(self.root)), f.read_text(encoding="utf-8")))


def _read_csv(path: Path) -> list[dict]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _model_pack(pack: ContextPack, f: Finding, firm: _Firm) -> None:
    parsed = firm.by_file.get(Path(f.file).name)
    if parsed is None or f.cell not in parsed.get("cells", {}):
        pack.notes.append("The workbook or cell could not be found in the parsed models.")
        return
    cells, cid = parsed["cells"], f.cell
    cell = cells[cid]
    src = f"{cid}@{parsed['file']}"
    if cell_value(cell) is None:
        pack.notes.append(f"{cid} has no computable value ({cell.get('status', 'unknown')}).")
    elif "feed_value" in cell and "computed" not in cell:
        feed = cell.get("status", "add-in").removeprefix("add-in: ")
        pack.add(
            f"{_label(cell)} ({cid}), value from a data feed ({feed}), as last saved",
            cell_value(cell),
            _unit(cell),
            src,
        )
    else:
        pack.add(f"{_label(cell)} ({cid}), current value", cell_value(cell), _unit(cell), src)
    if cell.get("comment"):
        pack.add_untrusted(f"cell comment on {cid}", cell["comment"])

    prev_file = f.evidence.get("previous_file")
    prev = firm.by_file.get(prev_file) if prev_file else None
    if prev and cid in prev["cells"]:
        pc = prev["cells"][cid]
        pack.add(f"{_label(pc)} ({cid}) in the previous version", cell_value(pc), _unit(pc), f"{cid}@{prev_file}")

    # upstream: what feeds this cell
    for u in _walk(cid, _deps(parsed), UPSTREAM_HOPS)[:MAX_UPSTREAM]:
        if u in cells and _num(cell_value(cells[u])) is not None:
            c = cells[u]
            pack.add(f"Input to {cid}: {_label(c)} ({u})", cell_value(c), _unit(c), f"{u}@{parsed['file']}")

    # downstream ripple: what this cell feeds, and which key outputs it reaches
    down = _walk(cid, _users(parsed))
    keys = key_outputs(parsed)
    reached = {name: k for name, k in keys.items() if k == cid or k in down}
    pack.ripple = {"downstream_cells": len(down), "reaches": sorted(reached), "key_cells": reached}
    pack.add(f"Number of formula cells downstream of {cid}", len(down), "count", f"graph@{parsed['file']}")

    # counterfactual: recompute with the suspected problem undone
    fix = proposed_fix(f, parsed)
    hold = _num(firm.limits.get("min_upside_to_hold_pct"))
    if fix:
        overrides, how = fix
        pack.impact["fix"] = pack.add("Proposed fix", how, "text", "computed")
        new = overrides.get(cid, {})
        if "value" in new:  # a typed number would change: state the new value so the model need not compute it
            pack.add(f"{_label(cell)} ({cid}) if fixed", new["value"], _unit(cell), "computed")
        _impact(pack, parsed, recalculate(parsed, overrides), reached, "if fixed", hold)
    elif _num(cell_value(cell)) and "formula" not in cell:
        v = _num(cell_value(cell))
        pack.impact["fix"] = None
        pack.notes.append("The correct value is unknown; impact is shown as a sensitivity to a 1% change.")
        sens = recalculate(parsed, {cid: {"value": v * (1 + SENSITIVITY)}})
        _impact(pack, parsed, sens, reached, f"if {_label(cell)} were 1% higher", hold, sensitivity=True)
    else:
        pack.notes.append("No fix can be computed for this finding, so its effect on outputs is unknown.")

    # documents quoting this file's outputs, and trades based on this version
    ticker, version = parsed["identity"].get("ticker"), parsed["identity"].get("version")
    tp_cell = keys.get("target_price")
    tp = _num(cell_value(cells[tp_cell])) if tp_cell else None
    if ticker and tp is not None:
        quoted = _money(tp)
        for path, text in firm.docs:
            if ticker in text and quoted in text:
                line = next(ln for ln in text.splitlines() if quoted in ln)
                pack.add(f"{path} mentions {ticker} and quotes the same target price as this file", tp, "usd", path)
                pack.add_untrusted(path, line.strip())
    if ticker and version is not None:
        based = [t for t in firm.trades if t.get("model_version") == f"wbv:{ticker}:v{version}"]
        if based:
            pack.add(f"Trades recorded as based on {parsed['file']}", len(based), "count", "portfolio/trades.csv")
        for t in based[:MAX_TRADES]:
            pack.add(
                f"Trade {t['trade_id']} ({t['side']} {ticker} on {t['date']}) notional",
                _num(float(t["notional"])),
                "usd",
                f"trade:{t['trade_id']}",
            )


def _impact(pack, parsed, after_cells, reached, scenario, hold, sensitivity=False) -> None:
    cells = parsed["cells"]
    for name, k in reached.items():
        before, after = _num(cell_value(cells[k])), _num(cell_value(after_cells.get(k, {})))
        if before is None or after is None:
            pack.notes.append(f"{name} could not be recalculated.")
            continue
        unit = _unit(cells[k])
        src = f"{k}@{parsed['file']}"
        b = pack.add(f"{_label(cells[k])} ({k}) as the file stands", before, unit, src)
        a = pack.add(f"{_label(cells[k])} ({k}) {scenario}", after, unit, f"recalc:{src}")
        entry = {"before": b, "after": a}
        if unit == "pct":
            entry["change"] = pack.add(f"Change in {name} {scenario}", after - before, "pct_points", f"recalc:{src}")
        elif before:
            entry["change"] = pack.add(f"Change in {name} {scenario}", after / before - 1, "pct", f"recalc:{src}")
        pack.impact[name] = entry
        if name == "upside" and hold is not None:
            th = hold / 100
            entry["hold_threshold"] = pack.add(
                "Minimum upside to keep holding (risk limits)", th, "pct", "portfolio/risk_limits.json"
            )
            if (before >= th) != (after >= th) and not sensitivity:
                entry["crosses_hold_threshold"] = True
    pack.impact["sensitivity"] = sensitivity


def _document_pack(pack: ContextPack, f: Finding, firm: _Firm) -> None:
    ev = f.evidence
    quoted = _num(ev.get("quoted"))
    model_val = _num(ev.get("model", ev.get("current")))
    is_upside = f.message.lower().startswith("memo upside")
    unit = "pct" if is_upside else "usd"
    # memo upside is quoted in percent (12.3) while the model holds a fraction (0.123)
    q = quoted / 100 if is_upside and quoted is not None else quoted
    if q is not None:
        pack.add(f"Number quoted in {f.file}", q, unit, f.file)
    if model_val is not None:
        model_file = ev.get("model_file") or ev.get("matches")
        pack.add("Same number in the current model", model_val, unit, model_file or "model")
    if q is not None and model_val:
        if unit == "pct":
            pack.add("Gap between document and model", q - model_val, "pct_points", "computed")
        else:
            pack.add("Gap between document and model", q / model_val - 1, "pct", "computed")
    if ev.get("matches"):
        pack.add("Older model version that the quoted number matches", ev["matches"], "text", ev["matches"])
    text = dict(firm.docs).get(f.file, "")
    needle = (f"{quoted:.1f}%" if is_upside else _money(quoted)) if quoted is not None else None
    if needle and needle in text:
        pack.add_untrusted(f.file, next(ln for ln in text.splitlines() if needle in ln).strip())


def _trade_pack(pack: ContextPack, f: Finding, firm: _Firm) -> None:
    t = next((t for t in firm.trades if str(t["trade_id"]) == str(f.trade_id)), None)
    if t is None:
        pack.notes.append("The trade could not be found in portfolio/trades.csv.")
        return
    src = f"trade:{t['trade_id']}"
    what = f"Trade {t['trade_id']}: {t['side']} {t['ticker']} on {t['date']}"
    pack.add(f"{what}, notional", float(t["notional"]), "usd", src)
    pack.add(f"Trade {t['trade_id']} shares", float(t["shares"]), "number", src)
    pack.add(f"Trade {t['trade_id']} price", float(t["price"]), "usd", src)
    if f.rule == "pre_trade_limit":
        weight = f.evidence["weight_after"]
        pack.add(f"{t['ticker']} weight of NAV after the trade", weight, "pct", "portfolio/positions.csv")
        pack.add("Single-name limit", f.evidence["limit"], "pct", "portfolio/risk_limits.json")
        pack.add("Amount over the limit", f.evidence["weight_after"] - f.evidence["limit"], "pct_points", "computed")
    if f.rule == "trade_approval":
        pack.notes.append("The trade's decision_id is empty: no recorded decision or approval.")


FLOOR_MOVE = 0.02  # a key output moving 2% or more is at least "high"
LETTER_MOVE = 0.01  # an investor letter quoting a target that moves 1% or more is "critical"
RELY_MOVE = 0.005  # a document or trade relying on numbers that move 0.5% or more is "high"


def severity_floor(pack: ContextPack) -> dict:
    """Minimum severity decided by code from facts, so text in a file cannot talk it down.

    critical: a limit breach, a trade with no recorded decision, a wrong number in an investor
    letter, or a fix that moves upside across the hold threshold, or moves a target price that an
    investor letter quotes by 1% or more. high: a key output moves 2% or more, or a memo, committee
    note or trade relies on numbers that move 0.5% or more. Otherwise no floor ("low").
    """
    f, facts = pack.finding, {x.id: x for x in pack.facts}
    reasons: dict[str, list[str]] = {"critical": [], "high": []}
    if f["rule"] == "pre_trade_limit":
        reasons["critical"].append("a trade breaches a risk limit")
    if f["rule"] == "trade_approval":
        reasons["critical"].append("a trade has no recorded decision")
    if f["rule"] == "document_number_check":
        if "investor_letters" in (f.get("file") or ""):
            reasons["critical"].append("an investor letter quotes a number that does not match the model")
        else:
            reasons["high"].append("a memo or note quotes a number that does not match the model")
    sensitivity = pack.impact.get("sensitivity")
    if pack.impact.get("upside", {}).get("crosses_hold_threshold"):
        reasons["critical"].append("fixing it moves upside across the hold threshold")
    moves = {}
    for name in ("target_price", "upside", "equity_value", "enterprise_value"):
        ch = facts.get(pack.impact.get(name, {}).get("change"))
        if ch is not None and isinstance(ch.value, (int, float)) and not sensitivity:
            moves[name] = abs(ch.value)
    sources = [x.source for x in pack.facts]
    letters = any(s.startswith("documents/investor_letters/") for s in sources)
    if letters and moves.get("target_price", 0) >= LETTER_MOVE:
        reasons["critical"].append("an investor letter quotes a target price that the fix moves")
    if any(m >= FLOOR_MOVE for m in moves.values()):
        reasons["high"].append("a key output moves 2% or more if fixed")
    if any(s.startswith(("documents/", "trade:")) for s in sources) and max(moves.values(), default=0) >= RELY_MOVE:
        reasons["high"].append("a document or trade relies on the affected numbers")
    for level in ("critical", "high"):
        if reasons[level]:
            return {"severity": level, "reasons": reasons[level]}
    return {"severity": "low", "reasons": []}


def build_pack(finding: Finding, firm: _Firm) -> ContextPack:
    pack = ContextPack(
        finding={k: getattr(finding, k) for k in ("rule", "type", "severity", "file", "cell", "trade_id")}
    )
    pack.add_untrusted("rule message (may quote labels from the file)", finding.message)
    if finding.trade_id:
        _trade_pack(pack, finding, firm)
    elif finding.cell:
        _model_pack(pack, finding, firm)
    else:
        _document_pack(pack, finding, firm)
    pack.severity_floor = severity_floor(pack)
    return pack


def build_packs(firm: Path, findings: list[Finding], parsed: list[dict] | None = None) -> list[ContextPack]:
    """One context pack per finding, in the same order."""
    ctx = _Firm(firm, parsed)
    return [build_pack(f, ctx) for f in findings]
