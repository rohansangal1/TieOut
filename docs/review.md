# Review: version diff and rule-based reviewer

The reviewer is product code: it reads only what a fund has (models, portfolio files, documents) and never the answer key. It is the **baseline** any AI reviewer must beat.

```bash
tieout diff "old.xlsx" "new.xlsx"                         # cell-level changes between two versions
tieout review data/synthetic/fake_capital                 # findings with evidence
tieout review data/synthetic/fake_capital --json data/reports/findings.json
tieout eval review --benchmark data/benchmark --split dev # recall per bug type, precision
tieout eval review --benchmark data/benchmark --split clean
```

## Version diff

`diff_workbooks(old, new)` compares two parsed workbooks cell by cell:

| Kind | Meaning |
| --- | --- |
| `input_changed` | A typed number changed |
| `formula_changed` | The formula text changed |
| `formula_to_value` | A formula was replaced by a typed number (a possible hardcode) |
| `value_to_formula` | A typed number became a formula |
| `output_changed` | Same formula, different result (an upstream change rippled here) |
| `added`, `removed` | Cells that exist in only one version |

Versions of the same model are chained by the ticker and version inferred from file names; byte-identical copies are skipped.

### Inserted, removed and moved rows and columns, renamed sheets

Rows and columns are matched before cells are compared (`review/align.py`, 2026-12-24). Matching by address alone, one row inserted in `Valuation` made every cell below it look edited, and the reviewer raised false "formula is now a typed number" errors.

1. Each row is described by its labels, dates and years. Rows that are the same and unique on both sides are paired first; the gaps between them are then filled in the same way, and finally by similar labels.
2. Old formulas are rewritten as Excel would have after the insertion (`=C4-C5` becomes `=C4-C6`), then compared. A formula whose text did not change but should have is reported, because it now reads another row.
3. A change in a moved cell shows both addresses (`old_cell`), and `tieout diff` lists the rows and columns added or removed.

4. Rows found once on each side but in another order were cut and pasted; they are paired before the steps above. A range keeps covering a row moved around inside it, and loses one moved out of it.
5. A sheet that exists under one name only is paired with the sheet on the other side that has mostly the same content.
6. Each match is checked against the sheet's formulas. If comparing by address leaves fewer formulas different, the match is dropped. This was added after real daily reports whose date headers roll forward a column while the formulas stay put: the headers alone looked like an inserted column.

If nothing moved, cells are compared by address, exactly as before.

| Check: insert one empty row or column | Compared by address | With matching |
| --- | --- | --- |
| 700 insertions on the clean split: false errors from the reviewer | 500 (in 100 insertions) | 0 |
| 119 real Enron workbooks, a row inserted at row 12: files with no false change | 33 | 117 |
| Same files: cells wrongly shown as "formula became a number" | 1,651 | 0 |

In the two Enron files with entries left, every row was matched correctly; the entries are recalculated values and removed cells, probably from the test's simplified insertion (not Excel's own), not confirmed. All of these insertions were made by a script on otherwise unchanged files. 

**Real successive files (2026-12-24).** 51 pairs of neighbouring Enron files by the same person that share most sheet names, probably versions of one workbook (not confirmed). In 25 of them the layout changed. For those 25:

| Entries in the diff | Compared by address | With matching |
| --- | --- | --- |
| Formula edits | 6,515 | 2,601 |
| of which "formula became a number" | 833 | 218 |
| Added or removed cells | 14,238 | 9,003 |

No pair got worse. We do not know which remaining entries are real edits, and step 6 was designed on these same files, so this is not an independent test. They contained only one renamed sheet, so renames rest mostly on unit tests.

Not handled: moved rows whose labels repeat (they show as removed and added). A tab that was deleted and replaced by one built from the same template counts as renamed.

## Rules

