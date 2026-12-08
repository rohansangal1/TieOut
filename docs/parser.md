# Parser

`tieout parse` turns spreadsheets into a dependency graph with recalculated values. It is product code: it works from the files alone and never reads a synthetic firm's `answer_key/`.

```bash
tieout parse data/synthetic/fake_capital/models                  # summary table
tieout parse path/to/model.xlsx --out data/parsed/one            # also write the JSON graph
tieout eval parser --firm data/synthetic/fake_capital            # score against one firm
tieout eval parser --benchmark data/benchmark --split dev        # score the dev split
tieout eval parser --stress data/synthetic/stress                # speed on ~45,000-cell models
```

## What it extracts

| Item | How |
| --- | --- |
| Cells | Every non-empty cell: typed inputs, formulas, text labels, number formats, comments |
| Labels | Nearest text to the left in the same row ("Revenue growth") |
| Dependencies | openpyxl's formula tokenizer, independent of the generator's code. Handles sheet-qualified and quoted references, absolute refs, ranges, named ranges |
| Large ranges | Whole columns or rows (`B:B`, `$B:$D`, `Sheet2!A:A`, `3:3`) and ranges over 20,000 cells stay one `whole:` node instead of being expanded. The formula links to the node, and the node links once to each cell that exists inside it, so 500 formulas reading `$A:$A` add 500 edges, not 500 times the column |
| External links | `[file.xlsx]Sheet!A1` and Excel's `[1]Sheet!A1` become `external:` targets |
| Dynamic formulas | `INDIRECT`, `OFFSET` and `INDEX` are flagged, since their real targets depend on values |
| Values | Recalculated in dependency order (no recursion, so long chains are fine) |
| Identity | Ticker, version and quarter guessed from messy file names |
| Duplicates | Byte-identical files; the copy without "copy" in its name is treated as the original |
| Sheets | Hidden sheets flagged |

## Recalculation

A small recursive-descent parser applies Excel's precedence (comparison, `&`, `+ -`, `* /`, `^`, unary minus, `%`), including Excel quirks: `-3^2 = 9`, `2^3^2 = 64`, and `ROUND` rounding half away from zero.

Supported functions: `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `COUNTA`, `PRODUCT`, `ABS`, `ROUND`, `ROUNDUP`, `ROUNDDOWN`, `INT`, `MOD`, `POWER`, `SQRT`, `EXP`, `LN`, `LOG`, `LOG10`, `SIGN`, `AND`, `OR`, `NOT`, `TRUE`, `FALSE`, `DATE`, `YEAR`, `MONTH`, `DAY`, `DAYS360`, `ISNUMBER`, `ISTEXT`, `ISBLANK`, `ISERROR`, `ISERR`, `IF`, `IFERROR` (only the branch taken is evaluated).

Finance: `NPV`, `PV`, `FV`, `PMT`, `IPMT`, `PPMT`, `NPER`, `RATE`, `IRR`, `XNPV`, `XIRR`, using Excel's formulas and sign convention (money paid out is negative). `IRR`, `XIRR` and `RATE` search for a rate that makes the value zero, like Excel, and return `#NUM!` when they find none. With cash flows that change sign more than once there can be several answers, and a different starting point may find a different one than Excel did. Checked against Excel's documentation examples, and against 1,981 values saved in real Enron files, all equal (`docs/real-files.md`).

