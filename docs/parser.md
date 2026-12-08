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

Supported functions: `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `COUNTA`, `MAXA`, `MINA`, `AVERAGEA`, `PRODUCT`, `ABS`, `ROUND`, `ROUNDUP`, `ROUNDDOWN`, `TRUNC`, `INT`, `MOD`, `POWER`, `SQRT`, `EXP`, `LN`, `LOG`, `LOG10`, `SIGN`, `AND`, `OR`, `NOT`, `TRUE`, `FALSE`, `DATE`, `YEAR`, `MONTH`, `DAY`, `DAYS360`, `ISNUMBER`, `ISTEXT`, `ISBLANK`, `ISERROR`, `ISERR`, `IF`, `IFERROR`, `IFNA`, `ISNA`, `CHOOSE` (only the branch taken is evaluated), `CELL` (see below), `TABLE` (data tables) and `TRANSPOSE`, see below.

Lookup, text, conditional, date and statistics functions (`parser/lookups.py`): `VLOOKUP`, `HLOOKUP`, `MATCH`, `INDEX`, `LOOKUP`, `ROWS`, `COLUMNS`, `SUMIF`, `SUMIFS`, `COUNTIF`, `COUNTIFS`, `AVERAGEIF`, `COUNTBLANK`, `SUMPRODUCT` (with array arithmetic in its arguments), `LEN`, `LEFT`, `RIGHT`, `MID`, `FIND`, `SEARCH`, `UPPER`, `LOWER`, `PROPER`, `TRIM`, `CONCATENATE`, `SUBSTITUTE`, `REPT`, `EXACT`, `VALUE`, `T`, `N`, `NA`, `MEDIAN`, `PERCENTILE(.INC)`, `QUARTILE(.INC)`, `LARGE`, `SMALL`, `STDEV(.S)`, `STDEVP`/`STDEV.P`, `VAR(.S)`, `VARP`/`VAR.P`, `WEEKDAY`, `EDATE`, `EOMONTH`, `WORKDAY`, `NETWORKDAYS`, `YEARFRAC`.

Bond and day-count functions (`parser/bonds.py`): `PRICE`, `YIELD`, `DURATION`, `MDURATION`, `COUPDAYS`, `COUPDAYBS`, `COUPDAYSNC`, `COUPNCD`, `COUPPCD`, `COUPNUM`, `DISC`, `PRICEDISC`, `YIELDDISC`, `INTRATE`, `RECEIVED`, `TBILLPRICE`, `TBILLYIELD`, `TBILLEQ`, `ACCRINTM`.

Finance: `NPV`, `PV`, `FV`, `PMT`, `IPMT`, `PPMT`, `NPER`, `RATE`, `IRR`, `XNPV`, `XIRR`, using Excel's formulas and sign convention (money paid out is negative). `IRR`, `XIRR` and `RATE` search for a rate that makes the value zero, like Excel, and return `#NUM!` when they find none. With cash flows that change sign more than once there can be several answers; there `IRR` follows Excel's and LibreOffice's own search (Newton's method from the guess, at most 20 steps, `#NUM!` if it does not settle), so it finds the same root, or none, as they do (2026-12-07). With one sign change the answer is unique and a wider search is used. `IRR` over a block of several rows and columns (`IRR(C63:AB68)`) is `unsupported` (2026-12-08): Excel does not document the order it reads such a block in, LibreOffice reads it column by column, and a wrong order gives a wrong rate with no warning; until a file saved by Excel settles it, no number is better than a guessed one. Checked against Excel's documentation examples, and against 1,981 values saved in real Enron files, all equal (`docs/real-files.md`).

