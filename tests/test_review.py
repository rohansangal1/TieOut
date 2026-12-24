import shutil
from pathlib import Path

from openpyxl import Workbook

from tieout.eval.review_eval import run
from tieout.parser.workbook import parse_workbook
from tieout.review.diff import diff_workbooks, version_chains
from tieout.review.rules import (
    external_links,
    inconsistent_row_formulas,
    percent_outliers,
    review_firm,
    short_sum_ranges,
)
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]


def _row_model(path: Path, *, middle: str, total: str, margin: float, price) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Calc"
    ws["A1"], ws["A2"], ws["A3"] = "Revenue", "Cost", "Profit"
    for i, col in enumerate("BCDEF"):
        ws[f"{col}1"] = 100 + i
        ws[f"{col}2"] = 40 + i
        ws[f"{col}3"] = f"={col}1-{col}2"
    ws["D3"] = middle
    ws["A5"], ws["B5"] = "Total profit", total
    ws["A6"], ws["B6"] = "Margin", margin
    ws["B6"].number_format = "0.0%"
    ws["A7"], ws["B7"] = "Share price", price
    wb.save(path)
    return path


def test_diff_kinds(tmp_path):
    old = parse_workbook(
        _row_model(tmp_path / "OLD_v1.xlsx", middle="=D1-D2", total="=SUM(B3:F3)", margin=0.2, price="=B5/10")
    )
    new = parse_workbook(
        _row_model(tmp_path / "OLD_v2.xlsx", middle="=D1-D2", total="=SUM(B3:E3)", margin=0.25, price=33.3)
    )
    kinds = {c["cell"]: c["kind"] for c in diff_workbooks(old, new)}
    assert kinds["Calc!B5"] == "formula_changed"
    assert kinds["Calc!B6"] == "input_changed"
    assert kinds["Calc!B7"] == "formula_to_value"


def test_model_rules_on_handmade_workbook(tmp_path):
    p = parse_workbook(
        _row_model(
            tmp_path / "X_v1.xlsx", middle="=D1+D2", total="=SUM(B3:E3)", margin=18, price="='[feed.xlsx]Prices'!B4"
        )
    )
    assert [f.cell for f in inconsistent_row_formulas(p)] == ["Calc!D3"]
    assert [f.cell for f in short_sum_ranges(p)] == ["Calc!B5"]
    assert [f.cell for f in percent_outliers(p)] == ["Calc!B6"]
    links = external_links(p, {"X_v1.xlsx"})
    assert links[0].cell == "Calc!B7" and links[0].evidence["missing"] is True


def test_version_chains_skip_duplicates(tmp_path):
    a = parse_workbook(_row_model(tmp_path / "ABC_v1.xlsx", middle="=D1-D2", total="=SUM(B3:F3)", margin=0.2, price=1))
    b = dict(parse_workbook(tmp_path / "ABC_v1.xlsx"), file="Copy of ABC_v1.xlsx", duplicate_of="ABC_v1.xlsx")
    assert [p["file"] for p in version_chains([a, b])["ABC"]] == ["ABC_v1.xlsx"]


def test_review_catches_planted_bugs_and_is_quiet_on_clean_twin(tmp_path):
    firm, clean = tmp_path / "firm", tmp_path / "clean"
    generate(firm, seed=4, universe="seed", root=ROOT)
    generate(clean, seed=4, universe="seed", root=ROOT, plant_bugs=False)
    s = run(firm=firm)
    assert s["bugs_caught"] == s["bugs_planted"] == 11
    assert s["false_alarms"] == 0
    assert run(firm=clean)["findings"] == 0


def test_review_never_reads_answer_key(tmp_path):
    firm = tmp_path / "firm"
    generate(firm, seed=4, universe="seed", root=ROOT)
    with_key = len(review_firm(firm))
    shutil.rmtree(firm / "answer_key")
    assert len(review_firm(firm)) == with_key


def test_a_different_typed_number_is_not_an_inconsistent_formula(tmp_path):
    """Days in the month and rates differ along a row on purpose; references and signs do not."""

    def flagged(middle):
        wb = Workbook()
        ws = wb.active
        ws.title = "S"
        for i, col in enumerate("BCD"):
            ws[f"{col}1"] = 100 + i
            ws[f"{col}2"] = f"=ROUND(({col}1/365)*31,4)"
        ws["C2"] = middle
        wb.save(tmp_path / "x.xlsx")
        return [f.cell for f in inconsistent_row_formulas(parse_workbook(tmp_path / "x.xlsx"))]

    assert flagged("=ROUND((C1/365)*30,4)") == []
    assert flagged("=ROUND((B1/365)*31,4)") == ["S!C2"]  # wrong cell
    assert flagged("=ROUND((C1/365)*-31,4)") == ["S!C2"]  # wrong sign
    assert flagged("=ROUND((C1/365)*31,4)+5") == ["S!C2"]  # an added plug number
