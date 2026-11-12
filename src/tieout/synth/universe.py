"""Company universes for the generator.

`seed`: ten fictional companies with invented, plausible figures (offline).
`real`: companies from data/raw/edgar/fundamentals.json and data/raw/prices/.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

QUARTER_END = {"Q1": "03-31", "Q2": "06-30", "Q3": "09-30", "Q4": "12-31"}


def quarter_end(quarter: str) -> str:
    """'2025Q2' -> '2025-06-30'."""
    return f"{quarter[:4]}-{QUARTER_END[quarter[4:]]}"


@dataclass
class Company:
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
    base_growth: float
    intl_share: float
    wacc: float
    fictional: bool
    provider: str  # "seed" or "edgar"
    prices: dict[str, float] = field(default_factory=dict)  # quarter -> price (real mode)
    fallbacks: list[str] = field(default_factory=list)
    data_notes: list[str] = field(default_factory=list)  # derived or rescaled EDGAR values

    @property
    def margin(self) -> float:
        return self.operating_income / self.revenue


# Fictional seed universe. Figures are invented (USD millions, shares in millions).
SEED: list[dict] = [
    dict(
        ticker="NWAP",
        name="Northwind Apparel",
        sector="Consumer Discretionary",
        revenue=12400,
        operating_income=1430,
        dna=440,
        capex=520,
        shares=312,
        net_debt=1800,
        tax_rate=0.22,
        base_growth=0.055,
        intl_share=0.42,
        wacc=0.086,
    ),
    dict(
        ticker="BLCF",
        name="Brightleaf Coffee",
        sector="Consumer Discretionary",
        revenue=8900,
        operating_income=1210,
        dna=390,
        capex=610,
        shares=228,
        net_debt=3100,
        tax_rate=0.24,
        base_growth=0.06,
        intl_share=0.31,
        wacc=0.084,
    ),
    dict(
        ticker="HBVG",
        name="Harborview Grocers",
        sector="Consumer Staples",
        revenue=31000,
        operating_income=1180,
        dna=620,
        capex=740,
        shares=405,
        net_debt=2600,
        tax_rate=0.25,
        base_growth=0.035,
        intl_share=0.12,
        wacc=0.072,
    ),
    dict(
        ticker="QNTC",
        name="Quanta Circuits",
        sector="Information Technology",
        revenue=22500,
        operating_income=5180,
        dna=1150,
        capex=1900,
        shares=890,
        net_debt=-4200,
        tax_rate=0.16,
        base_growth=0.09,
        intl_share=0.55,
        wacc=0.095,
    ),
    dict(
        ticker="LMCS",
        name="Lumen Cloud Software",
        sector="Information Technology",
        revenue=6800,
        operating_income=1290,
        dna=310,
        capex=180,
        shares=265,
        net_debt=-1500,
        tax_rate=0.18,
        base_growth=0.12,
        intl_share=0.38,
        wacc=0.098,
    ),
    dict(
        ticker="CDHL",
        name="Cedar Health Labs",
        sector="Health Care",
        revenue=14200,
        operating_income=2560,
        dna=700,
        capex=560,
        shares=380,
        net_debt=5200,
        tax_rate=0.19,
        base_growth=0.045,
        intl_share=0.36,
        wacc=0.078,
    ),
    dict(
        ticker="MDBT",
        name="Meridian Biotherapeutics",
        sector="Health Care",
        revenue=3900,
        operating_income=820,
        dna=150,
        capex=140,
        shares=145,
        net_debt=-900,
        tax_rate=0.17,
        base_growth=0.10,
        intl_share=0.28,
        wacc=0.102,
    ),
    dict(
        ticker="GRNE",
        name="Granite Energy",
        sector="Energy",
        revenue=41000,
        operating_income=5300,
        dna=3200,
        capex=4100,
        shares=720,
        net_debt=9800,
        tax_rate=0.24,
        base_growth=0.02,
        intl_share=0.40,
        wacc=0.088,
    ),
    dict(
        ticker="IRBM",
        name="Ironbridge Machinery",
        sector="Industrials",
        revenue=18700,
        operating_income=2470,
        dna=640,
        capex=700,
        shares=410,
        net_debt=4300,
        tax_rate=0.21,
        base_growth=0.045,
        intl_share=0.47,
        wacc=0.083,
    ),
    dict(
        ticker="SLMD",
        name="Silverline Media",
        sector="Communication Services",
        revenue=9600,
        operating_income=1150,
        dna=820,
        capex=600,
        shares=520,
        net_debt=6100,
        tax_rate=0.23,
        base_growth=0.04,
        intl_share=0.25,
        wacc=0.085,
    ),
]

SECTOR_DEFAULTS = {"tax_rate": 0.21, "dna_pct": 0.04, "capex_pct": 0.045, "wacc": 0.085, "base_growth": 0.05}

# Synthetic USD-per-EUR path used when no FRED data is available. Not real data.
SYNTHETIC_FX = {"2025Q1": 1.04, "2025Q2": 1.09, "2025Q3": 1.15, "2025Q4": 1.13}


def seed_universe() -> list[Company]:
    return [Company(fy0="FY2024", fictional=True, provider="seed", **row) for row in SEED]


def _price_at(path: Path, date: str) -> float | None:
    if not path.exists():
        return None
    last = None
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["date"] <= date and row.get("close"):
                last = float(row["close"])
    return last


def real_universe(raw: Path, quarters: list[str], rng) -> list[Company]:
    fpath = raw / "edgar" / "fundamentals.json"
    if not fpath.exists():
        raise SystemExit(f"{fpath} not found. Run `tieout pull edgar` and `tieout pull prices` first.")
    data = json.loads(fpath.read_text())
    out: list[Company] = []
    for ticker, r in data.items():
        if not r.get("revenue") or not r.get("diluted_shares") or not r.get("operating_income"):
            print(f"synth: skipping {ticker}, missing revenue, operating income or shares")
            continue
        fallbacks = []

        def pick(key: str, default: float, r=r, fallbacks=fallbacks) -> float:
            if r.get(key) is None:
                fallbacks.append(key)
                return default
            return float(r[key])

        revenue = float(r["revenue"])
        prices = {q: _price_at(raw / "prices" / f"{ticker}.csv", quarter_end(q)) for q in quarters}
        if any(v is None for v in prices.values()):
            print(f"synth: skipping {ticker}, no prices (run `tieout pull prices`)")
            continue
        out.append(
            Company(
                ticker=ticker,
                name=r.get("name", ticker),
                sector=r.get("sector", "Unknown"),
                fy0="FY" + str(r.get("fiscal_year_end", "0000"))[:4],
                revenue=revenue,
                operating_income=float(r["operating_income"]),
                dna=pick("dna", revenue * SECTOR_DEFAULTS["dna_pct"]),
                capex=pick("capex", revenue * SECTOR_DEFAULTS["capex_pct"]),
                shares=float(r["diluted_shares"]),
                net_debt=pick("net_debt", 0.0),
                tax_rate=pick("tax_rate", SECTOR_DEFAULTS["tax_rate"]),
                base_growth=round(rng.uniform(0.03, 0.08), 4),  # synthetic analyst view
                intl_share=round(rng.uniform(0.15, 0.5), 3),  # synthetic
                wacc=round(rng.uniform(0.075, 0.1), 4),  # synthetic analyst view
                fictional=False,
                provider="edgar",
                prices=prices,
                fallbacks=fallbacks,
                data_notes=list(r.get("derived", [])) + list(r.get("warnings", [])),
            )
        )
    if not out:
        raise SystemExit("No usable companies in the real universe.")
    return out


def fx_path(raw: Path | None, quarters: list[str]) -> tuple[dict[str, float], str]:
    """USD per EUR at each quarter end: FRED DEXUSEU if pulled, else the synthetic path."""
    if raw is not None:
        series = raw / "macro" / "DEXUSEU.csv"
        if series.exists():
            vals = {}
            for q in quarters:
                last = None
                with open(series, encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        if row["date"] <= quarter_end(q):
                            last = float(row["value"])
                vals[q] = last
            if all(v is not None for v in vals.values()):
                return vals, "macro:DEXUSEU"
    return {q: SYNTHETIC_FX.get(q, 1.10) for q in quarters}, "synthetic:EURUSD"
