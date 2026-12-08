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
from openpyxl.utils.cell import get_column_letter

try:
    from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
except ImportError:  # older openpyxl
    ArrayFormula = DataTableFormula = ()  # type: ignore[assignment,misc]

from tieout.parser.evaluate import (
    ADDIN_FUNCTIONS,
    AddIn,
    ExcelError,
    Unsupported,
    compile_array_cell,
    compile_formula,
    evaluate,
    parse_data_table,
)
from tieout.parser.refs import formula_refs, range_bounds

SUPPORTED = {".xlsx", ".xlsm"}
# A formula that calls an add-in (a data feed such as Bloomberg or Hyperion), however the file spells it.
ADDIN_CALL = re.compile(
    r"(?<![A-Za-z0-9_.])(?:_xll\.)?(?:" + "|".join(sorted(ADDIN_FUNCTIONS, key=len, reverse=True)) + r")\s*\(",
    re.IGNORECASE,
)
# Error values as openpyxl reads them from a saved file: not a usable feed value.
SAVED_ERRORS = {"#N/A", "#VALUE!", "#REF!", "#DIV/0!", "#NUM!", "#NAME?", "#NULL!", "#GETTING_DATA"}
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
    blocks: list[tuple[str, Any]] = []  # array formulas and data tables, spread over their cells below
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
                    if c.value[:7].upper() == "=TABLE(":  # a data table cell as LibreOffice writes it
                        try:
                            table = parse_data_table(c.value, ws.title, names)
                        except Unsupported:
                            table = None
                        if table:
                            entry["data_table"] = table
                elif isinstance(c.value, ArrayFormula):  # {=...} entered with Ctrl+Shift+Enter
                    entry["formula"] = c.value.text or "="
                    entry["array"] = c.value.ref
                    blocks.append((cid, c.value))
                elif isinstance(c.value, DataTableFormula):  # Excel's what-if data table: one block
                    entry["formula"] = "=TABLE()"  # replaced in _spread_data_table
                    blocks.append((cid, c.value))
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

    for cid, block in blocks:
        if isinstance(block, ArrayFormula):
            _spread_array(cells, text_at, cid, block)
        else:
            _spread_data_table(cells, text_at, cid, block)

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

    _read_feed_values(path, cells)
    deps, edges, counts = _dependencies(cells, names)
    _recalculate(cells, deps, names, counts)
    _drop_unused_feed_values(cells)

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


def _drop_unused_feed_values(cells: dict) -> None:
    """Keep a saved feed value only where it stands in for the cell: a cell whose status is still
    `add-in: ...`. A formula that only names an add-in (inside a text, or a cell later found in a circular
    reference) is not fed, and showing its saved value would contradict the cells that depend on it."""
    for entry in cells.values():
        if "feed_value" in entry and not entry.get("status", "").startswith("add-in"):
            del entry["feed_value"]


def _read_feed_values(path: Path, cells: dict) -> None:
    """For formulas that call an add-in, the value Excel saved when the file was last calculated.

    The add-in's code is not in the file, so we can never compute these; but the saved value is what
    the model's author saw, and what every cell downstream was built on. It is kept as `feed_value`
    (the cell's status stays `add-in: ...`), and cells that read it compute from it. The file is opened
    a second time with saved values only when it has add-in formulas.
    """
    wanted = [cid for cid, e in cells.items() if "formula" in e and ADDIN_CALL.search(e["formula"])]
    if not wanted:
        return
    try:
        wb = load_workbook(path, data_only=True)
    except Exception:  # noqa: BLE001 - the first load worked; without saved values the cells stay unknown
        return
    for cid in wanted:
        entry = cells[cid]
        try:
            v = wb[entry["sheet"]][entry["addr"]].value
        except (KeyError, ValueError):
            continue
        if isinstance(v, (datetime, date)):
            v = _excel_serial(v)
        if v is None or (isinstance(v, str) and v.strip().upper() in SAVED_ERRORS):
            continue
        entry["feed_value"] = _json_value(v)


