"""A tiny evaluator for the Excel formula subset the generator writes.

Supports + - * / ^, parentheses, SUM over ranges, and references such as
C5, $C$5, Inputs!D14 and Valuation!D7:H7. It exists so that every number the
generator quotes in documents is computed from the same formula text that is
written into the workbook.
"""

from __future__ import annotations

import re
from collections.abc import Callable

REF_RE = re.compile(
    r"(?:(?P<sheet>[A-Za-z_][A-Za-z0-9_]*)!)?"
    r"\$?(?P<c1>[A-Z]{1,3})\$?(?P<r1>\d+)"
    r"(?::\$?(?P<c2>[A-Z]{1,3})\$?(?P<r2>\d+))?"
)
EXTERNAL_RE = re.compile(r"'\[[^\]]+\][^']*'![$A-Z0-9]+")


def col_to_num(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def num_to_col(n: int) -> str:
    s = ""
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def expand_range(sheet: str, c1: str, r1: int, c2: str, r2: int) -> list[str]:
    cells = []
    for r in range(min(r1, r2), max(r1, r2) + 1):
        for c in range(min(col_to_num(c1), col_to_num(c2)), max(col_to_num(c1), col_to_num(c2)) + 1):
            cells.append(f"{sheet}!{num_to_col(c)}{r}")
    return cells


def references(formula: str, own_sheet: str) -> list[str]:
    """All cell ids a formula reads, ranges expanded, in order of appearance."""
    body = EXTERNAL_RE.sub("", formula.lstrip("="))
    body = re.sub(r"\b[A-Z]+\(", "(", body)  # drop function names such as SUM(
    refs: list[str] = []
    for m in REF_RE.finditer(body):
        sheet = m.group("sheet") or own_sheet
        if m.group("c2"):
            refs.extend(expand_range(sheet, m.group("c1"), int(m.group("r1")), m.group("c2"), int(m.group("r2"))))
        else:
            refs.append(f"{sheet}!{m.group('c1')}{m.group('r1')}")
    seen: set[str] = set()
    return [r for r in refs if not (r in seen or seen.add(r))]


def evaluate(formula: str, own_sheet: str, lookup: Callable[[str], float]) -> float:
    """Evaluate a formula, resolving references through `lookup(cell_id)`."""
    body = formula.lstrip("=")
    if EXTERNAL_RE.search(body):
        raise ValueError("external references cannot be evaluated")

    def repl(m: re.Match) -> str:
        sheet = m.group("sheet") or own_sheet
        if m.group("c2"):
            ids = expand_range(sheet, m.group("c1"), int(m.group("r1")), m.group("c2"), int(m.group("r2")))
            return "[" + ",".join(f"_v({i!r})" for i in ids) + "]"
        return f"_v({sheet + '!' + m.group('c1') + m.group('r1')!r})"

    expr = re.sub(r"\bSUM\(", "_sum(", body)
    # Substitute references outside the helper names we just introduced.
    parts = re.split(r"(_sum\()", expr)
    expr = "".join(p if p == "_sum(" else REF_RE.sub(repl, p) for p in parts)
    expr = expr.replace("^", "**")
    if re.search(r"[A-Za-z]", re.sub(r"_v\('[^']*'\)|_sum", "", expr)):
        raise ValueError(f"unsupported formula: {formula}")

    def _sum(*args):
        total = 0.0
        for a in args:
            total += sum(a) if isinstance(a, list) else a
        return total

    return float(eval(expr, {"__builtins__": {}}, {"_v": lookup, "_sum": _sum}))  # noqa: S307
