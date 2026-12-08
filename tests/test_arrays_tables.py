"""Follow-ups from the Enron re-run: MAXA, MINA and AVERAGEA; array formulas (TRANSPOSE); data tables (TABLE)."""

import pytest
from openpyxl import Workbook
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from tieout.eval.realfiles import _status_kind, check_file, summarize
from tieout.parser.evaluate import (
    ExcelError,
    Unsupported,
    compile_array_cell,
    compile_formula,
    evaluate,
    parse_data_table,
)
from tieout.parser.workbook import parse_workbook

# Excel's documentation examples: MAXA (A2:A6), MINA (B2:B6), AVERAGEA (C2:C6, C7 blank)
CELLS = {
    "S!A2": 0.0,
    "S!A3": 0.2,
    "S!A4": 0.5,
    "S!A5": 0.4,
    "S!A6": True,
    "S!B2": False,
    "S!B3": 0.2,
    "S!B4": 0.5,
    "S!B5": 0.4,
    "S!B6": 0.8,
    "S!C2": 10.0,
    "S!C3": 7.0,
    "S!C4": 9.0,
    "S!C5": 2.0,
    "S!C6": "Not available",
    "S!D1": "abc",
    "S!D2": -3.0,
    "S!D3": "5",
    "S!E1": -1.0,
    "S!E2": -2.0,
}


def run(formula: str, cell: str = "Z1"):
    return evaluate(compile_formula(formula, "S", None, cell), lambda r: CELLS.get(r, 0.0), CELLS.get)


# ---------------- MAXA, MINA, AVERAGEA ----------------


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=MAXA(A2:A6)", 1.0),  # Excel's example: TRUE in a reference is 1
        ("=MINA(B2:B6)", 0.0),  # Excel's example: FALSE in a reference is 0
        ("=AVERAGEA(C2:C6)", 5.6),  # Excel's example: text in a reference is 0
        ("=AVERAGEA(C2:C5,C7)", 7.0),  # Excel's example: a blank cell is skipped
        ("=MAXA(D1,D2)", 0.0),  # text in a one-cell reference is 0
        ("=MAXA(D1:D2)", 0.0),
        ("=MINA(D1:D3)", -3.0),  # "5" in a reference is text: 0
        ("=MAXA(D3,1)", 1.0),
        ("=MAXA(E1:E2)", -1.0),
        ("=MINA(E1:E2,TRUE)", -2.0),
        ("=MAXA(E1:E2,TRUE)", 1.0),  # a logical typed as an argument counts
        ('=MAXA("5",2)', 5.0),  # numeric text typed as an argument counts
        ('=MINA("5",7)', 5.0),
        ("=MAXA(Z9)", 0.0),  # only blanks: 0
        ("=MINA(Z9:Z10)", 0.0),
        ("=MAXA(E1,E2)", -1.0),
        ("=AVERAGEA(TRUE,FALSE)", 0.5),
        ("=MAXA(A2:A6)*2", 2.0),
    ],
)
def test_maxa_mina_averagea(formula, expected):
    assert run(formula) == pytest.approx(expected)


@pytest.mark.parametrize(
    "formula, error",
    [('=MAXA("abc",1)', "#VALUE!"), ("=MINA(1/0,2)", "#DIV/0!"), ("=AVERAGEA(Z9)", "#DIV/0!"), ("=MAXA(#N/A)", "#N/A")],
)
def test_maxa_errors(formula, error):
    with pytest.raises(ExcelError, match=error):
        run(formula)


def test_maxa_takes_ranges_without_implicit_intersection():
    assert run("=MAXA(A2:A6)", cell="Z4") == 1.0  # not the A4 of the formula's row
    assert run("=MAXA(A2:A6)", cell="Z100") == 1.0


# ---------------- array formulas ----------------


def _cell(addr: str, ref: str, formula: str) -> str:
    return compile_array_cell(formula, "S", None, addr, ref)


