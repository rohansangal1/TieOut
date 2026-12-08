"""Follow-ups from the Enron re-run: add-in functions, arithmetic on numbers stored as text, TRUNC, CELL."""

import pytest
from openpyxl import Workbook

from tieout.eval.realfiles import _status_kind, summarize
from tieout.parser.evaluate import ADDIN_FUNCTIONS, AddIn, ExcelError, Unsupported, compile_formula, evaluate
from tieout.parser.workbook import parse_workbook

CELLS = {
    "S!A1": "5",
    "S!A2": "abc",
    "S!A3": " 12 ",
    "S!A4": "5%",
    "S!A5": 2.0,
    "S!B1": "1,000",
    "Other!A1": 7.0,
}


def run(formula: str, cell: str = "Z1"):
    return evaluate(compile_formula(formula, "S", None, cell), lambda r: CELLS.get(r, 0.0), CELLS.get)


# ---------------- arithmetic on numbers stored as text ----------------


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('="5"-1', 4.0),
        ('="5"*"2"', 10.0),
        ('=-"3"', -3.0),
        ('=+"3"+0', 3.0),
        ('="1e3"+0', 1000.0),
        ('="10"/"4"', 2.5),
        ('=2^"3"', 8.0),
        ('="50"%', 0.5),
        ('="5%"*100', 5.0),
        ('=" 5 "+1', 6.0),
        ('="-2.5"+0', -2.5),
        ('="1,000"+1', 1001.0),
        ("=A1-1", 4.0),  # text in a cell
        ("=A3*2", 24.0),
        ("=A4*200", 10.0),
        ("=B1/10", 100.0),
        ("=TRUE+1", 2.0),
    ],
)
def test_operators_convert_numeric_text(formula, expected):
    assert run(formula) == pytest.approx(expected)


@pytest.mark.parametrize(
    "formula",
    ['="abc"+1', "=A2*2", '=""+1', '="inf"+1', '="nan"*1', '="1_000"+1', '="TRUE"+0', '="13/1/06"+0', '="2/30/06"+0'],
)
def test_non_numeric_text_in_arithmetic_is_value_error(formula):
    with pytest.raises(ExcelError, match="#VALUE!"):
        run(formula)


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('="3/1/06"-"2/1/06"', 28.0),  # seen in Enron files
        ('="3/1/2006"+0', 38777.0),
        ('="2006-03-01"+0', 38777.0),
        ('="1/1/30"+0', 10959.0),  # two-digit years 30-99 are 1930-1999
        ('="12/31/29"+0', 47483.0),  # and 00-29 are 2000-2029
    ],
)
def test_dates_as_text_in_arithmetic(formula, expected):
    assert run(formula) == expected


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('="$5"+0', 5.0),
        ('="$1,000.50"+0', 1000.5),
        ('="-$5"+0', -5.0),
        ('="$-5"+0', -5.0),
        ('="(5)"+0', -5.0),  # accounting negative
        ('="($1,200)"+0', -1200.0),
        ('="(5%)"*100', -5.0),
        ('="12:00"+0', 0.5),  # times are fractions of a day
        ('="6:00 PM"*24', 18.0),
        ('="12:30 AM"*24', 0.5),
        ('="9:30:30"*86400', 9 * 3600 + 30 * 60 + 30),
        ('="1-Mar-06"+0', 38777.0),
        ('="1-Mar-2006"+0', 38777.0),
        ('="1 March 2006"+0', 38777.0),
        ('="Mar 1, 2006"+0', 38777.0),
        ('="Sept 1, 2006"+0', 38961.0),
        ('="March 2006"+0', 38777.0),  # the first of the month
        ('="3/1/06 6:00 PM"+0', 38777.75),
        ('="1-Mar-06 12:00"+0', 38777.5),
    ],
)
def test_currency_brackets_times_and_month_names(formula, expected):
    assert run(formula) == pytest.approx(expected)


@pytest.mark.parametrize(
    "formula",
    ['="(-5)"+0', '="-$-5"+0', '="$"+0', '="()"+0', '="25:61"+0', '="13:00 PM"+0', '="1-Foo-06"+0', '="1-Mar"+0'],
)
def test_text_that_is_still_not_a_number(formula):
    with pytest.raises(ExcelError, match="#VALUE!"):
        run(formula)


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('=SUM("5",1)', 6.0),  # typed as an argument: converted (in a reference it is skipped)
        ("=SUM(TRUE,1)", 2.0),
        ('=SUM("$5",A5)', 7.0),
        ('=AVERAGE("4",2)', 3.0),
        ('=MAX("9",A5)', 9.0),
        ('=PRODUCT("3",A5)', 6.0),
        ('=COUNT("5",A1,"abc",TRUE,A5)', 3.0),  # "5", TRUE and 2; text "5" in A1 is not counted
        ('=SUM(A1&"",1)', 6.0),  # a computed value counts too
        ("=SUM(IF(TRUE,A1),1)", 1.0),  # IF returns the reference A1, so its text is skipped
    ],
)
def test_values_typed_into_sum_are_converted(formula, expected):
    assert run(formula) == pytest.approx(expected)


