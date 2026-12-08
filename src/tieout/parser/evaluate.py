"""Recalculate formula values.

openpyxl stores formulas without their results, so the parser computes values
itself. A small recursive-descent parser turns formula tokens into a Python
expression using Excel's operator precedence:

    comparison  <  &  <  + -  <  * /  <  ^  <  unary -  <  %

It covers arithmetic, comparisons, text joining (&) and common functions; lookup,
text, conditional, date and statistics functions live in `lookups.py`. Whole
columns and rows (`B:B`, `3:3`) are read only up to the last cell that exists in
them, so `SUM(B:B)` does not visit a million rows.

Implicit intersection: where a formula gives a range but one value is expected (the whole formula,
an operand of an operator, or a function argument that takes a single value, such as VLOOKUP's
lookup value), Excel before dynamic arrays reads the one cell of the range in the formula's own row
(a one-column range) or column (a one-row range). See `_intersect` for the rules. It needs the
formula cell's position, so it applies only when `compile_formula` is given `cell`.

Arithmetic operators convert text to a number as Excel does (`"5"-1` is 4, `"abc"+1` is #VALUE!);
see `_n`. Functions given a reference still skip text (`SUM`).

Array formulas (`{=...}`, entered with Ctrl+Shift+Enter) are computed in two cases, see
`compile_array_cell`: `TRANSPOSE` of a range or a plain range spread over the array's cells, and an
array formula that needs no array arithmetic (it gives the same value as a normal formula). Data
tables (`TABLE`, Excel's what-if tables) are computed by the workbook parser, which recalculates the
table's formula with each input substituted (`parse_data_table` reads LibreOffice's form of them).

Anything else (other array formulas, dynamic references, external links)
raises Unsupported or ExcelError; the parser then records the value as unknown
but keeps the cell's dependencies. Add-in functions (`ADDIN_FUNCTIONS`: Bloomberg, Hyperion...)
raise AddIn, a kind of Unsupported that can never be fixed in the evaluator: the value comes from
outside the file.
"""

from __future__ import annotations

import datetime as _dt
import functools
import math
import re
from collections.abc import Callable
from typing import Any

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from tieout.parser.refs import parse_reference, range_bounds


class Unsupported(Exception):
    """The formula uses something the evaluator does not implement."""


class ExcelError(Exception):
    """An Excel-style error such as #DIV/0! or #REF!."""


class AddIn(Unsupported):
    """The formula calls a function from an add-in (a data feed such as Bloomberg or Hyperion).

    Its code is not in the file and its result comes from outside, so it can never be computed from
    the workbook alone. Kept apart from plain Unsupported so reports can separate "cannot compute"
    from "not implemented yet".
    """


# Add-in functions we recognise by name. A short list of the ones common in finance files; any
# other unknown name is reported as an unsupported function.
ADDIN_FUNCTIONS: dict[str, str] = {
    "HPVAL": "Hyperion",  # Hyperion retrieve: a value from the database (Enron files)
    "HPHEA": "Hyperion",  # Hyperion retrieve: a member name or header (Enron files)
    "HSGETVALUE": "Hyperion Smart View",
    "BDP": "Bloomberg",  # current value of a field
    "BDH": "Bloomberg",  # history
    "BDS": "Bloomberg",  # bulk data
    "FDS": "FactSet",
    "CIQ": "S&P Capital IQ",
    "CIQRANGE": "S&P Capital IQ",
}


def _flat(args) -> list:
    out = []
    for a in args:
        out.extend(_flat(a) if isinstance(a, list) else [a])
    return out


def _nums(args) -> list[float]:
    """Numbers among the arguments. Blank cells (None), text and booleans in references are skipped, as in Excel."""
    return [float(x) for x in _flat(args) if isinstance(x, (int, float)) and not isinstance(x, bool)]


