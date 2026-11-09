"""Write a ModelSpec to an .xlsx file with live formulas.

Note: openpyxl stores formulas without cached results. Excel and LibreOffice
recalculate on open; a parser reading values must recalculate (or use the
`value` recorded in the answer key).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill

from tieout.synth.modelspec import ModelSpec

FORMATS = {"usd_m": "#,##0.0", "usd": "$#,##0.00", "pct": "0.0%", "x": "0.000", "int": "0", "num": "#,##0.0"}
INPUT_FONT = Font(color="0000CC")  # finance convention: blue = typed input
TITLE_FONT = Font(bold=True, size=13)
HEADER_FONT = Font(bold=True)
KEY_FILL = PatternFill("solid", fgColor="FFF2CC")


@dataclass
class MessOptions:
    scratch_sheet: bool = False
    hidden_old: dict[str, float] | None = None  # previous version's valuation values
    comments: list[tuple[str, str]] = field(default_factory=list)  # (cell id, text)
    odd_formats: list[str] = field(default_factory=list)  # cell ids with inconsistent formats


def write_workbook(spec: ModelSpec, path: Path, mess: MessOptions | None = None) -> None:
    mess = mess or MessOptions()
    wb = Workbook()
    wb.remove(wb.active)
    sheets = {name: wb.create_sheet(name) for name in ("Inputs", "Forecast", "Valuation")}

    for name, ws in sheets.items():
        ws.column_dimensions["A"].width = 3
        ws.column_dimensions["B"].width = 46
        for col in "CDEFGH":
            ws.column_dimensions[col].width = 13
        for addr, text in spec.headers.get(name, {}).items():
            ws[addr] = text
            ws[addr].font = TITLE_FONT if addr == "A1" else HEADER_FONT

    for (sheet, row), text in spec.row_labels.items():
        sheets[sheet][f"B{row}"] = text

    for cell in spec.cells.values():
        ws = sheets[cell.sheet]
        target = ws[cell.addr]
        if cell.kind == "formula":
            target.value = cell.formula
        else:
            target.value = cell.value
            target.font = INPUT_FONT
        target.number_format = FORMATS[cell.fmt]

    for cid in ("Valuation!C16", "Valuation!C18"):
        sheet, addr = cid.split("!")
        sheets[sheet][addr].fill = KEY_FILL

    for cid in mess.odd_formats:
        sheet, addr = cid.split("!")
        sheets[sheet][addr].number_format = "0.00"
    for cid, text in mess.comments:
        sheet, addr = cid.split("!")
        sheets[sheet][addr].comment = Comment(text, "analyst")

    if mess.hidden_old:
        old = wb.create_sheet("old_DCF")
        old["A1"] = "old valuation (pasted values, do not use)"
        for i, (label, value) in enumerate(mess.hidden_old.items(), start=3):
            old[f"B{i}"] = label
            old[f"C{i}"] = value
        old.sheet_state = "hidden"
    if mess.scratch_sheet:
        scratch = wb.create_sheet("Sheet1 (2)")
        scratch["A1"] = "scratch"
        scratch["A3"] = "comps quick look"
        scratch["A4"] = "peer avg EV/EBIT ~14x?"
        scratch["A6"] = "todo: ask Dana re: China"

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