def test_non_numeric_text_typed_into_sum_is_an_error():
    with pytest.raises(ExcelError, match="#VALUE!"):
        run('=SUM("abc",1)')


def test_functions_still_skip_text_in_references_and_comparisons_do_not_convert():
    assert run("=SUM(A1,A5)") == 2.0  # SUM skips "5" in a reference, as Excel does
    assert run("=SUM(A1:A5)") == 2.0
    assert run('="5"=5') is False  # text never equals a number
    assert run('="5"&1') == "51"


def test_text_arithmetic_in_a_workbook(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws["A1"] = "42"  # a number typed as text
    ws["A2"] = "=A1*2"
    ws["A3"] = "=A1+A2"
    ws["A4"] = "=SUM(A1:A2)"
    path = tmp_path / "text.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert cells["Sheet!A2"]["computed"] == 84.0
    assert cells["Sheet!A3"]["computed"] == 126.0
    assert cells["Sheet!A4"]["computed"] == 84.0  # the text cell is skipped by SUM


# ---------------- TRUNC ----------------


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("=TRUNC(8.9)", 8.0),
        ("=TRUNC(-8.9)", -8.0),  # toward zero, unlike INT
        ("=TRUNC(0.45,1)", 0.4),
        ("=TRUNC(0.29,2)", 0.29),  # 0.29*100 is 28.999... in binary
        ("=TRUNC(1234.567,-2)", 1200.0),
        ("=TRUNC(-1234.567,-1)", -1230.0),
        ("=TRUNC(3.14159,3)", 3.141),
        ("=TRUNC(5.5,0.9)", 5.0),  # digits are truncated too
        ('=TRUNC("7.7")', 7.0),
    ],
)
def test_trunc(formula, expected):
    assert run(formula) == pytest.approx(expected)


# ---------------- CELL ----------------


@pytest.mark.parametrize(
    "formula, expected",
    [
        ('=CELL("row",C7)', 7.0),
        ('=CELL("col",C7)', 3.0),
        ('=CELL("COL",S!D2:E9)', 4.0),  # top-left of a range; info type ignores case
        ('=CELL("address",$C$7)', "$C$7"),
        ('=CELL("contents",A5)', 2.0),
        ('=CELL("row",Other!B4)', 4.0),
        ('=CELL("row",A9)+1', 10.0),
    ],
)
def test_cell_info_types_that_depend_on_position(formula, expected):
    assert run(formula) == expected


@pytest.mark.parametrize(
    "formula, reason",
    [
        ('=CELL("filename")', "filename"),
        ('=CELL("filename",A1)', "filename"),
        ('=CELL("format",A1)', "info type format"),
        ('=CELL("row")', "without a reference"),
        ('=CELL("address",Other!A1)', "another sheet"),
        ("=CELL(A1,A2)", "not written as text"),
    ],
)
def test_cell_info_types_we_cannot_know_stay_unsupported(formula, reason):
    with pytest.raises(Unsupported, match=reason):
        compile_formula(formula, "S", None, "Z1")


# ---------------- add-in functions ----------------


@pytest.mark.parametrize(
    "formula",
    [
        "=HPVAL(A1,A2)",
        "=hphea(A1)",
        '=BDP("IBM US Equity","PX_LAST")',
        "=_xll.BDH(A1)",
        "=IFERROR(HPVAL(A1),0)",
        "=1+CIQ(A1)",
    ],
)
def test_add_in_functions_are_reported_as_add_ins(formula):
    with pytest.raises(AddIn):
        compile_formula(formula, "S", None, "Z1")


def test_add_in_list_is_short_and_add_ins_are_unsupported():
    assert {"HPVAL", "HPHEA", "BDP", "BDH", "BDS"} <= set(ADDIN_FUNCTIONS)
    assert issubclass(AddIn, Unsupported)  # callers that only know Unsupported still treat it as unknown
    with pytest.raises(Unsupported, match="function MDETERM"):  # a plain unknown function is not an add-in
        compile_formula("=MDETERM(A1:A3)", "S", None, "Z1")