# Text Excel reads as a number: optional spaces and sign, digits with optional US-style thousands
# commas ("1,000") and decimals, an optional exponent, an optional trailing percent sign.
_NUMERIC_TEXT = re.compile(r"\s*([+-]?)((?:\d{1,3}(?:,\d{3})+|\d*)(?:\.\d*)?(?:[eE][+-]?\d+)?)\s*(%?)\s*")
# Dates as text: US month/day/year ("3/1/06", "3/1/2006") and ISO year-month-day ("2006-03-01").
_US_DATE_TEXT = re.compile(r"\s*(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\s*")
_ISO_DATE_TEXT = re.compile(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*")


def _date_text(s: str) -> float | None:
    """The serial number of a date written as text, or None. Two-digit years 00-29 are 2000-2029 and
    30-99 are 1930-1999, as in Excel."""
    m = _US_DATE_TEXT.fullmatch(s)
    if m:
        month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if len(m.group(3)) == 2:
            year += 2000 if year < 30 else 1900
    else:
        m = _ISO_DATE_TEXT.fullmatch(s)
        if m is None:
            return None
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        d = _dt.date(year, month, day)
    except ValueError:
        return None
    if d < _dt.date(1900, 3, 1):
        return None  # before Excel's fake 1900-02-29: not worth the special cases
    return _serial(d)


def _text_number(s: str) -> float:
    """Text as a number the way Excel converts it in arithmetic: "5" is 5, " 5 " is 5, "1e3" is 1000,
    "1,000" is 1000, "5%" is 0.05, and a date such as "3/1/06" (US order) or "2006-03-01" is its
    serial number. Anything else is #VALUE!, including "" and Python-only spellings such as "inf",
    "nan" or "1_000". Not converted yet: currency ("$5"), negatives in brackets ("(5)"), times
    ("9:30"), dates with month names ("1-Mar-06"), and other regional formats (day/month order,
    decimal commas). Excel follows the computer's regional settings; we assume US English."""
    m = _NUMERIC_TEXT.fullmatch(s)
    if m is None or not any(ch.isdigit() for ch in m.group(2)):
        serial = _date_text(s)
        if serial is None:
            raise ExcelError("#VALUE!")
        return serial
    v = float(m.group(2).replace(",", ""))
    if m.group(1) == "-":
        v = -v
    return v / 100.0 if m.group(3) else v


def _n(x):
    """An operand of an arithmetic operator (+ - * / ^, unary minus, %): text is converted to a
    number as Excel does ("5"-1 is 4, "abc"+1 is #VALUE!) and a blank is 0. Numbers and logicals
    pass through unchanged. Functions such as SUM skip text in references; this is only for operators."""
    if isinstance(x, str):
        return _text_number(x)
    if x is None:
        return 0.0
    return x


def _num(x) -> float:
    """A single argument as a number: blank is 0, TRUE is 1, numeric text is converted, other text is #VALUE!."""
    if x is None:
        return 0.0
    if isinstance(x, bool):
        return float(x)
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        return _text_number(x)
    raise ExcelError("#VALUE!")


# Excel serial dates (1900 system): day 1 is 1900-01-01, and Excel counts a non-existent 1900-02-29,
# so for dates from 1900-03-01 on, serial = days since 1899-12-30.
_EPOCH = _dt.date(1899, 12, 30)


def _ymd(x) -> tuple[int, int, int]:
    """Year, month, day of an Excel serial, with Excel's quirks below day 61: serial 0 is
    "1900-01-00" and serial 60 is the non-existent 1900-02-29."""
    n = int(math.floor(_num(x)))
    if n < 0:
        raise ExcelError("#NUM!")
    if n == 0:
        return 1900, 1, 0
    if n == 60:
        return 1900, 2, 29
    d = _EPOCH + _dt.timedelta(days=n) if n > 60 else _dt.date(1900, 1, 1) + _dt.timedelta(days=n - 1)
    return d.year, d.month, d.day


def _to_date(x) -> _dt.date:
    n = int(math.floor(_num(x)))
    if n < 61:
        raise Unsupported("date arithmetic before 1900-03-01")
    return _EPOCH + _dt.timedelta(days=n)


def _serial(d: _dt.date) -> float:
    return float((d - _EPOCH).days)


def _date(y, m, d):
    y, m, d = int(_num(y)), int(_num(m)), int(_num(d))
    if 0 <= y < 1900:
        y += 1900
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return _serial(_dt.date(y, m, 1)) + d - 1


def _last_day(d: _dt.date) -> bool:
    return (d + _dt.timedelta(days=1)).month != d.month


def _days360(start, end, european=False):
    """Excel DAYS360: US (NASD) method by default, European when the third argument is TRUE."""
    a, b = _to_date(start), _to_date(end)
    d1, m1, y1, d2, m2, y2 = a.day, a.month, a.year, b.day, b.month, b.year
    if european:
        d1, d2 = min(d1, 30), min(d2, 30)
    else:
        if _last_day(a):
            d1 = 30
        if _last_day(b) and d2 == 31:
            if d1 < 30:
                d2, m2 = 1, m2 + 1
            else:
                d2 = 30
    return float((y2 - y1) * 360 + (m2 - m1) * 30 + (d2 - d1))


def _round_dir(x, digits=0, up=True):
    factor = 10 ** int(_num(digits))
    v = abs(_num(x)) * factor
    v = math.ceil(v - 1e-9) if up else math.floor(v + 1e-9)
    return math.copysign(v / factor, _num(x))


def _log(x, base=10.0):
    x, base = _num(x), _num(base)
    if x <= 0 or base <= 0 or base == 1:
        raise ExcelError("#NUM!")
    return math.log(x, base)


def _mod(n, d):
    n, d = _num(n), _num(d)
    if d == 0:
        raise ExcelError("#DIV/0!")
    return n - d * math.floor(n / d)


def _average(*args):
    vals = _nums(args)
    if not vals:
        raise ExcelError("#DIV/0!")
    return sum(vals) / len(vals)


def _a_values(args) -> list[float]:
    """The values MAXA, MINA and AVERAGEA use, as in Excel. In a reference (a range, or one cell)
    TRUE is 1, FALSE and text are 0, and blank cells are skipped. A value given directly must be a
    number, a logical or text that reads as a number ("5"); other text is #VALUE!. Errors propagate."""
    out: list[float] = []
    for a in args:
        if isinstance(a, list):  # a reference: the compiler passes even one cell as a range
            for x in _flat([a]):
                if x is None:
                    continue
                out.append(float(x) if isinstance(x, (int, float)) else 0.0)  # bool is an int: TRUE 1, FALSE 0
        elif a is not None:
            out.append(_num(a))
    return out


def _averagea(*args):
    vals = _a_values(args)
    if not vals:
        raise ExcelError("#DIV/0!")
    return sum(vals) / len(vals)


def _round(x, digits=0):
    factor = 10 ** int(digits)
    return math.copysign(math.floor(abs(x) * factor + 0.5) / factor, x)  # half away from zero, like Excel


# ---------------- finance (time value of money) ----------------
# Formulas follow Excel's documentation. Sign convention as in Excel: money paid out is negative.


def _tvm_factor(rate: float, nper: float) -> float:
    return (1 + rate) ** nper


def _pv(rate, nper, pmt, fv=0.0, typ=0.0):
    r, n, p, f, t = _num(rate), _num(nper), _num(pmt), _num(fv), _num(typ)
    if r == 0:
        return -(p * n + f)
    g = _tvm_factor(r, n)
    return -(f + p * (1 + r * t) * (g - 1) / r) / g


def _fv(rate, nper, pmt, pv=0.0, typ=0.0):
    r, n, p, v, t = _num(rate), _num(nper), _num(pmt), _num(pv), _num(typ)
    if r == 0:
        return -(v + p * n)
    g = _tvm_factor(r, n)
    return -(v * g + p * (1 + r * t) * (g - 1) / r)


def _pmt(rate, nper, pv, fv=0.0, typ=0.0):
    r, n, v, f, t = _num(rate), _num(nper), _num(pv), _num(fv), _num(typ)
    if n == 0:
        raise ExcelError("#NUM!")
    if r == 0:
        return -(v + f) / n
    g = _tvm_factor(r, n)
    return -r * (f + v * g) / ((1 + r * t) * (g - 1))


def _ipmt(rate, per, nper, pv, fv=0.0, typ=0.0):
    """Interest part of payment number `per`: the balance after per-1 payments times the rate."""
    r, k, n, v, f, t = _num(rate), _num(per), _num(nper), _num(pv), _num(fv), _num(typ)
    if k < 1 or k > n:
        raise ExcelError("#NUM!")
    payment = _pmt(r, n, v, f, t)
    interest = _fv(r, k - 1, payment, v, t) * r
    if t:
        interest = 0.0 if k == 1 else interest / (1 + r)
    return interest


def _ppmt(rate, per, nper, pv, fv=0.0, typ=0.0):
    """Principal part of payment number `per` (payment minus its interest)."""
    return _pmt(rate, nper, pv, fv, typ) - _ipmt(rate, per, nper, pv, fv, typ)


def _nper(rate, pmt, pv, fv=0.0, typ=0.0):
    r, p, v, f, t = _num(rate), _num(pmt), _num(pv), _num(fv), _num(typ)
    if r == 0:
        if p == 0:
            raise ExcelError("#NUM!")
        return -(v + f) / p
    num, den = p * (1 + r * t) - f * r, p * (1 + r * t) + v * r
    if num / den <= 0 or 1 + r <= 0:
        raise ExcelError("#NUM!")
    return math.log(num / den) / math.log(1 + r)


def _npv(rate, *values):
    r = _num(rate)
    if r == -1:
        raise ExcelError("#DIV/0!")
    return sum(v / (1 + r) ** i for i, v in enumerate(_nums(values), 1))


def _solve(f, guess: float, lo: float = -0.999999999, hi: float = 100.0) -> float:
    """Find a rate where f(rate) = 0: Newton's method from `guess`, then bisection over a bracket.

    Excel uses an iterative search too and returns #NUM! when it finds no answer; so do we. Where
    several answers exist (cash flows that change sign more than once), a different starting point
    can find a different one, so a disagreement with Excel there is possible and is reported, not hidden.
    """
    x = guess
    for _ in range(100):
        try:
            y = f(x)
            h = 1e-6 * max(1.0, abs(x))
            d = (f(x + h) - y) / h
        except (OverflowError, ZeroDivisionError, ValueError):
            break
        if d == 0 or not math.isfinite(d):
            break
        nxt = x - y / d
        if not math.isfinite(nxt) or nxt <= -1:
            break
        if abs(nxt - x) < 1e-12 * max(1.0, abs(x)):
            if abs(f(nxt)) < 1e-6 * max(1.0, abs(y) + 1):
                return nxt
            break
        x = nxt
    # bisection fallback: scan for a sign change, then narrow it down
    grid = [lo] + [i / 100 for i in range(-99, 100)] + [1, 2, 5, 10, hi]
    prev = None
    for b in grid:
        try:
            fb = f(b)
        except (OverflowError, ZeroDivisionError, ValueError):
            continue
        if prev is not None and (prev[1] < 0) != (fb < 0):
            a, fa = prev
            for _ in range(200):
                m = (a + b) / 2
                fm = f(m)
                if (fa < 0) == (fm < 0):
                    a, fa = m, fm
                else:
                    b = m
            return (a + b) / 2
        prev = (b, fb)
    raise ExcelError("#NUM!")


def _irr(values, guess=0.1):
    cf = _nums([values])
    if not any(v > 0 for v in cf) or not any(v < 0 for v in cf):
        raise ExcelError("#NUM!")
    return _solve(lambda r: sum(v / (1 + r) ** i for i, v in enumerate(cf)), _num(guess))


def _pairs(values, dates) -> list[tuple[float, float]]:
    vs, ds = _flat([values]), _flat([dates])
    if len(vs) != len(ds) or not vs:
        raise ExcelError("#NUM!")
    out = []
    for v, d in zip(vs, ds, strict=True):
        if v is None or d is None:
            raise ExcelError("#VALUE!")
        out.append((_num(v), float(math.floor(_num(d)))))
    if any(d < out[0][1] for _, d in out):
        raise ExcelError("#NUM!")  # Excel: no date may come before the first one
    return out


def _xnpv_of(rate: float, flows: list[tuple[float, float]]) -> float:
    d0 = flows[0][1]
    return sum(v / (1 + rate) ** ((d - d0) / 365) for v, d in flows)


def _xnpv(rate, values, dates):
    r = _num(rate)
    if r <= -1:
        raise ExcelError("#NUM!")
    return _xnpv_of(r, _pairs(values, dates))


def _xirr(values, dates, guess=0.1):
    flows = _pairs(values, dates)
    if not any(v > 0 for v, _ in flows) or not any(v < 0 for v, _ in flows):
        raise ExcelError("#NUM!")
    return _solve(lambda r: _xnpv_of(r, flows), _num(guess))


def _rate(nper, pmt, pv, fv=0.0, typ=0.0, guess=0.1):
    n, p, v, f, t = _num(nper), _num(pmt), _num(pv), _num(fv), _num(typ)

    def gap(r: float) -> float:
        if abs(r) < 1e-12:
            return v + p * n + f
        g = (1 + r) ** n
        return v * g + p * (1 + r * t) * (g - 1) / r + f

    return _solve(gap, _num(guess))


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "SUM": lambda *a: sum(_nums(a)),
    "AVERAGE": _average,
    "MIN": lambda *a: min(_nums(a), default=0.0),
    "MAX": lambda *a: max(_nums(a), default=0.0),
    "COUNT": lambda *a: float(len(_nums(a))),
    "COUNTA": lambda *a: float(sum(1 for x in _flat(a) if x is not None)),
    "MAXA": lambda *a: max(_a_values(a), default=0.0),
    "MINA": lambda *a: min(_a_values(a), default=0.0),
    "AVERAGEA": _averagea,
    "PRODUCT": lambda *a: math.prod(_nums(a)),
    "ABS": lambda x: abs(_num(x)),
    "ROUND": lambda x, d=0: _round(_num(x), _num(d)),
    "ROUNDUP": lambda x, d=0: _round_dir(x, d, up=True),
    "ROUNDDOWN": lambda x, d=0: _round_dir(x, d, up=False),
    "INT": lambda x: float(math.floor(_num(x))),
    "TRUNC": lambda x, d=0: _round_dir(x, d, up=False),  # toward zero, like ROUNDDOWN
    "MOD": _mod,
    "POWER": lambda x, y: _num(x) ** _num(y),
    "SQRT": lambda x: math.sqrt(_num(x)),
    "EXP": lambda x: math.exp(_num(x)),
    "LN": lambda x: _log(x, math.e),
    "LOG": _log,
    "LOG10": lambda x: _log(x, 10.0),
    "SIGN": lambda x: float((_num(x) > 0) - (_num(x) < 0)),
    "AND": lambda *a: all(x for x in _flat(a) if x is not None),
    "OR": lambda *a: any(x for x in _flat(a) if x is not None),
    "NOT": lambda x: not x,
    "TRUE": lambda: True,
    "FALSE": lambda: False,
    "DATE": _date,
    "YEAR": lambda x: float(_ymd(x)[0]),
    "MONTH": lambda x: float(_ymd(x)[1]),
    "DAY": lambda x: float(_ymd(x)[2]),
    "DAYS360": _days360,
    "ISNUMBER": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
    "ISTEXT": lambda x: isinstance(x, str),
    "ISBLANK": lambda x: x is None,
    "PV": _pv,
    "FV": _fv,
    "PMT": _pmt,
    "NPER": _nper,
    "IPMT": _ipmt,
    "PPMT": _ppmt,
    "NPV": _npv,
    "IRR": _irr,
    "XNPV": _xnpv,
    "XIRR": _xirr,
    "RATE": _rate,
}
# Deliberately not supported: NOW and TODAY (change every time the file opens, so they can never match
# a saved value), SUBTOTAL (skips nested subtotals, which needs to know which cells hold SUBTOTAL; a
# naive version double-counts), add-in functions whose code is not in the file (ADDIN_FUNCTIONS), and
# CELL("filename"), which gives the path the file was saved at.
COMPARE = {"=": "==", "<>": "!=", "<": "<", ">": ">", "<=": "<=", ">=": ">="}