def test_transpose_cells():
    assert _cell("B1", "B1:D1", "=TRANSPOSE(A1:A3)") == "_v('S!A1')"
    assert _cell("D1", "B1:D1", "=TRANSPOSE(A1:A3)") == "_v('S!A3')"
    assert _cell("E1", "B1:E1", "=TRANSPOSE(A1:A3)") == "_err('#N/A')"  # past the end of the result
    assert _cell("C2", "B1:D1", "=_xlfn.TRANSPOSE(Other!$A$1:$A$3)") == "_v('Other!A2')"
    # a one-row result repeats down the rows of the array
    assert _cell("C9", "B8:D9", "=TRANSPOSE(A1:A3)") == "_v('S!A2')"
    # 2 x 3 source into a 3 x 2 array: element (i, j) is source (j, i)
    assert _cell("F2", "E1:F3", "=TRANSPOSE(A1:C2)") == "_v('S!B2')"
    assert _cell("E3", "E1:F3", "=TRANSPOSE(A1:C2)") == "_v('S!C1')"
    assert _cell("C2", "B1:C3", "=A1:B3") == "_v('S!B2')"  # a plain range


# A1:A3 = 1, -2, 3; B1:B3 = 10, 20, 30; C1:C3 = 2, 0, 5; D1 "x" (text); A4:A5 blank
ARR = {"S!A1": 1.0, "S!A2": -2.0, "S!A3": 3.0, "S!B1": 10.0, "S!B2": 20.0, "S!B3": 30.0}
ARR.update({"S!C1": 2.0, "S!C2": 0.0, "S!C3": 5.0, "S!D1": "x", "S!E1": "a", "S!E2": "b", "S!E3": "c"})


def arr(formula: str, addr: str = "Z1", ref: str = "Z1"):
    return evaluate(_cell(addr, ref, formula), lambda r: ARR.get(r, 0.0), lambda r: ARR.get(r))


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=SUM(A1:A3*B1:B3)", 1 * 10 - 2 * 20 + 3 * 30),
        ("=SUM(IF(A1:A3>0,B1:B3))", 40.0),  # FALSE elements are skipped by SUM
        ("=SUM(IF(A1:A3>0,B1:B3,0))", 40.0),
        ("=MAX(ABS(A1:A3))", 3.0),  # ABS runs once per element
        ("=SUM(TRANSPOSE(A1:A3))", 2.0),
        ("=SUM(TRANSPOSE(A1:A3)*B1:B3)", 2.0 * 60),  # 1x3 by 3x1: a 3x3 grid, (sum of A) * (sum of B)
        ("=SUM(B1:B3/C1:C3)", None),  # a division by zero in one element: SUM gives the error
        ("=SUM(IFERROR(B1:B3/C1:C3,0))", 5.0 + 6.0),  # IFERROR replaces just that element
        ("=SUM(IF(ISERROR(B1:B3/C1:C3),0,B1:B3/C1:C3))", 11.0),
        ("=SUM(--(A1:A3>0))", 2.0),  # double minus turns TRUE/FALSE into 1/0
        ("=SUM((A1:A3>0)*1)", 2.0),
        ("=MAX(IF(A1:A3<0,-A1:A3))", 2.0),
        ('=SUM(LEN(E1:E3&"x"))', 6.0),  # & and LEN element by element
        ("=SUM(A1:A3*2)+1", 5.0),
        ("=SUM(A1:A3)+1", 3.0),  # no array arithmetic: same as the normal formula
        ("=SUM(A1:A2*B1:B3)", None),  # past the end of the shorter array is #N/A
        ("=SUM(A1:A3*D1)", None),  # text times a number: #VALUE! in each element
    ],
)
def test_array_arithmetic(formula, expected):
    if expected is None:
        with pytest.raises(ExcelError):
            arr(formula)
    else:
        assert arr(formula) == pytest.approx(expected)


def test_array_results_spread_over_the_array():
    # {=A1:A3*B1:B3} entered over Z1:Z4: one element per row, #N/A past the end
    assert [arr("=A1:A3*B1:B3", f"Z{r}", "Z1:Z3") for r in (1, 2, 3)] == [10.0, -40.0, 90.0]
    with pytest.raises(ExcelError, match="N/A"):
        arr("=A1:A3*B1:B3", "Z4", "Z1:Z4")
    assert arr("=SUM(A1:A3)", "Z3", "Z1:Z3") == 2.0  # a single value fills every cell
    assert arr("=A1:A3+B1", "Y2", "X1:Y3") == -2.0 + 10  # a one-column result repeats across columns
    assert arr('=IF(A1:A3>0,B1:B3,"neg")', "Z2", "Z1:Z3") == "neg"


