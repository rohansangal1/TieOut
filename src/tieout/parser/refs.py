"""Parse the reference operands of an Excel formula.

Uses openpyxl's formula tokenizer, deliberately independent of the synthetic
generator's own reference code, so the parser is not graded against itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils.cell import column_index_from_string, get_column_letter

# Whole-row or whole-column ranges and very large ranges are kept as one range
# reference instead of being expanded into cells. The workbook parser links them to
# the cells that exist inside them, and the evaluator reads only up to the last one.
MAX_EXPAND = 20_000
MAX_ROW, MAX_COL = 1_048_576, 16_384  # Excel's sheet size
DYNAMIC_FUNCTIONS = {"INDIRECT", "OFFSET", "INDEX"}  # targets depend on values, not just formula text

_CELL = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")
_COL = re.compile(r"^\$?([A-Z]{1,3})$")
_ROW = re.compile(r"^\$?(\d+)$")


@dataclass
class Reference:
    text: str  # as written in the formula
    kind: str  # "cell" | "range" | "whole" | "external" | "name" | "unknown"
    sheet: str | None = None
    cells: list[str] = field(default_factory=list)  # "Sheet!A1" ids, expanded
    target: str | None = None  # for external links and unexpanded ranges


@dataclass
class FormulaRefs:
    references: list[Reference]
    functions: list[str]
    dynamic: bool  # uses INDIRECT/OFFSET/INDEX, so static references may be incomplete
    error: str | None = None


def split_sheet(text: str) -> tuple[str | None, str | None, str]:
    """'[file.xlsx]Sheet'!A1 -> (workbook, sheet, address)."""
    if "!" not in text:
        return None, None, text
    left, addr = text.rsplit("!", 1)
    left = left.strip()
    if left.startswith("'") and left.endswith("'"):
        left = left[1:-1].replace("''", "'")
    book = None
    m = re.match(r"^\[([^\]]+)\](.*)$", left)
    if m:
        book, left = m.group(1), m.group(2)
    return book, left, addr


def _expand(sheet: str, a: str, b: str) -> list[str] | None:
    ma, mb = _CELL.match(a), _CELL.match(b)
    if not (ma and mb):
        return None
    c1, c2 = sorted((column_index_from_string(ma.group(1)), column_index_from_string(mb.group(1))))
    r1, r2 = sorted((int(ma.group(2)), int(mb.group(2))))
    if (c2 - c1 + 1) * (r2 - r1 + 1) > MAX_EXPAND:
        return None
    return [f"{sheet}!{get_column_letter(c)}{r}" for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]


def range_bounds(addr: str) -> tuple[int, int, int, int] | None:
    """'B:D' -> (2, 1, 4, 1048576) as (first col, first row, last col, last row); also '3:5' and 'A1:B9'.

    None if the text is not a valid range (a column past XFD, row 0, a row past 1,048,576).
    """
    a, _, b = addr.replace("$", "").upper().partition(":")
    if not b:
        return None
    ca, cb, ra, rb = _COL.match(a), _COL.match(b), _ROW.match(a), _ROW.match(b)
    if ca and cb:
        c1, c2 = sorted((column_index_from_string(ca.group(1)), column_index_from_string(cb.group(1))))
        r1, r2 = 1, MAX_ROW
    elif ra and rb:
        r1, r2 = sorted((int(ra.group(1)), int(rb.group(1))))
        c1, c2 = 1, MAX_COL
    else:
        ma, mb = _CELL.match(a), _CELL.match(b)
        if not (ma and mb):
            return None
        c1, c2 = sorted((column_index_from_string(ma.group(1)), column_index_from_string(mb.group(1))))
        r1, r2 = sorted((int(ma.group(2)), int(mb.group(2))))
    if c1 < 1 or c2 > MAX_COL or r1 < 1 or r2 > MAX_ROW:
        return None
    return c1, r1, c2, r2


def parse_reference(text: str, own_sheet: str, names: dict[str, str] | None = None) -> Reference:
    book, sheet, addr = split_sheet(text)
    if book is not None:
        return Reference(text, "external", sheet, target=f"[{book}]{sheet}!{addr.replace('$', '')}")
    sheet = sheet or own_sheet
    addr = addr.upper()
    if _CELL.match(addr):
        m = _CELL.match(addr)
        return Reference(text, "cell", sheet, [f"{sheet}!{m.group(1)}{m.group(2)}"])
    if ":" in addr:
        a, b = addr.split(":", 1)
        cells = _expand(sheet, a, b)
        if cells is not None:
            return Reference(text, "range", sheet, cells)
        if range_bounds(addr) is not None:  # whole columns (B:B, $B:$D), whole rows (3:3) or a huge range
            return Reference(text, "whole", sheet, target=f"{sheet}!{a.replace('$', '')}:{b.replace('$', '')}")
    if names and (f"{own_sheet}!{text}" in names or text in names):
        target = names.get(f"{own_sheet}!{text}") or names[text]  # the sheet's own name wins
        inner = parse_reference(target, own_sheet, None)
        inner.text, inner.kind = text, "name" if inner.kind in ("cell", "range") else inner.kind
        return inner
    return Reference(text, "unknown", sheet, target=text)


def formula_refs(formula: str, own_sheet: str, names: dict[str, str] | None = None) -> FormulaRefs:
    try:
        tokens = Tokenizer(formula).items
    except Exception as exc:  # malformed formula text
        return FormulaRefs([], [], False, error=f"tokenize: {exc}")
    refs, funcs = [], []
    for t in tokens:
        if t.type == Token.OPERAND and t.subtype == Token.RANGE:
            refs.append(parse_reference(t.value, own_sheet, names))
        elif t.type == Token.FUNC and t.subtype == Token.OPEN:
            funcs.append(t.value[:-1].upper())
    return FormulaRefs(refs, funcs, any(f in DYNAMIC_FUNCTIONS for f in funcs))
