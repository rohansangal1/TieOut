"""Planted bugs and deliberate mess.

Bugs are real errors a reviewer should catch. Mess is normal finance-file
untidiness a reviewer should NOT flag. Both are recorded in the answer key.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from tieout.synth.modelspec import FX_INPUT, PRICE_INPUT, TARGET_PRICE, ModelSpec
from tieout.synth.workbook import MessOptions

MODEL_BUG_TYPES = [
    "hardcoded_value",
    "stale_input",
    "wrong_reference",
    "sign_error",
    "range_omission",
    "broken_external_link",
    "unit_mismatch",
]


@dataclass
class Bug:
    id: str
    type: str
    artifact: str  # "model" | "document" | "trade"
    description: str
    expected: str
    ticker: str | None = None
    version: int | None = None
    quarter: str | None = None
    file: str | None = None
    sheet: str | None = None
    cell: str | None = None
    node: str | None = None  # graph node id where the bug lives
    impact: list[str] = field(default_factory=list)  # downstream graph node ids


def plan_model_bugs(rng: random.Random, tickers: list[str], versions: list[int]) -> dict[tuple[str, int], str]:
    """Assign each model bug type to a distinct (ticker, version) slot."""
    slots = [(t, v) for t in tickers for v in versions]
    rng.shuffle(slots)
    if len(slots) < len(MODEL_BUG_TYPES):
        raise ValueError("not enough model versions to plant every bug type")
    return {slots[i]: bug for i, bug in enumerate(MODEL_BUG_TYPES)}


def apply_model_bug(spec: ModelSpec, bug_type: str, prev: ModelSpec, prev_quarter: str) -> dict:
    """Mutate an uncomputed spec in place. Returns location and description fields."""
    p = spec.inputs
    cells = spec.cells
    if bug_type == "hardcoded_value":
        cell = cells[TARGET_PRICE]
        cell.kind, cell.formula, cell.deps = "input", None, []
        cell.value = round(prev.value(TARGET_PRICE), 2)
        return dict(
            sheet="Valuation",
            cell="C16",
            description="Target price formula was overwritten with a pasted number from the previous version.",
            expected="=C14/C15",
        )
    if bug_type == "stale_input":
        cell = cells[FX_INPUT]
        current = cell.value
        cell.value = prev.value(FX_INPUT)
        return dict(
            sheet="Inputs",
            cell="C20",
            description=f"FX rate left at last quarter's {cell.value:.3f}; the {p.quarter} rate was {current:.3f}.",
            expected=f"{current:.4f}",
        )
    if bug_type == "wrong_reference":
        cell = cells["Forecast!F9"]
        cell.formula = "=E7*Inputs!F15"
        cell.deps = ["Forecast!E7", "Inputs!F15"]
        return dict(
            sheet="Forecast",
            cell="F9",
            description="Year 3 operating income multiplies the margin by year 2 revenue (E7) instead of year 3 (F7).",
            expected="=F7*Inputs!F15",
        )
    if bug_type == "sign_error":
        cell = cells["Forecast!E16"]
        cell.formula = "=E12+E13+E14-E15"
        return dict(
            sheet="Forecast",
            cell="E16",
            description="Year 2 free cash flow adds capex instead of subtracting it.",
            expected="=E12+E13-E14-E15",
        )
    if bug_type == "range_omission":
        cell = cells["Valuation!C9"]
        cell.formula = "=SUM(D7:G7)"
        cell.deps = ["Valuation!D7", "Valuation!E7", "Valuation!F7", "Valuation!G7"]
        return dict(
            sheet="Valuation",
            cell="C9",
            description="Sum of discounted cash flows skips year 5 (H7).",
            expected="=SUM(D7:H7)",
        )
    if bug_type == "broken_external_link":
        cell = cells[PRICE_INPUT]
        link = f"[Pricing_feed_{prev_quarter}.xlsx]Prices"
        cell.kind = "formula"
        cell.formula = f"='{link}'!$B$4"
        cell.deps = [f"external:{link}!B4"]
        cell.external = True
        cell.value = prev.value(PRICE_INPUT)
        return dict(
            sheet="Inputs",
            cell="C26",
            description=(
                f"Share price links to a workbook that does not exist ({link}); the answer key uses last "
                "quarter's price as the cached value, and a fresh recalculation shows #N/A here and downstream."
            ),
            expected="Typed or sourced current share price",
        )
    if bug_type == "unit_mismatch":
        cell = cells["Inputs!E15"]
        typed = cell.value
        cell.value = round(typed * 100, 2)
        return dict(
            sheet="Inputs",
            cell="E15",
            description=f"Year 2 operating margin typed as {cell.value} instead of {typed:.4f}.",
            expected=f"{typed:.4f}",
        )
    raise ValueError(bug_type)


# ---------------- Mess ----------------

NAME_STYLES = [
    "{t}_model_v{v}.xlsx",
    "{t}_DCF_v{v}_FINAL.xlsx",
    "{t} model v{v} ({i} edits).xlsx",
    "{t}_DCF_v{v}_FINAL_FINAL.xlsx",
    "{t}_valuation_{q}_v{v}.xlsx",
]


@dataclass
class MessPlan:
    file_name: str
    options: MessOptions
    records: list[dict]


def plan_mess(rng: random.Random, spec: ModelSpec, prev: ModelSpec | None, initials: str) -> MessPlan:
    p = spec.inputs
    style = rng.choice(NAME_STYLES)
    file_name = style.format(t=p.ticker, v=p.version, i=initials, q=p.quarter)
    opts = MessOptions()
    records: list[dict] = []
    if style != NAME_STYLES[0]:
        records.append({"type": "messy_file_name", "description": "Non-standard file name; version must be inferred."})
    if rng.random() < 0.25:
        opts.scratch_sheet = True
        records.append({"type": "scratch_sheet", "sheet": "Sheet1 (2)", "description": "Scratch tab with loose notes."})
    if prev is not None and rng.random() < 0.2:
        opts.hidden_old = {
            c.label: round(c.value, 4) for c in prev.cells.values() if c.sheet == "Valuation" and c.addr.startswith("C")
        }
        records.append(
            {
                "type": "hidden_old_sheet",
                "sheet": "old_DCF",
                "description": "Hidden tab with pasted values from an older version; not referenced by any formula.",
            }
        )
    if rng.random() < 0.3:
        cid = rng.choice(["Inputs!D14", "Inputs!C24", "Inputs!C19"])
        opts.comments.append((cid, "check with Dana"))
        records.append({"type": "cell_comment", "cell": cid, "description": "Reminder comment left in a cell."})
    if rng.random() < 0.2:
        cid = rng.choice(["Forecast!D8", "Forecast!E10", "Valuation!C20"])
        opts.odd_formats.append(cid)
        records.append(
            {
                "type": "inconsistent_format",
                "cell": cid,
                "description": "Percentage shown as a decimal; the value is correct.",
            }
        )
    return MessPlan(file_name, opts, records)
