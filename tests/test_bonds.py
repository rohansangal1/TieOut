"""Bond and day-count functions, checked against Excel's documented examples and basic bond facts."""

import datetime as dt

import pytest

from tieout.parser.evaluate import ExcelError, compile_formula, evaluate


def d(y: int, m: int, day: int) -> int:
    """Excel serial number of a date."""
    return (dt.date(y, m, day) - dt.date(1899, 12, 30)).days


def ev(formula: str):
    return evaluate(compile_formula(formula, "S"), lambda r: 0.0, lambda r: None)


# Each row is the example from the function's page in Excel's documentation.
EXCEL_EXAMPLES = [
    (f"=PRICE({d(2008, 2, 15)},{d(2017, 11, 15)},0.0575,0.065,100,2,0)", 94.63436162),
    (f"=YIELD({d(2008, 2, 15)},{d(2016, 11, 15)},0.0575,95.04287,100,2,0)", 0.065),
    (f"=DURATION({d(2018, 7, 1)},{d(2048, 1, 1)},0.08,0.09,2,1)", 10.9191453),
    (f"=MDURATION({d(2008, 1, 1)},{d(2016, 1, 1)},0.08,0.09,2,1)", 5.73567),
    (f"=COUPDAYBS({d(2011, 1, 25)},{d(2011, 11, 15)},2,1)", 71),
    (f"=COUPDAYS({d(2011, 1, 25)},{d(2011, 11, 15)},2,1)", 181),
    (f"=COUPDAYSNC({d(2011, 1, 25)},{d(2011, 11, 15)},2,1)", 110),
    (f"=COUPNCD({d(2011, 1, 25)},{d(2011, 11, 15)},2,1)", d(2011, 5, 15)),
    (f"=COUPPCD({d(2011, 1, 25)},{d(2011, 11, 15)},2,1)", d(2010, 11, 15)),
    (f"=COUPNUM({d(2007, 1, 25)},{d(2008, 11, 15)},2,1)", 4),
    (f"=YEARFRAC({d(2012, 1, 1)},{d(2012, 7, 30)})", 0.58055556),
    (f"=YEARFRAC({d(2012, 1, 1)},{d(2012, 7, 30)},1)", 0.57650273),
    (f"=YEARFRAC({d(2012, 1, 1)},{d(2012, 7, 30)},3)", 0.57808219),
    (f"=PRICEDISC({d(2008, 2, 16)},{d(2008, 3, 1)},0.0525,100,2)", 99.79583),
    (f"=DISC({d(2018, 1, 25)},{d(2018, 6, 15)},97.975,100,1)", 0.052420213),
    (f"=YIELDDISC({d(2008, 2, 16)},{d(2008, 3, 1)},99.795,100,2)", 0.052823),
    (f"=INTRATE({d(2008, 2, 15)},{d(2008, 5, 15)},1000000,1014420,2)", 0.05768),
    (f"=RECEIVED({d(2008, 2, 15)},{d(2008, 5, 15)},1000000,0.0575,2)", 1014584.654),
    (f"=TBILLPRICE({d(2008, 3, 31)},{d(2008, 6, 1)},0.09)", 98.45),
    (f"=TBILLYIELD({d(2008, 3, 31)},{d(2008, 6, 1)},98.45)", 0.091417),
    (f"=TBILLEQ({d(2008, 3, 31)},{d(2008, 6, 1)},0.0914)", 0.094151),
    (f"=ACCRINTM({d(2008, 4, 1)},{d(2008, 6, 15)},0.1,1000,3)", 20.54794521),
]


@pytest.mark.parametrize("formula, expected", EXCEL_EXAMPLES)
def test_excel_documentation_examples(formula, expected):
    assert ev(formula) == pytest.approx(expected, rel=1e-6, abs=1e-6)


@pytest.mark.parametrize("basis", [0, 1, 4])
def test_par_bond_on_a_coupon_date_is_worth_100(basis):
    # yield equal to the coupon rate, bought on a coupon date: price is exactly par
    assert ev(f"=PRICE({d(2020, 6, 15)},{d(2030, 6, 15)},0.05,0.05,100,2,{basis})") == pytest.approx(100.0)


@pytest.mark.parametrize("basis", [2, 3])
def test_actual_360_and_365_are_slightly_off_par_as_in_excel(basis):
    # Excel's formula counts real days to the next coupon (183 here) but fixes the period at 360/2 or
    # 365/2 days, so even a par bond on a coupon date is not exactly 100. We match Excel, quirk included.
    p = ev(f"=PRICE({d(2020, 6, 15)},{d(2030, 6, 15)},0.05,0.05,100,2,{basis})")
    assert 99.9 < p < 100.0


