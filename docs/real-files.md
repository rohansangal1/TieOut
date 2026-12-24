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
3. **Compare** our recalculated value of every formula with the value saved in the file (a cell saved
   as a date is compared as its serial number).
4. **Run the single-file rules** and count where they fire, then sample 50 findings into
   `data/reports/realfiles_findings_to_label.csv` for a person to label. `tieout rate` shows each finding with
   the cells around it and saves the answers; `tieout eval label-score` gives the share that are real, per rule.
   Cell contents go to the page only, never to a file. A re-run never overwrites a sheet that has labels.

## Re-run after review: `IRR` over a block is unsupported (2026-12-08)

A code review pointed out that reading a block of several rows and columns column by column was
chosen to match LibreOffice, which recalculated these files when they were converted, so it says
nothing about what Excel does, and Excel does not document its order. `IRR` over such a block is now
`unsupported` rather than a guess. The same review fixed blanks in comparisons, `ISNUMBER`/`ISTEXT`/
`ISBLANK` on errors, `IFERROR` on errors returned as values, `COUNTA` and `COUNTIF` over error
elements, and references on sheets whose name has an apostrophe (`docs/parser.md`); none of these
changed a number in these files.

| | 2026-12-07 | 2026-12-08 |
| --- | --- | --- |
| Data-table cells computed | 82 of 108 | **24 of 108** (all 24 agree) |
| `IRR` over a block, `unsupported` | 0 | 67 |
| Compared with saved values | 374,365 | 374,311 |
| Differences | 63 | 63 |
| Files computed completely | 213 of 337 | 213 of 337 |

The 58 data-table cells lost all came from one formula pattern, `IF(IRR(C63:AB68, ...)>0, ...)`.
They come back once a file saved by Excel shows Excel's order.

## Results: array arithmetic, `IRR` roots, text, add-in values (2026-12-07)

Same 616 files. The 2026-12-06 code (git `1d9abb3`) and the new code were both run on the same
machine on the same day, so the columns compare code only.

| Measure | 2026-12-06 code | 2026-12-07 code |
| --- | --- | --- |
| Formulas computed, all files | 45.4% (377,023) | 45.4% (377,054) |
| Formulas computed, files without external links | 97.3% (305,814 of 314,365) | unchanged |
| Data-table cells computed | 51 of 108 | **82 of 108** |
| `TABLE` values agreeing with saved values | 48 of 51 | **71 of 71** |
| `#NUM!` results | 36 | **2** |
| Agreement with saved values | 99.98% (66 differences in 374,345) | 99.98% (**63** differences in 374,365) |
| Files computed completely | 213 of 337 | 213 of 337 |

- **The `IRR` differences are fixed.** Two causes, both found from the 3 differing table cells. (1)
  The formula `IF(IRR(C63:AB68,+B63)>0, ...)` takes `IRR` of a block of six rows; LibreOffice reads
  such a block column by column, we read it row by row, which gives a different cash-flow order and a
  different rate. `IRR` read such a block column by column for this run; after review (2026-12-08)
  it is `unsupported` instead, because LibreOffice's order says nothing about Excel's, which is not
  documented (see below for the re-run). (2) With several sign changes, `IRR` now follows Excel's and
  LibreOffice's own search (Newton's method from the guess, at most 20 steps) instead of a wider
  search, so it finds the same root or none.
- **What is left in the tables:** 26 table cells are still not computed: 21 wait for external links,
  2 are `#NUM!` and 3 are blocked by a cell in the chain that is itself an `IRR` that does not
  converge. 5 computed table cells give the text `"   N/A"` where the file saved `#N/A`: LibreOffice
  saves its "no convergence" error as `#N/A`, so there its `IRR` gave up after 20 steps and ours,
  starting from the same guess, settled. These are not counted as differences (an error is not
  compared), and they sit on the edge of convergence, where tiny differences in arithmetic decide.
- **Array arithmetic** (`{=SUM(A1:A9*B1:B9)}`, `SUMPRODUCT((A1:A9>0)*B1:B9)`), **`INDEX` returning a
  range**, **text-to-number for currency, brackets, times and month names**, and **`SUM("5", 1)`**
  change nothing here: the Enron files use none of them (their only array formulas are
  `TRANSPOSE`, all of which already agreed, and their 18,000 `SUMPRODUCT`s are of plain ranges in
  files with external links). They are checked by unit tests.
- **Add-in saved values:** all 4,358 add-in formulas (`HPVAL`, `HPHEA`) were saved as `#NAME?`,
  because LibreOffice converted the files without the Hyperion add-in. So no feed value is usable and
  the 1,924 formulas that wait for them stay blocked. Files saved by Excel with the add-in installed
  hold the real values, which the parser now reads.

## Results: `MAXA`, array formulas, data tables (2026-12-06)

