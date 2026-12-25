# Tieout: project handoff

Read this with `CLAUDE.md` (repo rules and layout) and `roadmap.md` (what is done and next). It records what lives outside the repo: working agreements, environment quirks, pending actions and links.

## Start here (25 December 2026)

**Where things stand.** Q&A with sources (`docs/qa-design.md`) is built and runs on a free model: 226 of 239 synthetic questions right, 33 of 41 on messy phrasings held out from tuning, planted instructions never obeyed. Branch `feat/qa-facts`, PR #11. If `git status` shows changes, the free-model work, the PR comment fixes and the rating page are not committed yet.

**Waiting on the user:** rate 30 Q&A answers. The sheet is made (`data/reports/rating/qa_sheet.csv`); `tieout rate` opens it, on the "Rate answers" tab. Do not regenerate it, and do not open `qa_key.json` for the user before they finish: it holds the automatic verdicts.

**Next, once the ratings are in:**

1. `tieout eval qa-rating-score`. Read every answer where the user and the automatic score disagree: one of the two is wrong.
2. Fix what the ratings show, then write `docs/qa.md` (how Q&A works, results, limits) from `docs/qa-design.md`. That closes Q&A step 6.
3. Regenerate the benchmark (pending action 2), then pick the next item in `docs/roadmap.md` with the user.

**Known Q&A gaps, not fixed**

- "10.1 percent" in words is not recognised as 10.1%, so a correct answer written that way is rejected. Decimals with a comma ("47,9 %") are too. Both cost a retry or a fallback.
- Reports are named after the last part of the model name, so two providers' models with the same name would share one.
- The rating leaves out questions Tieout declined and answers that fell back to a list of facts (2 in this run).
- Two old lineage questions are still misread, one unknown company is called unsupported. Do not read the held-out failures.
- Changing a prompt means asking everything again: about 420 of the 1,000 free calls a day.

**What the user's earlier results showed**

- AI comments: accurate 5.0, impact clear 4.7, actionable 5.0, against 4.9, 1.0 and 1.0 for rule messages (`docs/ai-review.md`).
- Rules on real files: only 11 of 46 judged findings were real (`docs/review.md`). The synthetic 100% does not carry over. A fresh sample is needed to measure the changed rule.

**Question for the user:** move `configs/ai.yaml` (AI reviews) from Sonnet 5.5 to 5.6? It means paying for new runs because the cache is keyed by model.

## Working agreements

