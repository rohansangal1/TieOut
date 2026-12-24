"""Whole-column and whole-row ranges (`SUM(B:B)`, `VLOOKUP(x, A:D, 2, 0)`, `SUM(3:3)`)."""

import time
from pathlib import Path

import pytest
from openpyxl import Workbook

from tieout.parser.evaluate import Unsupported, compile_formula, evaluate
from tieout.parser.refs import formula_refs, parse_reference, range_bounds
from tieout.parser.workbook import parse_workbook, recalculate


def _book(tmp_path: Path, build) -> dict:
    wb = Workbook()
    build(wb)
    path = tmp_path / "book.xlsx"
    wb.save(path)
    return parse_workbook(path)


def _data(wb) -> None:
    """Data!A1:C5 a small price table with a header; Calc holds the formulas."""
    ws = wb.active
    ws.title = "Data"
    rows = [("Fruit", "Price", "Qty"), ("Apples", 0.69, 40), ("Bananas", 0.34, 38), ("Lemons", 0.55, 15)]
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row, 1):
            ws.cell(r, c, v)
    ws["A6"], ws["B6"] = "Pears", 0.59  # row 5 left blank on purpose; C6 blank too


def test_references_are_recognised():
    for text, bounds in [
        ("B:B", (2, 1, 2, 1_048_576)),
        ("$B:$D", (2, 1, 4, 1_048_576)),
        ("3:3", (1, 3, 16_384, 3)),
        ("$2:$5", (1, 2, 16_384, 5)),
        ("D:B", (2, 1, 4, 1_048_576)),  # written backwards
    ]:
        assert range_bounds(text) == bounds
    for text in ["0:0", "A:XFE", "1:1048577", "A1", "12.5"]:
        assert range_bounds(text) is None
    ref = parse_reference("'My Data'!$A:$A", "Calc")
    assert (ref.kind, ref.sheet, ref.target) == ("whole", "My Data", "My Data!A:A")
    ref = parse_reference("Sheet2!2:5", "Calc")
    assert (ref.kind, ref.target) == ("whole", "Sheet2!2:5")
    assert parse_reference("0:0", "Calc").kind == "unknown"
    refs = formula_refs('=SUMIF(A:A,"12:30",B:B)+COUNTA(3:3)', "S").references
    assert [r.target for r in refs] == ["S!A:A", "S!B:B", "S!3:3"]  # "12:30" in quotes is text, not a range


def test_sum_average_counta_over_columns(tmp_path):
    def build(wb):
        _data(wb)
        calc = wb.create_sheet("Calc")
        calc["A1"] = "=SUM(Data!B:B)"
        calc["A2"] = "=AVERAGE(Data!B:B)"  # header text and the blank row are skipped
        calc["A3"] = "=COUNTA(Data!A:A)"
        calc["A4"] = "=COUNT(Data!$B:$C)"
        calc["A5"] = "=MAX(Data!C:C)"
        calc["A6"] = "=COUNTBLANK(Data!C:C)"  # counts all the blank cells of the column
        calc["A7"] = "=ROWS(Data!A:A)"
        calc["A8"] = "=SUM(Data!B:B)*2"

    cells = _book(tmp_path, build)["cells"]
    assert cells["Calc!A1"]["computed"] == pytest.approx(0.69 + 0.34 + 0.55 + 0.59)
    assert cells["Calc!A2"]["computed"] == pytest.approx((0.69 + 0.34 + 0.55 + 0.59) / 4)
    assert cells["Calc!A3"]["computed"] == 5.0
    assert cells["Calc!A4"]["computed"] == 7.0
    assert cells["Calc!A5"]["computed"] == 40.0
    assert cells["Calc!A6"]["computed"] == 1_048_576 - 4
    assert cells["Calc!A7"]["computed"] == 1_048_576
    assert cells["Calc!A8"]["computed"] == pytest.approx(2 * (0.69 + 0.34 + 0.55 + 0.59))


