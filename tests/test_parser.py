"""Parser tests on a hand-built workbook with constructs the synthetic generator never writes."""

from pathlib import Path

import pytest
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName

from tieout.parser.evaluate import compile_formula, evaluate
from tieout.parser.refs import formula_refs
from tieout.parser.workbook import infer_identity, parse_path, parse_workbook


@pytest.fixture()
def tricky(tmp_path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "My Inputs"
    ws["A1"], ws["B1"] = "Revenue", 100
    ws["A2"], ws["B2"] = "Growth", 0.1
    ws["A3"], ws["B3"] = "Rate", 5
    calc = wb.create_sheet("Calc")
    calc["A1"], calc["B1"] = "Next year", "='My Inputs'!B1*(1+'My Inputs'!B2)"
    calc["A2"], calc["B2"] = "Named", "=Revenue_Base*2"
    calc["A3"], calc["B3"] = "Column total", "=SUM('My Inputs'!B:B)"
    calc["A4"], calc["B4"] = "Lookup", "=VLOOKUP(\"Growth\",'My Inputs'!A1:B3,2,FALSE)"
    calc["A5"], calc["B5"] = "Branch", "=IF(B1>100,B1-100,0)"
    calc["A6"], calc["B6"] = "Percent", "='My Inputs'!B3%"
    calc["A7"], calc["B7"] = "Loop A", "=B8+1"
    calc["A8"], calc["B8"] = "Loop B", "=B7+1"
    calc["A9"], calc["B9"] = "Dynamic", '=INDIRECT("B1")'
    calc["A10"], calc["B10"] = "External", "=[1]Prices!B4*2"
    calc["A11"], calc["B11"] = "Uses column total", "=B3*10"
    calc["A12"], calc["B12"] = "Safe divide", "=IFERROR(B1/0,-1)"
    wb.defined_names["Revenue_Base"] = DefinedName("Revenue_Base", attr_text="'My Inputs'!$B$1")
    path = tmp_path / "TRKY model v2 (jd edits).xlsx"
    wb.save(path)
    return path


def test_references_in_tricky_workbook(tricky):
    r = parse_workbook(tricky)
    edges = {(s, d) for s, d in r["edges"]}
    assert ("Calc!B1", "My Inputs!B1") in edges and ("Calc!B1", "My Inputs!B2") in edges
    assert ("Calc!B2", "My Inputs!B1") in edges  # named range resolved
    assert ("Calc!B3", "whole:My Inputs!B:B") in edges  # whole column kept as one range node
    assert ("whole:My Inputs!B:B", "My Inputs!B3") in edges  # which links to the cells in the column
    assert ("Calc!B10", "external:[1]Prices!B4") in edges
    assert r["cells"]["Calc!B9"].get("dynamic") is True
    assert r["cells"]["Calc!B1"]["label"] == "Next year"


def test_values_and_statuses(tricky):
    cells = parse_workbook(tricky)["cells"]
    assert cells["Calc!B1"]["computed"] == pytest.approx(110.0)
    assert cells["Calc!B2"]["computed"] == pytest.approx(200.0)
    assert cells["Calc!B5"]["computed"] == pytest.approx(10.0)
    assert cells["Calc!B6"]["computed"] == pytest.approx(0.05)
    assert cells["Calc!B12"]["computed"] == pytest.approx(-1.0)
    assert cells["Calc!B4"]["computed"] == pytest.approx(0.1)  # VLOOKUP across a quoted sheet name
    assert cells["Calc!B3"]["computed"] == pytest.approx(105.1)  # whole column, up to its last cell
    assert cells["Calc!B11"]["computed"] == pytest.approx(1051.0)  # depends on the column total
    assert cells["Calc!B7"]["status"] == "error: circular reference"
    assert cells["Calc!B10"]["status"].startswith("error: #REF!")


def test_excel_precedence():
    values = {"S!A1": 3.0}
    run = lambda f: evaluate(compile_formula(f, "S"), lambda k: values.get(k, 0.0))  # noqa: E731
    assert run("=-A1^2") == 9.0  # unary minus binds tighter than ^ in Excel
    assert run("=2^3^2") == 64.0  # ^ is left-associative in Excel
    assert run("=ROUND(2.5,0)") == 3.0 and run("=ROUND(-2.5,0)") == -3.0


def test_formula_refs_quoted_sheet_and_external():
    refs = formula_refs("='[Pricing_feed.xlsx]Prices'!$B$4+'My Sheet'!A1", "S")
    assert [r.kind for r in refs.references] == ["external", "cell"]
    assert refs.references[0].target == "[Pricing_feed.xlsx]Prices!B4"
    assert refs.references[1].cells == ["My Sheet!A1"]


def test_identity_from_messy_names():
    assert infer_identity("NWAP_DCF_v3_FINAL.xlsx")["version"] == 3
    assert infer_identity("CDHL model v2 (pn edits).xlsx") == {
        "ticker": "CDHL",
        "version": 2,
        "quarter": None,
        "copy_in_name": False,
    }
    assert infer_identity("LMCS_valuation_2025Q1_v1.xlsx")["quarter"] == "2025Q1"
    assert infer_identity("Copy of QNTC_model_v4.xlsx")["copy_in_name"] is True


def test_unsupported_and_duplicate_files(tmp_path, tricky):
    (tmp_path / "old.xls").write_bytes(b"not really excel")
    (tmp_path / f"Copy of {tricky.name}").write_bytes(tricky.read_bytes())
    results = {r["file"]: r for r in parse_path(tmp_path)}
    assert "unsupported format" in results["old.xls"]["error"]
    assert results[f"Copy of {tricky.name}"]["duplicate_of"] == tricky.name
    assert "duplicate_of" not in results[tricky.name]


def test_sheet_scoped_names_resolve_per_sheet(tmp_path):
    """Two sheets each define the same sheet-scoped name for their own range (seen in real files)."""
    wb = Workbook()
    a = wb.active
    a.title = "North"
    b = wb.create_sheet("South")
    for ws, flags, vals in ((a, ["y", "n", "y"], [1, 2, 4]), (b, ["n", "y", "n"], [10, 20, 40])):
        for i, (f, v) in enumerate(zip(flags, vals, strict=True), start=1):
            ws.cell(row=1, column=i, value=f)
            ws.cell(row=2, column=i, value=v)
        ws["E1"] = '=SUMIF(flags,"y",A2:C2)'
        ws.defined_names["flags"] = DefinedName("flags", attr_text=f"{ws.title}!$A$1:$C$1")
    path = tmp_path / "scoped.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert cells["North!E1"]["computed"] == pytest.approx(5.0)
    assert cells["South!E1"]["computed"] == pytest.approx(20.0)


def test_array_formula_is_a_formula_not_a_value(tmp_path):
    """openpyxl returns {=...} cells as ArrayFormula objects; they must not reach arithmetic as values."""
    from openpyxl.worksheet.formula import ArrayFormula

    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["A2"], ws["B1"], ws["B2"] = 1, 2, 3, 4
    ws["C1"] = ArrayFormula("C1", "=SUM(A1:A2*B1:B2)")
    ws["D1"] = "=C1+1"
    path = tmp_path / "array.xlsx"
    wb.save(path)
    r = parse_workbook(path)
    cells = r["cells"]
    assert cells["Sheet!C1"]["formula"] == "=SUM(A1:A2*B1:B2)"
    assert cells["Sheet!C1"]["status"] == "unsupported: array formula"
    assert cells["Sheet!D1"]["status"].startswith("blocked")
    assert ("Sheet!C1", "Sheet!A1") in {(s, d) for s, d in r["edges"]}
