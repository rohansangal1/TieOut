# Real-file test: Enron spreadsheets

Everything else in Tieout is scored on synthetic firms that our own generator wrote. This is the
first test on spreadsheets real people made: the Enron spreadsheet corpus, files attached to Enron
emails that became public during the investigation.

```bash
brew install --cask libreoffice                                       # once: converts old .xls files
git clone --depth 1 --filter=blob:none --sparse https://github.com/SheetJS/enron_xls data/external/enron/repo
git -C data/external/enron/repo sparse-checkout set nuix               # only the cleaned subset (617 files, ~40 MB)
tieout convert-xls data/external/enron/repo/nuix data/external/enron/xlsx      # ~4 minutes
tieout eval realfiles data/external/enron/xlsx                         # ~3 minutes; report in data/reports/
```

`data/external/` is git-ignored. Never commit these files.

## Where the files come from, and privacy

The SheetJS copy (CC0) holds about 20,900 `.xls` files in two folders. `nuix/` (617 files) was
extracted from Nuix's cleaned version of the email set. `edrm/` (about 20,300) comes from the original
EDRM archive, which its README says contained personal data such as birth dates and Social Security
numbers. We test on `nuix/`.

Whatever the source, the harness never prints or stores cell values, text, labels or formulas.
Reports hold counts, error types, function names, file names and cell addresses only. A test plants a
fake Social Security number in a workbook and checks it never reaches the report.

## Pipeline

1. **Convert.** `openpyxl` cannot read the old binary `.xls` format, so LibreOffice converts each file
   to `.xlsx` (about 0.4 s per file). Some "xls" files are really HTML, text or SYLK; LibreOffice
   converts most of those too.
2. **Parse** each file in a worker process with a 60-second limit, so one huge or broken file cannot
   stop the run.
3. **Compare** our recalculated value of every formula with the value saved in the file.
4. **Run the single-file rules** and count where they fire, then sample 50 findings into
   `data/reports/realfiles_findings_to_label.csv` for a person to open and label.

## Results: 616 cleaned files (2026-11-17)

| Measure | Result |
| --- | --- |
| Files opened | 612 of 616 (99.4%, 95% interval 98.3% to 99.7%). The 4 failures are converted files openpyxl rejects |
| Cells, formulas | 2.1 million cells, 829,335 formulas, in 337 files with formulas |
| Formulas computed, all files | 36.9%. Misleading: 515,000 formulas are in 16 files that link to *other* workbooks not attached to the emails, which no tool could compute |
| Formulas computed, files without external links | **83.4%** (262,298 of 314,365) |
| Files computed completely | 172 of 337 with formulas (161 before the finance functions) |
| Agreement with saved values | **99.96%** (115 differences in 306,148 compared values; `tieout eval realfiles` also reports agreement for each function) |
| Speed | median 0.03 s per file, slowest 17 s (80,000 cells), about 14,000 cells/s |

**Finance functions** (added after the first run): every value we could compare agrees with the file.

| Function | Values compared | Agree |
| --- | --- | --- |
| `PMT` | 871 | 871 |
| `PV` | 720 | 720 |
| `NPV` | 211 | 211 |
| `IPMT`, `PPMT` | 75 each | 75 each |
| `FV` | 21 | 21 |
| `IRR` | 8 | 8 |

`XNPV` and `XIRR` appear in 18,000 formulas in 9 files, but all of them take their cash flows from
other workbooks that were not attached, so they are checked only against Excel's documentation
examples, not against real files. `IRR` (8 values) is a thin real-file check too.

