"""Lookup, text, conditional, date and statistics functions, checked against Excel's documented results."""

import pytest

from tieout.parser.evaluate import ExcelError, Unsupported, compile_formula, evaluate

# A small table like the ones in Excel's help pages:
#      A          B      C
# 1  Apples     0.69    40
# 2  Bananas    0.34    38
# 3  Lemons     0.55    15
# 4  Oranges    0.25    25
# 5  Pears      0.59    40
TABLE = {
    "S!A1": "Apples",
    "S!B1": 0.69,
    "S!C1": 40.0,
    "S!A2": "Bananas",
    "S!B2": 0.34,
    "S!C2": 38.0,
    "S!A3": "Lemons",
    "S!B3": 0.55,
    "S!C3": 15.0,
    "S!A4": "Oranges",
    "S!B4": 0.25,
    "S!C4": 25.0,
    "S!A5": "Pears",
    "S!B5": 0.59,
    "S!C5": 40.0,
    "S!E1": 1.0,
    "S!E2": 2.0,
    "S!E3": 3.0,
    "S!E4": 4.0,  # sorted numbers for approximate matches
    "S!H1": "Q1",
    "S!I1": "Q2",
    "S!H2": 10.0,
    "S!I2": 20.0,  # a sideways table for HLOOKUP
    "S!F1": "one",
    "S!F2": "two",
    "S!F3": "three",
    "S!F4": "four",
}


def ev(formula: str, cells: dict | None = None):
    cells = TABLE if cells is None else cells
    return evaluate(compile_formula(formula, "S"), lambda r: cells.get(r, 0.0), lambda r: cells.get(r))


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('=VLOOKUP("Lemons",A1:C5,2,FALSE)', 0.55),
        ('=VLOOKUP("lemons",A1:C5,3,0)', 15.0),  # text matching ignores case
        ('=VLOOKUP("Ban*",A1:C5,2,FALSE)', 0.34),  # wildcard
        ("=VLOOKUP(2.5,E1:F4,2,TRUE)", "two"),  # approximate: largest value <= 2.5
        ("=VLOOKUP(9,E1:F4,2)", "four"),  # approximate is the default
        ('=HLOOKUP("q2",H1:I2,2,FALSE)', 20.0),
        ('=MATCH("Oranges",A1:A5,0)', 4.0),
        ("=MATCH(3.7,E1:E4)", 3.0),
        ("=INDEX(A1:C5,2,3)", 38.0),
        ('=INDEX(B1:B5,MATCH("Pears",A1:A5,0))', 0.59),
        ("=INDEX(E1:E4,3)", 3.0),
        ("=SUM(INDEX(A1:C5,0,3))", 158.0),  # column 0 means the whole column
        ("=LOOKUP(3.2,E1:E4,F1:F4)", "three"),
        ("=CHOOSE(2,E1,E2,E3)", 2.0),
        ("=CHOOSE(1,5,1/0)", 5.0),  # options not chosen are never evaluated
        ("=ROWS(A1:C5)*10+COLUMNS(A1:C5)", 53.0),
    ],
)
def test_lookups(formula, expected):
    assert ev(formula) == pytest.approx(expected) if isinstance(expected, float) else ev(formula) == expected


def test_lookup_misses_are_na_and_catchable():
    with pytest.raises(ExcelError, match="#N/A"):
        ev('=VLOOKUP("Kiwi",A1:C5,2,FALSE)')
    with pytest.raises(ExcelError, match="#N/A"):
        ev("=MATCH(0.5,E1:E4)")  # smaller than every value
    with pytest.raises(ExcelError, match="#REF!"):
        ev('=VLOOKUP("Lemons",A1:C5,4,FALSE)')
    assert ev('=IFERROR(VLOOKUP("Kiwi",A1:C5,2,FALSE),0)') == 0.0
    assert ev('=_xlfn.IFNA(MATCH("Kiwi",A1:A5,0),-1)') == -1.0  # files store IFNA with an _xlfn. prefix
    assert ev('=ISNA(MATCH("Kiwi",A1:A5,0))') is True
    with pytest.raises(ExcelError, match="#DIV/0!"):
        ev("=IFNA(1/0,0)")  # IFNA catches only #N/A


def test_lookup_of_a_blank_cell_is_zero():
    assert ev("=VLOOKUP(1,E1:G4,3,FALSE)") == 0.0


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('=SUMIF(C1:C5,">30")', 118.0),
        ('=SUMIF(A1:A5,"<>Lemons",C1:C5)', 143.0),
        ('=SUMIF(A1:A5,"*an*",C1:C5)', 63.0),  # Bananas and Oranges
        ("=SUMIF(C1:C5,40,B1:B5)", 1.28),
        ("=COUNTIF(C1:C5,40)", 2.0),
        ('=COUNTIF(C1:C5,"40")', 2.0),  # "40" as text still matches the number 40
        ('=COUNTIF(A1:A5,"?ears")', 1.0),
        ('=AVERAGEIF(C1:C5,"<40")', 26.0),
        ('=SUMIFS(C1:C5,C1:C5,">20",B1:B5,"<0.6")', 103.0),
        ('=COUNTIFS(C1:C5,">=25",A1:A5,"<M")', 2.0),  # Apples, Bananas
        ("=SUMPRODUCT(B1:B5,C1:C5)", 0.69 * 40 + 0.34 * 38 + 0.55 * 15 + 0.25 * 25 + 0.59 * 40),
        ("=COUNTBLANK(A1:A7)", 2.0),
    ],
)
def test_conditional_functions(formula, expected):
    assert ev(formula) == pytest.approx(expected)


