"""Read an .xlsx workbook into a dependency graph with recalculated values."""

from __future__ import annotations

import hashlib
import re
import time
from collections import defaultdict, deque
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

try:
    from openpyxl.worksheet.formula import ArrayFormula
except ImportError:  # older openpyxl
    ArrayFormula = ()  # type: ignore[assignment,misc]

from tieout.parser.evaluate import AddIn, ExcelError, Unsupported, compile_formula, evaluate
from tieout.parser.refs import formula_refs, range_bounds

SUPPORTED = {".xlsx", ".xlsm"}
# A cell typed as a line of "=" or "-" is a visual separator stored as text, not a formula.
SEPARATOR = re.compile(r"=[=\-_*~.\s]*")


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def infer_identity(file_name: str) -> dict[str, Any]:
    """Best guess at ticker, version and quarter from a (possibly messy) file name."""
    stem = Path(file_name).stem
    copy = bool(re.match(r"(?i)^copy of ", stem))
    stem = re.sub(r"(?i)^copy of ", "", stem)
    ticker = (re.match(r"^([A-Z]{1,5})(?=[ _\-.]|$)", stem) or [None, None])[1]
    versions = re.findall(r"(?i)(?:^|[ _\-])v(\d+)(?=[ _\-.(]|$)", stem)
    quarter = re.search(r"(20\d\d)\s*[_\- ]?Q([1-4])", stem, re.I)
    return {
        "ticker": ticker,
        "version": int(versions[-1]) if versions else None,
        "quarter": f"{quarter.group(1)}Q{quarter.group(2)}" if quarter else None,
        "copy_in_name": copy,
    }


def _defined_names(wb) -> dict[str, str]:
    names: dict[str, str] = {}
    try:
        for name, dn in wb.defined_names.items():
            if dn.attr_text:
                names[name] = dn.attr_text
    except AttributeError:  # older openpyxl
        for dn in wb.defined_names.definedName:
            names[dn.name] = dn.attr_text
    for ws in wb.worksheets:
        for name, dn in getattr(ws, "defined_names", {}).items():
            if dn.attr_text:
                # a sheet-scoped name: several sheets can each define the same name for their own range,
                # so keep it under `Sheet!name` too; references from that sheet resolve to it first
                names[f"{ws.title}!{name}"] = dn.attr_text
                names.setdefault(name, dn.attr_text)
    return names


def _excel_serial(v: datetime | date) -> float:
    """Excel's 1900-system serial number for a date or date-time."""
    base = datetime(1899, 12, 30)
    if not isinstance(v, datetime):
        v = datetime(v.year, v.month, v.day)
    delta = v - base
    return delta.days + delta.seconds / 86400