Same 616 `nuix/` files and conversion. The 2026-11-29 code was run again just before, on the same
machine, so the two columns compare code only.

| Measure | 2026-11-29 code | 2026-12-06 code |
| --- | --- | --- |
| Formulas | 829,384 | 830,303 (see below) |
| Formulas computed, all files | 44.2% (366,647) | **45.4%** (377,023) |
| Formulas computed, files without external links | 97.3% (305,814 of 314,365) | 97.3%, unchanged |
| Formulas computed, files with external links | 11.8% (60,833 of 515,019) | **13.8%** (71,209 of 515,938) |
| Files computed completely | 213 of 337 | 213 of 337 |
| Agreement with saved values | 99.98% (63 differences in 363,970) | 99.98% (66 differences in 374,345) |
| Rule findings | 593 / 85 / 167 / 1 | unchanged |

All three items were in 9 near-identical files with external links, so the files without links do
not change.

- **`MAXA`**: all 235 compute and agree with the saved values.
- **Array formulas**: all 49 are `{=TRANSPOSE(range)}` spread over part of a row. Every cell of the
  array range now holds the formula (968 cells), where before only the first did and the others
  looked like typed inputs. That is why the formula count grows by 919. All 968 compute and agree.
- **Data tables**: the 108 `TABLE` cells are LibreOffice's form, `=TABLE(formula, input, value,
  input, value)`, 12 in each file. 51 compute: 48 agree and 3 differ. 21 wait for inputs from the
  links (`blocked`). 36 give `#NUM!`. The report counts table and array cells, and how many compute,
  under `data_tables_and_arrays`.
- **The 3 differences and 36 `#NUM!`** come from one formula pattern: an `IF` on an `IRR` over cash
  flows that change sign many times, recalculated for each table value. In one file our `IRR` finds
  a positive rate (there are two, near 0.5% and 4.6%) where LibreOffice's result took the `"N/A"`
  branch. In 4 files our `IRR` finds no rate (`#NUM!`) where LibreOffice saved `"N/A"` text or
  `#N/A`. This is the known limit of `IRR` with several sign changes (`docs/parser.md`), not of the
  table itself; the other 48 table values agree.
- 10,376 more formulas compute in the linked files: the 919 new array cells, the 235 `MAXA`, 49 first
  array cells and 51 table cells, and 9,122 formulas that waited for them (blocked formulas fall
  from 93,665 to 84,563).
- Timing: total parse time 139 s before and 142 s after, on the same machine, run in chunks.

**Still not tested by real files:** no file here uses a bond or day-count function, a whole-column
or whole-row range, `INDEX`, `MATCH`, `SUMIFS`, `COUNTIFS`, `OFFSET` or `INDIRECT`, or Excel's own
data-table block (checked again on 2026-12-06 by scanning every formula in the 616 files). These
stay checked by unit tests only, until a set such as `edrm/` (personal data, not downloaded) or
newer files is used.

## Results: add-ins, text arithmetic, `TRUNC`, `CELL` (2026-11-29)

Same 616 `nuix/` files and conversion. The 2026-11-27 code was run again just before, on the same
machine, so the two columns compare code only.

| Measure | 2026-11-27 code | 2026-11-29 code |
| --- | --- | --- |
| Formulas computed, all files | 43.8% | **44.2%** |
| Formulas computed, files without external links | 97.2% (305,544 of 314,365) | **97.3%** (305,814 of 314,365) |
| Files computed completely | 210 of 337 | **213** of 337 |
| Agreement with saved values | 99.98% (63 differences in 360,391) | **99.98%** (63 differences in 363,970) |

- **Numbers stored as text** in arithmetic now convert as in Excel. In files without external links
  the 254 `TypeError`s compute and agree. In the linked files 184 more, such as dates written as text
  and subtracted (`="3/1/06"-"2/1/06"`, saved as 28), compute too, and 3,125 formulas that waited for
  them follow.
- **`TRUNC`**: all 16 compute and agree.
- **Add-in functions** have their own status. In files without external links: `HPVAL` 3,842 and
  `HPHEA` 516 formulas (Hyperion), and 1,924 formulas that wait for them, 6,282 in all, all in one
  file. These can never be computed from the file. The report lists them under `add_in_functions`
  and `add_in_formulas`, apart from `unsupported_functions`.
- **`CELL`**: all 120 are `CELL("filename")` with no reference, which gives the path the file was
  saved at. Still not computed, now reported as `unsupported: CELL filename`. `CELL` with a reference
  and `"row"`, `"col"`, `"address"` or `"contents"` is supported but not used by these files.
- The 63 differences are the same `ROUND(SUM(...))` rows as before.

