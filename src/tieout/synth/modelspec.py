"""Declarative spec of a company DCF model.

Every formula cell is built from explicit references, so the list of cells it
depends on is *declared*, not parsed. That declared list is the ground truth the
parser is graded against (see CLAUDE.md, rule 1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tieout.synth.formula import evaluate, expand_range

YEARS = ["D", "E", "F", "G", "H"]

CONCEPTS: dict[str, tuple[str, str]] = {
    # slug: (display name, sheet)
    "historical_financials": ("Historical financials", "Inputs"),
    "forecast_assumptions": ("Forecast assumptions", "Inputs"),
    "valuation_assumptions": ("Valuation assumptions", "Inputs"),
    "revenue_build": ("Revenue build", "Forecast"),
    "operating_profit": ("Operating profit", "Forecast"),
    "free_cash_flow": ("Free cash flow", "Forecast"),
    "discounting": ("Discounting", "Valuation"),
    "terminal_value": ("Terminal value", "Valuation"),
    "equity_bridge": ("Equity bridge", "Valuation"),
    "target_price_upside": ("Target price and upside", "Valuation"),
    "checks": ("Checks", "Valuation"),
}

# Cells other artifacts quote. Stable addresses keep documents and bugs simple.
TARGET_PRICE = "Valuation!C16"
CURRENT_PRICE_OUT = "Valuation!C17"
UPSIDE = "Valuation!C18"
PRICE_INPUT = "Inputs!C26"
FX_INPUT = "Inputs!C20"


@dataclass
class Ref:
    """A reference used while building a formula."""

    sheet: str
    addr: str
    absolute: bool = False

    def text(self, own_sheet: str) -> str:
        col = "".join(ch for ch in self.addr if ch.isalpha())
        row = "".join(ch for ch in self.addr if ch.isdigit())
        a1 = f"${col}${row}" if self.absolute else f"{col}{row}"
        return a1 if self.sheet == own_sheet else f"{self.sheet}!{a1}"

    @property
    def id(self) -> str:
        return f"{self.sheet}!{self.addr}"


@dataclass
class Rng:
    sheet: str
    start: str
    end: str

    def text(self, own_sheet: str) -> str:
        body = f"{self.start}:{self.end}"
        return body if self.sheet == own_sheet else f"{self.sheet}!{body}"

    @property
    def ids(self) -> list[str]:
        c1 = "".join(ch for ch in self.start if ch.isalpha())
        r1 = int("".join(ch for ch in self.start if ch.isdigit()))
        c2 = "".join(ch for ch in self.end if ch.isalpha())
        r2 = int("".join(ch for ch in self.end if ch.isdigit()))
        return expand_range(self.sheet, c1, r1, c2, r2)


@dataclass
class Cell:
    sheet: str
    addr: str
    label: str
    concept: str
    kind: str  # "input" | "formula"
    fmt: str  # "usd_m" | "usd" | "pct" | "x" | "int" | "num"
    value: float | None = None
    formula: str | None = None
    deps: list[str] = field(default_factory=list)
    source: str | None = None  # DataSource id for inputs that came from outside data
    external: bool = False  # formula points at another workbook (cached value used)

    @property
    def id(self) -> str:
        return f"{self.sheet}!{self.addr}"


@dataclass
class ModelInputs:
    ticker: str
    name: str
    sector: str
    fy0: str
    revenue: float
    operating_income: float
    dna: float
    capex: float
    shares: float
    net_debt: float
    tax_rate: float
    growth: list[float]
    margin: list[float]
    dna_pct: float
    capex_pct: float
    nwc_pct: float
    intl_share: float
    fx_rate: float
    budget_fx: float
    wacc: float
    terminal_growth: float
    price: float
    sources: dict[str, str]
    version: int
    quarter: str
    as_of: str
    author: str


@dataclass
class ModelSpec:
    inputs: ModelInputs
    cells: dict[str, Cell] = field(default_factory=dict)
    row_labels: dict[tuple[str, int], str] = field(default_factory=dict)
    headers: dict[str, dict[str, str]] = field(default_factory=dict)  # sheet -> {addr: text}
    sheet_order: list[str] = field(default_factory=lambda: ["Inputs", "Forecast", "Valuation"])
    concepts: dict[str, tuple[str, str]] = field(default_factory=lambda: dict(CONCEPTS))  # slug -> (name, sheet)

    def add_input(self, sheet, addr, label, concept, value, fmt, source=None) -> Cell:
        cell = Cell(sheet, addr, label, concept, "input", fmt, value=value, source=source)
        self.cells[cell.id] = cell
        return cell

    def add_formula(self, sheet, addr, label, concept, template: str, fmt: str, **refs) -> Cell:
        """`template` uses {name} placeholders filled from Ref/Rng keyword arguments."""
        texts = {k: r.text(sheet) for k, r in refs.items()}
        deps: list[str] = []
        for r in refs.values():
            deps.extend(r.ids if isinstance(r, Rng) else [r.id])
        cell = Cell(
            sheet,
            addr,
            label,
            concept,
            "formula",
            fmt,
            formula="=" + template.format(**texts),
            deps=list(dict.fromkeys(deps)),
        )
        self.cells[cell.id] = cell
        return cell

    def label_row(self, sheet: str, row: int, text: str) -> None:
        self.row_labels[(sheet, row)] = text

    def compute(self) -> None:
        """Evaluate every formula cell in dependency order."""
        cache: dict[str, float] = {}
        visiting: set[str] = set()

        def value_of(cell_id: str) -> float:
            if cell_id in cache:
                return cache[cell_id]
            cell = self.cells.get(cell_id)
            if cell is None:
                raise KeyError(f"{self.inputs.ticker} v{self.inputs.version}: reference to empty cell {cell_id}")
            if cell.kind == "input" or cell.external:
                result = float(cell.value)
            else:
                if cell_id in visiting:
                    raise ValueError(f"circular reference at {cell_id}")
                visiting.add(cell_id)
                result = evaluate(cell.formula, cell.sheet, value_of)
                visiting.discard(cell_id)
            cache[cell_id] = result
            return result

        for cid, cell in self.cells.items():
            cell.value = value_of(cid)

    def value(self, cell_id: str) -> float:
        return float(self.cells[cell_id].value)

    def concept_ranges(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for c in self.cells.values():
            out.setdefault(c.concept, []).append(c.id)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            cid: {
                "label": c.label,
                "concept": c.concept,
                "kind": c.kind,
                "formula": c.formula,
                "value": c.value,
                "deps": c.deps,
                "source": c.source,
            }
            for cid, c in self.cells.items()
        }


def build_model(p: ModelInputs) -> ModelSpec:
    s = ModelSpec(p)
    src = p.sources.get
    I, F, V = "Inputs", "Forecast", "Valuation"  # noqa: E741

    # ---------------- Inputs ----------------
    s.headers[I] = {
        "A1": f"{p.name} ({p.ticker}) DCF model",
        "A2": f"Version {p.version} | {p.quarter} | as of {p.as_of} | {p.author}",
        "B4": f"Historical ({p.fy0}, USD millions)",
        "B13": "Forecast assumptions",
        "B23": "Valuation assumptions",
    }
    hist = [
        (5, "Revenue", p.revenue, "usd_m", "revenue"),
        (6, "Operating income", p.operating_income, "usd_m", "operating_income"),
        (7, "Depreciation and amortization", p.dna, "usd_m", "dna"),
        (8, "Capital expenditure", p.capex, "usd_m", "capex"),
        (9, "Diluted shares (millions)", p.shares, "num", "diluted_shares"),
        (10, "Net debt", p.net_debt, "usd_m", "net_debt"),
        (11, "Tax rate", p.tax_rate, "pct", "tax_rate"),
    ]
    for row, label, val, fmt, key in hist:
        s.label_row(I, row, label)
        s.add_input(I, f"C{row}", label, "historical_financials", val, fmt, source=src(key))

    for i, col in enumerate(YEARS):
        s.headers[I][f"{col}13"] = f"Year {i + 1}"
    s.label_row(I, 14, "Revenue growth (constant currency)")
    s.label_row(I, 15, "Operating margin")
    for i, col in enumerate(YEARS):
        s.add_input(I, f"{col}14", f"Revenue growth Y{i + 1}", "forecast_assumptions", p.growth[i], "pct")
        s.add_input(I, f"{col}15", f"Operating margin Y{i + 1}", "forecast_assumptions", p.margin[i], "pct")
    singles = [
        (16, "D&A as % of revenue", p.dna_pct, "pct", None),
        (17, "Capex as % of revenue", p.capex_pct, "pct", None),
        (18, "Change in working capital as % of revenue change", p.nwc_pct, "pct", None),
        (19, "International revenue share", p.intl_share, "pct", None),
        (20, "FX rate (USD per EUR)", p.fx_rate, "x", src("fx_rate")),
        (21, "Budget FX rate (USD per EUR)", p.budget_fx, "x", None),
    ]
    for row, label, val, fmt, source in singles:
        s.label_row(I, row, label)
        s.add_input(I, f"C{row}", label, "forecast_assumptions", val, fmt, source=source)

    for row, label, val, fmt, source in [
        (24, "WACC", p.wacc, "pct", None),
        (25, "Terminal growth", p.terminal_growth, "pct", None),
        (26, "Current share price (USD)", p.price, "usd", src("price")),
    ]:
        s.label_row(I, row, label)
        s.add_input(I, f"C{row}", label, "valuation_assumptions", val, fmt, source=source)

    # ---------------- Forecast ----------------
    s.headers[F] = {"A1": f"{p.ticker} forecast (USD millions)", "C4": f"{p.fy0}A"}
    for i, col in enumerate(YEARS):
        s.headers[F][f"{col}4"] = f"Y{i + 1}E"
    rows = {
        5: "FX adjustment factor",
        6: "Revenue, constant currency",
        7: "Revenue, reported",
        8: "Revenue growth, reported",
        9: "Operating income",
        10: "Operating margin",
        11: "Taxes",
        12: "NOPAT",
        13: "D&A",
        14: "Capex",
        15: "Change in working capital",
        16: "Free cash flow",
    }
    for row, label in rows.items():
        s.label_row(F, row, label)

    s.add_formula(F, "C6", "Revenue, constant currency FY0", "revenue_build", "{a}", "usd_m", a=Ref(I, "C5"))
    s.add_formula(F, "C7", "Revenue, reported FY0", "revenue_build", "{a}", "usd_m", a=Ref(F, "C6"))
    s.add_formula(F, "C9", "Operating income FY0", "operating_profit", "{a}", "usd_m", a=Ref(I, "C6"))
    prev = "C"
    for i, col in enumerate(YEARS):
        y = f"Y{i + 1}"
        s.add_formula(
            F,
            f"{col}5",
            f"FX adjustment factor {y}",
            "revenue_build",
            "1+{share}*({fx}/{budget}-1)",
            "x",
            share=Ref(I, "C19", True),
            fx=Ref(I, "C20", True),
            budget=Ref(I, "C21", True),
        )
        s.add_formula(
            F,
            f"{col}6",
            f"Revenue, constant currency {y}",
            "revenue_build",
            "{prev}*(1+{g})",
            "usd_m",
            prev=Ref(F, f"{prev}6"),
            g=Ref(I, f"{col}14"),
        )
        s.add_formula(
            F,
            f"{col}7",
            f"Revenue, reported {y}",
            "revenue_build",
            "{cc}*{fx}",
            "usd_m",
            cc=Ref(F, f"{col}6"),
            fx=Ref(F, f"{col}5"),
        )
        s.add_formula(
            F,
            f"{col}8",
            f"Revenue growth, reported {y}",
            "revenue_build",
            "{cur}/{prev}-1",
            "pct",
            cur=Ref(F, f"{col}7"),
            prev=Ref(F, f"{prev}7"),
        )
        s.add_formula(
            F,
            f"{col}9",
            f"Operating income {y}",
            "operating_profit",
            "{rev}*{m}",
            "usd_m",
            rev=Ref(F, f"{col}7"),
            m=Ref(I, f"{col}15"),
        )
        s.add_formula(
            F,
            f"{col}10",
            f"Operating margin {y}",
            "operating_profit",
            "{oi}/{rev}",
            "pct",
            oi=Ref(F, f"{col}9"),
            rev=Ref(F, f"{col}7"),
        )
        s.add_formula(
            F,
            f"{col}11",
            f"Taxes {y}",
            "operating_profit",
            "{oi}*{t}",
            "usd_m",
            oi=Ref(F, f"{col}9"),
            t=Ref(I, "C11", True),
        )
        s.add_formula(
            F,
            f"{col}12",
            f"NOPAT {y}",
            "operating_profit",
            "{oi}-{tax}",
            "usd_m",
            oi=Ref(F, f"{col}9"),
            tax=Ref(F, f"{col}11"),
        )
        s.add_formula(
            F,
            f"{col}13",
            f"D&A {y}",
            "free_cash_flow",
            "{rev}*{pct}",
            "usd_m",
            rev=Ref(F, f"{col}7"),
            pct=Ref(I, "C16", True),
        )
        s.add_formula(
            F,
            f"{col}14",
            f"Capex {y}",
            "free_cash_flow",
            "{rev}*{pct}",
            "usd_m",
            rev=Ref(F, f"{col}7"),
            pct=Ref(I, "C17", True),
        )
        s.add_formula(
            F,
            f"{col}15",
            f"Change in working capital {y}",
            "free_cash_flow",
            "({rev}-{prev})*{pct}",
            "usd_m",
            rev=Ref(F, f"{col}7"),
            prev=Ref(F, f"{prev}7"),
            pct=Ref(I, "C18", True),
        )
        s.add_formula(
            F,
            f"{col}16",
            f"Free cash flow {y}",
            "free_cash_flow",
            "{n}+{da}-{cx}-{wc}",
            "usd_m",
            n=Ref(F, f"{col}12"),
            da=Ref(F, f"{col}13"),
            cx=Ref(F, f"{col}14"),
            wc=Ref(F, f"{col}15"),
        )
        prev = col

    # ---------------- Valuation ----------------
    s.headers[V] = {"A1": f"{p.ticker} valuation", "B4": "Discounting"}
    for i, col in enumerate(YEARS):
        s.headers[V][f"{col}4"] = f"Y{i + 1}"
    for row, label in {5: "Year", 6: "Discount factor", 7: "PV of free cash flow"}.items():
        s.label_row(V, row, label)
    for i, col in enumerate(YEARS):
        y = f"Y{i + 1}"
        s.add_input(V, f"{col}5", f"Year index {y}", "discounting", i + 1, "int")
        s.add_formula(
            V,
            f"{col}6",
            f"Discount factor {y}",
            "discounting",
            "1/(1+{w})^{n}",
            "x",
            w=Ref(I, "C24", True),
            n=Ref(V, f"{col}5"),
        )
        s.add_formula(
            V,
            f"{col}7",
            f"PV of free cash flow {y}",
            "discounting",
            "{fcf}*{df}",
            "usd_m",
            fcf=Ref(F, f"{col}16"),
            df=Ref(V, f"{col}6"),
        )

    singles_v = [
        (9, "Sum of PV of free cash flow", "discounting", "SUM({r})", "usd_m", {"r": Rng(V, "D7", "H7")}),
        (
            10,
            "Terminal value",
            "terminal_value",
            "{fcf}*(1+{g})/({w}-{g})",
            "usd_m",
            {"fcf": Ref(F, "H16"), "g": Ref(I, "C25", True), "w": Ref(I, "C24", True)},
        ),
        (11, "PV of terminal value", "terminal_value", "{tv}*{df}", "usd_m", {"tv": Ref(V, "C10"), "df": Ref(V, "H6")}),
        (12, "Enterprise value", "equity_bridge", "{pv}+{tv}", "usd_m", {"pv": Ref(V, "C9"), "tv": Ref(V, "C11")}),
        (13, "Net debt", "equity_bridge", "{nd}", "usd_m", {"nd": Ref(I, "C10")}),
        (14, "Equity value", "equity_bridge", "{ev}-{nd}", "usd_m", {"ev": Ref(V, "C12"), "nd": Ref(V, "C13")}),
        (15, "Diluted shares (millions)", "equity_bridge", "{sh}", "num", {"sh": Ref(I, "C9")}),
        (
            16,
            "Target price (USD)",
            "target_price_upside",
            "{eq}/{sh}",
            "usd",
            {"eq": Ref(V, "C14"), "sh": Ref(V, "C15")},
        ),
        (17, "Current price (USD)", "target_price_upside", "{p}", "usd", {"p": Ref(I, "C26")}),
        (18, "Upside", "target_price_upside", "{tp}/{cp}-1", "pct", {"tp": Ref(V, "C16"), "cp": Ref(V, "C17")}),
        (
            20,
            "Terminal value share of EV (check)",
            "checks",
            "{tv}/{ev}",
            "pct",
            {"tv": Ref(V, "C11"), "ev": Ref(V, "C12")},
        ),
    ]
    for row, label, concept, template, fmt, refs in singles_v:
        s.label_row(V, row, label)
        s.add_formula(V, f"C{row}", label, concept, template, fmt, **refs)
    return s