# Function arguments that take a range as it is (no implicit intersection), by function: "*" for every
# argument, else the 0-based argument positions, or a test on the position. Every other argument
# of a function takes one value, so a range there is intersected with the formula's row or column,
# as in Excel. IF's and CHOOSE's result arguments, IFERROR and IFNA pass a range through to their
# caller, so the caller decides (`SUM(IF(x, A1:A9, B1:B9))` sums a whole range).
_ALL = "*"
RANGE_ARGS: dict[str, Any] = {
    **dict.fromkeys(
        "SUM AVERAGE MIN MAX COUNT COUNTA MAXA MINA AVERAGEA PRODUCT AND OR SUMPRODUCT MEDIAN "
        "STDEV STDEV.S STDEVP STDEV.P VAR VAR.S VARP VAR.P".split(),
        _ALL,
    ),
    "NPV": lambda i: i >= 1,
    "IRR": {0},
    "XNPV": {1, 2},
    "XIRR": {0, 1},
    "VLOOKUP": {1},
    "HLOOKUP": {1},
    "MATCH": {1},
    "INDEX": {0},
    "LOOKUP": {1, 2},
    "ROWS": {0},
    "COLUMNS": {0},
    "SUMIF": {0, 2},
    "AVERAGEIF": {0, 2},
    "COUNTIF": {0},
    "SUMIFS": lambda i: i == 0 or i % 2 == 1,  # sum range, then (criteria range, criterion) pairs
    "COUNTIFS": lambda i: i % 2 == 0,
    "COUNTBLANK": {0},
    "PERCENTILE": {0},
    "PERCENTILE.INC": {0},
    "QUARTILE": {0},
    "QUARTILE.INC": {0},
    "LARGE": {0},
    "SMALL": {0},
    "WORKDAY": {2},
    "NETWORKDAYS": {2},
}


