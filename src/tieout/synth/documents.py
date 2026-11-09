"""Text for memos, committee notes, investor letters and emails.

Numbers are passed in from computed models, never invented here, so every
quoted figure can be traced to a cell (recorded as a CITES edge).
"""

from __future__ import annotations

SECTOR_RISKS = {
    "Consumer Discretionary": ["Weaker consumer spending", "Promotional pressure on margins"],
    "Consumer Staples": ["Private-label competition", "Input cost inflation"],
    "Information Technology": ["Cyclical demand", "Customer concentration"],
    "Health Care": ["Pricing regulation", "Pipeline setbacks"],
    "Energy": ["Commodity price swings", "Capital discipline"],
    "Industrials": ["Order cycle slowdown", "Raw material costs"],
    "Communication Services": ["Subscriber churn", "Content cost growth"],
}


def usd(x: float) -> str:
    return f"${x:,.2f}"


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def memo(
    *,
    name,
    ticker,
    sector,
    date,
    author,
    file_name,
    version,
    target,
    price,
    upside,
    growth_y1,
    margin_y5,
    wacc,
    tg,
    weight,
) -> str:
    risks = SECTOR_RISKS.get(sector, ["Execution risk", "Valuation risk"])
    return f"""# Investment memo: {name} ({ticker})

**Date:** {date}
**Analyst:** {author}
**Recommendation:** Buy, initial weight {pct(weight)} of NAV
**Model:** {file_name} (version {version})

## Thesis

Our DCF gives a target price of {usd(target)} against a current price of {usd(price)}, an upside of {pct(upside)}.

## Key assumptions

| Assumption | Value |
| --- | --- |
| Revenue growth, year 1 | {pct(growth_y1)} |
| Operating margin, year 5 | {pct(margin_y5)} |
| WACC | {pct(wacc)} |
| Terminal growth | {pct(tg)} |

## Risks

- {risks[0]}
- {risks[1]}
"""


def committee_note(*, quarter, date, rows: list[dict], attendees: list[str]) -> str:
    lines = "\n".join(
        f"| {r['ticker']} | {r['action']} | {usd(r['target'])} | {pct(r['upside'])} | {r['rationale']} |" for r in rows
    )
    return f"""# Investment committee notes: {quarter}

**Date:** {date}
**Attendees:** {", ".join(attendees)}

| Ticker | Decision | Target price | Upside | Rationale |
| --- | --- | --- | --- | --- |
{lines}
"""


def investor_letter(*, fund, quarter, date, nav, nav_change, holdings: list[dict], author) -> str:
    rows = "\n".join(
        f"| {h['name']} ({h['ticker']}) | {pct(h['weight'])} | {usd(h['target'])} | {pct(h['upside'])} |"
        for h in holdings
    )
    return f"""# {fund}: quarterly letter, {quarter}

**Date:** {date}
**Prepared by:** {author}

Dear partners,

Net asset value ended the quarter at {usd(nav / 1e6)} million, a change of {pct(nav_change)} over the quarter.

## Largest holdings

| Holding | Weight | Our target price | Upside |
| --- | --- | --- | --- |
{rows}

Thank you for your continued support.
"""


def model_update_email(*, ticker, version, target, upside, prev_target) -> tuple[str, str]:
    subject = f"{ticker} model updated to v{version}"
    change = "" if prev_target is None else f" (was {usd(prev_target)})"
    body = (
        f"Updated the {ticker} model for this quarter. Target price is now {usd(target)}{change}, "
        f"upside {pct(upside)}. File attached."
    )
    return subject, body


def trade_instruction_email(*, ticker, side, shares) -> tuple[str, str]:
    return (f"{side.title()} {ticker}", f"Please {side} {abs(shares):,} shares of {ticker}. Approved per committee.")


def execution_email(*, ticker, side, shares, price) -> tuple[str, str]:
    return (
        f"Executed: {side} {ticker}",
        f"Done: {side} {abs(shares):,} {ticker} at an average {usd(price)}. Please book and settle.",
    )


def risk_email(*, quarter, breaches: list[str], top_sector: str, top_sector_weight: float) -> tuple[str, str]:
    breach_text = "No limit breaches." if not breaches else "Breaches: " + "; ".join(breaches) + "."
    return (
        f"Exposure report {quarter}",
        f"Attached is the {quarter} exposure report. Largest sector is {top_sector} at "
        f"{pct(top_sector_weight)}. {breach_text}",
    )
