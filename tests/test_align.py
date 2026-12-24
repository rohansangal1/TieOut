"""Inserted and removed rows and columns must not look like edits to every cell they move."""

import re
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from tieout.parser.workbook import parse_path, parse_workbook, recalculate
from tieout.review.align import AxisMap, align, layout_changes, match, move_formula, renamed_sheets, same_formula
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
    assert layout_changes(align(a, b)) == ["Calc: rows 1 added (5)"]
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


# ---------------- renamed sheets and moved rows ----------------


def _rows_model(path: Path, order: list[str], **cells) -> Path:
    """Labelled rows in any order; formulas name rows as {Label}, filled in with each row's number."""
    rows = {
        "Price": [10, 11, 12],
        "Units": [5, 6, 7],
        "Fees": [1, 2, 3],
        "Rent": [4, 5, 6],
        "Wages": [7, 8, 9],
        "Total": ["=SUM(B{lo}:B{hi})", "=SUM(C{lo}:C{hi})", "=SUM(D{lo}:D{hi})"],
        "Profit": ["=B{Price}*B{Units}-B{Total}", "=C{Price}*C{Units}-C{Total}", "=D{Price}*D{Units}-D{Total}"],
    }
    at = {label: i for i, label in enumerate(order, 2)}
    costs = [at[x] for x in ("Fees", "Rent", "Wages")]
    wb = Workbook()
    ws = wb.active
    ws.title = "Calc"
    ws.append(["Model", 2024, 2025, 2026])
    for label in order:
        values = [v.format(lo=min(costs), hi=max(costs), **at) if isinstance(v, str) else v for v in rows[label]]
        ws.append([label, *values])
    for addr, v in cells.items():
        ws[addr] = v
    wb.save(path)
    return path


ORDER = ["Price", "Units", "Fees", "Rent", "Wages", "Total", "Profit"]


@pytest.mark.parametrize(
    "order",
    [
        ["Units", "Price", "Fees", "Rent", "Wages", "Total", "Profit"],  # neighbours swapped
        ["Price", "Units", "Wages", "Fees", "Rent", "Total", "Profit"],  # the end of a summed range moved inside it
        ["Price", "Units", "Rent", "Wages", "Fees", "Total", "Profit"],  # its start too
        ["Profit", "Price", "Units", "Fees", "Rent", "Wages", "Total"],  # last row to the top
        ["Fees", "Rent", "Wages", "Total", "Price", "Units", "Profit"],  # a whole block
    ],
)
def test_moved_rows_are_not_changes(tmp_path, order):
    a = parse_workbook(_rows_model(tmp_path / "ABC_v1.xlsx", ORDER))
    b = parse_workbook(_rows_model(tmp_path / "ABC_v2.xlsx", order))
    assert diff_workbooks(a, b) == []
    assert "moved" in layout_changes(align(a, b))[0]


def test_an_edit_in_a_moved_row_is_found(tmp_path):
    a = parse_workbook(_rows_model(tmp_path / "ABC_v1.xlsx", ORDER))
    order = ["Profit", *ORDER[:-1]]
    b = parse_workbook(_rows_model(tmp_path / "ABC_v2.xlsx", order, C2=99))  # 2025 profit typed over
    (f,) = version_rules(a, b)
    assert (f.rule, f.cell, f.evidence["previous_cell"]) == ("hardcode_over_formula", "Calc!C2", "Calc!C8")
    assert f.evidence["old_formula"] == "=C3*C4-C8"


def test_a_row_moved_out_of_a_sum_changes_the_sum(tmp_path):
    a = parse_workbook(_rows_model(tmp_path / "ABC_v1.xlsx", ORDER))
    order = ["Price", "Units", "Fees", "Rent", "Total", "Profit", "Wages"]
    new = _rows_model(tmp_path / "ABC_v2.xlsx", order)
    wb = load_workbook(new)
    for col in "BCD":
        wb["Calc"][f"{col}6"] = f"=SUM({col}4:{col}5)"
    wb.save(new)
    changes = diff_workbooks(a, parse_workbook(new))
    # the total and profit moved: a real effect the reader must see, though no formula was retyped
    assert {c["kind"] for c in changes} == {"output_changed"}
    assert {c["label"] for c in changes} == {"Total", "Profit"}


def test_span_of_a_range():
    m = AxisMap({2: 2, 3: 9, 4: 3, 5: 4, 9: 8}, removed=[6], relocated=[3])
    assert m.span(2, 5) == (2, 4)  # row 3 left the range
    assert m.span(4, 6) == (3, 4)  # row 6 was deleted
    assert m.span(3, 3) == (9, 9)
    assert m.span(6, 6) is None
    assert m.span(2, 7) == (2, 6)  # ends on an empty row


@pytest.mark.parametrize("name", ["Costs", "Cost build", "Bob's costs"])
def test_renamed_sheet_is_not_a_change(tmp_path, name):
    old = _model(tmp_path / "ABC_v1.xlsx")
    wb = load_workbook(old)
    wb["Calc"].title = name
    quoted = name if name.isalpha() else "'" + name.replace("'", "''") + "'"
    wb["Out"]["B1"] = f"={quoted}!$B$7/{quoted}!B8"
    wb.save(tmp_path / "ABC_v2.xlsx")
    a, b = parse_workbook(old), parse_workbook(tmp_path / "ABC_v2.xlsx")
    assert diff_workbooks(a, b) == []
    assert layout_changes(align(a, b)) == [f"{name}: renamed from Calc"]