def _takes_range(name: str, i: int) -> bool:
    spec = RANGE_ARGS.get(name)
    if spec is None:
        return False
    if spec == _ALL:
        return True
    return spec(i) if callable(spec) else i in spec


class _RefCode(str):
    """Compiled code for a multi-cell reference, remembering where it is: (sheet, c1, r1, c2, r2)."""

    bounds: tuple[str, int, int, int, int]


def _ref_code(code: str, bounds: tuple[str, int, int, int, int]) -> _RefCode:
    out = _RefCode(code)
    out.bounds = bounds
    return out


_CELL_ID = re.compile(r"^(.*)!([A-Z]+)(\d+)$")


def _cell_bounds(cells: list[str]) -> tuple[str, int, int, int, int]:
    """Bounds of an expanded range from its first (top-left) and last (bottom-right) cell ids."""
    a, b = _CELL_ID.match(cells[0]), _CELL_ID.match(cells[-1])
    return (
        a.group(1),
        column_index_from_string(a.group(2)),
        int(a.group(3)),
        column_index_from_string(b.group(2)),
        int(b.group(3)),
    )


def _intersect(bounds: tuple[str, int, int, int, int], row: int, col: int) -> str | None:
    """The cell implicit intersection reads from a range for a formula at (row, col), or None (#VALUE!).

    Rules, as in Excel before dynamic arrays (the range may be on another sheet; the formula's own row
    and column numbers are used either way):
    - one cell: that cell;
    - one column: the cell in the formula's row, if the range covers that row;
    - one row: the cell in the formula's column, if the range covers that column;
    - several rows and columns: the cell at the formula's row and column, if the range covers both
      (on the formula's own sheet that cell is the formula itself, a circular reference).
    Otherwise there is no intersection and the result is #VALUE!.
    """
    sheet, c1, r1, c2, r2 = bounds
    if c1 == c2 and r1 == r2:
        r, c = r1, c1
    elif c1 == c2:
        r, c = row, c1
    elif r1 == r2:
        r, c = r1, col
    else:
        r, c = row, col
    if not (r1 <= r <= r2 and c1 <= c <= c2):
        return None
    return f"{sheet}!{_letter(c)}{r}"


