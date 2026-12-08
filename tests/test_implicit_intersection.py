"""Implicit intersection: a range where one value is expected reads the cell in the formula's row or column.

Excel before dynamic arrays (the Enron files are from 2001) reads `=A1:A10*2` in C5 as `=A5*2`, and
`=Other!A3:D3` in C9 as `=Other!C3`. With no such cell the result is #VALUE!.
"""

import pytest
from openpyxl import Workbook

from tieout.parser.evaluate import ExcelError, _intersect, compile_formula, evaluate
from tieout.parser.workbook import parse_workbook

CELLS = {
    "S!A1": 1.0,
    "S!A2": 2.0,
    "S!A3": 3.0,
    "S!A4": 4.0,
    "S!A5": 5.0,
    "S!B5": "beta",
    "Other!A3": 30.0,
    "Other!B3": 31.0,
    "Other!C3": 32.0,
    "Other!D3": 33.0,
    "Other!B7": 70.0,
    "Lk!A1": "alpha",
    "Lk!B1": 100.0,
    "Lk!A2": "beta",
    "Lk!B2": 200.0,
}


def run(formula: str, cell: str):
    return evaluate(compile_formula(formula, "S", None, cell), lambda r: CELLS.get(r, 0.0), CELLS.get)


@pytest.mark.parametrize(
    "formula, cell, expected",
    [
        ("=A1:A5*2", "C3", 6.0),  # one column: the cell in the formula's row
        ("=A1:A5", "C4", 4.0),  # a bare range as the whole formula
        ("=-A1:A5", "C2", -2.0),
        ('=A1:A5&"x"', "C1", "1x"),
        ("=A1:A5>2", "C3", True),
        ("=Other!A3:D3", "C9", 32.0),  # one row on another sheet: the formula's column
        ("=Other!A3:D3+1", "A1", 31.0),
        ("=Other!A1:D9", "B7", 70.0),  # two dimensions: the formula's row and column
        ("=(A1:A5)+0", "D5", 5.0),  # parentheses keep it a range
        ("=A:A*10", "C2", 20.0),  # a whole column
        ("=A3:A3+1", "Z99", 4.0),  # a one-cell range is that cell anywhere
        ("=VLOOKUP(B1:B9,Lk!A1:B2,2,FALSE)", "C5", 200.0),  # lookup value as a column range
        ("=ROUND(A1:A5/3,2)", "C4", 1.33),
        ('=IF(A1:A5>2,"big","small")', "C4", "big"),  # IF's condition is one value
        ("=LEN(B1:B9)", "C5", 4.0),
    ],
)
def test_intersection(formula, cell, expected):
    got = run(formula, cell)
    if isinstance(expected, float):
        assert got == pytest.approx(expected)
    else:
        assert got == expected


@pytest.mark.parametrize(
    "formula, cell",
    [
        ("=A1:A5*2", "C9"),  # column range does not cover row 9
        ("=Other!A3:D3", "F3"),  # row range does not cover column F
        ("=Other!A1:D9", "F7"),  # 2-D: column outside
        ("=Other!A1:D9", "B12"),  # 2-D: row outside
        ("=VLOOKUP(B1:B4,Lk!A1:B2,2,FALSE)", "C5"),
    ],
)
def test_no_intersection_is_value_error(formula, cell):
    with pytest.raises(ExcelError, match="#VALUE!"):
        run(formula, cell)


def test_no_intersection_error_can_be_caught():
    assert run("=ISERROR(A1:A5)", "C9") is True
    assert run("=ISERROR(A1:A5)", "C2") is False
    assert run("=IFERROR(A1:A5*1,-1)", "C9") == -1


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=SUM(A1:A5)", 15.0),
        ("=SUM(A1:A5)*2", 30.0),
        ("=MAX(A1:A5)", 5.0),
        ("=COUNT(A1:A5)", 5.0),
        ('=SUMIF(A1:A5,">2",A1:A5)', 12.0),
        ("=SUMPRODUCT(A1:A2,A3:A4)", 11.0),
        ("=INDEX(A1:A5,4)", 4.0),
        ("=MATCH(3,A1:A5,0)", 3.0),
        ('=VLOOKUP("alpha",Lk!A1:B2,2,FALSE)', 100.0),
        ("=ROWS(A1:A5)", 5.0),
        ("=NPV(0,A1:A3)", 6.0),
        ("=SUM(IF(TRUE,A1:A5,0))", 15.0),  # IF passes a range through to SUM
        ("=SUM(CHOOSE(1,A1:A5,A1))", 15.0),
    ],
)
def test_functions_that_take_ranges_are_unchanged(formula, expected):
    # formula in row 2: an intersection, if one happened by mistake, would read A2 = 2
    assert run(formula, "C2") == pytest.approx(expected)


def test_without_the_formula_cell_ranges_are_left_alone():
    assert compile_formula("=A1:A3", "S") == compile_formula("=A1:A3", "S", None, None)
    assert compile_formula("=A1:A3", "S").startswith("_rng(")


