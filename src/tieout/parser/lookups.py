"""Lookup, conditional, text, date and statistics functions for the evaluator.

These follow Excel's documentation. They are kept apart from `evaluate.py` so that file stays about
the formula compiler and the arithmetic/finance functions.

Ranges reach these functions as `Range` objects: a list of cell values in row order (so the
older functions, which flatten their arguments, work unchanged) that also knows its width, which
lookups need to find rows and columns.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from collections.abc import Callable
from typing import Any

from tieout.parser.evaluate import ExcelError, Unsupported, _flat, _num, _nums, _serial, _to_date


class Range(list):
    """Cell values of a rectangular range in row order, with its width.

    `bounds` is where the range sits, (sheet, first column, first row, last column, last row), for a
    range read from the sheet; None for an array computed by a formula. INDEX keeps it for the row or
    column it returns, so the result can be intersected like a written range.
    """

    def __init__(self, cols: int, values, bounds: tuple[str, int, int, int, int] | None = None) -> None:
        super().__init__(values)
        self.cols = max(1, int(cols))
        self.bounds = bounds

    @property
    def rows(self) -> int:
        return max(1, len(self) // self.cols)

    def at(self, r: int, c: int):
        return self[r * self.cols + c]

    def row(self, r: int) -> list:
        return list(self[r * self.cols : (r + 1) * self.cols])

    def col(self, c: int) -> list:
        return [self[r * self.cols + c] for r in range(self.rows)]


class WholeRange(Range):
    """A whole column or row (`B:B`, `3:3`) or a very large range, held only up to its last existing cell.

    Everything past that point is blank. `at`, `row` and `col` return blanks there, and `full_rows`
    and `full_cols` keep the size as written, for ROWS, COLUMNS, INDEX, VLOOKUP and COUNTBLANK.
    """

    def __init__(self, cols: int, values, full_rows: int, full_cols: int, bounds=None) -> None:
        super().__init__(cols, values, bounds)
        self.full_rows, self.full_cols = full_rows, full_cols

    @property
    def hidden_blanks(self) -> int:
        return self.full_rows * self.full_cols - len(self)

    def at(self, r: int, c: int):
        return self[r * self.cols + c] if r < self.rows and c < self.cols else None

    def row(self, r: int) -> list:
        return [self.at(r, c) for c in range(self.cols)]

    def col(self, c: int) -> list:
        return [self.at(r, c) for r in range(self.rows)]


def _shape(t: Range) -> tuple[int, int]:
    """Rows and columns as written in the formula (a whole column has 1,048,576 rows)."""
    if isinstance(t, WholeRange):
        return t.full_rows, t.full_cols
    return t.rows, t.cols


def _align(xs: list) -> list:
    """Whole ranges of the same written size held to different lengths (`SUMIF(A:A, x, Other!B:B)`)
    are padded with blanks to the same shape, so they line up cell by cell."""
    if not xs or not all(isinstance(x, WholeRange) for x in xs):
        return list(xs)
    if len({_shape(x) for x in xs}) != 1 or len({(x.rows, x.cols) for x in xs}) == 1:
        return list(xs)
    rows, cols = max(x.rows for x in xs), max(x.cols for x in xs)
    return [Range(cols, [x.at(r, c) for r in range(rows) for c in range(cols)]) for x in xs]


def _range(x) -> Range:
    if isinstance(x, Range):
        return x
    if isinstance(x, list):
        return Range(len(x), x)  # an unshaped list is read as one row
    return Range(1, [x])


def _out(v):
    """A blank cell returned by a lookup shows as 0, as in Excel."""
    return 0.0 if v is None else v


def _na():
    return ExcelError("#N/A")


# ---------------- text ----------------


def _text(x) -> str:
    """A value as Excel turns it into text: TRUE, 12 (not 12.0), up to 15 significant digits."""
    if isinstance(x, list):
        raise Unsupported("a range where text is expected")
    if x is None:
        return ""
    if isinstance(x, bool):
        return "TRUE" if x else "FALSE"
    if isinstance(x, (int, float)):
        if float(x).is_integer() and abs(x) < 1e15:
            return str(int(x))
        return f"{float(x):.15g}".upper()
    return str(x)


def _int_arg(x, low: int = 0) -> int:
    n = int(math.floor(_num(x)))
    if n < low:
        raise ExcelError("#VALUE!")
    return n


def _left(t, n=1):
    return _text(t)[: _int_arg(n)]


def _right(t, n=1):
    n = _int_arg(n)
    s = _text(t)
    return s[len(s) - n :] if n else ""


def _mid(t, start, n):
    s0, n = _int_arg(start, 1), _int_arg(n)
    return _text(t)[s0 - 1 : s0 - 1 + n]


def _find(sub, t, start=1, case=True):
    s0 = _int_arg(start, 1)
    text, needle = _text(t), _text(sub)
    if s0 > len(text) + 1:
        raise ExcelError("#VALUE!")
    if case:
        pos = text.find(needle, s0 - 1)
    else:
        m = _wild(needle).search(text, s0 - 1)
        pos = m.start() if m else -1
    if pos < 0:
        raise ExcelError("#VALUE!")
    return float(pos + 1)


def _wild(pattern: str, whole: bool = False) -> re.Pattern:
    """Excel wildcards: * any run, ? one character, ~ escapes the next character. Case-insensitive."""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "~" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        out.append(".*" if ch == "*" else "." if ch == "?" else re.escape(ch))
        i += 1
    body = "".join(out)
    return re.compile(f"^{body}$" if whole else body, re.IGNORECASE | re.DOTALL)


def _substitute(t, old, new, instance=None):
    s, o, n = _text(t), _text(old), _text(new)
    if not o:
        return s
    if instance is None:
        return s.replace(o, n)
    k = _int_arg(instance, 1)
    pos = -1
    for _ in range(k):
        pos = s.find(o, pos + 1)
        if pos < 0:
            return s
    return s[:pos] + n + s[pos + len(o) :]


def _value(t):
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return float(t)
    s = _text(t).strip().replace(",", "")
    pct = s.endswith("%")
    s = s[:-1] if pct else s
    if s.startswith("$"):
        s = s[1:]
    try:
        v = float(s)
    except ValueError:
        raise ExcelError("#VALUE!") from None
    return v / 100 if pct else v


def _cat(a, b) -> str:
    return _text(a) + _text(b)


# ---------------- lookups ----------------


def _key(x):
    """Lookup comparison key: same type ordering as Excel (numbers, then text, then logicals)."""
    if isinstance(x, bool):
        return (2, x)
    if isinstance(x, (int, float)):
        return (0, float(x))
    if isinstance(x, str):
        return (1, x.lower())
    return None  # blank cells never match


def _exact_index(x, values: list) -> int:
    if isinstance(x, str) and any(ch in x for ch in "*?~"):
        pat = _wild(x, whole=True)
        for i, v in enumerate(values):
            if isinstance(v, str) and pat.match(v):
                return i
        raise _na()
    k = _key(x if x is not None else 0.0)
    for i, v in enumerate(values):
        if _key(v) == k:
            return i
    raise _na()


def _approx_index(x, values: list, descending: bool = False) -> int:
    """Sorted-data match: the last value <= x (ascending) or the last value >= x (descending).

    Excel uses a binary search, which assumes sorted data. On sorted data this linear version gives
    the same answer; on unsorted data the two can differ, and the real-file check would show it.
    """
    k = _key(x if x is not None else 0.0)
    best = -1
    for i, v in enumerate(values):
        kv = _key(v)
        if kv is None or kv[0] != k[0]:
            continue
        if (kv <= k) if not descending else (kv >= k):
            best = i
        else:
            break
    if best < 0:
        raise _na()
    return best


def _truthy(x) -> bool:
    if x is None:
        return False
    if isinstance(x, str):
        raise ExcelError("#VALUE!")
    return bool(x)


def _vlookup(x, table, col, approx=True):
    t = _range(table)
    c = _int_arg(col, 1)
    if c > _shape(t)[1]:
        raise ExcelError("#REF!")
    first = t.col(0)
    i = _approx_index(x, first) if _truthy(approx) else _exact_index(x, first)
    return _out(t.at(i, c - 1))


def _hlookup(x, table, row, approx=True):
    t = _range(table)
    r = _int_arg(row, 1)
    if r > _shape(t)[0]:
        raise ExcelError("#REF!")
    first = t.row(0)
    i = _approx_index(x, first) if _truthy(approx) else _exact_index(x, first)
    return _out(t.at(r - 1, i))


def _vector(v) -> list:
    t = _range(v)
    if t.rows > 1 and t.cols > 1:
        raise _na()
    return list(t)


def _match(x, values, kind=1.0):
    vals, k = _vector(values), _num(kind)
    if k == 0:
        return float(_exact_index(x, vals) + 1)
    return float(_approx_index(x, vals, descending=k < 0) + 1)


def _index(table, row, col=None):
    t = _range(table)
    r = _int_arg(row)
    c = None if col is None else _int_arg(col)
    rows, cols = _shape(t)
    if c is None:
        if rows == 1:  # INDEX(one row, n) picks the nth column
            r, c = 1, r
        else:
            c = 1 if cols == 1 else 0
    if r > rows or c > cols:
        raise ExcelError("#REF!")
    if r == 0 and c == 0:
        return t
    b = t.bounds
    if r == 0:
        return Range(1, t.col(c - 1), b and (b[0], b[1] + c - 1, b[2], b[1] + c - 1, b[4]))
    if c == 0:
        return Range(t.cols, t.row(r - 1), b and (b[0], b[1], b[2] + r - 1, b[3], b[2] + r - 1))
    return _out(t.at(r - 1, c - 1))


def _transpose(x):
    """TRANSPOSE: rows become columns. The result is a computed array (it has no place on the sheet)."""
    t = _range(x)
    return Range(t.rows, [t.at(i, j) for j in range(t.cols) for i in range(t.rows)])


def _lookup(x, looked, result=None):
    vals = _vector(looked)
    i = _approx_index(x, vals)
    out = vals if result is None else _vector(result)
    if i >= len(out):
        raise _na()
    return _out(out[i])


def _choose(i, *options):
    n = _int_arg(i, 1)
    if n > len(options):
        raise ExcelError("#VALUE!")
    return _out(options[n - 1]())


# ---------------- conditional sums and counts ----------------


_CRIT = re.compile(r"^(<=|>=|<>|=|<|>)?(.*)$", re.DOTALL)


def _criterion(c) -> Callable[[Any], bool]:
    """A SUMIF/COUNTIF criterion such as 5, ">=5", "<>x", "app*" as a test on one cell value."""
    if not isinstance(c, str):
        if c is None:
            c = 0.0
        k = _key(c)
        return lambda v: not isinstance(v, ExcelError) and _key(v) == k
    op, rest = _CRIT.match(c).groups()
    op = op or "="
    try:
        target: Any = float(rest.replace(",", "")) if rest.strip() else None
    except ValueError:
        target = rest
    if target is None:  # "=" or "<>" with nothing after: blank tests
        if op == "=":
            return lambda v: v is None or v == ""
        if op == "<>":
            return lambda v: not (v is None or v == "")
        return lambda v: False
    if isinstance(target, float):

        def num_test(v) -> bool:
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                return op == "<>"
            v = float(v)
            return {
                "=": v == target,
                "<>": v != target,
                "<": v < target,
                ">": v > target,
                "<=": v <= target,
                ">=": v >= target,
            }[op]

        return num_test
    if op in ("=", "<>"):
        pat = _wild(target, whole=True)

        def text_eq(v) -> bool:
            hit = isinstance(v, str) and bool(pat.match(v))
            return hit if op == "=" else not hit

        return text_eq
    tk = target.lower()

    def text_cmp(v) -> bool:
        if not isinstance(v, str):
            return False
        a = v.lower()
        return {"<": a < tk, ">": a > tk, "<=": a <= tk, ">=": a >= tk}[op]

    return text_cmp


def _same_shape(base: list, other: list) -> list:
    if len(other) != len(base):
        # Excel resizes a mismatched sum range from its top-left cell; we do not know the cells beyond it
        raise Unsupported("criteria ranges of different sizes")
    return other


def _mask(pairs) -> list[bool]:
    if len(pairs) % 2:
        raise ExcelError("#VALUE!")
    ranges = [_flat([pairs[i]], keep_errors=True) for i in range(0, len(pairs), 2)]
    tests = [_criterion(pairs[i]) for i in range(1, len(pairs), 2)]
    n = len(ranges[0])
    for r in ranges[1:]:
        if len(r) != n:
            raise ExcelError("#VALUE!")
    return [all(t(r[i]) for r, t in zip(ranges, tests, strict=True)) for i in range(n)]


def _numeric(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _raise_error(v):
    """An error cell that a criterion picked is passed on, as in Excel; one that is not picked is ignored."""
    if isinstance(v, ExcelError):
        raise v
    return v


def _summed(v) -> float:
    return _numeric(_raise_error(v)) or 0.0


def _sumif(rng, crit, sum_rng=None):
    if sum_rng is not None:
        rng, sum_rng = _align([rng, sum_rng])
    cells = _flat([rng], keep_errors=True)
    sums = cells if sum_rng is None else _same_shape(cells, _flat([sum_rng], keep_errors=True))
    test = _criterion(crit)
    return sum(_summed(s) for c, s in zip(cells, sums, strict=True) if test(c))


def _countif(rng, crit):
    test = _criterion(crit)
    hidden = rng.hidden_blanks if isinstance(rng, WholeRange) and test(None) else 0  # blanks past the last cell
    return float(sum(1 for c in _flat([rng], keep_errors=True) if test(c)) + hidden)


def _averageif(rng, crit, avg_rng=None):
    if avg_rng is not None:
        rng, avg_rng = _align([rng, avg_rng])
    cells = _flat([rng], keep_errors=True)
    vals = cells if avg_rng is None else _same_shape(cells, _flat([avg_rng], keep_errors=True))
    test = _criterion(crit)
    picked = [_numeric(_raise_error(v)) for c, v in zip(cells, vals, strict=True) if test(c)]
    picked = [v for v in picked if v is not None]
    if not picked:
        raise ExcelError("#DIV/0!")
    return sum(picked) / len(picked)


def _aligned_pairs(pairs: tuple, extra: list) -> tuple[list, list]:
    """`extra` ranges and the criteria ranges in (range, criterion) pairs, padded to one shape."""
    ranges = _align(extra + [pairs[i] for i in range(0, len(pairs), 2)])
    out = list(pairs)
    out[0::2] = ranges[len(extra) :]
    return ranges[: len(extra)], out


def _sumifs(sum_rng, *pairs):
    (sum_rng,), pairs = _aligned_pairs(pairs, [sum_rng])
    vals = _flat([sum_rng], keep_errors=True)
    mask = _mask(pairs)
    if len(mask) != len(vals):
        raise ExcelError("#VALUE!")
    return sum(_summed(v) for v, m in zip(vals, mask, strict=True) if m)


def _countifs(*pairs):
    ranges = list(pairs[0::2])
    hidden = 0
    if ranges and all(isinstance(r, WholeRange) for r in ranges) and len({_shape(r) for r in ranges}) == 1:
        # rows past the last filled cell of every range are blank in all of them: they count when every
        # criterion accepts a blank, as in COUNTIF
        if all(_criterion(c)(None) for c in pairs[1::2]):
            rows, cols = _shape(ranges[0])
            hidden = rows * cols
    _, pairs = _aligned_pairs(pairs, [])
    mask = _mask(pairs)
    return float(sum(mask) + (hidden - len(mask) if hidden else 0))


def _sumproduct(*arrays):
    lists = [_flat([a]) for a in _align(list(arrays))]
    n = len(lists[0])
    if any(len(x) != n for x in lists):
        raise ExcelError("#VALUE!")
    return sum(math.prod(_numeric(x[i]) or 0.0 for x in lists) for i in range(n))


# ---------------- statistics ----------------


def _median(*args):
    v = sorted(_nums(args))
    if not v:
        raise ExcelError("#NUM!")
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def _percentile(values, p):
    v, k = sorted(_nums([values])), _num(p)
    if not v or k < 0 or k > 1:
        raise ExcelError("#NUM!")
    pos = k * (len(v) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (pos - lo) * (v[hi] - v[lo])


def _quartile(values, q):
    q = int(math.floor(_num(q)))
    if q < 0 or q > 4:
        raise ExcelError("#NUM!")
    return _percentile(values, q / 4)


def _large(values, k, smallest=False):
    v = sorted(_nums([values]), reverse=not smallest)
    n = int(math.ceil(_num(k)))
    if n < 1 or n > len(v):
        raise ExcelError("#NUM!")
    return v[n - 1]


def _stdev(*args, population=False):
    v = _nums(args)
    n = len(v) - (0 if population else 1)
    if n <= 0:
        raise ExcelError("#DIV/0!")
    mean = sum(v) / len(v)
    return math.sqrt(sum((x - mean) ** 2 for x in v) / n)


def _var(*args, population=False):
    return _stdev(*args, population=population) ** 2


# ---------------- dates ----------------


def _serial_int(x) -> int:
    n = int(math.floor(_num(x)))
    if n < 0:
        raise ExcelError("#NUM!")
    return n


_WEEKDAY_START = {1: 6, 2: 0, 11: 0, 12: 1, 13: 2, 14: 3, 15: 4, 16: 5, 17: 6}  # Monday = 0


def _weekday(x, kind=1.0):
    """Excel WEEKDAY. Serial 1 counts as a Sunday, as in Excel (its fake 1900-02-29 keeps this consistent)."""
    n, k = _serial_int(x), int(_num(kind))
    monday0 = (n + 5) % 7  # Monday = 0 ... Sunday = 6
    if k == 3:
        return float(monday0)
    if k not in _WEEKDAY_START:
        raise ExcelError("#NUM!")
    return float((monday0 - _WEEKDAY_START[k]) % 7 + 1)


def _add_months(x, months) -> _dt.date:
    d = _to_date(x)
    m = d.month - 1 + int(_num(months))  # Excel truncates the month count
    y, m = d.year + m // 12, m % 12 + 1
    if y < 1900 or y > 9999:
        raise ExcelError("#NUM!")
    last = (_dt.date(y + (m == 12), m % 12 + 1, 1) - _dt.timedelta(days=1)).day
    return _dt.date(y, m, min(d.day, last))


def _edate(x, months):
    return _serial(_add_months(x, math.trunc(_num(months))))


def _eomonth(x, months):
    d = _add_months(x, math.trunc(_num(months)))
    nxt = _dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return _serial(nxt - _dt.timedelta(days=1))


def _holidays(h) -> set[int]:
    return {int(math.floor(_num(v))) for v in _flat([h]) if v is not None} if h is not None else set()


def _is_workday(n: int, holidays: set[int]) -> bool:
    return (n + 5) % 7 < 5 and n not in holidays  # Monday..Friday


def _workday(start, days, holidays=None):
    n, k, hol = _serial_int(start), int(math.trunc(_num(days))), _holidays(holidays)
    if n < 61:
        raise Unsupported("date arithmetic before 1900-03-01")
    step = 1 if k >= 0 else -1
    while k:
        n += step
        if _is_workday(n, hol):
            k -= step
    return float(n)


def _networkdays(start, end, holidays=None):
    a, b, hol = _serial_int(start), _serial_int(end), _holidays(holidays)
    sign = 1.0
    if b < a:
        a, b, sign = b, a, -1.0
    if b - a > 200_000:
        raise Unsupported("date span too long")
    return sign * sum(1 for n in range(a, b + 1) if _is_workday(n, hol))


def _raise_na():
    raise _na()


FUNCTIONS: dict[str, Callable[..., Any]] = {
    # text
    "LEN": lambda t: float(len(_text(t))),
    "LEFT": _left,
    "RIGHT": _right,
    "MID": _mid,
    "FIND": lambda s, t, n=1: _find(s, t, n, case=True),
    "SEARCH": lambda s, t, n=1: _find(s, t, n, case=False),
    "UPPER": lambda t: _text(t).upper(),
    "LOWER": lambda t: _text(t).lower(),
    "PROPER": lambda t: re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), _text(t)),
    "TRIM": lambda t: re.sub(" +", " ", _text(t)).strip(" "),
    "CONCATENATE": lambda *a: "".join(_text(x) for x in a),
    "SUBSTITUTE": _substitute,
    "REPT": lambda t, n: _text(t) * _int_arg(n),
    "EXACT": lambda a, b: _text(a) == _text(b),
    "VALUE": _value,
    "T": lambda x: x if isinstance(x, str) else "",
    "N": lambda x: _numeric(x) if _numeric(x) is not None else float(x is True),
    # lookups
    "VLOOKUP": _vlookup,
    "HLOOKUP": _hlookup,
    "MATCH": _match,
    "INDEX": _index,
    "LOOKUP": _lookup,
    "TRANSPOSE": _transpose,
    "ROWS": lambda r: float(_shape(_range(r))[0]),
    "COLUMNS": lambda r: float(_shape(_range(r))[1]),
    # conditional
    "SUMIF": _sumif,
    "SUMIFS": _sumifs,
    "COUNTIF": _countif,
    "COUNTIFS": _countifs,
    "AVERAGEIF": _averageif,
    "COUNTBLANK": lambda r: float(
        sum(1 for v in _flat([r], keep_errors=True) if v is None or v == "")
        + (r.hidden_blanks if isinstance(r, WholeRange) else 0)
    ),
    "SUMPRODUCT": _sumproduct,
    # statistics
    "MEDIAN": _median,
    "PERCENTILE": _percentile,
    "PERCENTILE.INC": _percentile,
    "QUARTILE": _quartile,
    "QUARTILE.INC": _quartile,
    "LARGE": _large,
    "SMALL": lambda v, k: _large(v, k, smallest=True),
    "STDEV": _stdev,
    "STDEV.S": _stdev,
    "STDEVP": lambda *a: _stdev(*a, population=True),
    "STDEV.P": lambda *a: _stdev(*a, population=True),
    "VAR": _var,
    "VAR.S": _var,
    "VARP": lambda *a: _var(*a, population=True),
    "VAR.P": lambda *a: _var(*a, population=True),
    # dates
    "WEEKDAY": _weekday,
    "EDATE": _edate,
    "EOMONTH": _eomonth,
    "WORKDAY": _workday,
    "NETWORKDAYS": _networkdays,
    # errors
    "NA": _raise_na,
}