What still stops formulas in files without external links (8,551): add-ins and formulas waiting for
them 6,282, `#DIV/0!` and `#REF!` 1,267, `NOW` and `TODAY` 499, other blocked formulas 359, `CELL` 120,
`SUBTOTAL` 18, other 6. Timing: one 144,000-cell file parsed back to back takes 6.3 to 6.6 s with the
new code and 6.1 to 6.3 s with the old one.

## Results: implicit intersection (2026-11-27)

Same 616 `nuix/` files and conversion as the 2026-11-25 run, with implicit intersection added
(`docs/parser.md`): a range where one value is expected reads the cell in the formula's row or column,
as Excel did before dynamic arrays.

| Measure | 2026-11-25 | 2026-11-27 |
| --- | --- | --- |
| Formulas computed, all files | 42.8% | **43.8%** |
| Formulas computed, files without external links | 94.6% (297,276 of 314,365) | **97.2%** (305,544 of 314,365) |
| Files computed completely | 207 of 337 | **210** of 337 (the 3 `VLOOKUP` files) |
| Agreement with saved values | 99.98% (66 differences in 352,123) | **99.98%** (63 differences in 360,391) |
| `VLOOKUP` values compared | 0 | **8,268, all agree** |
| Rule findings | 593 / 85 / 167 / 1 | unchanged |

The 8,268 `VLOOKUP` formulas (`VLOOKUP($B$4:$B$2636, ...)`, 2,756 in each of 3 near-identical files)
now compute and all agree. The 3 formulas that returned a whole range (`=Other!A3:D3`) now read one
cell and agree. The 63 differences left are the `ROUND(SUM(...))` rows in one file, unchanged.
Nothing else changed: the other reasons formulas stop are as in the table below, minus the `VLOOKUP`
line. Timing is not compared with 2026-11-25: this run was split into chunks on a busier machine; on
30 files timed back to back, the old and new code take the same time.

## Results: re-run with the new functions (2026-11-25)

Same 616 `nuix/` files, converted again from a fresh clone (LibreOffice on Linux this time), with the
lookup, text, conditional, date, statistics and bond functions and whole-column ranges. To separate
the new code from the new conversion, the 2026-11-17 code (commit `c77124c`) was also run on this
conversion; it gives almost the same numbers as the first run (82.7% vs 83.4% without external links,
171 vs 172 complete files, 116 vs 115 differences in the same 306,148 compared values).

| Measure | 2026-11-17 | 2026-11-25 |
| --- | --- | --- |
| Files opened | 612 of 616 | 612 of 616 (same 4 files openpyxl rejects) |
| Cells, formulas | 2.1 million, 829,335 | same |
| Formulas computed, all files | 36.9% (37.8% with the old code on this conversion) | **42.8%** (354,800). Most of the rest is still in the 16 files with external links |
| Formulas computed, files without external links | 83.4% (82.7% on this conversion) | **94.6%** (297,276 of 314,365) |
| Files computed completely | 172 of 337 | **207** of 337 |
| Agreement with saved values | 99.96% (115 differences in 306,148) | **99.98%** (66 differences in 352,123) |
| Speed | median 0.03 s, slowest 17 s, ~14,000 cells/s | median 0.03 s, 95th percentile 0.8 s, slowest 20 s (80,000 cells), ~14,800 cells/s |
| Rule findings | 593 / 85 / 167 / 1 | unchanged (`inconsistent_row_formula` / `short_sum_range` / `external_link` / `percent_outlier`) |

The first pass of the new code found **803** differences: 687 of them in 3 near-identical files,
where `SUMIF` read a name that several sheets define for their own range (fixed below). The 66 left:
63 in one file (`ROUND(SUM(...))` rows), the same 63 the old code gets, so they are not from the new
functions; and 3 formulas that return a whole range (`=Other!A3:D3`), which need implicit
intersection (follow-up). 9,089 of the compared values are new for another reason: the harness now
compares cells saved as dates (as serial numbers); before, they were skipped.

**New functions on real files:**

