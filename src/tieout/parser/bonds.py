"""Bond and day-count functions: YEARFRAC, the COUP* family, PRICE, YIELD, DURATION, MDURATION, and
the discount-security functions (DISC, PRICEDISC, YIELDDISC, INTRATE, RECEIVED, TBILL*, ACCRINTM).

A bond pays a coupon (`rate` x 100 / `frequency`) on fixed dates counted back from maturity, and its
price is the present value of those payments at the yield, minus the interest already earned since the
last coupon (accrued interest, which the buyer pays the seller separately). How days are counted
between dates is the "basis":

    0  US 30/360       every month has 30 days, a year 360 (the NASD rules for month ends)
    1  actual/actual   real days; a year is 365 or 366
    2  actual/360      real days over a 360-day year
    3  actual/365      real days over a 365-day year
    4  European 30/360 like 0, with simpler month-end rules

Formulas follow Excel's documentation. Where it is silent (the 30/360 days to the next coupon) they
follow LibreOffice, which is also what recalculated the Enron files whose saved values the real-file
test compares against. Every function is checked against Excel's documented example.
"""

from __future__ import annotations

import datetime as _dt
import math
from collections.abc import Callable
from typing import Any

from tieout.parser.evaluate import ExcelError, _num, _serial, _solve, _to_date


def _int(x) -> int:
    return int(math.floor(_num(x)))


def _basis(b) -> int:
    n = _int(b)
    if n < 0 or n > 4:
        raise ExcelError("#NUM!")
    return n


def _freq(f) -> int:
    n = _int(f)
    if n not in (1, 2, 4):
        raise ExcelError("#NUM!")
    return n


def _dates(settlement, maturity) -> tuple[_dt.date, _dt.date]:
    s, m = _to_date(math.floor(_num(settlement))), _to_date(math.floor(_num(maturity)))
    if s >= m:
        raise ExcelError("#NUM!")
    return s, m


def _is_leap(y: int) -> bool:
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)


def _month_end(y: int, m: int) -> int:
    return (_dt.date(y + (m == 12), m % 12 + 1, 1) - _dt.timedelta(days=1)).day


def _is_month_end(d: _dt.date) -> bool:
    return d.day == _month_end(d.year, d.month)


def _days_30_360(a: _dt.date, b: _dt.date, basis: int) -> int:
    """Days between two dates on a 30/360 basis: US (NASD, basis 0) or European (basis 4)."""
    d1, d2 = a.day, b.day
    if basis == 4:
        d1, d2 = min(d1, 30), min(d2, 30)
    else:
        feb_end = lambda d: d.month == 2 and _is_month_end(d)  # noqa: E731
        if feb_end(a) and feb_end(b):
            d2 = 30
        if feb_end(a):
            d1 = 30
        if d2 == 31 and d1 >= 30:
            d2 = 30
        if d1 == 31:
            d1 = 30
    return (b.year - a.year) * 360 + (b.month - a.month) * 30 + (d2 - d1)


def _days(a: _dt.date, b: _dt.date, basis: int) -> int:
    return _days_30_360(a, b, basis) if basis in (0, 4) else (b - a).days


def _yearfrac_dates(a: _dt.date, b: _dt.date, basis: int) -> float:
    if a > b:
        a, b = b, a
    if basis in (0, 4):
        return _days_30_360(a, b, basis) / 360
    days = (b - a).days
    if basis == 2:
        return days / 360
    if basis == 3:
        return days / 365
    # actual/actual (Excel's method): one year's length if the span fits in a year, else the average
    if a.year == b.year:
        return days / (366 if _is_leap(a.year) else 365)
    one_year_on = _dt.date(a.year + 1, a.month, min(a.day, _month_end(a.year + 1, a.month)))
    if b <= one_year_on:
        feb29 = (_is_leap(a.year) and a <= _dt.date(a.year, 2, 29)) or (
            _is_leap(b.year) and b >= _dt.date(b.year, 2, 29)
        )
        return days / (366 if feb29 else 365)
    years = range(a.year, b.year + 1)
    avg = sum(366 if _is_leap(y) else 365 for y in years) / len(years)
    return days / avg


def _yearfrac(start, end, basis=0):
    return _yearfrac_dates(_to_date(math.floor(_num(start))), _to_date(math.floor(_num(end))), _basis(basis))


# ---------------- coupon schedule ----------------