Excel rules the evaluator follows (several found by the real-file test, `docs/real-files.md`):
- A blank cell passed to a function is skipped (`MIN(5, blank, 2)` is 2; `AVERAGE` and `COUNT` ignore it). In arithmetic a blank is 0.
- Comparisons never treat different types as equal (`1 = TRUE` is false), text compares without case, and numbers sort before text before logicals.
- Dates reach formulas as serial numbers (1900 system, including Excel's fake 1900-02-29).
- A cell typed as a separator line (`=========`) is text, not a formula.
- A whole column or row is read only down to (or across to) the last cell that exists in it; the rest is blank, so `SUM(B:B)` does not visit a million rows. `ROWS`, `INDEX`, `VLOOKUP`, `COUNTBLANK` and `COUNTIF` still see the full size (`ROWS(A:A)` is 1,048,576). A formula inside the column it reads (`=SUM(B:B)` in B10) is a circular reference, as in Excel.
- A sheet-scoped name is looked up on the formula's own sheet first: several sheets may each define the same name for their own range.
- Implicit intersection (added 2026-11-27): where a range is given but one value is expected, the formula reads the one cell of the range in its own row or column, as Excel did before dynamic arrays. `=Other!A3:D3` in C9 reads `Other!C3`; `=VLOOKUP($B$4:$B$2636, ...)` in row 10 looks up `$B$10`; `=A1:A10*2` in C5 is `=A5*2`. A one-column range gives the cell in the formula's row, a one-row range the cell in its column, a range of several rows and columns the cell at its row and column; the range may be on another sheet. If the range does not cover that row or column the result is `#VALUE!`. "One value expected" means: the whole formula, an operand of an operator (`+ - * / ^ & = <` ..., unary minus, `%`), `IF`'s and `CHOOSE`'s first argument, and every function argument except those that take a range (`SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT(A)`, `MAXA`, `MINA`, `AVERAGEA`, `PRODUCT`, `AND`, `OR`, `SUMPRODUCT`, statistics, `NPV`'s values, `IRR`, `XNPV`/`XIRR`, the table of `VLOOKUP`/`HLOOKUP`, `MATCH`'s and `LOOKUP`'s vectors, `INDEX`'s array, `ROWS`/`COLUMNS`, the ranges of `SUMIF(S)`/`COUNTIF(S)`/`AVERAGEIF`, `COUNTBLANK`, `PERCENTILE`/`QUARTILE`/`LARGE`/`SMALL`, holidays of `WORKDAY`/`NETWORKDAYS`; list in `RANGE_ARGS`, `parser/evaluate.py`). `IF`'s and `CHOOSE`'s results, `IFERROR` and `IFNA` pass a range on to their caller, so `SUM(IF(x, A1:A9, B1:B9))` still sums a range. Array formulas are not intersected (see below). A range returned by a function (`INDEX(A1:C9, 0, 1)`, or `IF`/`CHOOSE`/`IFERROR` passing one on) and used as one value is intersected when the formula runs (2026-12-07): ranges know where they sit on the sheet, so `=INDEX(A1:C9, 0, 1)*2` in row 5 reads A5. A computed array with no place on the sheet (`=TRANSPOSE(A1:C1)` in one cell) shows its first element, as Excel does. Every function is classified: `RANGE_ARGS` lists the arguments that take a range, and a test fails if a new function is in neither that list nor the single-value list (`tests/test_implicit_intersection.py`).
- Arithmetic on numbers stored as text (added 2026-11-29): the operators `+ - * / ^`, unary minus and `%` convert text to a number, as Excel does. `="5"-1` is 4, `="5"*"2"` is 10, `=-"3"` is -3, `="1e3"+0` is 1000, `=" 5 "+1` is 6, `="1,000"+1` is 1001, `="5%"*100` is 5, and a date written as text is its serial number (`="3/1/06"-"2/1/06"` is 28; US month/day/year, or `2006-03-01`). Other text is `#VALUE!` (`="abc"+1`, `=""+1`). Functions given a reference still skip text (`SUM(A1:A3)` ignores a `"5"` in A2), and comparisons do not convert (`="5"=5` is false). Also converted (2026-12-07): currency (`"$1,000.50"`, `"-$5"`), negatives in brackets (`"(5)"`, `"($1,200)"`), times (`"12:00"` is 0.5, `"6:00 PM"`, `"9:30:15"`), dates with month names (`"1-Mar-06"`, `"1 March 2006"`, `"Mar 1, 2006"`, `"March 2006"` for the first of the month) and a date followed by a time. A month and day with no year (`"1-Mar"`) is not converted, since Excel uses the current year. Not converted: other currencies and other regional formats (day/month order, decimal commas). Excel follows the computer's regional settings; we assume US English. A value typed as an argument of `SUM`, `AVERAGE`, `MIN`, `MAX`, `PRODUCT` or `COUNT` is converted too, unlike one in a reference: `SUM("5", 1)` is 6, `SUM(TRUE, 1)` is 2, `SUM("abc")` is `#VALUE!`, `COUNT("5", "abc")` is 1. A call that can return a reference (`IF`, `INDEX`, `CHOOSE`) keeps the reference rule.
- `CELL` (added 2026-11-29): `CELL("row", ref)`, `CELL("col", ref)`, `CELL("address", ref)` (same sheet only) and `CELL("contents", ref)` compute, reading the top-left cell of a range. The info type must be written in the formula. `CELL("filename")` is not supported: it gives the path the file was saved at, which the file does not hold reliably and which changes when the file is copied (all 120 `CELL` formulas in the Enron files are `CELL("filename")` with no reference). Also not supported: `CELL` without a reference (it reads whichever cell changed last), the format info types (`"format"`, `"color"`, `"width"`, ...), and `"address"` of another sheet (Excel adds the file name).
- `MAXA`, `MINA`, `AVERAGEA` (added 2026-12-06): in a reference (a range or one cell) `TRUE` is 1, `FALSE` and text are 0, and blank cells are skipped. A value typed as an argument must be a number, a logical or text that reads as a number (`MAXA("5", 2)` is 5); other text is `#VALUE!`. Errors pass through. `MAXA` and `MINA` of nothing but blanks are 0; `AVERAGEA` is `#DIV/0!`. Checked against Excel's documentation examples.
- Array formulas (`{=...}`, added 2026-12-06): openpyxl puts the formula only in the first cell of the array's range; the other cells hold saved values. Every cell of the range now gets the formula, as Excel shows it, so they are no longer read as typed inputs. Array formulas are worked element by element (2026-12-07): ranges stay whole, operators (`+ - * / ^ & = <` ..., unary minus, `%`) apply to each pair of elements, `IF` with an array condition picks per element, `IFERROR`/`IFNA`/`ISERROR`/`ISNA` act per element, and any function given an array where it takes one value runs once per element (`{=SUM(ABS(A1:A9))}`, `{=SUM(VLOOKUP(A1:A3, T, 2, 0))}`). An error in one element stays in that element, so `{=SUM(IFERROR(B1:B9/C1:C9, 0))}` works, and `SUM` of an array holding an error is that error. Arrays of different sizes follow Excel: a one-row or one-column array (or a single value) repeats, and past the end of a smaller array is `#N/A`. Each cell of the array's range gets the element of the result at its position; a single value fills every cell. `TRANSPOSE` is a function and works inside larger formulas (`{=SUM(TRANSPOSE(A1:A3)*B1:B3)}`). `SUMPRODUCT`'s arguments are worked the same way in a normal formula, as in Excel (`SUMPRODUCT((A1:A9>0)*B1:B9)`, `SUMPRODUCT(--(A1:A9="x"), B1:B9)`). Array arithmetic over a whole column (`(A:A>0)*B:B`) is `unsupported`. Fixed after review (2026-12-08): `ISNUMBER`, `ISTEXT` and `ISBLANK` take an error as a value and give FALSE, so `SUMPRODUCT(--ISNUMBER(SEARCH("ap", A1:A9)))` counts the matches; in any comparison a blank cell equals `0`, `""` and FALSE (`SUMPRODUCT((B1:B9<>"")*1)`, and `IF(B1="", ...)` in a normal formula too); `IFERROR`/`IFNA` also catch an error returned as a value (`INDEX` into a computed array); `COUNTA` counts error elements and `COUNTIF`/`SUMIF` skip them unless a criterion picks one to sum; a reference on a sheet whose name has an apostrophe (`'Bob''s model'!A1`) is still a reference for `SUM`, `COUNT` and the like. Each cell's dependencies are the whole formula's references, as in Excel's precedent tracer.
- Data tables (`TABLE`, added 2026-12-06): a what-if table shows a formula's result for several values of one or two input cells. Each table cell is computed by putting its values in the input cells and recalculating only the cells between those inputs and the formula; every other cell keeps its value. Both ways files store them are read: Excel saves a table as one block (openpyxl's `DataTableFormula`; the formula is in the row above or the column to the left, and the values along the other edge), shown as `=TABLE(row input, column input)`; LibreOffice, which converted the Enron `.xls` files, writes each cell as `=TABLE(formula, input, value, input, value)`. A table cell whose chain reads a cell that cannot be computed is `blocked`, and an error in the formula itself is the cell's error, as in Excel. `TABLE` written in any other form is `unsupported: data table`. Excel's own block form is checked on synthetic files only (no real file here uses it).
- Add-in functions (added 2026-11-29): functions from data add-ins get their values from outside the file, so they can never be computed from it. They have their own status, `add-in: HPVAL (Hyperion)`, so reports can tell "cannot compute" from "not implemented yet". Since 2026-12-07 the value Excel saved for an add-in cell is read (a second, values-only load, only for files with add-in formulas) and kept as `feed_value`: the review, the knowledge graph (`value_source` on the Cell node) and the explorer show it as a value from a data feed, as last saved, and formulas that read it compute from it. Formulas wait (`blocked: depends on X (add-in)`) only when no value was saved or the saved value is an error. Known add-ins (`ADDIN_FUNCTIONS`, `parser/evaluate.py`): Hyperion `HPVAL`, `HPHEA` (used in the Enron files) and `HsGetValue`, Bloomberg `BDP`, `BDH`, `BDS`, FactSet `FDS`, S&P Capital IQ `CIQ`, `CIQRANGE`. Any other unknown name, including a macro (VBA) function, is reported as `unsupported: function NAME`.
- Not supported on purpose: `NOW`/`TODAY` (change on every open), `SUBTOTAL` (skips nested subtotals), `CELL("filename")`.

