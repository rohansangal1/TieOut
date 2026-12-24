"""Rule-based review: the checks plain code can do without an LLM.

Every finding names the rule, the bug type it suspects, where it is, and the
evidence. This is the baseline any AI reviewer has to beat.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from tieout.files import read_csv, read_json, read_text
from tieout.parser.workbook import parse_path
from tieout.review.align import align, move_cell
from tieout.review.diff import cell_value, diff_workbooks, model_quarter, version_chains

MARKET_INPUT = re.compile(r"\bFX\b|exchange rate|share price", re.I)
CELL_REF = re.compile(r"(\$?)([A-Z]{1,3})(\$?)(\d+)")


@dataclass
class Finding:
    rule: str
    type: str  # suspected bug type
    message: str
    severity: str = "warning"  # "error" | "warning" | "info"
    file: str | None = None
    cell: str | None = None  # "Sheet!A1"
    trade_id: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


# ---------------- model rules ----------------


def _relative(formula: str, row: int, col: int) -> str:
    """Rewrite references relative to the cell (R1C1 style) so copied formulas compare equal."""

    def sub(m: re.Match) -> str:
        cabs, c, rabs, r = m.groups()
        cc = c if cabs else f"C[{column_index_from_string(c) - col}]"
        rr = r if rabs else f"R[{int(r) - row}]"
        return f"{rr}{cc}"

    return CELL_REF.sub(sub, formula)


def _rc(addr: str) -> tuple[int, int]:
    m = re.match(r"([A-Z]+)(\d+)", addr)
    return int(m.group(2)), column_index_from_string(m.group(1))


def _without_numbers(formula: str) -> str:
    """The formula with every typed number replaced by "#": =B4/365*31 and =B4/365*30 become the same."""
    try:
        items = Tokenizer(formula).items
    except Exception:  # noqa: BLE001 - malformed formula text: compare it as written
        return formula
    return "=" + "".join("#" if t.type == Token.OPERAND and t.subtype == Token.NUMBER else t.value for t in items)


def inconsistent_row_formulas(parsed: dict) -> list[Finding]:
    """A formula that differs from both neighbours in its row while those neighbours agree.

    A difference in typed numbers only (days in the month, a rate that changed) is not reported: a
    person labelled 36 of these findings on real files and almost all were such cases. The cost is
    that a mistyped number inside a formula is missed. See docs/review.md.

    Like Excel's own check, only interior cells are judged: the first and last columns of a
    block often differ on purpose (an actual year next to forecast years).
    """
    patterns: dict[tuple[str, int, int], tuple[str, str]] = {}
    for cid, c in parsed["cells"].items():
        if "formula" in c:
            r, col = _rc(c["addr"])
            patterns[(c["sheet"], r, col)] = (cid, _relative(c["formula"], r, col))
    out = []
    for (sheet, r, col), (cid, pat) in patterns.items():
        left, right = patterns.get((sheet, r, col - 1)), patterns.get((sheet, r, col + 1))
        if not (left and right) or left[1] != right[1] or pat == left[1]:
            continue
        here, beside = parsed["cells"][cid]["formula"], parsed["cells"][left[0]]["formula"]
        if _relative(_without_numbers(here), r, col) == _relative(_without_numbers(beside), r, col - 1):
            continue
        out.append(
            Finding(
                "inconsistent_row_formula",
                "inconsistent_formula",
                severity="error",
                file=parsed["file"],
                cell=cid,
                message=f"{cid} ({parsed['cells'][cid].get('label')}) is {parsed['cells'][cid]['formula']}, but the "
                f"formulas on both sides of it follow a different pattern.",
                evidence={
                    "formula": parsed["cells"][cid]["formula"],
                    "left": parsed["cells"][left[0]]["formula"],
                    "right": parsed["cells"][right[0]]["formula"],
                },
            )
        )
    return out


def short_sum_ranges(parsed: dict) -> list[Finding]:
    """A SUM that stops one cell before the end of the series it adds up.

    Only the *last* item is suspicious. A sum that stops in the middle of a longer run (a quarterly
    subtotal in a monthly row, a year-to-date or rolling sum) is usually deliberate: on 616 real Enron
    workbooks, 98.5% of the "stops one short" cases continued past the excluded cell, so the rule now
    requires the excluded cell to be the final one of the series.
    """
    cells = parsed["cells"]
    out = []
    for cid, c in cells.items():
        f = c.get("formula", "")
        for m in re.finditer(r"SUM\(\s*\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)\s*\)", f, re.I):
            c1, r1, c2, r2 = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
            sheet = c["sheet"]
            if r1 == r2:  # along a row: check the next column
                nxt = f"{sheet}!{get_column_letter(column_index_from_string(c2) + 1)}{r1}"
                last = f"{sheet}!{c2}{r1}"
            elif c1 == c2:  # along a column: check the next row
                nxt, last = f"{sheet}!{c1}{r2 + 1}", f"{sheet}!{c1}{r2}"
            else:
                continue
            if nxt == cid or nxt not in cells or last not in cells:
                continue
            after = (
                f"{sheet}!{get_column_letter(column_index_from_string(c2) + 2)}{r1}"
                if r1 == r2
                else f"{sheet}!{c1}{r2 + 2}"
            )
            if after in cells and "text" not in cells[after] and after != cid:
                continue  # the series goes on after the excluded cell: a deliberate partial sum
            a, b = cells[last], cells[nxt]
            same_kind = ("formula" in a) == ("formula" in b) and "text" not in b
            if same_kind and "formula" in a:
                ra, ca = _rc(a["addr"])
                rb, cb = _rc(b["addr"])
                same_kind = _relative(a["formula"], ra, ca) == _relative(b["formula"], rb, cb)
            if same_kind:
                out.append(
                    Finding(
                        "short_sum_range",
                        "range_omission",
                        severity="error",
                        file=parsed["file"],
                        cell=cid,
                        message=f"{cid} sums {m.group(0)} but stops just before {nxt}, "
                        "which looks like part of the same series.",
                        evidence={"formula": f, "excluded": nxt},
                    )
                )
    return out


def external_links(parsed: dict, folder_files: set[str]) -> list[Finding]:
    """One finding per linked workbook (not per cell): a model with 2,000 links to one file needs one comment."""
    by_target: dict[str, list[tuple[str, str]]] = {}
    for src, dst in parsed.get("edges", []):
        if not dst.startswith("external:"):
            continue
        m = re.match(r"external:\[([^\]]+)\]", dst)
        target = m.group(1) if m else dst
        by_target.setdefault(target, []).append((src, dst))
    out = []
    for target, links in by_target.items():
        missing = target not in folder_files
        cells = sorted({src for src, _ in links}, key=_cell_order)
        first = cells[0]
        more = f" and {len(cells) - 1} other cell{'s' if len(cells) > 2 else ''}" if len(cells) > 1 else ""
        out.append(
            Finding(
                "external_link",
                "broken_external_link",
                severity="error" if missing else "info",
                file=parsed["file"],
                cell=first,
                message=f"{first}{more} link to another workbook ({target})"
                + (", which is not in this folder." if missing else "."),
                evidence={"target": links[0][1], "missing": missing, "cells": len(cells), "examples": cells[:5]},
            )
        )
    return out


def _cell_order(cid: str) -> tuple:
    sheet, addr = cid.split("!", 1)
    m = re.match(r"([A-Z]+)(\d+)", addr)
    return (sheet, int(m.group(2)), column_index_from_string(m.group(1))) if m else (sheet, 0, 0)


def percent_outliers(parsed: dict) -> list[Finding]:
    """Typed inputs formatted as percentages whose value is implausible (e.g. 18 instead of 0.18)."""
    out = []
    for cid, c in parsed["cells"].items():
        v = c.get("value")
        if "formula" in c or not isinstance(v, (int, float)) or "%" not in (c.get("format") or ""):
            continue
        if abs(v) > 1.5:
            out.append(
                Finding(
                    "percent_outlier",
                    "unit_mismatch",
                    severity="error",
                    file=parsed["file"],
                    cell=cid,
                    message=f"{cid} ({c.get('label')}) is formatted as a percentage but holds {v}, "
                    f"i.e. {v * 100:,.0f}%.",
                    evidence={"value": v, "label": c.get("label")},
                )
            )
    return out


def version_rules(old: dict, new: dict) -> list[Finding]:
    """Rules that need the previous version: pasted hardcodes and stale market inputs."""
    out = []
    old_q, new_q = model_quarter(old), model_quarter(new)
    maps = align(old, new)
    for ch in diff_workbooks(old, new, maps):
        if ch["kind"] == "formula_to_value" and "'[" not in ch["old_formula"] and "[" not in ch["old_formula"]:
            out.append(
                Finding(
                    "hardcode_over_formula",
                    "hardcoded_value",
                    severity="error",
                    file=new["file"],
                    cell=ch["cell"],
                    message=f"{ch['cell']} ({ch.get('label')}) was the formula {ch['old_formula']} "
                    f"and is now the typed "
                    f"number {ch['new']}.",
                    evidence={
                        "old_formula": ch["old_formula"],
                        "new_value": ch["new"],
                        "previous_file": old["file"],
                        "previous_cell": ch.get("old_cell", ch["cell"]),
                    },
                )
            )
    if old_q and new_q and old_q != new_q:
        came_from = {move_cell(cid, maps): cid for cid in old["cells"]}
        for cid, c in new["cells"].items():
            prev_cid = came_from.get(cid)
            prev = old["cells"].get(prev_cid)
            if (
                "formula" in c
                or prev is None
                or "formula" in prev
                or not MARKET_INPUT.search(c.get("label") or "")
                or re.search(r"budget", c.get("label") or "", re.I)
            ):
                continue
            if c.get("value") == prev.get("value"):
                out.append(
                    Finding(
                        "stale_market_input",
                        "stale_input",
                        file=new["file"],
                        cell=cid,
                        message=f"{cid} ({c.get('label')}) is unchanged from {old_q} at {c.get('value')} although the "
                        f"model is now dated {new_q}.",
                        evidence={
                            "value": c.get("value"),
                            "previous_file": old["file"],
                            "previous_cell": prev_cid,
                        },
                    )
                )
    return out


# ---------------- documents and trades ----------------

MONEY = r"\$([\d,]+\.\d+)"
PCT = r"(-?[\d.]+)%"


def _labelled(parsed: dict, pattern: str) -> Any:
    """Value of the first cell whose row label matches `pattern`."""
    for c in parsed["cells"].values():
        if ("formula" in c or "value" in c) and re.search(pattern, c.get("label") or "", re.I):
            return cell_value(c)
    return None


def _model_numbers(parsed: dict) -> tuple[float | None, float | None]:
    return _labelled(parsed, r"^target price"), _labelled(parsed, r"^upside")


def _close(quoted: float, actual: Any, decimals: int) -> bool:
    return isinstance(actual, (int, float)) and abs(round(actual, decimals) - quoted) <= 10**-decimals * 1.01


def document_rules(firm: Path, parsed: list[dict], notes: list[str] | None = None) -> list[Finding]:
    notes = notes if notes is not None else []
    by_file = {p["file"]: p for p in parsed}
    chains = version_chains(parsed)
    out: list[Finding] = []
    docs = firm / "documents"
    for memo in sorted((docs / "memos").glob("*.md")) if (docs / "memos").exists() else []:
        text = read_text(memo)
        m = re.search(r"\*\*Model:\*\* (.+?) \(version (\d+)\)", text)
        tp = re.search(r"target price of " + MONEY, text)
        up = re.search(r"upside of " + PCT, text)
        if not (m and tp and up) or m.group(1) not in by_file:
            continue
        target, upside = _model_numbers(by_file[m.group(1)])
        rel = str(memo.relative_to(firm))
        q_tp, q_up = float(tp.group(1).replace(",", "")), float(up.group(1))
        if target is None or upside is None:
            notes.append(f"{rel}: {m.group(1)} has no computable target price or upside to compare with")
        if target is not None and not _close(q_tp, target, 2):
            out.append(
                Finding(
                    "document_number_check",
                    "memo_model_mismatch",
                    severity="error",
                    file=rel,
                    message=f"Memo target ${q_tp:,.2f} differs from {m.group(1)} (${target:,.2f}).",
                    evidence={"quoted": q_tp, "model": target, "model_file": m.group(1)},
                )
            )
        if upside is not None and not _close(q_up, upside * 100, 1):
            out.append(
                Finding(
                    "document_number_check",
                    "memo_model_mismatch",
                    severity="error",
                    file=rel,
                    message=f"Memo upside {q_up:.1f}% differs from {m.group(1)} ({upside:.1%}).",
                    evidence={"quoted": q_up, "model": upside, "model_file": m.group(1)},
                )
            )
    for letter in sorted((docs / "investor_letters").glob("*.md")) if (docs / "investor_letters").exists() else []:
        text = read_text(letter)
        qm = re.search(r"quarterly letter, (20\d\dQ[1-4])", text)
        if not qm:
            continue
        quarter = qm.group(1)
        rel = str(letter.relative_to(firm))
        for row in re.finditer(r"\| .+? \(([A-Z]{1,5})\) \| [\d.]+% \| " + MONEY + r" \| " + PCT + r" \|", text):
            ticker, q_tp = row.group(1), float(row.group(2).replace(",", ""))
            versions = chains.get(ticker, [])
            current = [p for p in versions if model_quarter(p) == quarter]
            if not current:
                continue
            target, _ = _model_numbers(current[-1])
            if target is None:
                notes.append(f"{rel}: {current[-1]['file']} has no computable target price to compare with")
                continue
            if _close(q_tp, target, 2):
                continue
            older = [
                p
                for p in versions
                if p["identity"]["version"] < current[-1]["identity"]["version"]
                and _close(q_tp, _model_numbers(p)[0], 2)
            ]
            if older:
                out.append(
                    Finding(
                        "document_number_check",
                        "stale_number_in_document",
                        severity="error",
                        file=rel,
                        message=f"Letter quotes {ticker} target ${q_tp:,.2f} from {older[-1]['file']}; the {quarter} "
                        f"model ({current[-1]['file']}) says ${target:,.2f}.",
                        evidence={"ticker": ticker, "quoted": q_tp, "current": target, "matches": older[-1]["file"]},
                    )
                )
            else:
                out.append(
                    Finding(
                        "document_number_check",
                        "document_model_mismatch",
                        severity="error",
                        file=rel,
                        message=f"Letter quotes {ticker} target ${q_tp:,.2f}; the {quarter} model says ${target:,.2f}.",
                        evidence={"ticker": ticker, "quoted": q_tp, "current": target},
                    )
                )
    return out


def trade_rules(firm: Path) -> list[Finding]:
    portfolio = firm / "portfolio"
    trades = read_csv(portfolio / "trades.csv")
    # a position with no weight filled in cannot be checked against the limit
    positions = {
        (p["quarter"], p["ticker"]): float(p["weight"]) for p in read_csv(portfolio / "positions.csv") if p["weight"]
    }
    limits = read_json(portfolio / "risk_limits.json", {})
    limit = limits["max_single_name_pct"] / 100 if limits.get("max_single_name_pct") else None
    out = []
    for t in trades:
        if not t.get("decision_id"):
            out.append(
                Finding(
                    "trade_approval",
                    "trade_without_approval",
                    severity="error",
                    file="portfolio/trades.csv",
                    trade_id=t["trade_id"],
                    message=f"Trade {t['trade_id']} ({t['side']} {t['shares']} {t['ticker']} on {t['date']}) has no "
                    f"decision or approval behind it.",
                    evidence=t,
                )
            )
        w = positions.get((t["quarter"], t["ticker"]))
        if limit and t["side"] == "buy" and w is not None and w > limit:
            out.append(
                Finding(
                    "pre_trade_limit",
                    "limit_breach",
                    severity="error",
                    file="portfolio/trades.csv",
                    trade_id=t["trade_id"],
                    message=f"Trade {t['trade_id']} buys {t['ticker']} and leaves it at {w:.1%} of NAV, above the "
                    f"{limit:.0%} single-name limit.",
                    evidence={"weight_after": w, "limit": limit},
                )
            )
    return out


# ---------------- entry point ----------------


def not_checked(firm: Path, parsed: list[dict]) -> list[str]:
    """Files the review could not read or compare. "0 findings" means little if this list is not empty."""
    notes = [] if parsed else [f"no spreadsheets found in {firm / 'models'}"]
    for p in parsed:
        ident = p.get("identity", {})
        if p.get("error"):
            notes.append(f"{p['file']}: not reviewed ({p['error']})")
        elif not p.get("duplicate_of") and (not ident.get("ticker") or ident.get("version") is None):
            notes.append(f"{p['file']}: no ticker or version in the file name, so not compared with other versions")
    return notes


def review_firm(firm: Path, parsed: list[dict] | None = None, notes: list[str] | None = None) -> list[Finding]:
    """Run every rule over a firm folder (models/, portfolio/, documents/).

    `parsed` avoids parsing the models again; what could not be checked is appended to `notes`.
    """
    firm = Path(firm)
    parsed = parsed if parsed is not None else parse_path(firm / "models")
    if notes is not None:
        notes += not_checked(firm, parsed)
    names = {p["file"] for p in parsed}
    findings: list[Finding] = []
    for p in parsed:
        if p.get("error") or p.get("duplicate_of"):
            continue
        findings += inconsistent_row_formulas(p) + short_sum_ranges(p) + external_links(p, names) + percent_outliers(p)
    for chain in version_chains(parsed).values():
        for old, new in zip(chain, chain[1:], strict=False):
            findings += version_rules(old, new)
    findings += document_rules(firm, parsed, notes)
    findings += trade_rules(firm)
    return findings


def findings_json(findings: list[Finding]) -> list[dict]:
    return [asdict(f) for f in findings]
