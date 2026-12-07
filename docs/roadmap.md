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
- [ ] Follow-ups from arrays and data tables: element-by-element arithmetic in array formulas and `SUMPRODUCT` (`{=SUM(A1:A9*B1:B9)}`); `TRANSPOSE` and other array-returning functions inside larger formulas; `IRR` should pick the same root as Excel/LibreOffice when cash flows change sign several times (start from the guess, search near 0); update the real-file line in `docs/handoff.md`
- [ ] Follow-ups from add-ins and text arithmetic: show add-in cells in the review and explorer as "value from a data feed" rather than unknown (the parser does not keep the saved value; it could read it with `data_only=True` for add-in cells only); text-to-number for currency (`"$5"`), brackets (`"(5)"`), times and month-name dates, and non-US regional formats; text given directly to `SUM` (`SUM("5",1)` is 6 in Excel, while text in a reference is skipped)
- [ ] Follow-ups from whole-column ranges: `COUNTIFS` over whole columns should count blanks past the last cell (as `COUNTIF` does); a proper Range node type in the knowledge graph (`graph/build.py` turns `whole:` ids into cell-style ids with no node record); refresh the out-of-date "Not supported yet" list in `docs/parser.md` (done 2026-11-29)
- [ ] Follow-ups from implicit intersection: a range returned by a function and used as one value (`INDEX(A1:C9,0,1)*2` gives `TypeError`; a bare one is reported unsupported), which needs the `Range` object to know where it sits; a check or test that every function taking a range is listed in `RANGE_ARGS`, so new functions are not intersected by mistake
- [ ] Label 50 real-file findings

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
- [ ] First live run through OpenRouter: confirm structured outputs on `anthropic/claude-sonnet-5.5` and compare with run 2 (the old cache is not reused)
- [ ] Blind rating done and results written up in `docs/ai-review.md`

## Open questions

- Who pays at a small fund: the PM, COO or CFO?
- Which review checkpoint will users accept first: upload, save, or before sending?
- Where do small funds keep models today: SharePoint, Google Drive or local disks?
- Which finance rules should the reviewer encode first?