def test_add_in_status_in_workbook_and_real_file_report(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws["A1"] = 5
    ws["B1"] = "=HPVAL(A1)"
    ws["C1"] = "=B1*2"  # waits for the add-in value
    ws["D1"] = "=C1+1"  # two steps away
    ws["E1"] = "=MDETERM(A1)"
    ws["F1"] = "=E1+1"
    path = tmp_path / "addin.xlsx"
    wb.save(path)
    cells = parse_workbook(path)["cells"]
    assert cells["Sheet!B1"]["status"] == "add-in: HPVAL (Hyperion)"
    assert cells["Sheet!C1"]["status"] == "blocked: depends on Sheet!B1 (add-in)"
    assert cells["Sheet!D1"]["status"] == "blocked: depends on Sheet!C1 (add-in)"
    assert cells["Sheet!E1"]["status"] == "unsupported: function MDETERM"
    assert cells["Sheet!F1"]["status"] == "blocked: depends on Sheet!E1"

    kinds = [_status_kind(cells[f"Sheet!{c}1"]["status"]) for c in "BCDEF"]
    assert kinds == [
        "add-in function HPVAL",
        "blocked by an add-in value",
        "blocked by an add-in value",
        "unsupported function MDETERM",
        "blocked by an uncomputed input",
    ]


def test_summary_separates_add_ins_from_unsupported_functions():
    row = {
        "file": "x.xlsx",
        "outcome": "ok",
        "formulas": 10,
        "values_computed": 5,
        "cells": 20,
        "parse_seconds": 0.1,
        "seconds": 0.1,
        "agree": 5,
        "disagree": 0,
        "findings": [],
        "mismatch_functions": {},
        "functions": {},
        "formula_status": {
            "add-in function HPVAL": 2,
            "blocked by an add-in value": 1,
            "unsupported function MDETERM": 1,
            "blocked by an uncomputed input": 1,
        },
    }
    s = summarize([row])
    assert s["add_in_functions"] == {"add-in function HPVAL": 2}
    assert s["add_in_formulas"] == 3
    assert s["unsupported_functions"] == {"unsupported function MDETERM": 1}


def test_unsupported_reason_drops_the_explanation_in_brackets():
    assert _status_kind("unsupported: CELL filename (the path the file was saved at)") == "unsupported: CELL filename"


def _with_saved_values(path, saved: dict[str, str]) -> None:
    """Write cached results into formula cells, as Excel does when it saves (openpyxl writes none)."""
    import zipfile

    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    xml = files["xl/worksheets/sheet1.xml"].decode()
    for addr, value in saved.items():
        start = xml.index(f'<c r="{addr}"')
        end = xml.index("</c>", start)
        if value.startswith("#"):  # an error value is marked as one
            xml = xml[:start] + f'<c r="{addr}" t="e"' + xml[start + len(f'<c r="{addr}"') :]
            end = xml.index("</c>", start)
        xml = (
            xml[:start]
            + xml[start:end].replace("<v></v>", f"<v>{value}</v>").replace("<v />", f"<v>{value}</v>")
            + xml[end:]
        )
    files["xl/worksheets/sheet1.xml"] = xml.encode()
    with zipfile.ZipFile(path, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)


def test_add_in_saved_value_is_used_as_a_data_feed_value(tmp_path):
    from tieout.graph.build import _value_source
    from tieout.review.diff import cell_value

    wb = Workbook()
    ws = wb.active
    ws["A1"] = 5
    ws["B1"] = "=HPVAL(A1)"
    ws["C1"] = "=B1*2"
    ws["D1"] = "=_xll.BDP(A1)"  # saved as an error: no usable value
    ws["E1"] = "=D1+1"
    ws["F1"] = '="HPVAL(A1) is the feed"'  # names an add-in only inside a text: not fed
    path = tmp_path / "feed.xlsx"
    wb.save(path)
    _with_saved_values(path, {"B1": "123.5", "C1": "999", "D1": "#N/A", "F1": "7"})

    cells = parse_workbook(path)["cells"]
    b1 = cells["Sheet!B1"]
    assert b1["status"] == "add-in: HPVAL (Hyperion)" and b1["feed_value"] == 123.5
    assert cell_value(b1) == 123.5 and "computed" not in b1
    assert _value_source(b1) == "data feed: HPVAL (Hyperion), value as last saved"
    assert (
        cells["Sheet!C1"]["status"] == "ok" and cells["Sheet!C1"]["computed"] == 247.0
    )  # recalculated, not the saved 999
    assert "feed_value" not in cells["Sheet!C1"]  # only add-in cells keep a saved value
    assert "feed_value" not in cells["Sheet!D1"]
    assert cells["Sheet!E1"]["status"] == "blocked: depends on Sheet!D1 (add-in)"
    f1 = cells["Sheet!F1"]
    assert "feed_value" not in f1 and _value_source(f1) is None and cell_value(f1) == "HPVAL(A1) is the feed"