**Functions added after this run** (2026-11-18), the ones that blocked most formulas in the sample:
text (`LEN`, `LEFT`, `RIGHT`, `MID`, `FIND`, `SEARCH`, `TRIM`, `SUBSTITUTE`, `VALUE`, `&`...), lookups
(`VLOOKUP`, `HLOOKUP`, `INDEX`, `MATCH`, `LOOKUP`, `CHOOSE`), conditional (`SUMIF(S)`, `COUNTIF(S)`,
`AVERAGEIF`, `SUMPRODUCT` over plain ranges), dates (`WEEKDAY`, `EDATE`, `EOMONTH`, `WORKDAY`,
`NETWORKDAYS`) and statistics (`MEDIAN`, `PERCENTILE`, `QUARTILE`, `LARGE`, `SMALL`, `STDEV`, `VAR`),
plus `IFNA`/`ISNA` and the `_xlfn.` prefix files use for newer functions; and bond and day-count
functions (`parser/bonds.py`): `PRICE`, `YIELD`, `DURATION`, `MDURATION`, `YEARFRAC`, the `COUP*`
family, `DISC`, `PRICEDISC`, `YIELDDISC`, `INTRATE`, `RECEIVED`, `TBILLPRICE`, `TBILLYIELD`, `TBILLEQ`,
`ACCRINTM`. They are checked against Excel's documented examples (`tests/test_lookups.py`,
`tests/test_bonds.py`; all 22 bond examples agree to 6 or more digits), **not yet against these
files**: the 83.4% above is from before them. Whole-column and whole-row ranges (`SUM(B:B)`,
`VLOOKUP(x, A:D, 2, 0)`, `SUM(3:3)`) were added after this run too (2026-11-25). They are checked on
unit tests only (`tests/test_whole_column.py`); the Enron re-run is still pending. Still unsupported: array
arithmetic (`SUMPRODUCT((A1:A9>0)*B1:B9)`), `TEXT` formats, `ACCRINT` and odd-period bonds
(`ODDFPRICE`...). Kept unsupported on purpose: `NOW`/`TODAY` (change on every open), `SUBTOTAL` (it skips
nested subtotals; a naive version would double-count), and add-in functions whose code is not in the file.

### Rule behaviour

| Rule | Before this test | After the fixes below | Files with findings |
| --- | --- | --- | --- |
| `short_sum_range` | 5,451 | 85 | 69 |
| `inconsistent_row_formula` | 593 | 593 | 28 |
| `external_link` | 360,738 (one per cell) | 167 (one per linked file) | 16 |
| `percent_outlier` | 1 | 1 | 1 |

Without labels we cannot say how many findings are real problems. Opening the 50 sampled findings and
marking each one is the next step; until then, treat the remaining counts as alarms, not errors found.

## What the test changed in the product

| Problem found | Fix | Effect |
| --- | --- | --- |
| Blank cells counted as 0 inside `MIN`, `MAX`, `AVERAGE`, `COUNT`, `PRODUCT` (Excel skips them) | References passed to functions are read raw; blanks are skipped. In arithmetic a blank is still 0 | 60-file sample: mismatches with saved values 88 to 22 |
| `1 = TRUE` was true, `"abc" = "ABC"` was false | Comparisons follow Excel: types never equal each other, text ignores case, numbers < text < logicals | |
| Separator lines typed as `=========` read as formulas | Treated as text | 78 false "inconsistent formula" alarms gone in the sample |
| Dates in cells reached formulas as text | Dates are passed to formulas as Excel serial numbers | `YEAR(A1)` works |
| Missing common functions | Added `TRUE`, `FALSE`, `INT`, `MOD`, `POWER`, `EXP`, `LN`, `LOG`, `LOG10`, `SIGN`, `ROUNDUP`, `ROUNDDOWN`, `COUNTA`, `DATE`, `YEAR`, `MONTH`, `DAY`, `DAYS360`, `ISNUMBER`, `ISTEXT`, `ISBLANK`, `ISERROR`, `ISERR` | Sample coverage 79.6% to 85.1% |
| `short_sum_range` fired on deliberate partial sums (quarterly subtotals, year-to-date) | Only flags a sum that misses the *last* item of its series (98.5% of alarms were mid-series) | 5,451 to 85 alarms; synthetic dev still 110 of 110 bugs, 0 false alarms |
| `external_link` raised one finding per linked cell | One finding per linked workbook, with the cell count | 360,738 to 167 findings |
| A file over the time limit was reported as "could not open" | The harness's timeout can no longer be caught by the parser's error handling | Reported as a timeout |

## Read these results with care

- **"Agreement with saved values" means agreement with LibreOffice**, which recalculated the files
  when converting them, not with the Excel that made them. The two disagree in corners. For example,
  for day 0 Excel says year 1900 and LibreOffice says 1899, which explains 29 of the 43
  differences in the 60-file sample. We follow Excel.
- **Agreement is only measured on formulas we computed.** The 16% we cannot compute are not in it, so
  99.96% describes the formulas we handle, not all formulas.
- **Enron is 2000-2001 energy trading, not a 2026 hedge fund.** The files are older, use fewer
  functions and have no versions of the same model, so the version-diff rules (hardcodes, stale inputs)
  and document checks were not tested here.
- **One run, one subset, no labels.** The rule changes were made on this same set, so the 85 and 593
  counts are not a clean held-out result. The `edrm/` folder (20,300 files) is the natural test set for
  a second run, with care for the personal data it contains.
