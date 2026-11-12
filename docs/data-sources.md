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

Companies tag the same number differently, so each field has fallbacks. These were chosen by inspecting the real filings for the 15-company universe.

| Field | XBRL tags tried, in order | If none is found |
| --- | --- | --- |
| Revenue | `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `SalesRevenueNet` | Company skipped |
| Pre-tax income | `IncomeLossFromContinuingOperationsBeforeIncomeTaxes...` | Domestic + foreign parts |
| Operating income | `OperatingIncomeLoss` | Pre-tax income minus `InterestIncomeExpenseNonoperatingNet`, or plus interest expense (NKE, JNJ, PFE, CVX don't tag operating income) |
| D&A | Largest of `DepreciationDepletionAndAmortization`, `DepreciationAndAmortization`, `DepreciationAmortizationAndAccretionNet`, `Depreciation` | Sector default in the generator |
| Capex | `PaymentsToAcquirePropertyPlantAndEquipment`, `PaymentsToAcquireProductiveAssets` | Sector default in the generator |
| Cash | `CashAndCashEquivalentsAtCarryingValue`, `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents` | Net debt treated as 0 |
| Debt | `LongTermDebt`, `DebtLongtermAndShorttermCombinedAmount` | Noncurrent + current tags; never the current portion alone |
| Diluted shares | `WeightedAverageNumberOfDilutedSharesOutstanding`, then `...BasicAndDiluted`, basic weighted average, year-end shares outstanding (XOM tags only basic) | Company skipped. Values under 100,000 are treated as already in millions (MCD reports this way) |
| Tax rate | Income tax / pre-tax income | Clamped to 5% to 35%, with a warning |

Each company record in `fundamentals.json` lists `missing`, `derived` and `warnings`; the generator copies `derived` and `warnings` into the firm's `answer_key/manifest.json` as `data_notes`.

**Pinned CIKs.** A ticker can move to a new legal entity (XOM now maps to a newly created holding company with no filing history). Add `cik:` to a company in `configs/universe.yaml` to pin the entity that holds the filings.

## Off limits

Bloomberg, FactSet, Capital IQ and other licensed data, unless we hold a license.