| Function | Formulas using it | Values compared | Agree | Note |
| --- | --- | --- | --- | --- |
| `LEN`, `LEFT`, `RIGHT`, `FIND` | 21,094 each (the same formulas) | 21,094 | 21,094 | |
| `WEEKDAY` | 11,268 | 11,268 | 11,268 | |
| `EDATE` | 2,112 | 2,112 | 2,112 | |
| `SUMIF` | 635 | 635 | 635 | 485 before the sheet-scoped name fix |
| `WORKDAY` | 303 | 303 | 303 | saved as dates, compared as serial numbers |
| `CHOOSE` | 466 | 12 | 12 | the other 454 read inputs that LibreOffice could not compute either (`#NAME?`) |
| `VLOOKUP` | 8,268 | 0 | | all `#N/A`: the lookup value is written as a column range, which old Excel reads by implicit intersection (the cell in the formula's row). Not supported yet; 3 files |
| `SUMPRODUCT` | 18,000 | 0 | | all in files with external links: inputs not available |
| `XNPV`, `XIRR` | 9,000 each | 0 | | same |
| `PERCENTILE` | 502 | 0 | | same |
| `LOOKUP` | 13 | 0 | | same |

Finance functions are unchanged: `PMT` 871, `PV` 720, `NPV` 211, `IPMT` and `PPMT` 75 each, `FV` 21,
`IRR` 8, all agree. **Not tested by these files at all:** no formula uses a bond or day-count
function, and no formula uses a whole-column or whole-row range or a range over 20,000 cells, so both
are still checked on unit tests only. `INDEX`, `MATCH`, `HLOOKUP`, `SUMIFS`, `COUNTIF(S)`, the
statistics functions other than `PERCENTILE`, `MID`, `SEARCH`, `SUBSTITUTE` and `TRIM` do not appear
either.

**What still stops formulas** in files without external links (17,089 formulas):

| Reason | Formulas |
| --- | --- |
| `VLOOKUP` with a range as the lookup value (implicit intersection) | 8,268 |
| Add-in functions `HPVAL` (3,842) and `HPHEA` (516); their code is not in the files | 4,358 |
| Blocked by an uncomputed input | 2,283 |
| `#DIV/0!` and `#REF!` (most are saved as errors too) | 1,267 |
| `NOW` (463) and `TODAY` (36), kept unsupported on purpose | 499 |
| Arithmetic on numbers stored as text (`="5"-1`; Excel converts, we raise an error) | 254 |
| `CELL` 120, `SUBTOTAL` 18, `TRUNC` 16, other syntax 6 | 160 |

In the files with external links, besides the links themselves: `MAXA` 235, `TABLE` (data tables)
108, and 49 array formulas (`TRANSPOSE`). All three compute since 2026-12-06 (see above).

### Fixes from this run

| Problem found | Fix | Effect |
| --- | --- | --- |
| Several sheets defined the same sheet-scoped name for their own range; the parser kept the first one for every sheet | A sheet's own names win when its formulas use them (`parser/workbook.py`, `parser/refs.py`; test with synthetic data in `tests/test_parser.py`) | 687 differences in 3 files gone; 1,225 formulas in another file that read an unknown name now compute |
| Array formulas (`{=...}`) reached other formulas as openpyxl objects: `TypeError`s, and in one case a wrong "ok" value | Read as formulas, with status `unsupported: array formula` | 49 array formulas; 128 `TypeError`s become "blocked" |
| Cells saved as dates were never compared | Compared as serial numbers (`eval/realfiles.py`) | 9,089 more values compared; `WORKDAY` now checked |
| A quoted sheet name with brackets (`'Name (2)'!A1`) was counted as a function, so sheet names could reach the report | Quoted sheet names and text are removed before function names are counted | Function counts hold function names only |

## Results: 616 cleaned files (2026-11-17, first run)

Kept as history; the 2026-11-25 re-run above replaces these numbers.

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
`tests/test_bonds.py`; all 22 bond examples agree to 6 or more digits). The 83.4% above is from
before them. Whole-column and whole-row ranges (`SUM(B:B)`, `VLOOKUP(x, A:D, 2, 0)`, `SUM(3:3)`) were
added after this run too (2026-11-25; `tests/test_whole_column.py`). The re-run with all of them is the
2026-11-25 section above; the Enron files use none of the bond functions or whole-column ranges. Still unsupported: array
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
- **Agreement is only measured on formulas we computed.** The 5.4% we cannot compute in files without
  external links (16.6% in the first run) are not in it, so 99.98% describes the formulas we handle,
  not all formulas. Some new functions have few or no compared values (`CHOOSE` 12, `VLOOKUP` 0), and
  bond functions and whole-column ranges are not used by these files at all.
- **Most of the new agreement comes from few files.** The 21,094 text-function values come from 9
  files, `WEEKDAY` and `WORKDAY` from 3, `CHOOSE` from 1, so they test a few formula patterns many
  times. `SUMIF` (84 files) and `EDATE` (9) are broader checks.
- **The second run used a new conversion** (LibreOffice on Linux, not macOS). The old code on the new
  conversion computes 0.7 points fewer formulas than in the first run, so small changes between runs
  can come from the conversion. Speeds are from a different machine too.
- **Enron is 2000-2001 energy trading, not a 2026 hedge fund.** The files are older, use fewer
  functions and have no versions of the same model, so the version-diff rules (hardcodes, stale inputs)
  and document checks were not tested here.
- **Same subset, no labels.** The rule changes and the 2026-11-25 fixes were made on this same set,
  so the 85 and 593 counts and the 99.98% are not a clean held-out result. The `edrm/` folder (20,300 files) is the natural test set for
  a second run, with care for the personal data it contains.