def test_edits_in_a_renamed_sheet_with_an_inserted_row(tmp_path):
    old = _model(tmp_path / "ABC_v1.xlsx")
    new = insert(old, tmp_path / "ABC_v2.xlsx", "Calc", "row", 5)
    wb = load_workbook(new)
    wb["Calc"]["C7"] = 99
    wb["Calc"].title = "Costs"
    wb["Out"]["B1"] = "='Costs'!$B$8/Costs!B9"  # Excel would not quote this name; other programs do
    wb.save(new)
    a, b = parse_workbook(old), parse_workbook(new)
    (f,) = version_rules(a, b)
    assert (f.cell, f.evidence["previous_cell"], f.evidence["old_formula"]) == ("Costs!C7", "Calc!C6", "=C4-C6")
    assert "formula_changed" not in {c["kind"] for c in diff_workbooks(a, b)}


def test_tabs_from_one_template_are_told_apart_by_their_numbers(tmp_path):
    def book(path, tabs):
        wb = Workbook()
        wb.remove(wb.active)
        for title, base in tabs:
            ws = wb.create_sheet(title)
            for i, label in enumerate(("Revenue", "Cost", "Margin")):
                ws.append([label, base + i, base + 10 * i])
        wb.save(path)
        return parse_workbook(path)

    a = book(tmp_path / "A_v1.xlsx", [("Seg 1", 100), ("Seg 2", 500), ("Old notes", 7)])
    b = book(tmp_path / "A_v2.xlsx", [("Europe", 500), ("Asia", 100), ("Old notes", 7)])
    assert renamed_sheets(a, b) == {"Seg 1": "Asia", "Seg 2": "Europe"}


def test_an_unrelated_new_sheet_is_not_a_rename(tmp_path):
    old = _model(tmp_path / "ABC_v1.xlsx")
    wb = load_workbook(old)
    wb.remove(wb["Out"])
    wb.create_sheet("Comps").append(["Peer multiple", 12])
    wb.save(tmp_path / "ABC_v2.xlsx")
    a, b = parse_workbook(old), parse_workbook(tmp_path / "ABC_v2.xlsx")
    assert renamed_sheets(a, b) == {}
    assert {(c["cell"], c["kind"]) for c in diff_workbooks(a, b)} == {("Out!B1", "removed"), ("Comps!B1", "added")}


def test_date_headers_that_roll_forward_are_not_an_inserted_column(tmp_path):
    """A daily report: today and yesterday move one column, the formulas stay where they are."""

    def report(path, today):
        wb = Workbook()
        ws = wb.active
        ws.append(["Position", f"day {today}", f"day {today - 1}", "Change"])
        for r in range(2, 8):
            ws.append([f"Stock {r}", today * r, (today - 1) * r, f"=B{r}-C{r}"])
        wb.save(path)
        return parse_workbook(path)

    a, b = report(tmp_path / "R_v1.xlsx", 10), report(tmp_path / "R_v2.xlsx", 11)
    assert {c["kind"] for c in diff_workbooks(a, b)} == {"input_changed"}
    assert layout_changes(align(a, b)) == []


@pytest.mark.parametrize("sheets", [("Report", "Inputs"), ("Inputs", "Report")])
def test_rows_inserted_on_two_linked_sheets(tmp_path, sheets):
    """Each sheet's layout must be judged knowing that the sheet it reads moved too."""
    wb = Workbook()
    wb.remove(wb.active)
    for name in sheets:
        ws = wb.create_sheet(name)
        ws.append(["Title"])
        for r, label in enumerate(("Price", "Units", "Fees"), 2):
            ws.append([label, r * 10 if name == "Inputs" else f"=Inputs!B{r}"])
    old = tmp_path / "ABC_v1.xlsx"
    wb.save(old)
    new = insert(old, tmp_path / "ABC_v2.xlsx", "Report", "row", 2)
    new = insert(new, new, "Inputs", "row", 2)
    assert diff_workbooks(parse_workbook(old), parse_workbook(new)) == []


def test_quotes_are_ignored_around_sheet_names_but_not_in_text():
    assert same_formula("='Costs'!A1+1", "=Costs!A1+1")
    assert not same_formula("""=IF(A1="'Costs'!A1",100,0)""", """=IF(A1="Costs!A1",100,0)""")
    assert not same_formula("='Costs'!A1", "=Costs!A2")
    assert same_formula(None, None) and not same_formula("=A1", None)


@pytest.mark.parametrize("sheets", [("Daily", "Summary"), ("Summary", "Daily")])
def test_a_rejected_match_on_one_sheet_does_not_mislead_another(tmp_path, sheets):
    """Daily only rolls its headers forward; Summary, which reads it, really has a new row."""

    def book(path, today, extra):
        wb = Workbook()
        wb.remove(wb.active)
        for name in sheets:
            ws = wb.create_sheet(name)
            if name == "Daily":
                ws.append(["Position", f"day {today}", f"day {today - 1}", "Change"])
                for r in range(2, 6):
                    ws.append([f"Stock {r}", today * r, (today - 1) * r, f"=B{r}-C{r}"])
            else:
                ws.append(["Summary"])
                if extra:
                    ws.append([])
                for r in range(2, 6):
                    ws.append([f"Line {r}", f"=Daily!B{r}+Daily!C{r}"])
        wb.save(path)
        return parse_workbook(path)

    a, b = book(tmp_path / "R_v1.xlsx", 10, False), book(tmp_path / "R_v2.xlsx", 11, True)
    assert {c["kind"] for c in diff_workbooks(a, b)} == {"input_changed", "output_changed"}
    assert layout_changes(align(a, b)) == ["Summary: rows shifted by empty ones"]