def test_intersect_rules():
    assert _intersect(("S", 1, 1, 1, 10), 4, 9) == "S!A4"
    assert _intersect(("S", 1, 3, 4, 3), 99, 2) == "S!B3"
    assert _intersect(("S", 1, 1, 4, 9), 9, 4) == "S!D9"
    assert _intersect(("S", 1, 1, 1, 10), 11, 1) is None
    assert _intersect(("S", 2, 3, 2, 3), 500, 500) == "S!B3"


def test_workbook_intersection_and_array_formulas(tmp_path):
    """In a parsed workbook: bare ranges and lookups intersect; array formulas are not intersected."""
    from openpyxl.worksheet.formula import ArrayFormula

    wb = Workbook()
    ws = wb.active
    ws.title = "Main"
    other = wb.create_sheet("Other")
    for c, v in zip("ABCD", (10, 20, 30, 40), strict=True):
        other[f"{c}3"] = v
    for r in range(1, 6):
        ws[f"A{r}"] = f"k{r}"
        other[f"F{r}"] = f"k{r}"
        other[f"G{r}"] = r * 100
    ws["B3"] = "=Other!A3:D3"  # column B: Other!B3
    ws["C2"] = "=VLOOKUP($A$1:$A$5,Other!$F$1:$G$5,2,FALSE)"
    ws["C4"] = "=VLOOKUP($A$1:$A$5,Other!$F$1:$G$5,2,FALSE)"
    ws["D9"] = "=Other!A3:C3"  # column D is outside A:C
    ws["E1"] = ArrayFormula("E1", "=SUM(Other!A3:D3*2)")
    path = tmp_path / "ii.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert cells["Main!B3"]["status"] == "ok" and cells["Main!B3"]["computed"] == 20
    assert cells["Main!C2"]["computed"] == 200
    assert cells["Main!C4"]["computed"] == 400
    assert cells["Main!D9"]["status"] == "error: #VALUE!"
    assert cells["Main!E1"]["computed"] == 200.0  # {=SUM(Other!A3:D3*2)}: the whole row, not one cell


def test_computed_range_is_intersected_when_the_formula_runs(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["A2"], ws["B1"], ws["B2"] = 1, 2, 3, 4
    ws["C2"] = "=INDEX(A1:B2,0,1)"  # column A; row 2 reads A2
    ws["C1"] = "=INDEX(A1:B2,0,2)*10"  # column B; row 1 reads B1
    ws["A3"] = "=INDEX(A1:B2,2,0)"  # row 2; column A reads A2
    ws["C3"] = "=INDEX(A1:B2,0,1)"  # row 3 is outside A1:A2
    ws["D1"] = "=SUM(INDEX(A1:B2,0,2))"  # a range where a range is expected: not intersected
    ws["D2"] = "=IF(A1>0,B1:B2,A1:A2)+1"  # IF returning a range, then arithmetic
    ws["D3"] = "=TRANSPOSE(A1:B1)"  # a computed array in one cell shows its first element
    path = tmp_path / "computed.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert cells["Sheet!C2"]["computed"] == 2
    assert cells["Sheet!C1"]["computed"] == 30
    assert cells["Sheet!A3"]["computed"] == 2
    assert cells["Sheet!C3"]["status"] == "error: #VALUE!"
    assert cells["Sheet!D1"]["computed"] == 7
    assert cells["Sheet!D2"]["computed"] == 5
    assert cells["Sheet!D3"]["computed"] == 1


# Every function whose arguments all take a single value. A function in neither this list nor
# RANGE_ARGS fails the test below: decide which arguments take a range before adding it, or a range
# given there would be intersected to one cell by mistake.
SINGLE_VALUE_FUNCTIONS = set(
    """ABS ACCRINTM CONCATENATE COUPDAYBS COUPDAYS COUPDAYSNC COUPNCD COUPNUM COUPPCD DATE DAY DAYS360
    DISC DURATION EDATE EOMONTH EXACT EXP FALSE FIND FV INT INTRATE IPMT ISBLANK ISNUMBER ISTEXT LEFT
    LEN LN LOG LOG10 LOWER MDURATION MID MOD MONTH N NA NOT NPER PMT POWER PPMT PRICE PRICEDISC PROPER
    PV RATE RECEIVED REPT RIGHT ROUND ROUNDDOWN ROUNDUP SEARCH SIGN SQRT SUBSTITUTE T TBILLEQ TBILLPRICE
    TBILLYIELD TRIM TRUE TRUNC UPPER VALUE WEEKDAY YEAR YEARFRAC YIELD YIELDDISC""".split()
)


def test_every_function_says_which_arguments_take_a_range():
    from tieout.parser.evaluate import FUNCTIONS, RANGE_ARGS

    unclassified = set(FUNCTIONS) - set(RANGE_ARGS) - SINGLE_VALUE_FUNCTIONS
    assert not unclassified, f"add to RANGE_ARGS or SINGLE_VALUE_FUNCTIONS: {sorted(unclassified)}"
    assert not set(RANGE_ARGS) & SINGLE_VALUE_FUNCTIONS
    assert not (set(RANGE_ARGS) | SINGLE_VALUE_FUNCTIONS) - set(FUNCTIONS), "names that are not functions"