def test_lookups_and_conditionals_over_columns(tmp_path):
    def build(wb):
        _data(wb)
        calc = wb.create_sheet("Calc")
        calc["A1"] = '=VLOOKUP("Lemons",Data!A:C,3,0)'
        calc["A2"] = '=MATCH("Lemons",Data!A:A,0)'  # position counts from row 1
        calc["A3"] = '=INDEX(Data!B:B,MATCH("Bananas",Data!$A:$A,0))'
        calc["A4"] = '=SUMIF(Data!A:A,"<>Apples",Data!B:B)'
        calc["A5"] = '=COUNTIF(Data!C:C,">20")'
        calc["A6"] = '=SUMIFS(Data!C:C,Data!B:B,">0.5")'
        calc["A7"] = "=SUMPRODUCT(Data!B:B,Data!C:C)"
        calc["A8"] = '=VLOOKUP("Pears",Data!A:E,5,0)'  # column E is empty: blank shows as 0
        calc["A9"] = "=INDEX(Data!A:A,500)"  # far below the last cell: blank, not #REF!
        calc["A10"] = '=MATCH("Kiwi",Data!A:A,0)'

    cells = _book(tmp_path, build)["cells"]
    assert cells["Calc!A1"]["computed"] == 15.0
    assert cells["Calc!A2"]["computed"] == 4.0
    assert cells["Calc!A3"]["computed"] == pytest.approx(0.34)
    assert cells["Calc!A4"]["computed"] == pytest.approx(0.34 + 0.55 + 0.59)
    assert cells["Calc!A5"]["computed"] == 2.0
    assert cells["Calc!A6"]["computed"] == 55.0
    assert cells["Calc!A7"]["computed"] == pytest.approx(0.69 * 40 + 0.34 * 38 + 0.55 * 15)
    assert cells["Calc!A8"]["computed"] == 0.0
    assert cells["Calc!A9"]["computed"] == 0.0
    assert cells["Calc!A10"]["status"].startswith("error: #N/A")


def test_columns_on_other_sheets_line_up(tmp_path):
    def build(wb):
        _data(wb)
        keys = wb.create_sheet("Keys")
        keys["A1"], keys["A2"] = "x", "y"  # shorter than the Data sheet
        quoted = wb.create_sheet("My Prices")
        quoted["A1"], quoted["A2"] = 10, 20
        calc = wb.create_sheet("Calc")
        calc["A1"] = '=SUMIF(Keys!A:A,"y",Data!B:B)'  # Keys!A2 lines up with Data!B2
        calc["A2"] = "=SUM('My Prices'!A:A)"
        calc["A3"] = "=SUM(Empty!A:A)"  # a sheet with no cells reads as blank

    cells = _book(tmp_path, build)["cells"]
    assert cells["Calc!A1"]["computed"] == pytest.approx(0.69)
    assert cells["Calc!A2"]["computed"] == 30.0
    assert cells["Calc!A3"]["computed"] == 0.0


def test_row_ranges(tmp_path):
    def build(wb):
        ws = wb.active
        ws.title = "S"
        for c, v in enumerate([1, 2, 3, None, 5], 1):
            ws.cell(3, c, v)
        ws.cell(4, 2, 10)
        ws.cell(5, 7, 100)
        ws["A10"] = "=SUM(3:3)"
        ws["B10"] = "=SUM($3:$5)"
        ws["C10"] = "=HLOOKUP(3,3:4,2,0)"  # the 3 in row 3 sits above a blank
        ws["D10"] = "=COLUMNS(3:3)"

    cells = _book(tmp_path, build)["cells"]
    assert cells["S!A10"]["computed"] == 11.0
    assert cells["S!B10"]["computed"] == 121.0
    assert cells["S!C10"]["computed"] == 0.0
    assert cells["S!D10"]["computed"] == 16_384


def test_edges_go_through_one_range_node(tmp_path):
    def build(wb):
        _data(wb)
        calc = wb.create_sheet("Calc")
        calc["A1"] = "=SUM(Data!B:B)"
        calc["A2"] = "=SUM(Data!$B:$B)+1"  # same column: same node, member edges written once
        calc["A3"] = "=A1*2"

    r = _book(tmp_path, build)
    edges = [tuple(e) for e in r["edges"]]
    node = "whole:Data!B:B"
    assert ("Calc!A1", node) in edges and ("Calc!A2", node) in edges
    members = [d for s, d in edges if s == node]
    assert members == ["Data!B1", "Data!B2", "Data!B3", "Data!B4", "Data!B6"]  # only cells that exist
    assert len(edges) == len(set(edges))
    assert r["stats"]["unexpanded_ranges"] == 2
    assert r["cells"]["Calc!A3"]["computed"] == pytest.approx(2 * (0.69 + 0.34 + 0.55 + 0.59))


def test_formulas_in_the_column_are_computed_first(tmp_path):
    def build(wb):
        ws = wb.active
        ws.title = "S"
        ws["B1"], ws["B2"] = 1, 2
        ws["B3"] = "=B1+B2"  # a formula inside the summed column
        ws["D1"] = "=SUM(B:B)"
        ws["B4"] = "=SUM(B:B)"  # inside its own column: circular, as in Excel

    cells = _book(tmp_path, build)["cells"]
    assert cells["S!B3"]["computed"] == 3.0
    assert cells["S!B4"]["status"] == "error: circular reference"
    # D1 reads the column that holds the loop, so like any cell downstream of a loop it is not computed
    assert cells["S!D1"]["status"] == "error: circular reference"