| Rule | Suspects | How it decides |
| --- | --- | --- |
| `hardcode_over_formula` | hardcoded value | A cell was a formula in the previous version and is now a typed number. Replacing a broken external link with a value is not flagged |
| `external_link` | broken external link | Formulas point at another workbook; an error if that file is not in the folder. One finding per linked workbook, with the number of linking cells |
| `stale_market_input` | stale input | An FX rate or share price input is unchanged while the model's quarter moved on (budget rates excluded) |
| `percent_outlier` | unit mismatch | A typed input formatted as a percentage holds a value above 150% |
| `inconsistent_row_formula` | wrong reference, sign error | A formula differs from both neighbours in its row while they agree (Excel's own check works this way). A difference in typed numbers only is ignored. Edge cells are not judged |
| `short_sum_range` | range omission | A SUM over a row or column stops one cell before the *last* cell of the same series. Sums that stop mid-series (quarterly subtotals, year-to-date) are not flagged |
| `document_number_check` | memo mismatch, stale number in a letter | Numbers quoted in memos and letters are compared with the model they name, or with the model for the letter's quarter; a match with an older version is reported as stale |
| `trade_approval` | trade without approval | A trade has no decision behind it |
| `pre_trade_limit` | limit breach | A buy leaves the position above the single-name limit |

## Precision on real files (labelled by a person, 2026-12-24)

The user labelled the 50 sampled Enron findings (`tieout eval label-score`):

| Rule | Real | False alarm | Unsure | Precision (95% interval) |
| --- | --- | --- | --- | --- |
| `external_link` | 9 | 0 | 0 | 100% (70% to 100%) |
| `inconsistent_row_formula` | 1 | 31 | 4 | 3% (1% to 16%) |
| `short_sum_range` | 1 | 4 | 0 | 20% (4% to 62%) |
| All | 11 | 35 | 4 | 24% (14% to 38%) |

**The 100% precision on the synthetic benchmark did not carry over.** Most row-pattern alarms were formulas that differ from their neighbours only in a typed number, such as days in the month (`*31` next to `*30`) or a rate. The rule now ignores those: 26 of the 31 false alarms and 1 of the 4 unsure ones disappear, the real one stays, and dev is still 110/110. On 606 Enron files it flags 213 cells instead of 571. The cost: a mistyped number inside a formula is no longer caught.

Read with care: the fix was designed on these labels, so its real precision needs a fresh sample. The 50 findings come from 18 files, 27 of the 36 row-pattern ones from one person's workbooks, and the labels are one person's judgement. `short_sum_range` is still weak, on only 5 examples.

## What was not checked

"0 findings" is only good news if everything was read. `tieout review` ends with a NOT CHECKED list: workbooks that could not be opened, files whose name gives no ticker or version (so they are not compared with other versions), and memos or letters whose model has no computable target price. A path that does not exist is an error.

## Scores (dev and clean splits)

| Split | Bugs caught | Precision | False alarms | Mess flagged |
| --- | --- | --- | --- | --- |
| dev (10 firms, 110 bugs) | 110 of 110 (95% interval 97% to 100%) | 100% | 0 | 0 |
| clean (10 firms, no bugs) | n/a | n/a | 0 | 0 |

Per bug type: 10 of 10 each (95% interval 72% to 100%). The test split is held back for checkpoints.

Both rules were tightened after the real-file test (`docs/real-files.md`): on 616 Enron workbooks the old `short_sum_range` raised 5,451 alarms, 98.5% of them deliberate partial sums, and `external_link` raised 360,738 findings, one per cell. Dev scores are unchanged.

## Read these scores with care

- **The rules were written knowing the 11 bug types.** These numbers show the rules fit the generator; they say little about real files.
- **Document checks depend on our document formats** ("target price of $X", "Model: file (version N)") and on row labels such as "Target price". Real memos and models will not follow them.
- **Location, not meaning.** `inconsistent_row_formula` finds where a formula breaks pattern but cannot say whether it is a wrong reference or a sign error.
- **Edge cells are not checked** for row consistency, so a bug in the first or last forecast year would be missed.
- **Unchanged is not always stale.** A rate can legitimately stay the same; the rule is a warning, not an error.

## Context packs for the AI reviewer

`tieout.review.context.build_packs(firm, findings)` turns each finding into numbered facts: the cell, its inputs, its downstream ripple to the target price and upside, the before/after effect of fixing it (recalculated with `tieout.parser.workbook.recalculate`), and the memos, letters and trades it touches. Text from files is kept apart as untrusted data. See `docs/ai-review.md` (usage, eval) and `docs/ai-review-design.md` (design).

## What is left for an AI reviewer

Rules locate problems; they do not explain impact, prioritise, or cope with unfamiliar layouts. The AI reviewer's job is to:

1. Explain each finding in plain language, with its ripple ("this changes the target by 9% and the Q3 letter quotes it").
2. Rank findings by what matters to the reader.
3. Handle documents, layouts and labels the rules do not recognise.
4. Catch bugs no rule describes, measured on real files and new bug types, never only on this benchmark.