class _Compiler:
    def __init__(
        self, tokens, own_sheet: str, names: dict[str, str] | None, pos: tuple[int, int] | None = None
    ) -> None:
        self.t = tokens
        self.i = 0
        self.sheet = own_sheet
        self.names = names
        self.pos = pos  # (row, column) of the formula cell, for implicit intersection
        self.intersected = False  # a range was given where one value is expected (see compile_array_cell)

    def scalar(self, code: str) -> str:
        """`code` where one value is expected: a multi-cell reference becomes the cell implicit
        intersection picks, or #VALUE! when there is none. Other code is unchanged."""
        if not isinstance(code, _RefCode):
            return code
        self.intersected = True
        if self.pos is None:
            return code
        cell = _intersect(code.bounds, *self.pos)
        return f"_v({cell!r})" if cell else "_err('#VALUE!')"

    def num(self, code: str) -> str:
        """`code` as an operand of an arithmetic operator: one value, with text converted to a number."""
        code = self.scalar(code)
        return code if _NUMBER_CODE.fullmatch(code) else f"_n({code})"

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def is_op(self, kind, values) -> bool:
        tok = self.peek()
        return tok is not None and tok.type == kind and tok.value in values

    def expr(self) -> str:
        left = self.concat()
        while self.is_op(Token.OP_IN, COMPARE):
            op = COMPARE[self.take().value]
            left = f"_cmp({self.scalar(left)},{op!r},{self.scalar(self.concat())})"
        return left

    def concat(self) -> str:
        left = self.additive()
        while self.is_op(Token.OP_IN, {"&"}):
            self.take()
            left = f"_cat({self.scalar(left)},{self.scalar(self.additive())})"
        return left

    def additive(self) -> str:
        left = self.term()
        while self.is_op(Token.OP_IN, {"+", "-"}):
            op = self.take().value
            left = f"({self.num(left)}{op}{self.num(self.term())})"
        return left

    def term(self) -> str:
        left = self.power()
        while self.is_op(Token.OP_IN, {"*", "/"}):
            op = self.take().value
            left = f"({self.num(left)}{op}{self.num(self.power())})"
        return left

    def power(self) -> str:
        left = self.unary()
        while self.is_op(Token.OP_IN, {"^"}):  # left-associative in Excel
            self.take()
            left = f"({self.num(left)}**{self.num(self.unary())})"
        return left

    def unary(self) -> str:
        if self.is_op(Token.OP_PRE, {"-"}):
            self.take()
            return f"(-{self.num(self.unary())})"
        if self.is_op(Token.OP_PRE, {"+"}):
            self.take()
            return self.unary()
        return self.postfix()

    def postfix(self) -> str:
        value = self.primary()
        while self.is_op(Token.OP_POST, {"%"}):
            self.take()
            value = f"({self.num(value)}/100.0)"
        return value

    def primary(self) -> str:
        tok = self.take()
        if tok is None:
            raise Unsupported("unexpected end of formula")
        if tok.type == Token.OPERAND:
            return self.operand(tok)
        if tok.type == Token.PAREN and tok.subtype == Token.OPEN:
            inner = self.expr()
            close = self.take()
            if close is None or close.type != Token.PAREN:
                raise Unsupported("unbalanced parentheses")
            return inner if isinstance(inner, _RefCode) else f"({inner})"  # (A1:A9) is still a range
        if tok.type == Token.FUNC and tok.subtype == Token.OPEN:
            name = tok.value[:-1].upper()
            for prefix in ("_XLFN._XLWS.", "_XLFN.", "_XLWS.", "_XLL."):  # how files store newer and add-in functions
                if name.startswith(prefix):
                    name = name[len(prefix) :]
            return self.call(name)
        raise Unsupported(f"unexpected token {tok.value!r}")

    def operand(self, tok) -> str:
        if tok.subtype == Token.NUMBER:
            return repr(float(tok.value))
        if tok.subtype == Token.TEXT:
            return repr(tok.value[1:-1].replace('""', '"'))
        if tok.subtype == Token.LOGICAL:
            return "True" if tok.value.upper() == "TRUE" else "False"
        if tok.subtype == Token.ERROR:
            return f"_err({tok.value!r})"
        ref = parse_reference(tok.value, self.sheet, self.names)
        if ref.kind == "external":
            return f"_ext({ref.target!r})"
        if len(ref.cells) == 1 and ref.kind in ("cell", "name"):
            return f"_v({ref.cells[0]!r})"
        if ref.cells:
            code = f"_rng({_width(ref.cells)},[" + ",".join(f"_v({c!r})" for c in ref.cells) + "])"
            return _ref_code(code, _cell_bounds(ref.cells))
        if ref.kind == "whole":  # B:B, 3:3 or a range too large to write out: built when evaluated
            c1, r1, c2, r2 = range_bounds(ref.target.rsplit("!", 1)[1])
            return _ref_code(f"_w({ref.sheet!r},{c1},{r1},{c2},{r2})", (ref.sheet, c1, r1, c2, r2))
        raise Unsupported(f"reference {tok.value}")

    def call(self, name: str) -> str:
        if name in ADDIN_FUNCTIONS:
            raise AddIn(f"{name} ({ADDIN_FUNCTIONS[name]})")
        if name == "CELL":
            return self.cell_info()
        if name == "TABLE":  # a data table cell; the workbook parser computes the ones it can read
            raise Unsupported("data table")
        args: list[str] = []
        if self.peek() is not None and self.peek().type == Token.FUNC and self.peek().subtype == Token.CLOSE:
            self.take()
        else:
            while True:
                args.append(self.expr())
                tok = self.take()
                if tok is None:
                    raise Unsupported("unbalanced function call")
                if tok.type == Token.FUNC and tok.subtype == Token.CLOSE:
                    break
                if tok.type != Token.SEP:
                    raise Unsupported(f"unexpected {tok.value!r} in {name}()")
        if name == "IF" and args:
            args[0] = self.scalar(args[0])
        elif name == "CHOOSE" and args:
            args[0] = self.scalar(args[0])
        elif name not in ("IFERROR", "IFNA"):
            args = [a if _takes_range(name, i) else self.scalar(a) for i, a in enumerate(args)]
        if name == "IF":
            branches = [f"lambda: {a}" for a in args[1:]] or ["lambda: False"]
            return f"_if({args[0]},{','.join(branches)})"
        if name == "IFERROR":
            return f"_iferror({','.join(f'lambda: {a}' for a in args)})"
        if name in ("ISERROR", "ISERR") and len(args) == 1:
            return f"_iserror(lambda: {args[0]})"
        if name == "IFNA" and len(args) == 2:
            return f"_ifna(lambda: {args[0]},lambda: {args[1]})"
        if name == "ISNA" and len(args) == 1:
            return f"_isna(lambda: {args[0]})"
        if name == "CHOOSE" and len(args) >= 2:  # only the chosen option is evaluated, as in Excel
            return f"_choose({args[0]},{','.join(f'lambda: {a}' for a in args[1:])})"
        if name == "SUMPRODUCT" and not all(_IS_REF.fullmatch(a) for a in args):
            raise Unsupported("array arithmetic inside SUMPRODUCT")
        if name in _REFERENCE_AWARE:  # one cell is still a reference for these: MAXA(A1) reads text in A1 as 0
            args = [f"_rng(1,[{a}])" if _ONE_CELL.fullmatch(a) else a for a in args]
        # A reference passed straight to a function is read raw, so a blank cell is None (skipped by
        # SUM, MIN, AVERAGE, COUNT...) rather than 0. Inside arithmetic a blank still counts as 0.
        args = [_RAW_W.sub("_wr(", _RAW.sub("_r(", a)) if _IS_REF.fullmatch(a) else a for a in args]
        if name not in FUNCTIONS:
            raise Unsupported(f"function {name}")
        return f"_f({name!r},{','.join(args)})"

    def cell_info(self) -> str:
        """CELL(info_type, [reference]) for the info types that depend only on where the reference is
        or what it holds: "address", "row", "col", "contents". The info type must be written in the
        formula. "filename" (the path the file was saved at) and the format types ("format", "color",
        "width", ...) are not supported, nor is CELL without a reference (it reads whichever cell was
        changed last)."""
        tok = self.take()
        if tok is None or tok.type != Token.OPERAND or tok.subtype != Token.TEXT:
            raise Unsupported("CELL with an info type that is not written as text")
        info = tok.value[1:-1].lower()
        ref_tok = None
        if self.peek() is not None and self.peek().type == Token.SEP:
            self.take()
            ref_tok = self.take()
        close = self.take()
        if close is None or close.type != Token.FUNC or close.subtype != Token.CLOSE:
            raise Unsupported("CELL with a reference that is not a plain cell or range")
        if info == "filename":
            raise Unsupported("CELL filename (the path the file was saved at)")
        if info not in ("address", "row", "col", "contents"):
            raise Unsupported(f"CELL info type {info[:12]}")
        if ref_tok is None:
            raise Unsupported("CELL without a reference")
        if ref_tok.type != Token.OPERAND or ref_tok.subtype != Token.RANGE:
            raise Unsupported("CELL with a reference that is not a plain cell or range")
        ref = parse_reference(ref_tok.value, self.sheet, self.names)
        if ref.kind == "external":
            return f"_ext({ref.target!r})"
        if not ref.cells:
            raise Unsupported("CELL of a whole column or row")
        sheet, col, row, _, _ = _cell_bounds(ref.cells)  # CELL reads the top-left cell of a range
        if info == "row":
            return repr(float(row))
        if info == "col":
            return repr(float(col))
        if info == "contents":
            return f"_v({ref.cells[0]!r})"
        address = f"${_letter(col)}${row}"
        if sheet != self.sheet:  # Excel adds the sheet (and file) for another sheet; file name unknown
            raise Unsupported("CELL address of a cell on another sheet")
        return repr(address)


