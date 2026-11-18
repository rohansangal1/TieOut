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

Versions of the same model are chained by the ticker and version inferred from file names; byte-identical copies are skipped. Cells are matched by address, so inserted rows are not yet handled (see the course, Module 2).

## Rules

| Rule | Suspects | How it decides |
| --- | --- | --- |
| `hardcode_over_formula` | hardcoded value | A cell was a formula in the previous version and is now a typed number. Replacing a broken external link with a value is not flagged |
| `external_link` | broken external link | Formulas point at another workbook; an error if that file is not in the folder. One finding per linked workbook, with the number of linking cells |
| `stale_market_input` | stale input | An FX rate or share price input is unchanged while the model's quarter moved on (budget rates excluded) |
| `percent_outlier` | unit mismatch | A typed input formatted as a percentage holds a value above 150% |
| `inconsistent_row_formula` | wrong reference, sign error | A formula differs from both neighbours in its row while they agree (Excel's own check works this way). Edge cells are not judged |
| `short_sum_range` | range omission | A SUM over a row or column stops one cell before the *last* cell of the same series. Sums that stop mid-series (quarterly subtotals, year-to-date) are not flagged |
| `document_number_check` | memo mismatch, stale number in a letter | Numbers quoted in memos and letters are compared with the model they name, or with the model for the letter's quarter; a match with an older version is reported as stale |
| `trade_approval` | trade without approval | A trade has no decision behind it |
| `pre_trade_limit` | limit breach | A buy leaves the position above the single-name limit |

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