Every formula cell gets a status:

| Status | Meaning |
| --- | --- |
| `ok` | Value computed |
| `unsupported: ...` | Uses something not implemented yet (for example `unsupported: function TEXT`, `unsupported: data table`) |
| `add-in: ...` | Calls an add-in function (`add-in: HPVAL (Hyperion)`): the value comes from outside the file and can never be computed; `feed_value` holds the value saved in the file, if any |
| `error: ...` | Excel-style error (`#DIV/0!`, `#REF!` from an external link, circular reference) |
| `blocked: depends on X` | An input cell could not be computed; `(add-in)` at the end when the input is, or waits for, an add-in value |

Dependencies are recorded whatever the status, so the graph stays complete even when a value is unknown.

## Scores so far

| Data | Edge precision / recall | Value accuracy | Identity | Duplicates | Speed |
| --- | --- | --- | --- | --- | --- |
| Dev split (10 firms, 400 workbooks) | 100% / 100% | 100% (20 values correctly unknown: planted broken links) | 100% | 10/10 | ~14,000 cells/s |
| Stress model (52,000 cells) | 100% / 100% | 100% | n/a | n/a | ~19,000 cells/s |

Perfect scores on synthetic data are expected: the generator writes a narrow formula vocabulary. On 616 real Enron workbooks (`docs/real-files.md`, re-run 2026-12-06): 99.4% open, 97.3% of formulas computed in files without external links (6,282 of the rest are add-in formulas or wait for one), and 99.98% of computed values agree with the values saved in the files.

## Not supported yet

- `.xls` files: convert first with `soffice --headless --convert-to xlsx file.xls`
- Array arithmetic over whole columns or rows; other array-returning functions (`MMULT`, `FREQUENCY`, `OFFSET`); a data table inside another data table's formula
- Functions seen in real files: `TEXT`, `SUBTOTAL`, `NOW`, `TODAY`, `CELL("filename")`
- Text arithmetic in non-US formats or other currencies (see above)
- Cached values from Excel-saved files are ignored, except for add-in formulas; values are always recalculated