- **The user makes every git commit and push.** Write files only; do not commit or push unless asked.
- **Code lives in the connected folder** `~/Desktop/Finance Workflow KB` (GitHub: `rohansangal1/TieOut`, default branch `main`).
- **Code review before the commit steps.** Every time code is written, a subagent reviews the uncommitted diff and its findings are fixed before the user gets the commit steps (user's rule, 2026-12-25; also in `CLAUDE.md`).
- **Plain explanations.** The user is learning finance and system design alongside the build; explain the why, and say when a result is less impressive than it looks.
- **Be honest about scores.** Synthetic benchmarks flatter components built with knowledge of the generator; always say what a number does and does not prove.

## Environment notes

- The user's Python environment is `.venv` in the repo (Python 3.11 on macOS). Each new terminal needs `source .venv/bin/activate`.
- Claude's sandboxes cannot reach SEC, FRED or Yahoo. Data pulls (`tieout pull ...`) must be run by the user in their own terminal.
- Remote tools cannot write files named `.env` or `Makefile`, and cannot delete files in the folder. Ask the user to do those steps.
- Enron files: use the cleaned `nuix/` subset; `edrm/` contains personal data. Real-file reports hold counts and cell addresses only, never content.
- `.env` holds `SEC_USER_AGENT` (the user's contact email for SEC). It is git-ignored; never copy the email into tracked files.
- To test on the user's machine without touching the folder, copy the repo (minus `data/` and `.git/`) to a scratch directory and run `pytest` there.

## Current status (25 December 2026)

| Piece | State |
| --- | --- |
| Data pulls (15 SEC companies, 13F, prices, FRED) | Done, run by the user. XOM pinned to CIK 34088; share-count, D&A, debt and operating-income fallbacks documented in `docs/data-sources.md` |
| Fake Capital generator, benchmark, clean controls, stress models | Done |
| `tieout explore` (HTML firm viewer) | Done |
| Parser (`tieout parse`, `tieout eval parser`) | Done. 100% edge precision and recall on dev, real-data firm and stress models; ~30,000 cells/s |
| Version diff and rule-based reviewer (`tieout diff`, `tieout review`, `tieout eval review`) | Done. Dev 110/110 bugs, 0 false alarms; clean split 0 findings. Matches inserted, removed and moved rows and columns and renamed sheets since 2026-12-24 (`review/align.py`). On real files 24% of labelled findings were real |
| AI review pipeline (`tieout review --ai`, `tieout eval ai-review`, rating sheet) | Run 3 (2026-12-08, first through OpenRouter) on 3 dev firms: 85% grounded first try, 100% after retry, 0 fallbacks; planted instructions had no effect. Citation guard tightened 2026-12-24, same scores. Blind rating done: preferred 30 of 30. See `docs/ai-review.md` |
| Knowledge graph (`tieout graph build/query/load`, `tieout eval graph`) | Built. Dev: model and portfolio layers 100%; CITES 98% recall, 79% precision vs answer key (extras are true links the key lacks). Neo4j loader checked against a running database (Cypher answers = in-memory answers). See `docs/graph.md` |
| Real-file test (`tieout convert-xls`, `tieout eval realfiles`) | 616 cleaned Enron files, re-run 2026-12-07 and 2026-12-08: 99.4% open, 97.3% of formulas computed in files without external links, 213 files computed completely, 99.98% agree with saved values (63 differences in 374,365). All `MAXA`, `TRANSPOSE`, `IRR` and data-table values that compute agree; `IRR` over a block of several rows and columns (67 cells) is `unsupported`, as Excel's order is not documented. Add-in formulas (6,282 with the ones waiting for them) cannot be computed from these files: they saved `#NAME?`. See `docs/real-files.md` |
| Lookup, text, conditional, date, statistics functions | Added 2026-11-18 (`parser/lookups.py`): `VLOOKUP`, `INDEX`/`MATCH`, `SUMIF(S)`, `COUNTIF(S)`, `SUMPRODUCT`, `LEN`, `LEFT`, `FIND`, `&`, `EDATE`, `WORKDAY`, `PERCENTILE` and more. Checked against Excel's documented examples; on Enron (2026-11-25) every compared value agrees, `VLOOKUP` not yet comparable (implicit intersection) |
| Bond and day-count functions | Added 2026-11-18 (`parser/bonds.py`): `PRICE`, `YIELD`, `DURATION`, `MDURATION`, `YEARFRAC`, `COUP*`, `DISC`, `PRICEDISC`, `YIELDDISC`, `INTRATE`, `RECEIVED`, `TBILL*`, `ACCRINTM`. All 22 Excel documentation examples agree; the Enron files use none of them |
| Whole-column and whole-row ranges | Added 2026-11-25 (`refs.range_bounds`, `lookups.WholeRange`, range nodes in `parser/workbook.py`): `SUM(B:B)`, `SUMIF($A:$A,...)`, `VLOOKUP(x, A:D, ...)`, `SUM(3:3)`, and ranges over 20,000 cells. Read only up to the last filled cell; `=SUM(B:B)` inside column B is circular, as in Excel. Unit tests only; the Enron files use none (re-run 2026-11-25) |
| Generator bug placement | Document and trade bugs now land in random quarters (separate seeded stream); stale letter numbers only where the target moved 1%+. Dev still 110/110, 0 false alarms: the rules never used timing |
| Concept grouping (`tieout eval concepts`) | Built 2026-11-18 (`graph/concepts.py`, `docs/concepts.md`): layout + contiguous-modularity split, names from labels, optional `--ai` naming. Dev: 64% of concepts recovered exactly (pair precision 99%, recall 98%); stress: 79%. Weak spot: the one-column Valuation stack |
| Q&A with sources (`tieout ask`, `tieout eval qa`, `eval qa-rating-sheet`, `eval qa-rating-score`) | Built, live run done on a free model, 30 answers waiting to be rated. See `docs/qa-design.md` |
| Tests | 775 passing at 92% coverage, plus 1 Neo4j test (runs with `TIEOUT_NEO4J_TEST=1` and Docker up) |

## Pending actions for the user

1. Rate the 30 Q&A answers: `tieout rate`, then `tieout eval qa-rating-score`. The paid OpenRouter key is at its $2 monthly limit until 1 January, so `tieout review --ai` on new files fails until then; free models still work.
2. After the rating, regenerate the benchmark. The command refuses a folder that is not empty, so move the old one first: `mv data/benchmark data/benchmark_nov17 && tieout benchmark --out data/benchmark`. The copy on disk is from 17 November, before document and trade bugs moved to random quarters, so its unapproved trades, limit breaches and wrong document numbers are not the ones the current code makes.
3. Label a fresh sample to measure the changed rule: `tieout eval realfiles data/external/enron/xlsx --seed 1 --report data/reports/realfiles_seed1.json`, then `tieout rate --labels data/reports/realfiles_seed1_findings_to_label.csv`.
4. Turn on secret scanning and push protection on GitHub (the repo is public on purpose).
5. Verify the reference fund CIK (Pershing Square, 1336528) and XOM CIK (34088) on EDGAR.
6. `data/benchmark/` holds three empty folders, `clean 2`, `dev 2` and `test 2` (probably from a sync tool); safe to delete.

## Decisions already made (do not reopen without new evidence)

- Neo4j for the knowledge graph plus Postgres for app data (`docs/decisions/0001`).
- No fine-tuning in the product yet; optional learning experiment only (`docs/decisions/0002`).
- Synthetic firm with an answer key built from declarations (`docs/decisions/0003`).
- Risk limits in `configs/fund.yaml`: 12% single name, 30% sector, hold rule 5% upside.
- First customer: small hedge funds and investment firms (5 to 30 people).
- Concept grouping (2026-11-18): no new dependency (plain-Python contiguous modularity, not networkx or Neo4j GDS); names from labels, LLM naming optional (`docs/concepts.md`).
- AI reviewer v1 (2026-11-17): explains and ranks rule findings only; Sonnet-class model only; `anthropic` SDK as optional `[ai]` extra; network allowed in `src/tieout/data/` and `src/tieout/llm/` (`docs/ai-review-design.md`).
- Q&A model (2026-12-25): a free model by default, for made-up firms only; real fund data needs a paid model (`docs/qa-design.md`).
- LLM access (2026-11-25): calls go through OpenRouter (`llm/client.py`, `requests`, no SDK), model `anthropic/claude-sonnet-5.5`, key `OPENROUTER_KEY` (or `OPENROUTER_API_KEY`) in `.env`. Earlier runs used the Anthropic API directly; their cached responses are not reused because the model id is part of the cache key.

## Related documents

- Project write-up: https://claude.ai/artifact/WjkcnjzG7y7e6TAwwFSX51
- Learning course (13 modules, research agenda, capstones): https://claude.ai/artifact/TGdVZKCzBSiM6JBiZfvyEM