# Functions that treat a value differently when it comes from a reference (MAXA("abc") is #VALUE!,
# MAXA(A1) with "abc" in A1 reads it as 0), so a single-cell reference reaches them as a range.
_REFERENCE_AWARE = {"MAXA", "MINA", "AVERAGEA"}
_ONE_CELL = re.compile(r"_v\('[^']*'\)")
_NUMBER_CODE = re.compile(r"\d+(?:\.\d*)?(?:e[+-]?\d+)?")  # a number literal as compiled (repr of a float)
_IS_REF = re.compile(r"_v\('[^']*'\)|_rng\(\d+,\[(?:_v\('[^']*'\),?)*\]\)|_w\((?:'[^']*'|\"[^\"]*\")(?:,\d+){4}\)")
_ROWNUM = re.compile(r"(\d+)$")


def _width(cells: list[str]) -> int:
    """Columns in an expanded range: cells come in row order, so count those on the first row."""
    first = _ROWNUM.search(cells[0]).group(1)
    n = 0
    for c in cells:
        if _ROWNUM.search(c).group(1) != first:
            break
        n += 1
    return n


_RAW = re.compile(r"_v\(")
_RAW_W = re.compile(r"_w\(")
_letter = functools.lru_cache(maxsize=None)(get_column_letter)

