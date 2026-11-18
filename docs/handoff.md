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
| AI review pipeline (`tieout review --ai`, `tieout eval ai-review`, rating sheet) | Built and tested with fake models; no live run yet. See `docs/ai-review.md` |
| Tests | 75 passing |

## Pending actions for the user

1. Regenerate data after the share-price fix (generators refuse non-empty folders):
   ```
   rm -rf data/benchmark data/synthetic/fake_capital data/synthetic/clean_control data/synthetic/fake_capital_real
   tieout benchmark --out data/benchmark
   tieout synth --out data/synthetic/fake_capital
   tieout synth --no-bugs --out data/synthetic/clean_control
   tieout synth --universe real --out data/synthetic/fake_capital_real
   ```
2. Commit and push the reviewer work and doc fixes.
3. Verify the reference fund CIK (Pershing Square, 1336528) and XOM CIK (34088) on EDGAR.

## Next steps (in recommended order)

1. **First live AI run** (user): add `ANTHROPIC_API_KEY` to `.env`, `pip install -e ".[dev,ai]"`, run `tieout eval ai-review --benchmark data/benchmark --split dev --max-firms 3 --injection`, then make and fill the rating sheet. Fix prompt or checker problems on dev only, then write the results into `docs/ai-review.md`.
2. **Neo4j loader** and the three product queries (upstream lineage, downstream ripple, trades without decisions). Needs Docker running.
3. **Real-file test**: Enron corpus into `data/external/enron/`, `.xls` conversion, crash-rate report.
4. Known generator limitation to fix: document and trade bugs land in fixed quarters.

## Decisions already made (do not reopen without new evidence)

- Neo4j for the knowledge graph plus Postgres for app data (`docs/decisions/0001`).
- No fine-tuning in the product yet; optional learning experiment only (`docs/decisions/0002`).
- Synthetic firm with an answer key built from declarations (`docs/decisions/0003`).
- Risk limits in `configs/fund.yaml`: 12% single name, 30% sector, hold rule 5% upside.
- First customer: small hedge funds and investment firms (5 to 30 people).
- AI reviewer v1 (2026-11-17): explains and ranks rule findings only; Sonnet-class model only; `anthropic` SDK as optional `[ai]` extra; network allowed in `src/tieout/data/` and `src/tieout/llm/` (`docs/ai-review-design.md`).

## Related documents

- Project write-up: https://claude.ai/artifact/WjkcnjzG7y7e6TAwwFSX51
- Learning course (13 modules, research agenda, capstones): https://claude.ai/artifact/TGdVZKCzBSiM6JBiZfvyEM
