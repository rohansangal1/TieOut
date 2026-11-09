# Data sources

Real public data describes the outside world; the synthetic firm (Fake Capital) describes everything inside a fund. No fund publishes its internal models, trades and emails, so that part has to be generated.

## Public data

| Source | What we use | Command | Notes |
| --- | --- | --- | --- |
| SEC EDGAR XBRL API | Annual financials for each company in `configs/universe.yaml` | `tieout pull edgar` | Free, no key. SEC requires a User-Agent with contact email and asks for at most 10 requests per second. |
| SEC 13F filings | Latest holdings of the reference fund, to shape a realistic portfolio | `tieout pull holdings` | Parsed from the filing's information table XML |
| Daily prices | Close prices per ticker | `tieout pull prices` | Uses `yfinance` if installed (`pip install -e ".[prices]"`), otherwise Stooq CSV. Unofficial sources: research use only. |
| FRED | 10-year and 3-month Treasury yields, USD/EUR, CNY/USD, CPI | `tieout pull macro` | CSV download, no key |
| Damodaran (NYU) | Reference valuation spreadsheets and industry data | Manual download | Use to check our model structure looks professional |
| Enron spreadsheet corpus | 15,000+ real corporate spreadsheets and related emails | Manual, into `data/external/enron/` | Old `.xls`; convert with LibreOffice. Contains personal emails: test parsers only, keep names out of demos. |
| Fuse corpus | ~249,000 spreadsheets from a web crawl | Manual, into `data/external/fuse/` | Parser stress testing |

### Running the pulls

These scripts call public websites, so run them on your own machine (some sandboxed environments block those sites):

```bash
# SEC_USER_AGENT is read from the git-ignored .env file (or your shell environment)
tieout pull edgar
tieout pull holdings
tieout pull prices
tieout pull macro
```

`tieout pull edgar` also writes `data/raw/edgar/fundamentals.json`, the compact set of annual figures the generator reads in `--universe real` mode.

### Fields extracted from EDGAR

| Field | XBRL concepts tried, in order |
| --- | --- |
| Revenue | `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `SalesRevenueNet` |
| Operating income | `OperatingIncomeLoss` |
| D&A | `DepreciationDepletionAndAmortization`, `DepreciationAndAmortization`, `DepreciationAmortizationAndAccretionNet` |
| Capex | `PaymentsToAcquirePropertyPlantAndEquipment` |
| Cash | `CashAndCashEquivalentsAtCarryingValue` |
| Debt | `LongTermDebt`, or `LongTermDebtNoncurrent` + `LongTermDebtCurrent` |
| Pre-tax income, tax | `IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest`, `IncomeTaxExpenseBenefit` |
| Diluted shares | `WeightedAverageNumberOfDilutedSharesOutstanding` |

Companies tag differently, so some fields can be missing. The puller logs gaps and the generator falls back to sector defaults, recording each fallback in the answer key manifest.

## Off limits

Bloomberg, FactSet, Capital IQ and other licensed data, unless we hold a license.
