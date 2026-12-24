"""Inserted and removed rows and columns must not look like edits to every cell they move."""

import re
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from tieout.parser.workbook import parse_path, parse_workbook, recalculate
from tieout.review.align import align, layout_changes, match, move_formula
from tieout.review.context import build_packs, proposed_fix
from tieout.review.diff import diff_workbooks, version_chains
from tieout.review.rules import review_firm, version_rules
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]
REF = re.compile(r"((?:'[^']+'|[A-Za-z_]\w*)!)?(\$?)([A-Z]{1,2})(\$?)(\d+)(?::(\$?)([A-Z]{1,2})(\$?)(\d+))?(?![\d(])")


def insert(src: Path, dst: Path, sheet: str, axis: str, at: int) -> Path:
    """Insert one empty row or column as Excel does (openpyxl moves cells but not references).

    Written with a regular expression on purpose, so it shares no code with align.py.
    """

    def point(c, r):
        if axis == "row":
            return c, str(int(r) + (int(r) >= at))
        n = column_index_from_string(c)
        return get_column_letter(n + (n >= at)), r

    def shift(formula, own):
        def one(m):
            if ((m[1] or "").strip("!'") or own) != sheet:
                return m[0]
            c, r = point(m[3], m[5])
            out = f"{m[1] or ''}{m[2]}{c}{m[4]}{r}"
            if m[7]:
                c, r = point(m[7], m[9])
                out += f":{m[6]}{c}{m[8]}{r}"
            return out

        return REF.sub(one, formula)

    wb = load_workbook(src)
    for ws in wb:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("=") and "[" not in c.value:
                    c.value = shift(c.value, ws.title)
    (wb[sheet].insert_rows if axis == "row" else wb[sheet].insert_cols)(at)
    wb.save(dst)
    return dst