# extent(sheet, c1, r1, c2, r2) -> (last row, last col) of the cells that exist inside that rectangle,
# or None when there are none. The workbook parser supplies it from the cells it read.
Extent = Callable[[str, int, int, int, int], "tuple[int, int] | None"]


def _whole(get: Callable[[str], Any], extent: Extent | None):
    """Builds whole-column/row ranges, reading only up to the last cell that exists in them.

    Every cell past that point is blank, so SUM, COUNTA, MATCH, VLOOKUP and the rest give the same
    answer as over the full million rows; the range still knows its full size for ROWS, INDEX and
    COUNTBLANK (see `lookups.WholeRange`).
    """

    def build(sheet: str, c1: int, r1: int, c2: int, r2: int):
        if extent is None:
            raise Unsupported("whole-column or whole-row range without the sheet's cells")
        last = extent(sheet, c1, r1, c2, r2)
        lr, lc = last if last else (r1, c1)
        letters = [_letter(c) for c in range(c1, max(lc, c1) + 1)]
        values = [get(f"{sheet}!{col}{r}") for r in range(r1, max(lr, r1) + 1) for col in letters]
        return _lookups.WholeRange(len(letters), values, r2 - r1 + 1, c2 - c1 + 1)

    return build


def _tokens(formula: str) -> list:
    try:
        return [t for t in Tokenizer(formula).items if t.type != Token.WSPACE]
    except Exception as exc:
        raise Unsupported(f"tokenize: {exc}") from exc


def _position(cell: str) -> tuple[int, int]:
    """(row, column) of an address such as "B7" or "$B$7"."""
    m = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d+)", cell)
    if m is None:
        raise ValueError(f"not a cell address: {cell}")
    return int(m.group(2)), column_index_from_string(m.group(1).upper())


def _compile(formula: str, own_sheet: str, names: dict[str, str] | None, cell: str | None) -> tuple[str, _Compiler]:
    c = _Compiler(_tokens(formula), own_sheet, names, _position(cell) if cell is not None else None)
    expr = c.scalar(c.expr())  # the formula's result is one value
    if c.peek() is not None:
        raise Unsupported(f"unexpected {c.peek().value!r}")
    return expr, c


def compile_formula(formula: str, own_sheet: str, names: dict[str, str] | None = None, cell: str | None = None) -> str:
    """Compile a formula to a Python expression for `evaluate`.

    `cell` is the formula's own address ("B7"); with it, a range where one value is expected is
    read by implicit intersection (see `_intersect`). Without it, ranges are left as they are.
    """
    return _compile(formula, own_sheet, names, cell)[0]


def compile_array_cell(formula: str, own_sheet: str, names: dict[str, str] | None, cell: str, ref: str) -> str:
    """Compile one cell of an array formula (`{=...}` entered over the range `ref`) for `evaluate`.

    Two kinds are computed:
    - `=TRANSPOSE(range)` or a plain `=range`: each cell of the array gets the matching element (the
      element at its row and column offset, swapped for TRANSPOSE). As in Excel, a one-row or
      one-column result is repeated across the array, and a cell past the end of the result is #N/A.
    - A formula that needs no array arithmetic, because it never gives a range where one value is
      expected (`{=SUM(A1:A9)}`): the same as the normal formula, repeated in every cell.
    Anything else (`{=SUM(A1:A9*B1:B9)}`, `{=SUM(IF(A1:A9>0, B1:B9))}`) works element by element on
    ranges, which the evaluator does not do: Unsupported("array formula").
    """
    tokens = _tokens(formula)
    src, transpose = None, False
    if len(tokens) == 1 and tokens[0].type == Token.OPERAND and tokens[0].subtype == Token.RANGE:
        src = tokens[0].value
    elif (
        len(tokens) == 3
        and tokens[0].type == Token.FUNC
        and tokens[0].value.upper().replace("_XLFN.", "") == "TRANSPOSE("
        and tokens[1].type == Token.OPERAND
        and tokens[1].subtype == Token.RANGE
        and tokens[2].type == Token.FUNC
        and tokens[2].subtype == Token.CLOSE
    ):
        src, transpose = tokens[1].value, True
    if src is not None:
        source = parse_reference(src, own_sheet, names)
        if source.kind == "external":
            return f"_ext({source.target!r})"
        if source.kind == "whole":
            raise Unsupported("array formula over a whole column or row")
        if not source.cells:
            raise Unsupported(f"reference {src}")
        sheet, c1, r1, c2, r2 = _cell_bounds(source.cells)
        rows, cols = r2 - r1 + 1, c2 - c1 + 1
        if transpose:
            rows, cols = cols, rows
        bounds = range_bounds(ref if ":" in ref else f"{ref}:{ref}")
        if bounds is None:
            raise Unsupported("array formula with an unreadable range")
        row, col = _position(cell)
        i, j = row - bounds[1], col - bounds[0]  # offset of this cell inside the array
        if rows == 1:
            i = 0  # a one-row result fills every row of the array
        if cols == 1:
            j = 0
        if i >= rows or j >= cols:
            return "_err('#N/A')"
        if transpose:
            i, j = j, i
        return f"_v({f'{sheet}!{_letter(c1 + j)}{r1 + i}'!r})"
    if "TRANSPOSE(" in formula.upper():
        raise Unsupported("array formula")
    expr, c = _compile(formula, own_sheet, names, None)
    if c.intersected:
        raise Unsupported("array formula")
    return expr


