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
# instant items are balance-sheet values at fiscal year end. Companies tag the
# same idea differently, so each field has fallbacks (found by inspecting real
# filings: see docs/data-sources.md).
FLOW_FIELDS: dict[str, list[str]] = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
    ],
    "operating_income": ["OperatingIncomeLoss"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
}
# D&A tags nest (Depreciation is inside DepreciationAndAmortization, and so on),
# so the largest value at the fiscal year end is the total.
DNA_CONCEPTS = [
    "DepreciationDepletionAndAmortization",
    "DepreciationAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
    "Depreciation",
]
PRETAX_PARTS = [
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign",
]
NET_INTEREST_INCOME = ["InterestIncomeExpenseNonoperatingNet"]  # negative when the company pays net interest
INTEREST_EXPENSE = ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense"]
INSTANT_FIELDS: dict[str, list[str]] = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "debt": ["LongTermDebt", "DebtLongtermAndShorttermCombinedAmount"],
    "debt_noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
    "debt_current": ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent", "DebtCurrent"],
}
SHARE_FIELDS: dict[str, list[str]] = {
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
}
# When no diluted count is tagged (XOM reports only basic, which equals diluted for it)
SHARE_FALLBACKS: list[tuple[list[str], bool]] = [
    (["WeightedAverageNumberOfShareOutstandingBasicAndDiluted"], True),
    (["WeightedAverageNumberOfSharesOutstandingBasic"], True),
    (["CommonStockSharesOutstanding"], False),  # year-end count, not an average
]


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
    """Turn a companyfacts response into the compact record the generator uses.

    `derived` lists fields computed from other tags; `warnings` flags values that
    needed rescaling or clamping. Both are carried into the synthetic answer key.
    """
    record: dict[str, Any] = {
        "ticker": ticker,
        "name": facts.get("entityName", ticker),
        "cik": facts.get("cik"),
        "sector": sector,
        "units": "USD millions; shares in millions",
        "sources": {},
        "missing": [],
        "derived": [],
        "warnings": [],
    }
    rev = latest_annual(facts, FLOW_FIELDS["revenue"])
    if rev is None:
        record["missing"].append("revenue")
        return record
    fy_end = rev["end"]
    record["fiscal_year_end"] = fy_end

    def take(field: str, point: dict | None, scale: float = 1e6, required: bool = True) -> None:
        if point is None:
            if required:
                record["missing"].append(field)
            return
        record[field] = round(point["val"] / scale, 3)
        record["sources"][field] = {"concept": point["concept"], "end": point["end"], "accn": point.get("accn")}

    def at(concepts: list[str], flow: bool, unit: str = "USD") -> dict | None:
        return value_at(facts, concepts, fy_end, unit=unit, flow=flow)

    take("revenue", rev)
    take("capex", at(FLOW_FIELDS["capex"], True))
    take("income_tax", at(FLOW_FIELDS["income_tax"], True))
    take("cash", at(INSTANT_FIELDS["cash"], False))

    # D&A: largest of the nested tags
    dna_points = [pt for c in DNA_CONCEPTS if (pt := at([c], True))]
    take("dna", max(dna_points, key=lambda pt: pt["val"]) if dna_points else None)

    # Pre-tax income: total tag, else domestic + foreign
    pretax = at(FLOW_FIELDS["pretax_income"], True)
    if pretax:
        take("pretax_income", pretax)
    else:
        parts = [at([c], True) for c in PRETAX_PARTS]
        if all(parts):
            record["pretax_income"] = round(sum(pt["val"] for pt in parts) / 1e6, 3)
            record["derived"].append("pretax_income = domestic + foreign")
        else:
            record["missing"].append("pretax_income")

    # Operating income: reported, else pre-tax income plus net interest expense
    op = at(FLOW_FIELDS["operating_income"], True)
    if op:
        take("operating_income", op)
    elif "pretax_income" in record:
        net_interest = at(NET_INTEREST_INCOME, True)
        expense = at(INTEREST_EXPENSE, True)
        if net_interest:
            record["operating_income"] = round(record["pretax_income"] - net_interest["val"] / 1e6, 3)
            how = f"pretax_income - {net_interest['concept']}"
        elif expense:
            record["operating_income"] = round(record["pretax_income"] + expense["val"] / 1e6, 3)
            how = f"pretax_income + {expense['concept']}"
        else:
            record["operating_income"] = record["pretax_income"]
            how = "pretax_income (no interest tag found)"
        record["derived"].append(f"operating_income = {how}")
    else:
        record["missing"].append("operating_income")

    # Debt: a total tag, else noncurrent + current. Never total from the current part alone.
    debt = at(INSTANT_FIELDS["debt"], False)
    if debt:
        take("debt", debt)
    else:
        nonc = at(INSTANT_FIELDS["debt_noncurrent"], False)
        cur = at(INSTANT_FIELDS["debt_current"], False)
        if nonc:
            record["debt"] = round((nonc["val"] + (cur["val"] if cur else 0)) / 1e6, 3)
            parts = nonc["concept"] + (f" + {cur['concept']}" if cur else "")
            record["derived"].append(f"debt = {parts}")
        else:
            record["missing"].append("debt")

    # Diluted shares: some filers report in millions despite the "shares" unit
    shares = at(SHARE_FIELDS["diluted_shares"], True, unit="shares")
    if shares is None:
        for concepts, flow in SHARE_FALLBACKS:
            shares = at(concepts, flow, unit="shares")
            if shares:
                record["derived"].append(f"diluted_shares = {shares['concept']} (no diluted tag)")
                break
    if shares and shares["val"] < 1e5:
        record["diluted_shares"] = round(shares["val"], 3)
        record["sources"]["diluted_shares"] = {
            "concept": shares["concept"],
            "end": shares["end"],
            "accn": shares.get("accn"),
        }
        record["warnings"].append(f"diluted_shares reported as {shares['val']}; treated as millions")
    else:
        take("diluted_shares", shares)

    if "debt" in record and "cash" in record:
        record["net_debt"] = round(record["debt"] - record["cash"], 3)
    if record.get("pretax_income") and record.get("income_tax") is not None and record["pretax_income"] > 0:
        rate = record["income_tax"] / record["pretax_income"]
        record["tax_rate"] = round(min(max(rate, 0.05), 0.35), 4)
        if record["tax_rate"] != round(rate, 4):
            record["warnings"].append(f"tax rate {rate:.3f} clamped to {record['tax_rate']}")
    margin = record.get("operating_income", 0) / record["revenue"] if record.get("revenue") else 0
    if not -0.2 <= margin <= 0.7:
        record["warnings"].append(f"operating margin {margin:.1%} looks unusual")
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
    ciks = resolve_ciks(client, [c["ticker"] for c in companies if "cik" not in c])
    for c in companies:
        if "cik" in c:  # pinned in configs/universe.yaml, e.g. after a corporate reorganization
            ciks[c["ticker"]] = int(c["cik"])
    fundamentals: dict[str, Any] = {}
    for c in companies:
        ticker = c["ticker"]
        if ticker not in ciks:
            continue
        print(f"edgar: {ticker} (CIK {ciks[ticker]})")
        facts = client.get_json(FACTS_URL.format(cik=ciks[ticker]))
        (out_dir / f"{ticker}_companyfacts.json").write_text(json.dumps(facts))
        rec = reduce_facts(facts, ticker, c["sector"])
        for label in ("missing", "derived", "warnings"):
            if rec[label]:
                print(f"  {label}: {rec[label]}")
        fundamentals[ticker] = rec

    path = out_dir / "fundamentals.json"
    path.write_text(json.dumps(fundamentals, indent=2))
    print(f"wrote {path} ({len(fundamentals)} companies)")
    return path
