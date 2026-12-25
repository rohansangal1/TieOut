# Tieout: project handoff

Read this with `CLAUDE.md` (repo rules and layout) and `roadmap.md` (what is done and next). It records what lives outside the repo: working agreements, environment quirks, pending actions and links.

## Start here (24 December 2026)

**Just finished (PR #10, merged):** renamed sheets and moved rows in the version diff (`review/align.py`), a fix to the `inconsistent_row_formula` rule, and the write-up of the user's ratings and labels.

**Next build: Q&A with sources**, decided by the blind rating (30 of 30 for the AI comments). The design is approved (`docs/qa-design.md`). Steps:

1. Done: the question set (`eval/qa_questions.py`, `configs/qa_questions.yaml`, `tieout eval qa-questions`), 220 questions on dev.
2. Done: step 2, the queries (`ripple` fixed, company names, `why_held`).
3. Done: step 3, the resolver and fact packs (`src/tieout/qa/`, `tieout eval qa`), 220 of 220 with no model at the time.
4. Done: step 4, the stricter check on answers (`qa/check.py`), and a bank of 159 messy phrasings (`configs/qa_bank.yaml`, 1,590 questions on dev). `tieout eval qa`: 1,800 of 1,810. The 10 misses are one held-out phrasing; do not read it while tuning.
5. Done: step 5, the model calls (`qa/ask.py`, `tieout ask`, `tieout eval qa --ai`), tested with a fake model only.
6. Started: step 6. The first live run stopped at the OpenRouter key's monthly limit: 86 of 89 answers right, 150 questions unasked, including nearly all messy ones and the planted-instruction test. Finish it (pending action 1) before changing any prompt, because the cache is keyed by the exact prompt. Then fix the failures together, rerun, rate about 30 answers and write `docs/qa.md`. Do not read held-out failures while tuning.
7. Reuse what exists: the graph queries (`graph/query.py`) supply facts, `qa/check.py` checks every number and identifier, `llm/client.py` calls and caches. Code finds the facts; the model only words the answer and must be able to say "not in the files".

**What the user's results showed**

- AI comments: accurate 5.0, impact clear 4.7, actionable 5.0, against 4.9, 1.0 and 1.0 for rule messages (`docs/ai-review.md`).
- Rules on real files: only 11 of 46 judged findings were real (`docs/review.md`). The synthetic 100% does not carry over. A fresh sample is needed to measure the changed rule.

**Questions for the user:** move `configs/ai.yaml` from Sonnet 5.5 to 5.6? The rating is done, so it no longer blocks this; it means paying for new runs because the cache is keyed by model.

## Working agreements

- **The user makes every git commit and push.** Write files only; do not commit or push unless asked.
- **Code lives in the connected folder** `~/Desktop/Finance Workflow KB` (GitHub: `rohansangal1/TieOut`, default branch `main`).
- **Plain explanations.** The user is learning finance and system design alongside the build; explain the why, and say when a result is less impressive than it looks.
- **Be honest about scores.** Synthetic benchmarks flatter components built with knowledge of the generator; always say what a number does and does not prove.

## Environment notes

- The user's Python environment is `.venv` in the repo (Python 3.11 on macOS). Each new terminal needs `source .venv/bin/activate`.
- Claude's sandboxes cannot reach SEC, FRED or Yahoo. Data pulls (`tieout pull ...`) must be run by the user in their own terminal.
- Remote tools cannot write files named `.env` or `Makefile`, and cannot delete files in the folder. Ask the user to do those steps.
- Enron files: use the cleaned `nuix/` subset; `edrm/` contains personal data. Real-file reports hold counts and cell addresses only, never content.
- `.env` holds `SEC_USER_AGENT` (the user's contact email for SEC). It is git-ignored; never copy the email into tracked files.
- To test on the user's machine without touching the folder, copy the repo (minus `data/` and `.git/`) to a scratch directory and run `pytest` there.

## Current status (24 December 2026)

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
| Tests | 720 passing at 92% coverage, plus 1 Neo4j test (runs with `TIEOUT_NEO4J_TEST=1` and Docker up) |

## Pending actions for the user

1. Finish the live Q&A run: raise the key's monthly limit on OpenRouter by about $3, then rerun `tieout eval qa --benchmark data/benchmark --ai --injection`. Replies already received are free. Keep the current `data/benchmark` until this is done: a new one changes the questions.
2. After that, regenerate the benchmark. The command refuses a folder that is not empty, so move the old one first: `mv data/benchmark data/benchmark_nov17 && tieout benchmark --out data/benchmark`. The copy on disk is from 17 November, before document and trade bugs moved to random quarters, so its unapproved trades, limit breaches and wrong document numbers are not the ones the current code makes.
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
- LLM access (2026-11-25): calls go through OpenRouter (`llm/client.py`, `requests`, no SDK), model `anthropic/claude-sonnet-5.5`, key `OPENROUTER_KEY` (or `OPENROUTER_API_KEY`) in `.env`. Earlier runs used the Anthropic API directly; their cached responses are not reused because the model id is part of the cache key.

## Related documents

- Project write-up: https://claude.ai/artifact/WjkcnjzG7y7e6TAwwFSX51
- Learning course (13 modules, research agenda, capstones): https://claude.ai/artifact/TGdVZKCzBSiM6JBiZfvyEM
