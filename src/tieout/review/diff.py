"""Cell-level diff between two parsed versions of a workbook."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

from tieout.review.align import SheetMap, align, move_cell, move_formula, same_formula

QUARTER_RE = re.compile(r"\b(20\d\d)\s*Q([1-4])\b")
TOL = 1e-9


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def cell_value(cell: dict) -> Any:
    """The value a reader would see: typed input, the recalculated formula result, or for an add-in
    formula (a data feed such as Bloomberg) the value saved in the file."""
    if "formula" in cell:
        return cell.get("computed", cell.get("feed_value"))
    return cell.get("value", cell.get("text"))


def _same(a: Any, b: Any) -> bool:
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return math.isclose(na, nb, rel_tol=TOL, abs_tol=TOL)
    return a == b


def diff_workbooks(old: dict, new: dict, maps: dict[str, SheetMap] | None = None) -> list[dict[str, Any]]:
    """Changes from `old` to `new` (both outputs of parse_workbook), one entry per cell.

    kinds: input_changed, formula_changed, formula_to_value (hardcode), value_to_formula,
    output_changed (formula unchanged but its result moved), added, removed.

    Sheets, rows and columns are matched first (align.py), so inserting a row is not a change to every
    cell below it. `cell` is the address in the new version (in the old one for `removed`); a cell that
    moved also has `old_cell`. `old_formula` is written with the new version's addresses, so it can
    be compared with, or pasted into, the new version.
    """
    maps = align(old, new) if maps is None else maps
    a, b = old.get("cells", {}), new.get("cells", {})
    changes: list[dict[str, Any]] = []
    pairs: dict[str, str] = {}  # new id -> old id
    removed = []
    for cid in a:
        there = move_cell(cid, maps)
        if there in b:
            pairs[there] = cid
        else:
            removed.append(cid)

    for cid in removed:
        if "text" not in a[cid]:  # labels and headers are not reported
            entry = {"cell": cid, "label": a[cid].get("label"), "kind": "removed", "old": cell_value(a[cid])}
            changes.append({**entry, "old_formula": a[cid].get("formula")})
    for cid, cb in b.items():
        entry = {"cell": cid, "label": cb.get("label")}
        if cid not in pairs:
            if "text" not in cb:
                changes.append({**entry, "kind": "added", "new": cell_value(cb), "new_formula": cb.get("formula")})
            continue
        ca = a[pairs[cid]]
        if "text" in ca and "text" in cb:
            continue
        if pairs[cid] != cid:
            entry["old_cell"] = pairs[cid]
        entry |= {"old": cell_value(ca), "new": cell_value(cb)}
        before, after = ca.get("formula"), cb.get("formula")
        if before is not None:
            before = move_formula(before, ca["sheet"], maps)
        if before is not None and after is None:
            changes.append({**entry, "kind": "formula_to_value", "old_formula": before})
        elif before is None and after is not None:
            changes.append({**entry, "kind": "value_to_formula", "new_formula": after})
        elif not same_formula(before, after):
            changes.append({**entry, "kind": "formula_changed", "old_formula": before, "new_formula": after})
        elif not _same(entry["old"], entry["new"]):
            if after is not None:
                changes.append({**entry, "kind": "output_changed", "formula": after})
            else:
                changes.append({**entry, "kind": "input_changed"})
    return sorted(changes, key=lambda c: (_sort_key(c["cell"]), c["kind"] != "removed"))


def _sort_key(cid: str):
    sheet, addr = cid.split("!", 1)
    m = re.match(r"([A-Z]+)(\d+)", addr)
    return (sheet, int(m.group(2)), m.group(1)) if m else (sheet, 0, addr)


def summarize(changes: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for c in changes:
        counts[c["kind"]] += 1
    return dict(counts)


def model_quarter(parsed: dict) -> str | None:
    """Quarter written inside the workbook (for example a header 'Version 3 | 2025Q3 | ...')."""
    for cell in parsed.get("cells", {}).values():
        m = QUARTER_RE.search(cell.get("text", "") or "")
        if m:
            return f"{m.group(1)}Q{m.group(2)}"
    return parsed.get("identity", {}).get("quarter")


def version_chains(parsed: list[dict]) -> dict[str, list[dict]]:
    """Group parsed workbooks by inferred ticker and order by version; duplicates are skipped."""
    chains: dict[str, list[dict]] = defaultdict(list)
    for p in parsed:
        ident = p.get("identity", {})
        if p.get("error") or p.get("duplicate_of") or not ident.get("ticker") or ident.get("version") is None:
            continue
        chains[ident["ticker"]].append(p)
    for ticker in chains:
        chains[ticker].sort(key=lambda p: p["identity"]["version"])
    return dict(chains)