@pytest.mark.parametrize("basis", [0, 1, 2, 3, 4])
@pytest.mark.parametrize("freq", [1, 2, 4])
def test_yield_inverts_price(basis, freq):
    args = f"{d(2021, 3, 10)},{d(2033, 9, 30)},0.045"
    price = ev(f"=PRICE({args},0.061,100,{freq},{basis})")
    assert price < 100  # yield above the coupon: the bond trades below par
    assert ev(f"=YIELD({args},{price},100,{freq},{basis})") == pytest.approx(0.061, abs=1e-9)


def test_last_coupon_period_uses_the_simple_formula():
    # one coupon left: Excel prices it with simple, not compound, discounting
    s, m = d(2024, 3, 1), d(2024, 6, 15)
    p = ev(f"=PRICE({s},{m},0.06,0.07,100,2,1)")
    dsc, e, a = ev(f"=COUPDAYSNC({s},{m},2,1)"), ev(f"=COUPDAYS({s},{m},2,1)"), ev(f"=COUPDAYBS({s},{m},2,1)")
    assert p == pytest.approx((100 + 3) / (1 + dsc / e * 0.07 / 2) - 3 * a / e)
    assert ev(f"=YIELD({s},{m},0.06,{p},100,2,1)") == pytest.approx(0.07, abs=1e-9)


def test_month_end_maturities_keep_month_end_coupons():
    # a bond maturing on 2030-08-31 pays on the last day of February and August
    assert ev(f"=COUPPCD({d(2024, 3, 15)},{d(2030, 8, 31)},2,1)") == d(2024, 2, 29)
    assert ev(f"=COUPNCD({d(2024, 3, 15)},{d(2030, 8, 31)},2,1)") == d(2024, 8, 31)


def test_30_360_month_end_rules():
    assert ev(f"=YEARFRAC({d(2023, 1, 31)},{d(2023, 3, 31)},0)") == pytest.approx(60 / 360)
    assert ev(f"=YEARFRAC({d(2023, 2, 28)},{d(2023, 3, 31)},0)") == pytest.approx(30 / 360)  # Feb end counts as 30
    assert ev(f"=YEARFRAC({d(2023, 2, 28)},{d(2023, 3, 31)},4)") == pytest.approx(32 / 360)  # European: no Feb rule
    assert ev(f"=YEARFRAC({d(2012, 7, 30)},{d(2012, 1, 1)},0)") == pytest.approx(0.58055556)  # order does not matter


def test_actual_actual_over_several_years_averages_year_lengths():
    days = d(2016, 6, 30) - d(2013, 1, 1)
    assert ev(f"=YEARFRAC({d(2013, 1, 1)},{d(2016, 6, 30)},1)") == pytest.approx(days / ((365 * 3 + 366) / 4))


def test_duration_facts():
    s, m = d(2020, 1, 15), d(2030, 1, 15)
    zero = ev(f"=DURATION({s},{m},0,0.05,2,1)")
    assert zero == pytest.approx(10.0)  # a zero-coupon bond's duration is its maturity
    assert ev(f"=DURATION({s},{m},0.08,0.05,2,1)") < zero  # coupons pull the average payment earlier
    mac, mod = ev(f"=DURATION({s},{m},0.08,0.05,2,1)"), ev(f"=MDURATION({s},{m},0.08,0.05,2,1)")
    assert mod == pytest.approx(mac / 1.025)


@pytest.mark.parametrize(
    "formula",
    [
        f"=PRICE({d(2020, 1, 1)},{d(2019, 1, 1)},0.05,0.05,100,2)",  # settlement after maturity
        f"=PRICE({d(2019, 1, 1)},{d(2020, 1, 1)},0.05,0.05,100,3)",  # frequency must be 1, 2 or 4
        f"=PRICE({d(2019, 1, 1)},{d(2020, 1, 1)},0.05,0.05,100,2,5)",  # basis 0 to 4
        f"=PRICE({d(2019, 1, 1)},{d(2020, 1, 1)},-0.05,0.05,100,2)",  # negative coupon
        f"=YIELD({d(2019, 1, 1)},{d(2020, 1, 1)},0.05,0,100,2)",  # price must be positive
        f"=TBILLPRICE({d(2019, 1, 1)},{d(2020, 3, 1)},0.05)",  # more than a year
        f"=DISC({d(2019, 1, 1)},{d(2020, 1, 1)},-1,100)",
    ],
)
def test_invalid_arguments_are_num_errors(formula):
    with pytest.raises(ExcelError, match="#NUM!"):
        ev(formula)


def test_bond_functions_read_dates_from_cells():
    cells = {"S!A1": float(d(2008, 2, 15)), "S!A2": float(d(2017, 11, 15))}
    v = evaluate(compile_formula("=PRICE(A1,A2,5.75%,6.5%,100,2)", "S"), lambda r: cells.get(r, 0.0), cells.get)
    assert v == pytest.approx(94.63436162)