def _coupon_date(maturity: _dt.date, months_back: int) -> _dt.date:
    """A coupon date `months_back` months before maturity, keeping the maturity's day (or month end)."""
    m = maturity.month - 1 - months_back
    y, m = maturity.year + m // 12, m % 12 + 1
    last = _month_end(y, m)
    return _dt.date(y, m, last if _is_month_end(maturity) else min(maturity.day, last))


def _schedule(s: _dt.date, m: _dt.date, freq: int) -> tuple[_dt.date, _dt.date, int]:
    """(previous coupon date, next coupon date, coupons left) for settlement `s`."""
    step = 12 // freq
    k = 1
    while _coupon_date(m, k * step) > s:
        k += 1
    return _coupon_date(m, k * step), _coupon_date(m, (k - 1) * step), k


def _coupdays(s, m, freq, basis) -> float:
    """E: days in the coupon period holding the settlement date."""
    if basis == 1:
        pcd, ncd, _ = _schedule(s, m, freq)
        return float((ncd - pcd).days)
    return (365.0 if basis == 3 else 360.0) / freq


def _coupdaybs(s, m, freq, basis) -> float:
    """A: days from the previous coupon to settlement (interest already earned)."""
    pcd, _, _ = _schedule(s, m, freq)
    return float(_days(pcd, s, basis))


def _coupdaysnc(s, m, freq, basis) -> float:
    """DSC: days from settlement to the next coupon. On 30/360 bases, E - A (as LibreOffice does)."""
    if basis in (0, 4):
        return _coupdays(s, m, freq, basis) - _coupdaybs(s, m, freq, basis)
    _, ncd, _ = _schedule(s, m, freq)
    return float((ncd - s).days)


def _coup(kind: str) -> Callable[..., Any]:
    def fn(settlement, maturity, frequency, basis=0):
        s, m = _dates(settlement, maturity)
        f, b = _freq(frequency), _basis(basis)
        if kind == "days":
            return _coupdays(s, m, f, b)
        if kind == "daybs":
            return _coupdaybs(s, m, f, b)
        if kind == "daysnc":
            return _coupdaysnc(s, m, f, b)
        pcd, ncd, n = _schedule(s, m, f)
        return {"ncd": _serial(ncd), "pcd": _serial(pcd), "num": float(n)}[kind]

    return fn


# ---------------- coupon bonds ----------------


def _price_at(s, m, rate, yld, redemption, freq, basis) -> float:
    e, a, dsc = _coupdays(s, m, freq, basis), _coupdaybs(s, m, freq, basis), _coupdaysnc(s, m, freq, basis)
    n = _schedule(s, m, freq)[2]
    c = 100 * rate / freq
    if n == 1:
        return (redemption + c) / (1 + dsc / e * yld / freq) - c * a / e
    g = 1 + yld / freq
    pv = redemption / g ** (n - 1 + dsc / e)
    pv += sum(c / g ** (k - 1 + dsc / e) for k in range(1, n + 1))
    return pv - c * a / e


def _bond_args(settlement, maturity, rate, frequency, basis):
    s, m = _dates(settlement, maturity)
    r = _num(rate)
    if r < 0:
        raise ExcelError("#NUM!")
    return s, m, r, _freq(frequency), _basis(basis)


def _price(settlement, maturity, rate, yld, redemption, frequency, basis=0):
    s, m, r, f, b = _bond_args(settlement, maturity, rate, frequency, basis)
    y, red = _num(yld), _num(redemption)
    if y < 0 or red <= 0:
        raise ExcelError("#NUM!")
    return _price_at(s, m, r, y, red, f, b)


def _yield(settlement, maturity, rate, pr, redemption, frequency, basis=0):
    """The yield that makes PRICE equal `pr`, found numerically (Excel iterates too)."""
    s, m, r, f, b = _bond_args(settlement, maturity, rate, frequency, basis)
    p, red = _num(pr), _num(redemption)
    if p <= 0 or red <= 0:
        raise ExcelError("#NUM!")
    return _solve(lambda y: _price_at(s, m, r, y, red, f, b) - p, max(r, 0.05), lo=-0.99 * f, hi=10.0)


