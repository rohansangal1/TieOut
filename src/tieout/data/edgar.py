"""Pull SEC EDGAR XBRL company facts and reduce them to annual fundamentals.

Writes:
  data/raw/edgar/<TICKER>_companyfacts.json   full SEC response (for later parsing work)
  data/raw/edgar/fundamentals.json            compact annual figures used by the generator
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from tieout.config import load_universe, raw_dir
from tieout.data.http import SecClient

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# Field -> XBRL concepts to try in order. Flow items are annual durations;
# instant items are balance-sheet values at fiscal year end.
FLOW_FIELDS: dict[str, list[str]] = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
    ],
    "operating_income": ["OperatingIncomeLoss"],
    "dna": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
    ],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
}
INSTANT_FIELDS: dict[str, list[str]] = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "debt": ["LongTermDebt"],
    "debt_noncurrent": ["LongTermDebtNoncurrent"],
    "debt_current": ["LongTermDebtCurrent"],
}
SHARE_FIELDS: dict[str, list[str]] = {
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
}


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _annual_points(facts: dict, concept: str, unit: str, flow: bool) -> list[dict]:
    try:
        points = facts["facts"]["us-gaap"][concept]["units"][unit]
    except KeyError:
        return []
    out = []
    for p in points:
        if not str(p.get("form", "")).startswith("10-K"):
            continue
        if flow:
            if "start" not in p or not 350 <= _days(p["start"], p["end"]) <= 380:
                continue
        out.append(p)
    return out


def latest_annual(facts: dict, concepts: list[str], unit: str = "USD", flow: bool = True) -> dict | None:
    """Most recent fiscal-year value across the concepts, preferring the latest filing."""
    best: dict | None = None
    for concept in concepts:
        for p in _annual_points(facts, concept, unit, flow):
            key = (p["end"], p.get("filed", ""))
            if best is None or key > (best["end"], best.get("filed", "")):
                best = {**p, "concept": concept}
    return best


def value_at(facts: dict, concepts: list[str], end: str, unit: str = "USD", flow: bool = False) -> dict | None:
    """Value for a specific fiscal year end (used to align balance-sheet items)."""
    best: dict | None = None
    for concept in concepts:
        for p in _annual_points(facts, concept, unit, flow):
            if p["end"] != end:
                continue
            if best is None or p.get("filed", "") > best.get("filed", ""):
                best = {**p, "concept": concept}
    return best


def reduce_facts(facts: dict, ticker: str, sector: str) -> dict[str, Any]:
    """Turn a companyfacts response into the compact record the generator uses."""
    record: dict[str, Any] = {
        "ticker": ticker,
        "name": facts.get("entityName", ticker),
        "cik": facts.get("cik"),
        "sector": sector,
        "units": "USD millions; shares in millions",
        "sources": {},
        "missing": [],
    }
    rev = latest_annual(facts, FLOW_FIELDS["revenue"])
    if rev is None:
        record["missing"].append("revenue")
        return record
    fy_end = rev["end"]
    record["fiscal_year_end"] = fy_end

    def take(field: str, point: dict | None, scale: float = 1e6) -> None:
        if point is None:
            record["missing"].append(field)
            return
        record[field] = round(point["val"] / scale, 3)
        record["sources"][field] = {"concept": point["concept"], "end": point["end"], "accn": point.get("accn")}

    take("revenue", rev)
    for field, concepts in FLOW_FIELDS.items():
        if field == "revenue":
            continue
        take(field, value_at(facts, concepts, fy_end, flow=True))
    for field, concepts in INSTANT_FIELDS.items():
        take(field, value_at(facts, concepts, fy_end, flow=False))
    take("diluted_shares", value_at(facts, SHARE_FIELDS["diluted_shares"], fy_end, unit="shares", flow=True))

    # Derived fields
    if "debt" not in record and ("debt_noncurrent" in record or "debt_current" in record):
        record["debt"] = round(record.get("debt_noncurrent", 0) + record.get("debt_current", 0), 3)
        record["missing"] = [m for m in record["missing"] if m != "debt"]
    if "debt" in record and "cash" in record:
        record["net_debt"] = round(record["debt"] - record["cash"], 3)
    if record.get("pretax_income") and record.get("income_tax") is not None and record["pretax_income"] > 0:
        rate = record["income_tax"] / record["pretax_income"]
        record["tax_rate"] = round(min(max(rate, 0.05), 0.35), 4)
    return record


def resolve_ciks(client: SecClient, tickers: list[str]) -> dict[str, int]:
    data = client.get_json(TICKERS_URL)
    by_ticker = {row["ticker"].upper(): int(row["cik_str"]) for row in data.values()}
    missing = [t for t in tickers if t.upper() not in by_ticker]
    if missing:
        print(f"warning: no CIK found for {missing}")
    return {t: by_ticker[t.upper()] for t in tickers if t.upper() in by_ticker}


def pull(root: Path | None = None) -> Path:
    cfg = load_universe(root)
    out_dir = raw_dir(root) / "edgar"
    out_dir.mkdir(parents=True, exist_ok=True)
    client = SecClient(cfg["sec"]["user_agent"], cfg["sec"].get("min_seconds_between_requests", 0.2))

    companies = cfg["companies"]
    ciks = resolve_ciks(client, [c["ticker"] for c in companies])
    fundamentals: dict[str, Any] = {}
    for c in companies:
        ticker = c["ticker"]
        if ticker not in ciks:
            continue
        print(f"edgar: {ticker} (CIK {ciks[ticker]})")
        facts = client.get_json(FACTS_URL.format(cik=ciks[ticker]))
        (out_dir / f"{ticker}_companyfacts.json").write_text(json.dumps(facts))
        rec = reduce_facts(facts, ticker, c["sector"])
        if rec["missing"]:
            print(f"  missing fields: {rec['missing']}")
        fundamentals[ticker] = rec

    path = out_dir / "fundamentals.json"
    path.write_text(json.dumps(fundamentals, indent=2))
    print(f"wrote {path} ({len(fundamentals)} companies)")
    return path
