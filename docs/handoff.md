# Tieout: project handoff

Read this with `CLAUDE.md` (repo rules and layout) and `roadmap.md` (what is done and next). It records what lives outside the repo: working agreements, environment quirks, pending actions and links.

## Working agreements

- **The user makes every git commit and push.** Write files only; never run git commands in the repo.
- **Code lives in the connected folder** `~/Desktop/Finance Workflow KB` (GitHub: `rohansangal1/TieOut`, branch `main`).
- **Plain explanations.** The user is learning finance and system design alongside the build; explain the why, and say when a result is less impressive than it looks.
- **Be honest about scores.** Synthetic benchmarks flatter components built with knowledge of the generator; always say what a number does and does not prove.

## Environment notes

- The user's Python environment is `.venv` in the repo (Python 3.11 on macOS). Each new terminal needs `source .venv/bin/activate`.
- Claude's sandboxes cannot reach SEC, FRED or Yahoo. Data pulls (`tieout pull ...`) must be run by the user in their own terminal.
- Remote tools cannot write files named `.env` or `Makefile`, and cannot delete files in the folder. Ask the user to do those steps.
- Enron files: use the cleaned `nuix/` subset; `edrm/` contains personal data. Real-file reports hold counts and cell addresses only, never content.
- `.env` holds `SEC_USER_AGENT` (the user's contact email for SEC). It is git-ignored; never copy the email into tracked files.
- To test on the user's machine without touching the folder, copy the repo (minus `data/` and `.git/`) to a scratch directory and run `pytest` there.

## Current status (November 2026)

| Piece | State |
| --- | --- |
| Data pulls (15 SEC companies, 13F, prices, FRED) | Done, run by the user. XOM pinned to CIK 34088; share-count, D&A, debt and operating-income fallbacks documented in `docs/data-sources.md` |
| Fake Capital generator, benchmark, clean controls, stress models | Done |
| `tieout explore` (HTML firm viewer) | Done |
| Parser (`tieout parse`, `tieout eval parser`) | Done. 100% edge precision and recall on dev, real-data firm and stress models; ~30,000 cells/s |
| Version diff and rule-based reviewer (`tieout diff`, `tieout review`, `tieout eval review`) | Done. Dev 110/110 bugs, 0 false alarms after the price-move fix; clean split 0 findings |
| AI review pipeline (`tieout review --ai`, `tieout eval ai-review`, rating sheet) | Run 2 on 3 dev firms: 85% grounded first try, 100% after retry, 0 fallbacks; injection test now has a harmless-note control. Blind rating pending. See `docs/ai-review.md` |
| Knowledge graph (`tieout graph build/query/load`, `tieout eval graph`) | Built. Dev: model and portfolio layers 100%; CITES 98% recall, 79% precision vs answer key (extras are true links the key lacks). Neo4j loader checked against a running database (Cypher answers = in-memory answers). See `docs/graph.md` |
| Real-file test (`tieout convert-xls`, `tieout eval realfiles`) | 616 cleaned Enron files, re-run 2026-12-07 and 2026-12-08: 99.4% open, 97.3% of formulas computed in files without external links, 213 files computed completely, 99.98% agree with saved values (63 differences in 374,365). All `MAXA`, `TRANSPOSE`, `IRR` and data-table values that compute agree; `IRR` over a block of several rows and columns (67 cells) is `unsupported`, as Excel's order is not documented. Add-in formulas (6,282 with the ones waiting for them) cannot be computed from these files: they saved `#NAME?`. See `docs/real-files.md` |
| Lookup, text, conditional, date, statistics functions | Added 2026-11-18 (`parser/lookups.py`): `VLOOKUP`, `INDEX`/`MATCH`, `SUMIF(S)`, `COUNTIF(S)`, `SUMPRODUCT`, `LEN`, `LEFT`, `FIND`, `&`, `EDATE`, `WORKDAY`, `PERCENTILE` and more. Checked against Excel's documented examples; on Enron (2026-11-25) every compared value agrees, `VLOOKUP` not yet comparable (implicit intersection) |
| Bond and day-count functions | Added 2026-11-18 (`parser/bonds.py`): `PRICE`, `YIELD`, `DURATION`, `MDURATION`, `YEARFRAC`, `COUP*`, `DISC`, `PRICEDISC`, `YIELDDISC`, `INTRATE`, `RECEIVED`, `TBILL*`, `ACCRINTM`. All 22 Excel documentation examples agree; the Enron files use none of them |
| Whole-column and whole-row ranges | Added 2026-11-25 (`refs.range_bounds`, `lookups.WholeRange`, range nodes in `parser/workbook.py`): `SUM(B:B)`, `SUMIF($A:$A,...)`, `VLOOKUP(x, A:D, ...)`, `SUM(3:3)`, and ranges over 20,000 cells. Read only up to the last filled cell; `=SUM(B:B)` inside column B is circular, as in Excel. Unit tests only; the Enron files use none (re-run 2026-11-25) |
| Generator bug placement | Document and trade bugs now land in random quarters (separate seeded stream); stale letter numbers only where the target moved 1%+. Dev still 110/110, 0 false alarms: the rules never used timing |
| Concept grouping (`tieout eval concepts`) | Built 2026-11-18 (`graph/concepts.py`, `docs/concepts.md`): layout + contiguous-modularity split, names from labels, optional `--ai` naming. Dev: 64% of concepts recovered exactly (pair precision 99%, recall 98%); stress: 79%. Weak spot: the one-column Valuation stack |
| Tests | 307 passing, plus 1 Neo4j test (passes with `TIEOUT_NEO4J_TEST=1` and Docker up) |

## Pending actions for the user

1. Regenerate data after the share-price fix (generators refuse non-empty folders):
   ```
   rm -rf data/benchmark data/synthetic/fake_capital data/synthetic/clean_control data/synthetic/fake_capital_real
   tieout benchmark --out data/benchmark
   tieout synth --out data/synthetic/fake_capital
   tieout synth --no-bugs --out data/synthetic/clean_control
   tieout synth --universe real --out data/synthetic/fake_capital_real
   ```
2. Commit the 2026-11-18 work (lookup functions, bug quarters, concept grouping, then bond functions) on branch `lookups-concepts-bug-quarters`, push, open and merge the PR. Then regenerate the data again (step 1), since bug placement changed.
3. Verify the reference fund CIK (Pershing Square, 1336528) and XOM CIK (34088) on EDGAR.

## Next steps (in recommended order)

1. **Blind rating** (user): rate `data/reports/rating/rating_sheet.csv` (made from run 2), then `tieout eval rating-score`. Optionally re-run `tieout eval ai-review ... --injection` to get the control-group verdict (about 35 extra calls).
2. **Label real files** (user): the re-run is done (2026-11-25, `docs/real-files.md`); open the 50 files in `data/reports/realfiles_findings_to_label.csv` and mark each finding real or false alarm. That gives the rules' precision on real files.
3. **Next build** (decided by the blind rating): if AI comments clearly beat rule messages, Q&A with sources; otherwise fix the comments first. In parallel: whole-column ranges are done (2026-11-25); next the small follow-ups in the roadmap (`COUNTIFS` blanks, a Range node type in the graph, the `docs/parser.md` unsupported list), then concept naming with `--ai` judged by a person.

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