def parse_data_table(formula: str, own_sheet: str, names: dict[str, str] | None = None) -> dict | None:
    """A data-table cell written as `=TABLE(formula, input, value[, input, value])`, or None.

    Excel saves a data table (Data > What-If Analysis > Data Table) as one block, which openpyxl reads
    as a `DataTableFormula` (see `workbook.py`). LibreOffice, which converted the Enron `.xls` files,
    writes each cell of the table as its own `TABLE` formula with five arguments instead (its
    MULTIPLE.OPERATIONS): the cell holding the formula, then pairs of (input cell, value to put in it).
    The cell's value is that formula recalculated with each input cell replaced by its value.
    Returns {"formula": cell id, "inputs": [[input cell id, value cell id], ...]}.
    """
    tokens = _tokens(formula)
    if len(tokens) < 3 or tokens[0].type != Token.FUNC or tokens[0].value.upper() != "TABLE(":
        return None
    if tokens[-1].type != Token.FUNC or tokens[-1].subtype != Token.CLOSE:
        return None
    args: list[str] = []
    for k, tok in enumerate(tokens[1:-1]):
        if k % 2 == 1:
            if tok.type != Token.SEP or tok.value != ",":
                return None
            continue
        if tok.type != Token.OPERAND or tok.subtype != Token.RANGE:
            return None
        ref = parse_reference(tok.value, own_sheet, names)
        if len(ref.cells) != 1:
            return None
        args.append(ref.cells[0])
    if len(args) not in (3, 5):
        return None
    return {"formula": args[0], "inputs": [[args[k], args[k + 1]] for k in range(1, len(args), 2)]}


def _if(cond, then, otherwise=lambda: False):
    return then() if cond else otherwise()


def _iferror(value, fallback):
    try:
        return value()
    except (ExcelError, ZeroDivisionError, TypeError, ValueError):
        return fallback()


def _rank(x) -> tuple[int, Any]:
    """Excel orders values by type first: numbers < text < logicals. Blank compares as 0 or as ""."""
    if isinstance(x, bool):
        return (2, x)
    if isinstance(x, (int, float)):
        return (0, float(x))
    if isinstance(x, str):
        return (1, x.lower())  # text comparison ignores case
    raise ExcelError("#VALUE!")


def _cmp(a, op: str, b) -> bool:
    """Comparison with Excel's rules: a number never equals TRUE/FALSE, and "abc" = "ABC"."""
    ra, rb = _rank(a), _rank(b)
    return {"==": ra == rb, "!=": ra != rb, "<": ra < rb, ">": ra > rb, "<=": ra <= rb, ">=": ra >= rb}[op]


def _is_na(exc: ExcelError) -> bool:
    return str(exc).startswith("#N/A")


def _ifna(value, fallback):
    try:
        return value()
    except ExcelError as exc:
        if _is_na(exc):
            return fallback()
        raise


def _isna(value) -> bool:
    try:
        value()
    except ExcelError as exc:
        return _is_na(exc)
    return False


def _iserror(value) -> bool:
    try:
        value()
    except (ExcelError, ZeroDivisionError, TypeError, ValueError):
        return True
    return False


def _ext(target: str):
    raise ExcelError(f"#REF! (external link {target})")


def _err(code: str):
    raise ExcelError(code)


def evaluate(
    expr: str,
    lookup: Callable[[str], Any],
    raw: Callable[[str], Any] | None = None,
    extent: Extent | None = None,
) -> Any:
    """Evaluate a compiled formula. `lookup` gives a cell's value with blanks as 0; `raw` gives None for blanks.

    `extent` bounds whole-column and whole-row ranges; without it they are unsupported.
    """
    env = {
        "_v": lookup,
        "_r": raw or lookup,
        "_w": _whole(lookup, extent),
        "_wr": _whole(raw or lookup, extent),
        "_iserror": _iserror,
        "_cmp": _cmp,
        "_n": _n,
        "_f": lambda name, *a: FUNCTIONS[name](*a),
        "_if": _if,
        "_iferror": _iferror,
        "_ext": _ext,
        "_err": _err,
        "_rng": _lookups.Range,
        "_cat": _lookups._cat,
        "_choose": _lookups._choose,
        "_ifna": _ifna,
        "_isna": _isna,
    }
    try:
        # helpers go in globals so the lambdas built for IF/IFERROR can see them
        return eval(expr, {"__builtins__": {}, **env})  # noqa: S307 - expression is built from formula tokens only
    except ZeroDivisionError as exc:
        raise ExcelError("#DIV/0!") from exc


# Lookup, text, conditional, date and statistics functions. Imported last because they use the
# helpers above.
from tieout.parser import lookups as _lookups  # noqa: E402

FUNCTIONS.update(_lookups.FUNCTIONS)

from tieout.parser import bonds as _bonds  # noqa: E402

FUNCTIONS.update(_bonds.FUNCTIONS)