def _json_value(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def parse_workbook(path: Path) -> dict[str, Any]:
    path = Path(path)
    started = time.perf_counter()
    result: dict[str, Any] = {
        "file": path.name,
        "path": str(path),
        "identity": infer_identity(path.name),
        "warnings": [],
    }
    if path.suffix.lower() not in SUPPORTED:
        result["error"] = f"unsupported format {path.suffix} (convert .xls with LibreOffice first)"
        return result
    result["sha256"] = file_hash(path)
    try:
        wb = load_workbook(path, data_only=False)
    except Exception as exc:  # corrupt or password-protected files
        result["error"] = f"could not open: {type(exc).__name__}: {exc}"
        return result

    names = _defined_names(wb)
    cells: dict[str, dict[str, Any]] = {}
    text_at: dict[tuple[str, int, int], str] = {}
    sheets = []
    for ws in wb.worksheets:
        sheets.append({"name": ws.title, "hidden": ws.sheet_state != "visible"})
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                cid = f"{ws.title}!{c.coordinate}"
                entry: dict[str, Any] = {"sheet": ws.title, "addr": c.coordinate, "format": c.number_format}
                if isinstance(c.value, str) and c.value.startswith("=") and not SEPARATOR.fullmatch(c.value):
                    entry["formula"] = c.value
                elif isinstance(c.value, ArrayFormula):  # {=...} entered with Ctrl+Shift+Enter
                    entry["formula"] = c.value.text or "="
                    entry["array"] = c.value.ref
                elif isinstance(c.value, str):
                    text_at[(ws.title, c.row, c.column)] = c.value
                    entry["text"] = c.value
                else:
                    entry["value"] = _json_value(c.value)
                    if isinstance(c.value, (datetime, date)):
                        entry["serial"] = _excel_serial(c.value)  # what formulas see
                if c.comment is not None:
                    entry["comment"] = c.comment.text
                cells[cid] = entry

    # Row labels: nearest text to the left in the same row
    for entry in cells.values():
        if "text" in entry:
            continue
        sheet = entry["sheet"]
        row = int(re.sub(r"[A-Z]+", "", entry["addr"]))
        col = _col_index(entry["addr"])
        for left in range(col - 1, 0, -1):
            label = text_at.get((sheet, row, left))
            if label:
                entry["label"] = label
                break

    deps, edges, counts = _dependencies(cells, names)
    _recalculate(cells, deps, names, counts)

    result.update(
        {
            "sheets": sheets,
            "defined_names": names,
            "cells": cells,
            "edges": edges,
            "stats": {
                "sheets": len(sheets),
                "cells": len(cells),
                "formulas": len(deps),
                "edges": len(edges),
                "external_links": counts["external"],
                "dynamic_formulas": counts["dynamic"],
                "unexpanded_ranges": counts["whole"],
                "unresolved_refs": counts["unknown"],
                "values_computed": counts["ok"],
                "values_unknown": len(deps) - counts["ok"],
                "seconds": round(time.perf_counter() - started, 3),
            },
        }
    )
    return result


class _SheetIndex:
    """Where the cells of each sheet are, to resolve whole columns and rows (`B:B`, `3:3`)."""

    def __init__(self, cells: dict) -> None:
        self.by_sheet: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
        for cid, entry in cells.items():
            m = _ADDR.match(entry["addr"])
            if m:
                self.by_sheet[entry["sheet"]].append((int(m.group(2)), _col_index(m.group(1)), cid))
        for v in self.by_sheet.values():
            v.sort()
        self._memo: dict[tuple, tuple[list[str], tuple[int, int] | None]] = {}

    def _scan(self, sheet: str, c1: int, r1: int, c2: int, r2: int) -> tuple[list[str], tuple[int, int] | None]:
        key = (sheet, c1, r1, c2, r2)
        if key not in self._memo:
            inside = [(r, c, cid) for r, c, cid in self.by_sheet.get(sheet, ()) if r1 <= r <= r2 and c1 <= c <= c2]
            last = (max(r for r, _, _ in inside), max(c for _, c, _ in inside)) if inside else None
            self._memo[key] = ([cid for _, _, cid in inside], last)
        return self._memo[key]

    def members(self, sheet: str, c1: int, r1: int, c2: int, r2: int) -> list[str]:
        """The cells that exist inside the rectangle, in row order."""
        return self._scan(sheet, c1, r1, c2, r2)[0]

    def extent(self, sheet: str, c1: int, r1: int, c2: int, r2: int) -> tuple[int, int] | None:
        """(last row, last column) of the cells that exist inside the rectangle; None if there are none."""
        return self._scan(sheet, c1, r1, c2, r2)[1]


_ADDR = re.compile(r"([A-Z]+)(\d+)$")


def _dependencies(cells: dict, names: dict) -> tuple[dict[str, list[str]], list[list[str]], dict]:
    """Each formula cell's references: deps (cell -> targets), edges (formula cell -> target), counts.

    A whole column, whole row or very large range (`whole:Sheet!B:B`) is one node: the formula links
    to it, and it links to each cell that exists inside it, once per workbook. That keeps the graph
    small when hundreds of formulas read the same column (`SUMIF($A:$A, A2, $B:$B)` filled down),
    and a path from a formula through the range node still reaches every cell it reads. Its members
    are in counts["ranges"] (range node -> cells) for the recalculation order. A formula inside the
    column it sums (`=SUM(B:B)` in B10) loops through the range node back to itself, so it is a
    circular reference, as in Excel.
    """
    edges: list[list[str]] = []
    deps: dict[str, list[str]] = {}
    counts: dict = defaultdict(int)
    ranges: dict[str, list[str]] = {}
    index: _SheetIndex | None = None
    for cid, entry in cells.items():
        f = entry.get("formula")
        if not f:
            continue
        parsed = formula_refs(f, entry["sheet"], names)
        if parsed.error:
            entry["status"] = f"unsupported: {parsed.error}"
            continue
        if parsed.dynamic:
            entry["dynamic"] = True
            counts["dynamic"] += 1
        targets: list[str] = []
        for ref in parsed.references:
            if ref.kind == "external":
                targets.append(f"external:{ref.target}")
                counts["external"] += 1
            elif ref.cells:
                targets.extend(ref.cells)
            elif ref.kind == "whole":
                node = f"whole:{ref.target}"
                targets.append(node)
                counts["whole"] += 1
                if node not in ranges:
                    index = index or _SheetIndex(cells)
                    ranges[node] = index.members(ref.sheet, *range_bounds(ref.target.rsplit("!", 1)[1]))
                    edges.extend([node, m] for m in ranges[node])
            else:
                targets.append(f"{ref.kind}:{ref.target}")
                counts[ref.kind] += 1
        targets = list(dict.fromkeys(targets))
        deps[cid] = targets
        edges.extend([cid, t] for t in targets)
    counts["ranges"] = ranges
    counts["index"] = index
    return deps, edges, counts


def recalculate(parsed: dict, overrides: dict[str, dict]) -> dict[str, dict]:
    """Recompute a copy of a parsed workbook's cells with some cells replaced ("what if" analysis).

    `overrides` maps a cell id to {"formula": "=..."} or {"value": number}. The parsed workbook is
    not changed. Used by the reviewer to measure what a finding does to outputs such as the target price.
    """
    import copy

    cells = copy.deepcopy(parsed["cells"])
    for cid, new in overrides.items():
        sheet, addr = cid.split("!", 1)
        entry = cells.setdefault(cid, {"sheet": sheet, "addr": addr, "format": "General"})
        for k in ("formula", "value", "text", "computed", "status", "dynamic"):
            entry.pop(k, None)
        entry.update(new)
    for entry in cells.values():
        if "formula" in entry:
            entry.pop("computed", None)
            entry.pop("status", None)
    names = parsed.get("defined_names", {})
    deps, _, counts = _dependencies(cells, names)
    _recalculate(cells, deps, names, counts)
    return cells


def _col_index(addr: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", addr).group(0):
        n = n * 26 + ord(ch) - 64
    return n


def _recalculate(cells, deps, names, counts) -> None:
    """Evaluate formula cells in dependency order (no recursion, so long chains are fine).

    Range nodes (`whole:...`) take part in the order: one waits for the formulas inside it, and a
    formula that reads it waits for the range node.
    """
    ranges: dict[str, list[str]] = counts.pop("ranges", None) or {}
    index: _SheetIndex | None = counts.pop("index", None)
    if ranges and index is None:
        index = _SheetIndex(cells)
    formula_ids = list(deps)
    graph = dict(deps)
    graph.update(ranges)
    waiting = {n: sum(1 for d in graph[n] if d in graph) for n in graph}
    users: dict[str, list[str]] = defaultdict(list)
    for n, targets in graph.items():
        for d in targets:
            if d in graph:
                users[d].append(n)
    queue = deque(n for n, k in waiting.items() if k == 0)
    order = []
    while queue:
        n = queue.popleft()
        if n in deps:
            order.append(n)
        for u in users[n]:
            waiting[u] -= 1
            if waiting[u] == 0:
                queue.append(u)
    for cid in formula_ids:
        if waiting[cid] > 0:
            cells[cid]["status"] = "error: circular reference"
    extent = index.extent if index is not None else None

    class Blocked(Exception):
        pass

    def raw(ref: str):
        """The cell's value as Excel functions see it: None for a blank cell, a serial number for a date."""
        entry = cells.get(ref)
        if entry is None:
            return None
        if "formula" in entry:
            if entry.get("status") != "ok":
                raise Blocked(ref)
            return entry["computed"]
        if "text" in entry:
            return entry["text"]
        return entry.get("serial", entry["value"])

    def lookup(ref: str):
        v = raw(ref)
        return 0.0 if v is None else v  # blank cells count as zero in Excel arithmetic

    for cid in order:
        entry = cells[cid]
        if "status" in entry:
            continue
        if "array" in entry:  # array formulas need array arithmetic, which the evaluator does not do yet
            entry["status"] = "unsupported: array formula"
            continue
        try:
            expr = compile_formula(entry["formula"], entry["sheet"], names, entry["addr"])
            value = evaluate(expr, lookup, raw, extent)
            if isinstance(value, list):  # a range computed by a function (INDEX(A1:C9, 0, 1)) as the result
                raise Unsupported("implicit intersection of a computed range")
            entry["computed"] = value
            entry["status"] = "ok"
            counts["ok"] += 1
        except AddIn as exc:  # an add-in function: its value comes from outside the file
            entry["status"] = f"add-in: {exc}"
        except Unsupported as exc:
            entry["status"] = f"unsupported: {exc}"
        except ExcelError as exc:
            entry["status"] = f"error: {exc}"
        except Blocked as exc:
            entry["status"] = f"blocked: depends on {exc}"
            upstream = cells[str(exc)].get("status", "")
            if upstream.startswith("add-in") or upstream.endswith("(add-in)"):
                entry["status"] += " (add-in)"  # the value it waits for comes from an add-in
        except (TypeError, ValueError, OverflowError) as exc:
            entry["status"] = f"error: {type(exc).__name__}"


def parse_path(path: Path) -> list[dict[str, Any]]:
    """Parse one file or every spreadsheet under a folder; flag byte-identical duplicates."""
    path = Path(path)
    files = (
        [path]
        if path.is_file()
        else sorted(
            p for p in path.rglob("*") if p.suffix.lower() in SUPPORTED | {".xls"} and not p.name.startswith("~$")
        )
    )
    results = [parse_workbook(f) for f in files]
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        if r.get("sha256"):
            groups[r["sha256"]].append(r)
    for same in groups.values():
        if len(same) < 2:
            continue
        # The original is the copy without "copy" in its name, then the shortest name
        original = min(same, key=lambda r: (r["identity"]["copy_in_name"], "copy" in r["file"].lower(), len(r["file"])))
        for r in same:
            if r is not original:
                r["duplicate_of"] = original["file"]
    return results