def _block_cells(cells, text_at, anchor: str, ref: str):
    """The cells of an array formula's or data table's range, made formula cells like its first one.

    openpyxl puts the formula only in the first (top-left) cell; the other cells hold the values
    Excel saved, which would otherwise look like typed inputs. Yields (cell id, entry, row, column).
    """
    first = cells[anchor]
    sheet = first["sheet"]
    bounds = range_bounds(ref if ":" in ref else f"{ref}:{ref}")
    if bounds is None:
        return
    c1, r1, c2, r2 = bounds
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            addr = f"{get_column_letter(c)}{r}"
            cid = f"{sheet}!{addr}"
            entry = cells.get(cid)
            if entry is None or cid != anchor:
                if entry is not None and "formula" in entry:
                    continue  # a formula of its own inside the range: keep it
                entry = {
                    "sheet": sheet,
                    "addr": addr,
                    "format": (entry or first)["format"],
                    **({"comment": entry["comment"]} if entry and "comment" in entry else {}),
                }
                cells[cid] = entry
                text_at.pop((sheet, r, c), None)
            yield cid, entry, r, c


def _spread_array(cells, text_at, anchor: str, block) -> None:
    """Every cell of an array formula's range holds the formula, as Excel shows it."""
    text = cells[anchor]["formula"]
    for _, entry, _, _ in _block_cells(cells, text_at, anchor, block.ref):
        entry["formula"] = text
        entry["array"] = block.ref


def _flag(v) -> bool:
    return str(v).lower() in ("1", "true")


