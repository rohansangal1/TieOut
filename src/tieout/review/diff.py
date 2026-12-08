"""Cell-level diff between two parsed versions of a workbook."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any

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


def diff_workbooks(old: dict, new: dict) -> list[dict[str, Any]]:
    """Changes from `old` to `new` (both outputs of parse_workbook), one entry per cell.

    kinds: input_changed, formula_changed, formula_to_value (hardcode), value_to_formula,
    output_changed (formula unchanged but its result moved), added, removed.
    """
    a, b = old.get("cells", {}), new.get("cells", {})
    changes: list[dict[str, Any]] = []
    for cid in sorted(set(a) | set(b), key=_sort_key):
        ca, cb = a.get(cid), b.get(cid)
        if ca is not None and "text" in ca and (cb is None or "text" in cb):
            continue  # labels and headers
        if cb is not None and "text" in cb and ca is None:
            continue
        entry = {"cell": cid, "label": (cb or ca or {}).get("label")}
        if ca is None:
            changes.append({**entry, "kind": "added", "new": cell_value(cb), "new_formula": cb.get("formula")})
        elif cb is None:
            changes.append({**entry, "kind": "removed", "old": cell_value(ca), "old_formula": ca.get("formula")})
        elif "formula" in ca and "formula" not in cb:
            changes.append(
                {
                    **entry,
                    "kind": "formula_to_value",
                    "old_formula": ca["formula"],
                    "old": cell_value(ca),
                    "new": cell_value(cb),
                }
            )
        elif "formula" not in ca and "formula" in cb:
            changes.append(
                {
                    **entry,
                    "kind": "value_to_formula",
                    "old": cell_value(ca),
                    "new_formula": cb["formula"],
                    "new": cell_value(cb),
                }
            )
        elif "formula" in ca:
            if ca["formula"] != cb["formula"]:
                changes.append(
                    {
                        **entry,
                        "kind": "formula_changed",
                        "old_formula": ca["formula"],
                        "new_formula": cb["formula"],
                        "old": cell_value(ca),
                        "new": cell_value(cb),
                    }
                )
            elif not _same(cell_value(ca), cell_value(cb)):
                changes.append(
                    {
                        **entry,
                        "kind": "output_changed",
                        "formula": cb["formula"],
                        "old": cell_value(ca),
                        "new": cell_value(cb),
                    }
                )
        elif not _same(cell_value(ca), cell_value(cb)):
            changes.append({**entry, "kind": "input_changed", "old": cell_value(ca), "new": cell_value(cb)})
    return changes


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