def test_sumproduct_works_element_by_element_in_a_normal_formula():
    run_ = lambda f: evaluate(compile_formula(f, "S", cell="Z9"), lambda r: ARR.get(r, 0.0), lambda r: ARR.get(r))  # noqa: E731
    assert run_("=SUMPRODUCT((A1:A3>0)*B1:B3)") == 40.0
    assert run_("=SUMPRODUCT(--(A1:A3>0),B1:B3)") == 40.0
    assert run_("=SUMPRODUCT(A1:A3,B1:B3)") == 60.0
    assert run_("=SUMPRODUCT(A1:A3>0)") == 0.0  # TRUE/FALSE without arithmetic count as 0, as in Excel
    assert run_("=SUM(A1:A3)*SUMPRODUCT(A1:A3*A1:A3)") == 2.0 * 14.0
    whole = compile_formula("=SUMPRODUCT((A:A>0)*B:B)", "S", cell="Z9")
    with pytest.raises(Unsupported, match="whole column"):
        evaluate(whole, lambda r: 0.0, lambda r: None, lambda *a: (3, 2))


# F1 is blank, F2 holds the text "5"; G holds words; H holds a zero, so 1/H1:H3 has one #DIV/0! element
ERR = {"S!F2": "5", "S!F3": 3.0, "S!G1": "apple", "S!G2": "pear", "S!G3": "apricot"}
ERR.update({"S!H1": 1.0, "S!H2": 0.0, "S!H3": 2.0, "S!K1": "a", "S!K2": "b", "S!K3": "a"})
ERR.update({"O'B!A1": "abc", "O'B!A2": 4.0})


def err(formula: str, array: bool = False):
    code = _cell("Z9", "Z9", formula) if array else compile_formula(formula, "S", cell="Z9")
    return evaluate(code, lambda r: ERR.get(r, 0.0), lambda r: ERR.get(r))


@pytest.mark.parametrize(
    "formula, array, expected",
    [
        # IS functions take an error as a value: FALSE, not the error
        ('=SUMPRODUCT(--ISNUMBER(SEARCH("ap",G1:G3)))', False, 2.0),
        ("=SUM(ISNUMBER(1/H1:H3)*1)", True, 2.0),
        ("=SUM(ISTEXT(1/H1:H3)*1)", True, 0.0),
        ("=SUM(ISBLANK(F1:F3)*1)", True, 1.0),
        ("=ISNUMBER(1/H2)", False, False),
        # a blank cell equals "" and 0 in a comparison
        ('=SUMPRODUCT((F1:F3<>"")*1)', False, 2.0),
        ('=SUM(IF(F1:F3="",1,0))', True, 1.0),
        ("=SUM(IF(F1:F3=0,1,0))", True, 1.0),
        ('=IF(F1="",1,0)', False, 1.0),
        ("=IF(F1=0,1,0)", False, 1.0),
        ('=IF(F3="",1,0)', False, 0.0),
        # IFERROR catches an error element returned as a single value
        ("=SUM(IFERROR(INDEX(1/H1:H3,2),7))", True, 7.0),
        ("=SUM(IFNA(INDEX(1/H1:H3,2),7))", True, None),  # not #N/A: IFNA passes #DIV/0! on
        # COUNTA counts an error element; COUNTIF and SUMIF skip it unless it is picked
        ("=COUNTA(1/H1:H3)", True, 3.0),
        ('=COUNTIF(1/H1:H3,">0")', True, 2.0),
        ('=SUMPRODUCT(SUMIF(K1:K3,"a",1/H1:H3))', False, 1.5),
        ('=SUMPRODUCT(SUMIF(K1:K3,"b",1/H1:H3))', False, None),  # the picked cell is #DIV/0!
        # a sheet name with an apostrophe: still a reference, so SUM skips the text in it
        ("=SUM('O''B'!A1)", False, 0.0),
        ("=SUM('O''B'!A1,'O''B'!A2)", False, 4.0),
        ("=COUNT('O''B'!A1)", False, 0.0),
    ],
)
def test_errors_and_blanks_in_arrays(formula, array, expected):
    if expected is None:
        with pytest.raises(ExcelError):
            err(formula, array)
    else:
        assert err(formula, array) == pytest.approx(expected)