def _spread_data_table(cells, text_at, anchor: str, block) -> None:
    """Excel's data table (Data > What-If Analysis > Data Table), saved as one block over `ref`.

    Layout, as in Excel: in a two-input table the formula is in the corner above and left of the
    block, the values for the row input cell (r1) in the row above, and the values for the column
    input cell (r2) in the column to the left. In a one-input table whose values run down a column,
    each column of the block has its own formula in the row above and the values are in the column
    to the left; when the values run across a row (dtr), the formulas are in the column to the left
    and the values in the row above. Each cell becomes a formula cell with a `data_table` spec:
    the formula cell and (input cell, value cell) pairs, computed by `_recalculate`.
    """
    sheet = cells[anchor]["sheet"]
    bounds = range_bounds(block.ref if ":" in block.ref else f"{block.ref}:{block.ref}")
    if bounds is None:
        return
    c0, r0 = bounds[0], bounds[1]
    two, by_row = _flag(block.dt2D), _flag(block.dtr)
    in1 = f"{sheet}!{str(block.r1 or '').replace('$', '')}"
    in2 = f"{sheet}!{str(block.r2 or '').replace('$', '')}"
    deleted = _flag(block.del1) or (two and _flag(block.del2)) or not block.r1 or (two and not block.r2)
    if two:
        text = f"=TABLE({block.r1},{block.r2})"
    else:
        text = f"=TABLE({block.r1},)" if by_row else f"=TABLE(,{block.r1})"
    for _, entry, r, c in _block_cells(cells, text_at, anchor, block.ref):
        entry["formula"] = text
        entry["data_table_block"] = block.ref
        if deleted:
            continue  # an input cell was deleted: no spec, so the cell reports "unsupported: data table"
        at = lambda row, col: f"{sheet}!{get_column_letter(col)}{row}"  # noqa: E731
        if two:
            spec = {"formula": at(r0 - 1, c0 - 1), "inputs": [[in1, at(r0 - 1, c)], [in2, at(r, c0 - 1)]]}
        elif by_row:
            spec = {"formula": at(r, c0 - 1), "inputs": [[in1, at(r0 - 1, c)]]}
        else:
            spec = {"formula": at(r0 - 1, c), "inputs": [[in1, at(r, c0 - 1)]]}
        entry["data_table"] = spec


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
        table = entry.get("data_table")
        if table:  # reads its formula cell, the value cells and the input cells
            targets = list(dict.fromkeys([table["formula"], *(c for pair in table["inputs"] for c in pair)]))
            deps[cid] = targets
            edges.extend([cid, t] for t in targets)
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
        for k in (
            "formula",
            "value",
            "text",
            "computed",
            "status",
            "dynamic",
            "array",
            "data_table",
            "data_table_block",
            "feed_value",
        ):
            entry.pop(k, None)
        entry.update(new)
    for entry in cells.values():
        if "formula" in entry:
            entry.pop("computed", None)
            entry.pop("status", None)
    names = parsed.get("defined_names", {})
    deps, _, counts = _dependencies(cells, names)
    _recalculate(cells, deps, names, counts)
    _drop_unused_feed_values(cells)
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

    class Failed:  # a cell that could not be computed inside a data table's what-if run
        pass

    overlay: dict[str, Any] = {}  # values in force while a data table recalculates its formula

    def raw(ref: str):
        """The cell's value as Excel functions see it: None for a blank cell, a serial number for a date."""
        if overlay and ref in overlay:
            v = overlay[ref]
            if v is Failed:
                raise Blocked(ref)
            return v
        entry = cells.get(ref)
        if entry is None:
            return None
        if "formula" in entry:
            if entry.get("status") != "ok":
                if "feed_value" in entry and entry.get("status", "").startswith("add-in"):
                    return entry["feed_value"]  # an add-in's value as last saved: see _read_feed_values
                raise Blocked(ref)
            return entry["computed"]
        if "text" in entry:
            return entry["text"]
        return entry.get("serial", entry["value"])

    def lookup(ref: str):
        v = raw(ref)
        return 0.0 if v is None else v  # blank cells count as zero in Excel arithmetic

    compiled: dict[str, str] = {}

    def code(cid: str) -> str:
        if cid not in compiled:
            e = cells[cid]
            if "data_table" in e:
                raise Unsupported("data table inside a data table's formula")
            if "array" in e:
                compiled[cid] = compile_array_cell(e["formula"], e["sheet"], names, e["addr"], e["array"])
            else:
                compiled[cid] = compile_formula(e["formula"], e["sheet"], names, e["addr"])
        return compiled[cid]

    def value_of(cid: str):
        value = evaluate(code(cid), lookup, raw, extent)
        if isinstance(value, list):  # a range computed by a function (INDEX(A1:C9, 0, 1)) as the result
            if "array" in cells[cid]:
                raise Unsupported("array formula")
            raise Unsupported("implicit intersection of a computed range")
        return value

    position = {n: k for k, n in enumerate(order)}
    rev: dict[str, list[str]] = {}
    ancestors_memo: dict[str, set[str]] = {}
    reach_memo: dict[tuple, set[str]] = {}

    def walk(start: list[str], links) -> set[str]:
        seen: set[str] = set()
        stack = list(start)
        while stack:
            n = stack.pop()
            for m in links(n):
                if m not in seen:
                    seen.add(m)
                    stack.append(m)
        return seen

    def data_table(spec: dict):
        """A data table cell: its formula recalculated with each input cell replaced by its value.

        Only the cells between the inputs and the formula are recomputed (in the usual order); every
        other cell keeps its value. A cell in that chain that cannot be computed blocks the table cell.
        """
        f = spec["formula"]
        values = {inp: raw(val) for inp, val in spec["inputs"]}  # Blocked if a value cell is not computed
        if not rev:
            for n, targets in graph.items():
                for t in targets:
                    rev.setdefault(t, []).append(n)
        if f not in ancestors_memo:
            ancestors_memo[f] = walk([f], lambda n: graph.get(n, ())) | {f}
        key = tuple(sorted(values))
        if key not in reach_memo:
            reach_memo[key] = walk(list(key), lambda n: rev.get(n, ()))
        chain = sorted((n for n in ancestors_memo[f] & reach_memo[key] if n in position), key=position.__getitem__)
        overlay.update(values)
        try:
            for n in chain:
                if n == f:
                    break
                try:
                    overlay[n] = value_of(n)
                except (Unsupported, ExcelError, Blocked, TypeError, ValueError, OverflowError):
                    overlay[n] = Failed
            if f in values:
                return values[f]
            if f in reach_memo[key] and f in position:
                return value_of(f)  # an error here is the table cell's error, as in Excel
            return raw(f)  # the formula does not read the inputs (or is a plain value)
        finally:
            overlay.clear()

    for cid in order:
        entry = cells[cid]
        if "status" in entry:
            continue
        try:
            if "data_table" in entry:
                value = data_table(entry["data_table"])
            else:
                value = value_of(cid)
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
