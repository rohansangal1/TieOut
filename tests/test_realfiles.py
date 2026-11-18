"""Real-file harness and the evaluator fixes it led to (blank cells, comparisons, dates, separators)."""

import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from tieout.eval.realfiles import _same, check_file, run, summarize
from tieout.parser.evaluate import compile_formula, evaluate
from tieout.parser.workbook import parse_workbook

SECRET = "SSN 123-45-6789"


def ev(formula: str, cells: dict | None = None):
    cells = cells or {}
    return evaluate(compile_formula(formula, "S"), lambda r: cells.get(r, 0.0), lambda r: cells.get(r))


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=MIN(A1,A2,A3)", 2.0),  # A2 is blank: skipped, as in Excel (was 0 before the fix)
        ("=MAX(A2,-1)", -1.0),
        ("=AVERAGE(A1:A3)", 3.5),
        ("=COUNT(A1:A3)", 2.0),
        ("=COUNTA(A1:A4)", 3.0),
        ("=A2+1", 1.0),  # in arithmetic a blank is still 0
        ("=MIN(A1,A2+0)", 0.0),  # an expression is not a reference
        ("=SUM(A1:A3)", 7.0),
    ],
)
def test_blank_cells_are_skipped_by_functions_but_zero_in_arithmetic(formula, expected):
    cells = {"S!A1": 5.0, "S!A3": 2.0, "S!A4": "text"}
    assert ev(formula, cells) == expected


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=IF(A1=TRUE(),1,2)", 2.0),  # 1 is not TRUE in Excel
        ("=IF(A2=TRUE(),1,2)", 1.0),
        ('=A3="ABC"', True),  # text comparison ignores case
        ("=A1<A3", True),  # numbers sort before text
        ("=A9=0", True),  # blank equals 0
    ],
)
def test_comparisons_follow_excel(formula, expected):
    assert ev(formula, {"S!A1": 1.0, "S!A2": True, "S!A3": "abc"}) == expected


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=YEAR(45000)", 2023.0),
        ("=MONTH(45000)", 3.0),
        ("=DAY(45000)", 15.0),
        ("=MONTH(A1)", 1.0),  # Excel: serial 0 is "1900-01-00"
        ("=DAY(A1)", 0.0),
        ("=DAY(60)", 29.0),  # Excel's non-existent 1900-02-29
        ("=DATE(2023,3,15)", 45000.0),
        ("=DATE(2023,14,1)", 45323.0),  # month 14 is February of the next year
        ("=DAYS360(45000,45045)", 44.0),  # 2023-03-15 to 2023-04-29, US method
        ("=DAYS360(DATE(2023,1,31),DATE(2023,3,31))", 60.0),
        ("=DAYS360(DATE(2023,1,30),DATE(2023,3,31),TRUE)", 60.0),
    ],
)
def test_date_functions(formula, expected):
    assert ev(formula) == expected


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=MOD(-7,3)", 2.0),
        ("=INT(-2.5)", -3.0),
        ("=ROUNDUP(2.341,1)", 2.4),
        ("=ROUNDDOWN(-2.349,2)", -2.34),
        ("=POWER(2,10)", 1024.0),
        ("=LOG(1000)", pytest.approx(3.0)),
        ("=ISERROR(1/0)", True),
        ("=ISBLANK(A1)", True),
        ("=ISNUMBER(A1)", False),
        ("=TRUE()", True),
    ],
)
def test_added_functions(formula, expected):
    assert ev(formula) == expected


def test_volatile_and_subtotal_stay_unsupported():
    from tieout.parser.evaluate import Unsupported

    for f in ("=NOW()", "=TODAY()", "=SUBTOTAL(9,A1:A3)"):
        with pytest.raises(Unsupported):
            compile_formula(f, "S")


def test_separator_lines_are_text_not_formulas(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["A2"], ws["B1"] = "=========", "=--------", "=1+1"
    wb.save(tmp_path / "s.xlsx")
    cells = parse_workbook(tmp_path / "s.xlsx")["cells"]
    assert "text" in cells["Sheet!A1"] and "text" in cells["Sheet!A2"]
    assert cells["Sheet!B1"]["computed"] == 2.0


def test_dates_in_cells_are_serial_numbers_to_formulas(tmp_path):
    import datetime as dt

    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["B1"] = dt.date(2023, 3, 15), "=YEAR(A1)+A1-A1"
    wb.save(tmp_path / "d.xlsx")
    assert parse_workbook(tmp_path / "d.xlsx")["cells"]["Sheet!B1"]["computed"] == 2023.0


def test_saved_value_comparison():
    assert _same(2.0, 2.0000000001) and not _same(2.0, 2.1)
    assert _same(True, 1) and _same(False, 0)  # converted files store TRUE/FALSE as 1/0
    assert _same("x", "#DIV/0!") is None  # saved Excel errors are not compared


def _workbook(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Calc"
    ws["A1"], ws["B1"], ws["C1"], ws["D1"], ws["E1"] = "Row", 1, 2, 3, 4
    ws["A2"] = SECRET  # stands in for personal data in a real file
    for col in "BCDE":
        ws[f"{col}3"] = f"={col}1*2"
    ws["D3"] = "=D1*3"  # breaks the row pattern
    ws["F1"] = "=SUM(B1:D1)"  # stops one short of E1
    wb.save(path)
    return path


def test_check_file_reports_counts_never_content(tmp_path):
    row = check_file(str(_workbook(tmp_path / "w.xlsx")))
    assert row["outcome"] == "ok" and row["formulas"] == 5
    assert {f["rule"] for f in row["findings"]} >= {"inconsistent_row_formula", "short_sum_range"}
    assert SECRET not in json.dumps(row) and "123-45" not in json.dumps(row)
    assert all(set(f) == {"rule", "cell"} for f in row["findings"])


def test_bad_files_are_reported_not_fatal(tmp_path):
    (tmp_path / "broken.xlsx").write_bytes(b"not a zip file")
    row = check_file(str(tmp_path / "broken.xlsx"))
    assert row["outcome"] == "could not open"


def test_run_over_a_folder_and_label_sheet(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    for i in range(3):
        _workbook(folder / f"w{i}.xlsx")
    (folder / "broken.xlsx").write_bytes(b"nope")
    s = run(folder, workers=2, report=tmp_path / "r.json", progress=False)
    assert s["files"] == 4 and s["outcomes"] == {"ok": 3, "could not open": 1}
    assert s["formulas_computed"] == 1.0
    report = (tmp_path / "r.json").read_text() + Path(s["label_sheet"]).read_text()
    assert SECRET not in report


def test_summary_handles_timeouts():
    rows = [
        {"file": "a", "outcome": "timeout", "seconds": 60.0},
        {"file": "b", "outcome": "crash", "error": "X", "seconds": 1},
    ]
    s = summarize(rows)
    assert s["outcomes"] == {"timeout": 1, "crash": 1} and s["formulas"] == 0