def test_array_formulas_in_a_workbook(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    for r, v in enumerate([1, 2, 3], 1):
        ws.cell(r, 1, v)
    ws["B1"] = ArrayFormula("B1:E1", "=TRANSPOSE(A1:A3)")
    ws["C1"] = 99  # stands in for the value Excel saves in the other cells of the array
    ws["D1"] = "old text"
    ws["B3"] = "=SUM(B1:D1)"
    ws["G1"] = ArrayFormula("G1:G3", "=A1:A3")
    ws["H1"] = ArrayFormula("H1", "=SUM(A1:A3)")
    ws["H2"] = ArrayFormula("H2", "=SUM(A1:A3*A1:A3)")
    path = tmp_path / "arrays.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert [cells[f"S!{c}1"]["computed"] for c in "BCD"] == [1, 2, 3]
    for c in "BCDE":
        assert cells[f"S!{c}1"]["formula"] == "=TRANSPOSE(A1:A3)"
        assert cells[f"S!{c}1"]["array"] == "B1:E1"
    assert "value" not in cells["S!C1"] and "text" not in cells["S!D1"]
    assert cells["S!E1"]["status"] == "error: #N/A"
    assert cells["S!B3"]["computed"] == 6
    assert [cells[f"S!G{r}"]["computed"] for r in (1, 2, 3)] == [1, 2, 3]
    assert cells["S!H1"]["computed"] == 6
    assert cells["S!H2"]["computed"] == 14.0  # {=SUM(A1:A3*A1:A3)}: 1 + 4 + 9


# ---------------- data tables ----------------


def _model(ws):
    """B1 rate, B2 years, B3 = 1000 * (1 + rate) ^ years, B4 = B3 + B5 (B5 does not depend on the inputs)."""
    ws["B1"], ws["B2"] = 0.1, 2
    ws["B3"] = "=1000*(1+B1)^B2"
    ws["B5"] = "=7"
    ws["B4"] = "=B3+B5"


def test_parse_data_table_reads_libreoffice_form():
    assert parse_data_table("=TABLE($B$4,$B$1,$C10,$B$2,D$9)", "S") == {
        "formula": "S!B4",
        "inputs": [["S!B1", "S!C10"], ["S!B2", "S!D9"]],
    }
    assert parse_data_table("=TABLE(B4,B1,C10)", "S") == {"formula": "S!B4", "inputs": [["S!B1", "S!C10"]]}
    assert parse_data_table("=TABLE(B1,B2)", "S") is None  # Excel's form needs the table's layout
    assert parse_data_table("=TABLE(B4,B1:B2,C10)", "S") is None
    assert parse_data_table("=SUM(B1)", "S") is None


def test_libreoffice_data_tables_in_a_workbook(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    _model(ws)
    ws["C10"], ws["C11"], ws["D9"], ws["E9"] = 0.05, 0.2, 1, 3
    for r in (10, 11):
        for c in "DE":
            ws[f"{c}{r}"] = f"=TABLE($B$4,$B$1,$C{r},$B$2,{c}$9)"
    ws["F10"] = "=TABLE($B$4,$B$1,$C10)"  # one input
    ws["F11"] = "=TABLE($B$5,$B$1,$C11)"  # a formula that does not read the input
    ws["F12"] = "=TABLE($B$4,$B$1,$C12)"  # a blank value: the input is blank (0)
    ws["G10"] = "=TABLE(B1,B2)"  # Excel's form without its layout
    path = tmp_path / "tables.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    for r, rate in ((10, 0.05), (11, 0.2)):
        for c, years in (("D", 1), ("E", 3)):
            assert cells[f"S!{c}{r}"]["computed"] == pytest.approx(1000 * (1 + rate) ** years + 7)
    assert cells["S!F10"]["computed"] == pytest.approx(1000 * 1.05**2 + 7)
    assert cells["S!F11"]["computed"] == 7
    assert cells["S!F12"]["computed"] == pytest.approx(1007)
    assert cells["S!G10"]["status"] == "unsupported: data table"
    # the model itself keeps its own values
    assert cells["S!B3"]["computed"] == pytest.approx(1210)
    assert cells["S!B4"]["computed"] == pytest.approx(1217)
    edges = {tuple(e) for e in parse_workbook(path)["edges"]}
    assert {("S!D10", "S!B4"), ("S!D10", "S!B1"), ("S!D10", "S!C10"), ("S!D10", "S!B2"), ("S!D10", "S!D9")} <= edges


def test_excel_data_tables_in_a_workbook(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    _model(ws)
    # two inputs: formula in the corner C8, rate values across D8:E8 (row input B1), years down C9:C10 (column input B2)
    ws["C8"] = "=B4"
    ws["D8"], ws["E8"], ws["C9"], ws["C10"] = 0.05, 0.2, 1, 3
    ws["D9"] = DataTableFormula(ref="D9:E10", dt2D=True, r1="B1", r2="B2")
    # one input, values down a column: formula above each column, rate values in C14:C15
    ws["D13"], ws["E13"] = "=B3", "=B4"
    ws["C14"], ws["C15"] = 0.05, 0.2
    ws["D14"] = DataTableFormula(ref="D14:E15", r1="B1")
    # one input, values across a row: formula left of each row, year values in D17:E17
    ws["C18"] = "=B3"
    ws["D17"], ws["E17"] = 1, 3
    ws["D18"] = DataTableFormula(ref="D18:E18", dtr=True, r1="B2")
    path = tmp_path / "excel_tables.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    for r, years in ((9, 1), (10, 3)):
        for c, rate in (("D", 0.05), ("E", 0.2)):
            assert cells[f"S!{c}{r}"]["computed"] == pytest.approx(1000 * (1 + rate) ** years + 7)
            assert cells[f"S!{c}{r}"]["formula"] == "=TABLE(B1,B2)"
    for r, rate in ((14, 0.05), (15, 0.2)):
        assert cells[f"S!D{r}"]["computed"] == pytest.approx(1000 * (1 + rate) ** 2)
        assert cells[f"S!E{r}"]["computed"] == pytest.approx(1000 * (1 + rate) ** 2 + 7)
        assert cells[f"S!D{r}"]["formula"] == "=TABLE(,B1)"
    assert cells["S!D18"]["computed"] == pytest.approx(1100)
    assert cells["S!E18"]["computed"] == pytest.approx(1331)
    assert cells["S!D18"]["formula"] == "=TABLE(B2,)"


def test_data_table_waits_for_inputs_it_cannot_compute(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    ws["B1"] = 0.1
    ws["B2"] = "=[1]Other!A1"  # an external link
    ws["B3"] = "=B1*B2"
    ws["B4"] = "=B1*10"
    ws["B5"] = "=1/(B1-0.5)"
    ws["C1"] = 0.5
    ws["D1"] = "=TABLE(B3,B1,C1)"
    ws["D2"] = "=TABLE(B4,B1,C1)"
    ws["D3"] = "=TABLE(B5,B1,C1)"  # the formula itself gives #DIV/0! with the input substituted
    path = tmp_path / "blocked.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert cells["S!D1"]["status"] == "blocked: depends on S!B2"
    assert cells["S!D2"]["computed"] == pytest.approx(5)
    assert cells["S!D3"]["status"] == "error: #DIV/0!"
    assert cells["S!B5"]["computed"] == pytest.approx(-2.5)


def test_data_tables_and_arrays_in_real_file_report(tmp_path):
    assert _status_kind("unsupported: data table") == "unsupported: data table"
    assert _status_kind("unsupported: array formula") == "unsupported: array formula"
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    _model(ws)
    ws["C10"] = 0.05
    ws["D10"] = "=TABLE($B$4,$B$1,$C10)"
    ws["D11"] = "=TABLE(B1,B2)"
    ws["F1"] = ArrayFormula("F1:H1", "=TRANSPOSE(B1:B3)")
    ws["F2"] = ArrayFormula("F2", "=SUM(B1:B2*B1:B2)")
    path = tmp_path / "blocks.xlsx"
    wb.save(path)
    row = check_file(str(path))
    assert row["blocks"] == {
        "data_table_cells": 2,
        "data_table_computed": 1,
        "array_formula_cells": 4,
        "array_formula_computed": 4,
    }
    assert summarize([row, row])["data_tables_and_arrays"]["array_formula_cells"] == 8