def test_what_if_recalculation_sees_new_cells_in_the_column(tmp_path):
    def build(wb):
        ws = wb.active
        ws.title = "S"
        ws["A1"], ws["A2"] = 1, 2
        ws["C1"] = "=SUM(A:A)"

    parsed = _book(tmp_path, build)
    cells = recalculate(parsed, {"S!A50": {"value": 10}})
    assert cells["S!C1"]["computed"] == 13.0


def test_column_on_a_small_sheet_does_not_visit_a_million_rows(tmp_path):
    def build(wb):
        ws = wb.active
        ws.title = "S"
        for r in range(1, 21):
            ws.cell(r, 1, r)
        for r in range(1, 201):  # 200 formulas, each over three whole columns
            ws.cell(r, 5, f'=SUMIF($A:$A,">"&A{r % 20 + 1},$A:$A)+COUNTA(B:D)+SUM(300:300)')

    seen: list[str] = []
    started = time.perf_counter()
    cells = _book(tmp_path, build)["cells"]
    assert time.perf_counter() - started < 5
    assert cells["S!E1"]["computed"] == pytest.approx(sum(range(3, 21)))

    # and the evaluator asks for cells only up to the last one that exists
    expr = compile_formula("=SUM(A:A)", "S")
    total = evaluate(
        expr,
        lambda k: seen.append(k) or 1.0,
        extent=lambda sheet, c1, r1, c2, r2: (20, 1),
    )
    assert total == 20.0 and len(seen) == 20


def test_without_sheet_cells_a_column_is_unsupported():
    with pytest.raises(Unsupported):
        evaluate(compile_formula("=SUM(A:A)", "S"), lambda k: 0.0)


def test_knowledge_graph_has_a_range_node(tmp_path):
    from tieout.graph.build import build_graph
    from tieout.graph.query import lineage, ripple

    wb = Workbook()
    _data(wb)
    calc = wb.create_sheet("Calc")
    calc["A1"] = "=SUM(Data!B:B)"
    calc["A2"] = "=A1*2"
    calc["A3"] = "=SUM(Data!Z:Z)"  # an empty column
    (tmp_path / "models").mkdir()
    wb.save(tmp_path / "models" / "FRUT_DCF_v1.xlsx")

    g = build_graph(tmp_path, tenant="t1")
    rid = "range:FRUT:v1:Data!B:B"
    nodes = {n["id"]: n for n in g["nodes"]}
    assert nodes[rid]["label"] == "Range" and nodes[rid]["ref"] == "B:B" and nodes[rid]["tenant_id"] == "t1"
    deps = {(e["src"], e["dst"]) for e in g["edges"] if e["rel"] == "DEPENDS_ON"}
    assert ("cell:FRUT:v1:Calc!A1", rid) in deps
    assert (rid, "cell:FRUT:v1:Data!B2") in deps
    assert not any("whole:" in e["src"] or "whole:" in e["dst"] for e in g["edges"])

    up = lineage(g, "cell:FRUT:v1:Calc!A2")
    inputs = {n["id"] for n in up["inputs"]}
    assert "cell:FRUT:v1:Data!B2" in inputs and rid not in inputs
    assert up["cells_in_between"] == 1  # Calc!A1; the range node is not a cell
    assert lineage(g, "cell:FRUT:v1:Calc!A3")["inputs"] == []  # an empty column is not an input
    down = ripple(g, "cell:FRUT:v1:Data!B2")
    assert down["downstream_cells"] == 2  # Calc!A1 and Calc!A2; the range node is not a cell


def test_graph_score_follows_edges_through_a_range_node():
    from tieout.eval.graph_eval import compare

    cell = lambda i: {"id": f"cell:T:v1:S!B{i}", "label": "Cell"}  # noqa: E731
    rid = "range:T:v1:S!B:B"
    product = {
        "nodes": [cell(1), cell(2), cell(3), {"id": rid, "label": "Range"}],
        "edges": [
            {"src": "cell:T:v1:S!B1", "rel": "DEPENDS_ON", "dst": rid},
            {"src": rid, "rel": "DEPENDS_ON", "dst": "cell:T:v1:S!B2"},
            {"src": rid, "rel": "DEPENDS_ON", "dst": "cell:T:v1:S!B3"},
        ],
    }
    truth = {
        "nodes": [cell(1), cell(2), cell(3)],
        "edges": [
            {"src": "cell:T:v1:S!B1", "rel": "DEPENDS_ON", "dst": "cell:T:v1:S!B2"},
            {"src": "cell:T:v1:S!B1", "rel": "DEPENDS_ON", "dst": "cell:T:v1:S!B3"},
        ],
    }
    out = compare(product, truth)
    assert out["edges"]["DEPENDS_ON"] == {"truth": 2, "product": 2, "matched": 2}
    assert "Range" not in out["nodes"]
