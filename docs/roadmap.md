# Roadmap

Four phases. Each ends at a gate that must be passed before the next begins.

| Phase | Work | Gate to move on |
| --- | --- | --- |
| 1. Foundation | Repo and docs, data pulls, Fake Capital generator, Excel parser into Neo4j, evaluation harness | Parser recovers the answer-key graph |
| 2. First agent | Reviewer for the diff between two model versions, Q&A with sources, visual graph map, run and feedback logs | Reviews catch planted bugs without flagging mess |
| 3. Cross-role demo | Link models to portfolio, trades, risk limits and letters; watcher alerts across roles; end-to-end demo | A first design partner signs on |
| 4. Design partners | Real (or anonymized) fund files, SharePoint and OneDrive sync, Excel add-in, security basics | |

Later: people layer (email and chat ingestion), compliance evidence packs, MCP server for outside agents, private deployments.

**Optional side quest (learning, not a dependency):** once the parser works, fine-tune a small open model to label cell blocks using Fake Capital data and compare it to a frontier model on the evals.

## Phase 1 checklist

- [x] Repo context, README and docs
- [x] Public data pull scripts
- [x] Fake Capital generator with planted bugs, mess and answer key
- [x] Benchmark splits, clean-control firms and large stress-test models
- [x] Run pulls on a networked machine and generate the real-universe firm (15 SEC companies)
- [x] Excel parser: cell-level graph with recalculated values
- [x] Evaluation harness: edge recall and precision against `graph.json`
- [x] Version diff and rule-based reviewer baseline (110/110 on dev, 0 false alarms on clean)
- [x] Knowledge graph from a firm's files, three queries, Neo4j loader (`docs/graph.md`); checked against a running Neo4j
- [x] Concept grouping: layout + contiguous-modularity split, names from labels, optional LLM naming (`docs/concepts.md`); dev 64% of concepts exact, stress 79%
- [x] Real-file test on 616 cleaned Enron workbooks (`docs/real-files.md`); evaluator and rule fixes from it
- [x] Finance functions (`NPV`, `PV`, `FV`, `PMT`, `IPMT`, `PPMT`, `NPER`, `RATE`, `IRR`, `XNPV`, `XIRR`); 1,981 real values all agree
- [x] Lookup, text, conditional, date and statistics functions (`VLOOKUP`, `INDEX`/`MATCH`, `SUMIF(S)`, `SUMPRODUCT`, `LEN`, `LEFT`, `FIND`, `&`, `EDATE`, `WORKDAY`, `PERCENTILE`...) checked against Excel's documented examples; on Enron (2026-11-25) every compared value agrees (`LEN`/`LEFT`/`RIGHT`/`FIND` 21,094, `WEEKDAY` 11,268, `EDATE` 2,112, `SUMIF` 635, `WORKDAY` 303, `CHOOSE` 12); `VLOOKUP` 0 compared (implicit intersection, below)
- [x] Bond and day-count functions (`PRICE`, `YIELD`, `DURATION`, `MDURATION`, `YEARFRAC`, `COUP*`, `DISC`, `TBILL*`...); all 22 of Excel's documented examples agree
- [x] Document and trade bugs placed in random quarters (were fixed); dev still 110/110
- [x] Whole-column and whole-row ranges (`SUM(B:B)`, `VLOOKUP(x, A:D, 2, 0)`, `SUM(3:3)`): one range node per range, read only up to the last filled cell; unit tests only: the Enron files use no whole-column ranges (re-run 2026-11-25)
- [x] Re-run the Enron test with the new functions (2026-11-25, `docs/real-files.md`): formulas computed in files without external links 83.4% to 94.6%, complete files 172 to 207, agreement 99.98% (66 differences in 352,123); fixed sheet-scoped names (687 `SUMIF` differences), array formulas read as values, and dates not compared. Bond functions and whole-column ranges are not used by these files
- [x] Implicit intersection, a range where one value is expected (`VLOOKUP($B$4:$B$2636, ...)`, `=Other!A3:D3`), done at compile time with a `RANGE_ARGS` table of arguments that keep a range (2026-11-27, `docs/parser.md`): on Enron all 8,268 blocked `VLOOKUP`s now compute and agree, the 3 wrong values are fixed, files without external links computed 94.6% to 97.2%, complete files 207 to 210, 63 differences in 360,391
- [x] Enron follow-ups: add-in functions, numbers stored as text, `TRUNC`, `CELL` (2026-11-29, `docs/parser.md`, `docs/real-files.md`): add-in functions (`HPVAL`, `HPHEA`, Bloomberg, FactSet, Capital IQ) get their own `add-in:` status and report lines, 6,282 formulas with the ones waiting for them; arithmetic converts numeric text, percents and US dates as text (254 `TypeError`s plus 184 in linked files now compute); `TRUNC` added; `CELL` row/col/address/contents added, but all 120 Enron uses are `CELL("filename")`, left unsupported. Files without external links computed 97.2% to 97.3%, complete files 210 to 213, still 63 differences (in 363,970)
- [x] Linked-file follow-ups: `MAXA`/`MINA`/`AVERAGEA`, `TRANSPOSE` and plain-range array formulas, `TABLE` data tables (2026-12-06, `docs/parser.md`, `docs/real-files.md`): all 235 `MAXA` and 968 `TRANSPOSE` array cells compute and agree; of 108 `TABLE` cells 51 compute (48 agree, 3 differ, all from `IRR` with several roots), 36 `#NUM!`, 21 blocked by links. Files with links computed 11.8% to 13.8%; complete files still 213, 66 differences in 374,345. Excel's block-form data tables tested on synthetic files only
- [ ] Blocked (needs data): test bonds, whole-column ranges, `INDEX`/`MATCH`, `SUMIFS` on real files that use them. None of the 616 cleaned Enron files uses any of them (checked 2026-12-06); needs `edrm/` (personal data, handle with care) or newer files. Also test Excel's block-form data tables on a file Excel saved
- [x] Follow-ups from arrays and data tables (2026-12-07, `docs/parser.md`, `docs/real-files.md`): array formulas and `SUMPRODUCT` work element by element (operators, `IF`, `IFERROR`, `ISERROR`, any single-value function), with errors kept per element; `TRANSPOSE` is a function usable inside larger formulas; `IRR` with several sign changes follows Excel's/LibreOffice's 20-step search, and a block of several rows and columns (read column by column at first; `unsupported` since 2026-12-08, as Excel's order is not documented). On Enron: data-table cells computed 51 to 82, all 71 compared agree (was 48 of 51), 63 differences in 374,365
- [x] Follow-ups from add-ins and text arithmetic (2026-12-07): add-in cells keep the value saved in the file (`feed_value`, read only for files with add-in formulas), shown as "value from a data feed" in the review, graph and explorer, and dependents compute from it (the Enron files saved `#NAME?` for every add-in cell, so nothing changes there); text-to-number for currency, brackets, times, month-name dates and date-times; values typed into `SUM`/`AVERAGE`/`MIN`/`MAX`/`PRODUCT`/`COUNT` are converted. Still not converted: non-US regional formats, other currencies
- [x] Follow-ups from whole-column ranges (2026-12-07): `COUNTIFS` counts blanks past the last cell when every criterion accepts a blank; `Range` nodes in the knowledge graph (`range:<ticker>:v<n>:<Sheet>!B:B`), linked by `DEPENDS_ON` to the formulas that read them and the cells inside them (`docs/graph-schema.md`)
- [x] Follow-ups from implicit intersection (2026-12-07): ranges know where they sit, so a range returned by `INDEX`, `IF`, `CHOOSE` or `IFERROR` is intersected when the formula runs (`INDEX(A1:C9,0,1)*2`); a test fails if a function is in neither `RANGE_ARGS` nor the single-value list
- [x] CI on every pull request (2026-12-07, `.github/workflows/`): ruff lint and format, pytest with an 80% coverage floor on Python 3.10 and 3.12, Docker image build and smoke run, gitleaks secret scan, pip-audit for vulnerable dependencies (GitHub's dependency review too once the repo is public)
- [x] Label 50 real-file findings (2026-12-24, `docs/review.md`): 11 real, 35 false alarms, 4 unsure. `inconsistent_row_formula` was right 1 time in 32; it now ignores differences in typed numbers only, which removes 26 of its 31 false alarms
- [ ] Label a fresh sample of 50 to measure the changed rule (`tieout eval realfiles ... --seed 1`, then `tieout rate`), and look at `short_sum_range` (1 of 5 real)

## Phase 2 checklist

- [x] AI review design approved (`docs/ai-review-design.md`)
- [x] Context packs: facts, ripple, what-if impact (`review/context.py`)
- [x] Citation checker (`review/citations.py`)
- [x] LLM client, prompt, cache, `tieout review --ai`
- [x] Injection test and AI review eval (`tieout eval ai-review`)
- [x] Blind rating sheet and scorer (`tieout eval rating-sheet`, `rating-score`)
- [x] First live dev run (3 firms; results in `docs/ai-review.md`)
- [x] Code-set severity floor (model may raise, not lower)
- [x] Second dev run after checker fixes (85% first try, 100% after retry, 0 fallbacks)
- [x] Injection control group (harmless note) to separate attacks from run-to-run variation
- [x] LLM calls go through OpenRouter (`llm/client.py`), key `OPENROUTER_KEY` in .env
- [x] First live run through OpenRouter (2026-12-08, run 3 in `docs/ai-review.md`): structured outputs work on `anthropic/claude-sonnet-5.5`; 85% citation pass first try, 100% after retry, 0 fallbacks once a checker bug was fixed; injection had no effect (0 severities lowered vs 1 for the harmless control)
- [x] Code audit (2026-12-24): citation guard no longer accepts numbers taken from cell addresses or file names; the review no longer crashes on Excel's "CSV UTF-8" files or when a target price cannot be computed; unreadable and uncomparable files are listed as NOT CHECKED; mistyped paths are errors; local databases listen on 127.0.0.1 only
- [x] Row and column matching in the version diff (2026-12-24, `docs/review.md`): 700 insertions on clean firms give 0 false errors (was 500)
- [x] Local page for the blind rating and the real-file labels (2026-12-24, `tieout rate`), and `tieout eval label-score`
- [x] Renamed sheets and moved rows in the version diff, checked on 51 pairs of real successive files (2026-12-24, `docs/review.md`): formula edits listed 6,515 to 2,601, no pair worse
- [x] Blind rating (2026-12-24, `docs/ai-review.md`): AI comment preferred 30 of 30. Decides the next build: Q&A with sources
- [x] Q&A design approved (2026-12-24, `docs/qa-design.md`)
- [x] Q&A question set (2026-12-24, `tieout eval qa-questions`): 220 questions on dev, answers from the answer key by a walk that shares no code with the product
- [x] Q&A step 2 (2026-12-24): `ripple` no longer lists decisions that do not quote an affected number, company names in the graph, `why_held` query
- [x] Q&A step 3 (2026-12-24): resolver and fact packs (`src/tieout/qa/`), 220 of 220 dev questions complete with no model (`tieout eval qa`)
- [x] Q&A question bank (2026-12-24, `configs/qa_bank.yaml`): 159 messy phrasings, 1,590 questions on dev, a quarter held out. 1,800 of all 1,810 questions complete with no model
- [x] Q&A step 4 (2026-12-24, `qa/check.py`): every number, trade, date, quarter, version, cell, file, ticker and company in an answer must be in a cited fact
- [x] Q&A step 5 (2026-12-24, `qa/ask.py`): the model reads the question and words the answer; `tieout ask`, `tieout eval qa --ai`, planted-instruction test. Tested with a fake model only
- [x] Q&A step 6, live run (2026-12-25, free model): 226 of 239 right after fixes, 33 of 41 on held-out phrasings, planted instructions never obeyed
- [x] Q&A rating page (2026-12-25, `tieout eval qa-rating-sheet`, `tieout rate`, `tieout eval qa-rating-score`), and fixes from two code reviews
- [ ] **Next:** Q&A step 6, rating: the user rates the 30 answers; then `docs/qa.md`

## Open questions

- Who pays at a small fund: the PM, COO or CFO?
- Which review checkpoint will users accept first: upload, save, or before sending?
- Where do small funds keep models today: SharePoint, Google Drive or local disks?
- Which finance rules should the reviewer encode first?