def _duration(settlement, maturity, coupon, yld, frequency, basis=0):
    """Macaulay duration in years: the cash-flow-weighted average time to payment, with payment times in
    coupon periods from settlement as in PRICE (which matches Excel's documented examples)."""
    s, m, r, f, b = _bond_args(settlement, maturity, coupon, frequency, basis)
    y = _num(yld)
    if y < 0:
        raise ExcelError("#NUM!")
    n = _schedule(s, m, f)[2]
    first = _coupdaysnc(s, m, f, b) / _coupdays(s, m, f, b)  # fraction of a period to the first coupon
    c, g = 100 * r / f, 1 + y / f
    times = [k - 1 + first for k in range(1, n + 1)]  # in coupon periods, as in PRICE
    flows = [c] * (n - 1) + [c + 100]
    pv = [cf / g**t for cf, t in zip(flows, times, strict=True)]
    return sum(t * v for t, v in zip(times, pv, strict=True)) / sum(pv) / f


def _mduration(settlement, maturity, coupon, yld, frequency, basis=0):
    """Modified duration: the % price change for a 1-point move in yield (Macaulay / (1 + yield/f))."""
    return _duration(settlement, maturity, coupon, yld, frequency, basis) / (1 + _num(yld) / _freq(frequency))


# ---------------- discount securities (no coupons) ----------------


def _span(settlement, maturity, basis) -> float:
    s, m = _dates(settlement, maturity)
    return _yearfrac_dates(s, m, _basis(basis))


def _positive(*xs) -> list[float]:
    vals = [_num(x) for x in xs]
    if any(v <= 0 for v in vals):
        raise ExcelError("#NUM!")
    return vals


def _disc(settlement, maturity, pr, redemption, basis=0):
    p, red = _positive(pr, redemption)
    return (red - p) / red / _span(settlement, maturity, basis)


def _pricedisc(settlement, maturity, discount, redemption, basis=0):
    d, red = _positive(discount, redemption)
    return red - d * red * _span(settlement, maturity, basis)


def _yielddisc(settlement, maturity, pr, redemption, basis=0):
    p, red = _positive(pr, redemption)
    return (red / p - 1) / _span(settlement, maturity, basis)


def _intrate(settlement, maturity, investment, redemption, basis=0):
    inv, red = _positive(investment, redemption)
    return (red - inv) / inv / _span(settlement, maturity, basis)


def _received(settlement, maturity, investment, discount, basis=0):
    inv, d = _positive(investment, discount)
    den = 1 - d * _span(settlement, maturity, basis)
    if den <= 0:
        raise ExcelError("#NUM!")
    return inv / den


def _tbill_days(settlement, maturity) -> int:
    s, m = _dates(settlement, maturity)
    dsm = (m - s).days
    if dsm > 365:  # Excel: more than one year after settlement
        raise ExcelError("#NUM!")
    return dsm


def _tbillprice(settlement, maturity, discount):
    (d,) = _positive(discount)
    price = 100 * (1 - d * _tbill_days(settlement, maturity) / 360)
    if price <= 0:
        raise ExcelError("#NUM!")
    return price


def _tbillyield(settlement, maturity, pr):
    (p,) = _positive(pr)
    return (100 - p) / p * 360 / _tbill_days(settlement, maturity)


def _tbilleq(settlement, maturity, discount):
    (d,) = _positive(discount)
    dsm = _tbill_days(settlement, maturity)
    if dsm <= 182:
        return 365 * d / (360 - d * dsm)
    # longer bills: Excel solves the semi-annual bond-equivalent quadratic
    p = 1 - d * dsm / 360
    a, b_, c = dsm / 730 - 0.25, dsm / 365, (p - 1) / p
    return (-b_ + math.sqrt(b_ * b_ - 4 * a * c)) / (2 * a) if a else -c / b_


def _accrintm(issue, settlement, rate, par=1000.0, basis=0):
    """Accrued interest of a security that pays interest at maturity: par x rate x years held."""
    r, p = _positive(rate, par)
    return p * r * _span(issue, settlement, basis)


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "YEARFRAC": _yearfrac,
    "COUPDAYS": _coup("days"),
    "COUPDAYBS": _coup("daybs"),
    "COUPDAYSNC": _coup("daysnc"),
    "COUPNCD": _coup("ncd"),
    "COUPPCD": _coup("pcd"),
    "COUPNUM": _coup("num"),
    "PRICE": _price,
    "YIELD": _yield,
    "DURATION": _duration,
    "MDURATION": _mduration,
    "DISC": _disc,
    "PRICEDISC": _pricedisc,
    "YIELDDISC": _yielddisc,
    "INTRATE": _intrate,
    "RECEIVED": _received,
    "TBILLPRICE": _tbillprice,
    "TBILLYIELD": _tbillyield,
    "TBILLEQ": _tbilleq,
    "ACCRINTM": _accrintm,
}