def _model(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Calc"
    rows = [
        ["Model", 2024, 2025, 2026],
        ["Price", 10, 11, 12],
        ["Units", 5, 6, 7],
        ["Revenue", "=B2*B3", "=C2*C3", "=D2*D3"],
        ["Cost", 20, 25, 30],
        ["Profit", "=B4-B5", "=C4-C5", "=D4-D5"],
        ["Total", "=SUM(B6:D6)"],
        ["Share price", 40],
    ]
    for r in rows:
        ws.append(r)
    out = wb.create_sheet("Out")
    out["A1"], out["B1"] = "Target price", "=Calc!$B$7/Calc!B8"
    wb.save(path)
    return path


@pytest.mark.parametrize("axis, at", [("row", 1), ("row", 3), ("row", 6), ("row", 8), ("col", 1), ("col", 3)])
def test_an_empty_row_or_column_is_not_a_change(tmp_path, axis, at):
    old = _model(tmp_path / "ABC_v1.xlsx")
    new = insert(old, tmp_path / "ABC_v2.xlsx", "Calc", axis, at)
    assert diff_workbooks(parse_workbook(old), parse_workbook(new)) == []


def test_edits_are_found_next_to_an_inserted_row(tmp_path):
    old = _model(tmp_path / "ABC_v1.xlsx")
    new = insert(old, tmp_path / "ABC_v2.xlsx", "Calc", "row", 5)
    wb = load_workbook(new)
    ws = wb["Calc"]
    ws["A5"], ws["B5"] = "Discounts", 3  # the new row
    ws["C7"] = 99  # profit, was =C4-C5 before the insertion
    ws["B2"] = 10.5
    ws["B8"] = "=SUM(B7:C7)"
    wb.save(new)
    a, b = parse_workbook(old), parse_workbook(new)
    ch = {c["cell"]: c for c in diff_workbooks(a, b) if c["kind"] != "output_changed"}
    assert {k: c["kind"] for k, c in ch.items()} == {
        "Calc!B2": "input_changed",
        "Calc!B5": "added",
        "Calc!C7": "formula_to_value",
        "Calc!B8": "formula_changed",
    }
    assert ch["Calc!C7"]["old_cell"] == "Calc!C6"
    assert ch["Calc!C7"]["old_formula"] == "=C4-C6"  # in the new version's addresses
    assert ch["Calc!B8"]["old_formula"] == "=SUM(B7:D7)"
    assert layout_changes(align(a, b)) == [{"sheet": "Calc", "axis": "rows", "added": ["5"], "removed": []}]
    # the finding's proposed fix can be pasted into the new version
    (f,) = version_rules(a, b)
    assert (f.cell, f.evidence["previous_cell"]) == ("Calc!C7", "Calc!C6")
    overrides, _ = proposed_fix(f, b)
    assert recalculate(b, overrides)["Calc!C7"]["computed"] == 11 * 6 - 25


def test_context_pack_quotes_the_old_cell_not_its_old_neighbour(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    old = _model(models / "ABC_v1.xlsx")
    new = insert(old, models / "ABC_v2.xlsx", "Calc", "row", 5)
    wb = load_workbook(new)
    wb["Calc"]["C7"] = 99
    wb.save(new)
    findings = [f for f in review_firm(tmp_path) if f.rule == "hardcode_over_formula"]
    (pack,) = build_packs(tmp_path, findings)
    (fact,) = [f for f in pack.facts if "previous version" in f.text]
    assert (fact.value, fact.source) == (41, "Calc!C6@ABC_v1.xlsx")


def test_removed_row(tmp_path):
    new = _model(tmp_path / "ABC_v2.xlsx")
    old = insert(new, tmp_path / "ABC_v1.xlsx", "Calc", "row", 5)
    wb = load_workbook(old)
    wb["Calc"]["A5"], wb["Calc"]["B5"] = "Discounts", 3
    wb.save(old)
    assert [(c["cell"], c["kind"]) for c in diff_workbooks(parse_workbook(old), parse_workbook(new))] == [
        ("Calc!B5", "removed")
    ]


def test_same_text_but_different_cell_is_a_formula_change(tmp_path):
    """After an insertion Excel would have written =B9; a formula still saying =B8 now reads another row."""
    old = _model(tmp_path / "ABC_v1.xlsx")
    new = insert(old, tmp_path / "ABC_v2.xlsx", "Calc", "row", 2)
    wb = load_workbook(new)
    wb["Out"]["B1"] = "=Calc!$B$8/Calc!B8"
    wb.save(new)
    kinds = {c["cell"]: c["kind"] for c in diff_workbooks(parse_workbook(old), parse_workbook(new))}
    assert kinds == {"Out!B1": "formula_changed"}


def test_references_are_moved_like_excel(tmp_path):
    old = _model(tmp_path / "ABC_v1.xlsx")
    maps = align(parse_workbook(old), parse_workbook(insert(old, tmp_path / "ABC_v2.xlsx", "Calc", "row", 3)))
    cases = {
        "=SUM(B2:B5)*Calc!$B$8": "=SUM(B2:B6)*Calc!$B$9",
        "=SUM($3:$5)+SUM(B:B)": "=SUM($4:$6)+SUM(B:B)",
        "='[x.xlsx]Calc'!B8+Out!B8+TAX+LOG10(B8)": "='[x.xlsx]Calc'!B8+Out!B8+TAX+LOG10(B9)",
        '=IF(B8>1,"B8","")': '=IF(B9>1,"B8","")',
    }
    assert {f: move_formula(f, "Calc", maps) for f in cases} == cases


def test_match_pairs_in_order():
    def sig(s):
        return [(x,) for x in s.split()]

    assert match(sig("a b c"), sig("a x b c")) == [(0, 0), (1, 2), (2, 3)]
    assert match(sig("a b c"), sig("a B c")) == [(0, 0), (1, 1), (2, 2)]  # relabelled
    # repeated labels (one "total" per section) are told apart by the unique headers around them
    assert match(sig("s1 rev total s2 rev total"), sig("s1 rev new total s2 rev total")) == [
        (0, 0),
        (1, 1),
        (2, 3),
        (3, 4),
        (4, 5),
        (5, 6),
    ]
    assert match(sig("wacc_rate growth"), sig("tax wacc_rates growth")) == [(0, 1), (1, 2)]  # added and relabelled


@pytest.mark.parametrize("plant_bugs", [True, False])
def test_firm_findings_survive_an_inserted_row(tmp_path, plant_bugs):
    """Insert a row at the top of Valuation in the newest version of every model: same findings, moved cells."""
    firm = tmp_path / "firm"
    generate(firm, seed=4, universe="seed", root=ROOT, plant_bugs=plant_bugs)
    before = review_firm(firm)
    newest = {c[-1]["file"] for c in version_chains(parse_path(firm / "models")).values()}
    for name in newest:
        path = firm / "models" / name
        insert(path, path, "Valuation", "row", 5)

    def moved(f):
        if f.file in newest and f.cell and f.cell.startswith("Valuation!"):
            col, row = re.match(r"Valuation!([A-Z]+)(\d+)", f.cell).groups()
            return f"Valuation!{col}{int(row) + (int(row) >= 5)}"
        return f.cell

    def key(cell, f):
        return (f.rule, f.file, cell or "", f.trade_id or "")

    assert sorted(key(f.cell, f) for f in review_firm(firm)) == sorted(key(moved(f), f) for f in before)
    assert len(before) == (11 if plant_bugs else 0)