def test_sumproduct_with_array_arithmetic_is_left_unsupported():
    # (C1:C5>20)*B1:B5 needs element-by-element arrays, which the evaluator does not do; better to
    # say "unsupported" than to compute a wrong number
    with pytest.raises(Unsupported):
        compile_formula("=SUMPRODUCT((C1:C5>20)*B1:B5)", "S")


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('=LEN("Phoenix, AZ")', 11.0),
        ('=LEFT("Sale Price",4)', "Sale"),
        ('=LEFT("Sweden")', "S"),
        ('=RIGHT("Sale Price",5)', "Price"),
        ('=MID("Fluid Flow",7,20)', "Flow"),
        ('=FIND("M","Miriam McGovern")', 1.0),
        ('=FIND("M","Miriam McGovern",3)', 8.0),
        ('=SEARCH("e","Statements",6)', 7.0),
        ('=SEARCH("margin","Profit Margin")', 8.0),  # case-insensitive
        ('=UPPER("total")', "TOTAL"),
        ('=PROPER("this is a TITLE")', "This Is A Title"),
        ('=TRIM("  First Quarter   Earnings ")', "First Quarter Earnings"),
        ('=CONCATENATE("Q",3," ",2026)', "Q3 2026"),
        ('=A1&" cost "&B1', "Apples cost 0.69"),
        ('="Total: "&C1*2', "Total: 80"),  # 80, not 80.0, as in Excel
        ('=SUBSTITUTE("Quarter 1, 2008","1","2",1)', "Quarter 2, 2008"),
        ('=SUBSTITUTE("Sales Data","Sales","Cost")', "Cost Data"),
        ('=VALUE("$1,000")', 1000.0),
        ('=VALUE("12%")', 0.12),
        ('=EXACT("Word","word")', False),
        ('=REPT("-",3)', "---"),
        ("=LEN(TRUE)", 4.0),
    ],
)
def test_text_functions(formula, expected):
    assert ev(formula) == expected


def test_text_errors():
    with pytest.raises(ExcelError, match="#VALUE!"):
        ev('=FIND("z","abc")')
    with pytest.raises(ExcelError, match="#VALUE!"):
        ev('=VALUE("abc")')


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=WEEKDAY(39506)", 5.0),  # 2008-02-14, a Thursday (Excel's own example)
        ("=WEEKDAY(39506,2)", 4.0),
        ("=WEEKDAY(39506,3)", 3.0),
        ("=WEEKDAY(46343)", 3.0),  # 2026-11-17, a Tuesday
        ("=EDATE(40558,1)", 40589.0),  # 2011-01-15 -> 2011-02-15 (Excel's example)
        ("=EDATE(40558,-1)", 40527.0),
        ("=EDATE(45688,1)", 45716.0),  # 2025-01-31 -> 2025-02-28: clamped to the month end
        ("=EOMONTH(40544,1)", 40602.0),  # 2011-01-01 -> 2011-02-28 (Excel's example)
        ("=EOMONTH(40544,-3)", 40482.0),  # -> 2010-10-31
        ("=WORKDAY(39722,151)", 39933.0),  # 2008-10-01 plus 151 working days: 2009-04-30 (Excel's example)
        ("=WORKDAY(39722,151,E1:E2)", 39933.0),  # holidays far in the past change nothing
        ("=NETWORKDAYS(41183,41334)", 110.0),  # 2012-10-01 to 2013-03-01 (Excel's example)
        ("=NETWORKDAYS(41183,41334,41235)", 109.0),  # minus Thanksgiving 2012
        ("=NETWORKDAYS(41334,41183)", -110.0),
        ("=NETWORKDAYS(39722,39722)", 1.0),
    ],
)
def test_date_functions(formula, expected):
    assert ev(formula) == expected


def test_workday_skips_holidays():
    cells = {"S!A1": 39762.0}  # Monday 2008-11-10 is a holiday
    assert ev("=WORKDAY(39759,1,A1)", cells) == 39763.0  # Friday 2008-11-07 plus one working day: Tuesday
    assert ev("=WORKDAY(39763,-1,A1)", cells) == 39759.0  # and back again


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=MEDIAN(1,2,3,4,5)", 3.0),
        ("=MEDIAN(1,2,3,4,5,6)", 3.5),
        ("=PERCENTILE(E1:E4,0.3)", 1.9),
        ("=_xlfn.PERCENTILE.INC(E1:E4,0.3)", 1.9),
        ("=QUARTILE(E1:E4,1)", 1.75),
        ("=LARGE(C1:C5,2)", 40.0),
        ("=SMALL(C1:C5,2)", 25.0),
        ("=STDEV(2,4,4,4,5,5,7,9)", 2.138089935299395),
        ("=STDEVP(2,4,4,4,5,5,7,9)", 2.0),
        ("=VARP(2,4,4,4,5,5,7,9)", 4.0),
    ],
)
def test_statistics(formula, expected):
    assert ev(formula) == pytest.approx(expected)


def test_old_functions_still_see_ranges_as_flat_lists():
    assert ev("=SUM(C1:C5)") == 158.0
    assert ev("=AVERAGE(B1:C2)") == pytest.approx((0.69 + 40 + 0.34 + 38) / 4)
    assert ev("=COUNTA(A1:C5)") == 15.0
