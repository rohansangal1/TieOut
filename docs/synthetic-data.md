# Synthetic data: Fake Capital

Fake Capital LP is a fictional 10-person, long-only equity fund. The generator creates one full year of its work, plus an answer key that records the true graph and every planted bug.

```bash
tieout synth --out data/synthetic/fake_capital --seed 7               # fictional companies, offline
tieout synth --universe real --out data/synthetic/fake_capital_real   # real EDGAR numbers (pull first)
```

The same seed always produces the same firm and the same answer key.

## What gets generated

| Artifact | Where | Notes |
| --- | --- | --- |
| Excel DCF models | `models/` | One workbook per company per quarter (v1 to v4), live formulas, three main tabs |
| Positions, trades | `portfolio/positions.csv`, `portfolio/trades.csv` | Each trade links to the decision and model version behind it |
| Risk limits, exposure | `portfolio/risk_limits.json`, `portfolio/exposure_<quarter>.csv` | Single-name and sector limits from `configs/fund.yaml` |
| Investment memos | `documents/memos/` | Written when a position opens; quote the model's target and upside |
| Committee notes | `documents/committee_notes/` | One per quarter; lists every decision |
| Investor letters | `documents/investor_letters/` | One per quarter; quotes targets for top holdings |
| Emails | `comms/emails.jsonl` | Model updates, trade instructions, confirmations, risk reports, letter drafts |
| Answer key | `answer_key/` | `graph.json`, `bugs.json`, `mess.json`, `manifest.json` |

## The model

Every workbook has the same structure, so the parser and agent can be tested consistently. Concepts (named blocks) are recorded in the answer key.

| Sheet | Concept | Contents |
| --- | --- | --- |
| Inputs | Historical financials | Last fiscal year revenue, operating income, D&A, capex, shares, net debt, tax rate |
| Inputs | Forecast assumptions | Revenue growth and operating margin for five years; D&A, capex and working-capital ratios; international share and FX rates |
| Inputs | Valuation assumptions | WACC, terminal growth, current share price |
| Forecast | Revenue build | Constant-currency revenue, FX adjustment, reported revenue |
| Forecast | Operating profit | Operating income, margin, taxes, NOPAT |
| Forecast | Free cash flow | D&A, capex, change in working capital, free cash flow |
| Valuation | Discounting | Year index, discount factors, present value of each year's cash flow |
| Valuation | Terminal value | Gordon-growth terminal value and its present value |
| Valuation | Equity bridge | Enterprise value, net debt, equity value, shares |
| Valuation | Target price and upside | Target price, current price, upside |
| Valuation | Checks | Terminal value share of enterprise value |

Every formula cell is declared with its inputs in `src/tieout/synth/modelspec.py`. The generator calculates values with a small built-in evaluator, so the numbers it quotes in memos and letters always match the workbook.

## Planted bugs

Each bug is recorded in `answer_key/bugs.json` with its location and type.

| Type | Where | What it looks like |
| --- | --- | --- |
| `hardcoded_value` | Model | Target price formula overwritten with a pasted number from the previous version |
| `stale_input` | Model | FX rate left at last quarter's value while the rest of the model was updated |
| `wrong_reference` | Model | Operating income in one year uses the previous year's revenue |
| `sign_error` | Model | Capex added to free cash flow instead of subtracted |
| `range_omission` | Model | Sum of discounted cash flows skips the final year |
| `broken_external_link` | Model | Share price linked to another workbook that does not exist |
| `unit_mismatch` | Model | Margin typed as 18 instead of 0.18 |
| `stale_number_in_document` | Investor letter | Quotes a target price from an older model version |
| `memo_model_mismatch` | Memo | Upside in the memo differs from the model it cites |
| `limit_breach` | Trade | A buy pushes one position over the single-name limit |
| `trade_without_approval` | Trade | A trade with no decision or PM approval behind it |

## Deliberate mess (not bugs)

Recorded in `answer_key/mess.json`. A good reviewer should not flag these as errors:

- File names like `NWAP_DCF_v3_FINAL_so_edits.xlsx` and `copy of ...` duplicates
- Scratch tabs such as `Sheet1 (2)` with loose notes
- A hidden `old_DCF` tab
- Inconsistent number formats and a few cell comments ("check with Dana")

## Clean control firms

`tieout synth --no-bugs` builds a firm with the same structure and deliberate mess but no planted bugs. Every quoted number matches its cell, every trade has a decision, and no limit is breached. Anything a reviewer flags here is a false alarm.

## Large stress-test models

`tieout synth --scale large --models 3` writes standalone bottom-up models, each about 45,000 cells across 39 tabs:

- The usual Inputs, Forecast and Valuation tabs
- 36 segment tabs, each with 40 products (volume x price) and 60 cost lines
- Forecast revenue is the sum of the segment tabs, so every segment cell sits on a real path to the target price
- A tie-out check (`Forecast!C18`) confirms segments add up to reported revenue

Each model's answer-key graph is written as `answer_key/<TICKER>_graph.json.gz` (about 150,000 dependency edges). Recalculating one in LibreOffice matched all 44,905 cell values.

## Known limitations

- Document and trade bugs used to land in fixed quarters; since 2026-11-18 their quarters are drawn from a separate seeded stream (`bug_rng`), so placing them never shifts the main stream (models, prices, decisions), and clean firms are unchanged. The memo bug goes in a random buy memo, and most buys happen in Q1, so it still lands in Q1 most often (42 of 50 dev and test firms). A stale letter number is only planted where the target moved at least 1% between versions (a one-cent "stale" number is not a bug).
- Seed-universe models all share one layout. Real models vary far more, which is why parsers are also tested on Enron and Fuse files.

## Fictional seed universe

Offline mode uses ten made-up companies (for example Northwind Apparel, `NWAP`). Their figures are invented to look plausible and must never be presented as real.