Excel rules the evaluator follows (several found by the real-file test, `docs/real-files.md`):
- A blank cell passed to a function is skipped (`MIN(5, blank, 2)` is 2; `AVERAGE` and `COUNT` ignore it). In arithmetic a blank is 0.
- Comparisons never treat different types as equal (`1 = TRUE` is false), text compares without case, and numbers sort before text before logicals.
- Dates reach formulas as serial numbers (1900 system, including Excel's fake 1900-02-29).
- A cell typed as a separator line (`=========`) is text, not a formula.
- A whole column or row is read only down to (or across to) the last cell that exists in it; the rest is blank, so `SUM(B:B)` does not visit a million rows. `ROWS`, `INDEX`, `VLOOKUP`, `COUNTBLANK` and `COUNTIF` still see the full size (`ROWS(A:A)` is 1,048,576). A formula inside the column it reads (`=SUM(B:B)` in B10) is a circular reference, as in Excel.
- A sheet-scoped name is looked up on the formula's own sheet first: several sheets may each define the same name for their own range.
- Implicit intersection (added 2026-11-27): where a range is given but one value is expected, the formula reads the one cell of the range in its own row or column, as Excel did before dynamic arrays. `=Other!A3:D3` in C9 reads `Other!C3`; `=VLOOKUP($B$4:$B$2636, ...)` in row 10 looks up `$B$10`; `=A1:A10*2` in C5 is `=A5*2`. A one-column range gives the cell in the formula's row, a one-row range the cell in its column, a range of several rows and columns the cell at its row and column; the range may be on another sheet. If the range does not cover that row or column the result is `#VALUE!`. "One value expected" means: the whole formula, an operand of an operator (`+ - * / ^ & = <` ..., unary minus, `%`), `IF`'s and `CHOOSE`'s first argument, and every function argument except those that take a range (`SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT(A)`, `PRODUCT`, `AND`, `OR`, `SUMPRODUCT`, statistics, `NPV`'s values, `IRR`, `XNPV`/`XIRR`, the table of `VLOOKUP`/`HLOOKUP`, `MATCH`'s and `LOOKUP`'s vectors, `INDEX`'s array, `ROWS`/`COLUMNS`, the ranges of `SUMIF(S)`/`COUNTIF(S)`/`AVERAGEIF`, `COUNTBLANK`, `PERCENTILE`/`QUARTILE`/`LARGE`/`SMALL`, holidays of `WORKDAY`/`NETWORKDAYS`; list in `RANGE_ARGS`, `parser/evaluate.py`). `IF`'s and `CHOOSE`'s results, `IFERROR` and `IFNA` pass a range on to their caller, so `SUM(IF(x, A1:A9, B1:B9))` still sums a range. Array formulas are not intersected (they are not computed at all yet). A range computed by a function and used as one value (`=INDEX(A1:C9, 0, 1)`) is not intersected yet: `unsupported: implicit intersection of a computed range`.
- Array formulas (`{=...}`) are recorded with their references but not computed yet (`unsupported: array formula`).
- Not supported on purpose: `NOW`/`TODAY` (change on every open), `SUBTOTAL` (skips nested subtotals), add-in functions.

Every formula cell gets a status:

| Status | Meaning |
| --- | --- |
| `ok` | Value computed |
| `unsupported: ...` | Uses something not implemented yet (for example `VLOOKUP`, text concatenation) |
| `error: ...` | Excel-style error (`#DIV/0!`, `#REF!` from an external link, circular reference) |
| `blocked: depends on X` | An input cell could not be computed |

Dependencies are recorded whatever the status, so the graph stays complete even when a value is unknown.

## Scores so far

| Data | Edge precision / recall | Value accuracy | Identity | Duplicates | Speed |
| --- | --- | --- | --- | --- | --- |
| Dev split (10 firms, 400 workbooks) | 100% / 100% | 100% (20 values correctly unknown: planted broken links) | 100% | 10/10 | ~14,000 cells/s |
| Stress model (52,000 cells) | 100% / 100% | 100% | n/a | n/a | ~19,000 cells/s |

Perfect scores on synthetic data are expected: the generator writes a narrow formula vocabulary. On 616 real Enron workbooks (`docs/real-files.md`, re-run 2026-11-27): 99.4% open, 97.2% of formulas computed in files without external links, and 99.98% of computed values agree with the values saved in the files.

## Not supported yet

- `.xls` files: convert first with `soffice --headless --convert-to xlsx file.xls`
- Lookup and text functions (`VLOOKUP`, `INDEX/MATCH`, `LEN`, `FIND`, `LEFT`, `RIGHT`, `TEXT`), `SUMPRODUCT`, `SUMIF`, `CHOOSE`, array formulas
- Bond functions seen in real files: `PRICE`, `YIELD`, `MDURATION` (they need day-count conventions); date functions `WEEKDAY`, `EDATE`, `WORKDAY`
- Cached values from Excel-saved files are ignored; values are always recalculated
- Implicit intersection of a range computed by a function (`=INDEX(A1:C9, 0, 1)` where one value is expected, or `=INDEX(A1:C9, 0, 1)*2`)
