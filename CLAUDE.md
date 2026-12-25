# CLAUDE.md: context for AI agents working in this repo

Read this first. It tells you what Tieout is, how the repo is laid out, and the rules for changing it.

## What Tieout is

Greptile-style review for finance. We parse a firm's artifacts (Excel models, code, market data, memos, emails, trades) into a knowledge graph, then run an agent that:

- **Reviews** each change (a new model version is the "pull request")
- **Watches** for changes that affect other roles downstream
- **Answers** questions with links to graph nodes
- **Drafts** follow-up work for a person to approve

First customers: small hedge funds and investment firms (5 to 30 people). Full background: `docs/vision.md`.

## Current stage

Prototype. Built: data pullers, the Fake Capital generator and answer keys, the benchmark, `tieout explore`, and the Excel parser with its scoring harness, the version diff, the rule-based reviewer baseline, and the AI review comment pipeline (context packs, citation check, LLM call, eval, injection test, blind rating), with a code-set severity floor, and the knowledge graph built from a firm's files (queries in memory and in Neo4j), and the real-file test on Enron spreadsheets (`docs/real-files.md`), lookup, text and bond functions, array arithmetic, and concept grouping (`docs/concepts.md`), and CI on every pull request (lint, format, tests with 80% coverage, Docker build, secret and dependency scans), and a version diff that copes with inserted and moved rows and columns and renamed sheets, and a local rating page. The blind rating (AI comment preferred 30 of 30) and the labels on 50 real-file findings (24% real) are in. Next: Q&A with sources (design approved; question set, messy question bank, graph queries, resolver, fact packs, answer check and model calls built, live run on a free model done (33 of 41 held-out messy phrasings right), rating page built, ratings next; `docs/qa-design.md`). Start with `docs/handoff.md`, then `docs/roadmap.md`.

## Working agreements

- **The user makes every commit and push.** Edit files only, unless asked to commit in this conversation.
- **Commit messages use Conventional Commits with a scope**: `type(scope): summary`, such as `fix(citations): ...` or `feat(diff): ...`. Types: feat, fix, docs, test, refactor, perf, build, ci, chore. One commit per type and scope where the files allow it. No `Co-Authored-By` line for Claude.
- **Code review before the commit steps.** Whenever any code was written or changed, spawn a subagent to review the whole uncommitted diff, fix what it finds, re-run the checks, and only then give the user the commit steps. Say what it found. Reviewers on the pull request come after this, not instead of it.
- **Say what a score does not prove.** Synthetic benchmarks flatter code written with knowledge of the generator.
- **Explain finance and design choices plainly**; the user is learning both alongside the build.
- **Keep docs in step with code**: `docs/roadmap.md` (done and next), the topic doc, and this file when the layout, commands or rules change. `docs/handoff.md` holds environment quirks and pending user actions.
- Before calling work done: tests, `ruff`, and `tieout eval review` on `dev` (110/110) and `clean` (0 findings). Pass `--report` with a scratch path so the user's reports in `data/reports/` are not overwritten.

## Layout

| Path | What lives there |
| --- | --- |
| `src/tieout/cli.py` | `tieout` command: `pull`, `synth`, `benchmark`, `explore`, `parse`, `diff`, `review` (`--ai`), `graph` (`build`, `load`, `query`), `convert-xls`, `eval` (`parser`, `review`, `ai-review`, `graph`, `concepts`, `realfiles`, `rating-sheet`, `rating-score`, `label-score`, `qa-questions`, `qa` (`--ai`), `qa-rating-sheet`, `qa-rating-score`), `ask`, `rate` |
| `src/tieout/files.py` | `read_csv`, `read_json`, `read_text` for a fund's files; accept Excel's byte-order mark. Use these in product code instead of `open` |
| `src/tieout/data/` | Public data pullers (SEC EDGAR, 13F, prices, FRED). Network calls only here, in `src/tieout/llm/` and in `src/tieout/graph/neo4j_store.py` (rule 8). |
| `src/tieout/synth/` | Fake Capital generator |
| `src/tieout/synth/modelspec.py` | Declarative spec for each Excel model. Every formula cell declares its inputs, which is how the ground-truth graph is built. |
| `src/tieout/synth/workbook.py` | Writes specs to `.xlsx` with live formulas |
| `src/tieout/synth/bugs.py` | Planted bugs and deliberate "mess" |
| `src/tieout/synth/generate.py` | Runs the firm: models per quarter, decisions, trades, positions, risk, memos, letters, emails |
| `src/tieout/synth/documents.py` | Text templates for memos, committee notes, letters and emails |
| `src/tieout/synth/answer_key.py` | Ground-truth graph and bug list |
| `src/tieout/synth/benchmark.py` | Dev, test and clean-control splits from fixed seed ranges |
| `src/tieout/synth/large.py` | Large multi-tab stress-test models (segment tabs feeding the DCF) |
| `src/tieout/parser/` | Product code. `refs.py` (tokenizer-based references), `evaluate.py` (recalculation), `lookups.py` (lookup, text, conditional, date and statistics functions), `bonds.py` (bond and day-count functions), `workbook.py` (cells, labels, edges, identity, duplicates). Must never read `answer_key/` |
| `src/tieout/review/` | Product code. `align.py` (matches sheets, rows and columns between versions, rewrites old formulas to new addresses), `diff.py` (version diffs, version chains), `rules.py` (rule-based findings, the baseline any AI reviewer must beat), `context.py` (fact packs: ripple, what-if impact, linked documents and trades), `citations.py` (every number in a comment must match a cited fact), `ai.py` (prompt, retry, fallback, ranking). Must never read `answer_key/` |
| `src/tieout/graph/` | Product code. `build.py` (knowledge graph from a firm's files), `query.py` (lineage, ripple, unapproved trades, why held; in memory), `neo4j_store.py` (load into Neo4j, the first three queries in Cypher), `concepts.py` (named blocks of cells). Must never read `answer_key/` |
| `src/tieout/qa/` | Product code. `firm.py` (loads a firm once), `resolve.py` (question words to exact graph nodes; asks when unclear), `facts.py` (numbered facts, notes, warnings), `check.py` (every number and identifier in an answer must be in a cited fact), `ask.py` (the model reads the question and words the answer; code does the rest). Must never read `answer_key/` |
| `src/tieout/llm/` | `client.py`: OpenRouter client, response cache, scripted fake for tests. Network code (rule 8) |
| `src/tieout/eval/` | Scoring harnesses: compare product output against answer keys. `ai_review_eval.py`, `injection.py` (planted instructions), `rating.py` (blind A/B sheet), `rate_app.py` and `rate.html` (`tieout rate`: local page to rate and label, saves into the CSVs; never sends the rating key or stores real-file content), `graph_eval.py`, `concept_eval.py`, `qa_questions.py` and `qa_bank.py` (Q&A question set and messy question bank; must not import product code), `qa_eval.py` (scores Q&A facts), `qa_ai_eval.py` (scores whole answers), `qa_rating.py` (sheet of about 30 answers to rate; the automatic verdict stays in the key file), `realfiles.py` (real spreadsheets: robustness, coverage, agreement with saved values; counts only, never content) |
| `src/tieout/explore/` | `build.py` bundles a firm into JSON; `template.html` is the page (plain JS, no external libraries). Reads the answer key for display only |
| `configs/` | `universe.yaml` (companies, fund, SEC contact), `fund.yaml` (Fake Capital settings), `ai.yaml` (model, retries, cache; `qa` block for `tieout ask`), `qa_questions.yaml` (20 free-wording Q&A questions), `qa_bank.yaml` (messy question phrasings; a quarter are held out, so do not read their failures while tuning) |
| `data/` | Git-ignored outputs. `data/raw/` = pulled; `data/synthetic/` = generated; `data/external/` = third-party files such as the Enron spreadsheets (may contain personal data; never commit) |
| `docs/` | Product and engineering docs; `docs/decisions/` holds decision records |
| `.github/workflows/` | `ci.yml` (ruff lint and format, pytest with 80% coverage on 3.10 and 3.12, Docker build), `security.yml` (gitleaks, pip-audit, dependency review when public) |

## Commands

```bash
pip install -e ".[dev]"
tieout synth --out data/synthetic/fake_capital --seed 7
tieout synth --no-bugs --out data/synthetic/clean_control
tieout synth --scale large --models 3 --out data/synthetic/stress
tieout benchmark --out data/benchmark
tieout explore data/synthetic/fake_capital          # writes <firm>/explore.html and opens it
tieout parse data/synthetic/fake_capital/models
tieout eval parser --benchmark data/benchmark --split dev
tieout review data/synthetic/fake_capital
tieout eval review --benchmark data/benchmark --split dev
tieout review data/synthetic/fake_capital --ai        # needs OPENROUTER_KEY in .env
tieout eval ai-review --benchmark data/benchmark --split dev --max-firms 3 --injection
tieout graph query data/synthetic/fake_capital ripple --node 'cell:HBVG:v3:Valuation!C9'
tieout graph load data/synthetic/fake_capital          # needs .[graph] and docker compose up -d
tieout eval graph --benchmark data/benchmark --split dev
tieout eval concepts --benchmark data/benchmark --split dev
tieout eval qa-questions --benchmark data/benchmark   # writes the Q&A question set with expected answers
tieout eval qa --benchmark data/benchmark             # scores Q&A facts against it, no model
tieout ask data/synthetic/fake_capital "Why do we own QNTC?"   # needs OPENROUTER_KEY in .env
tieout eval qa --benchmark data/benchmark --ai --injection   # whole answers, 3 firms, about 35 minutes on the free model; --model for another
tieout convert-xls data/external/enron/repo/nuix data/external/enron/xlsx   # needs LibreOffice
tieout eval realfiles data/external/enron/xlsx
tieout eval qa-rating-sheet --report data/reports/qa_ai_dev_nemotron-3.5-super-vl-free.json   # picks 30 answers to rate
tieout rate                                          # local page: rate AI comments and Q&A answers, label real-file findings
tieout eval qa-rating-score                          # score the rated Q&A answers
tieout eval rating-score && tieout eval label-score  # score them
pytest --cov                                         # CI gate: 80% line coverage (pyproject.toml)
pytest -q tests/test_align.py                        # one file; the full suite takes about a minute, or run groups of files in parallel
ruff format src tests && ruff check src tests        # CI runs `ruff format --check`
docker build -t tieout .                             # CLI image; CI builds it on every PR
docker compose up -d
```

## Rules

1. **Product code never reads `answer_key/`.** Only `src/tieout/eval/` and `src/tieout/explore/` may.
2. **Ground truth comes from declarations, never from parsing.** The answer key is built from `modelspec` declarations. Do not derive it by parsing the generated `.xlsx`, or the parser would be graded against itself.
3. **Determinism.** Same `--seed` gives byte-identical answer keys. Use the seeded `random.Random` passed around; never the global `random` module or the current time.
4. **Every planted bug is recorded** in `answer_key/bugs.json` with its file, version, sheet, cell and type. A bug that is not recorded is a test failure.
5. **Mess is not a bug.** Messy file names, scratch tabs and formatting quirks are recorded separately in `answer_key/mess.json` and should not be flagged as errors.
6. **Fictional vs real.** The offline seed universe uses fictional companies; never present its numbers as real. Real numbers only come from `data/raw/` pulls.
7. **No licensed data** (Bloomberg, FactSet, Capital IQ) in this repo.
8. **Network access lives only in `src/tieout/data/`, `src/tieout/llm/`** (the LLM client) **and `src/tieout/graph/neo4j_store.py`** (the local database). Generators and tests must run offline; LLM tests use a fake client or cached responses; Neo4j tests are opt-in (`TIEOUT_NEO4J_TEST=1`). `tieout rate` serves a page on 127.0.0.1 only and makes no outside calls.
9. **Security habits now:** every future table and graph node carries a `tenant_id`; never log file contents.
10. Keep dependencies few. Ask before adding a heavy one.
11. **Never tune on the test split.** Work on `dev` (seeds 1..), score `test` (seeds 101..) only at checkpoints, and treat any flag on `clean` (seeds 201..) as a false alarm.
12. **Never let the review stay silent about what it skipped.** A file that cannot be read or compared goes into `notes` (`review_firm(..., notes=)`), which the CLI prints as NOT CHECKED.

## Stack decisions (see `docs/decisions/`)

- Python 3.10+ backend, TypeScript/Next.js frontend (later)
- Neo4j for the knowledge graph, Postgres for app data, MinIO/S3 for file versions, Redis for jobs
- LLM through OpenRouter's API (`llm/client.py`, key `OPENROUTER_KEY` in `.env`) with structured JSON output; no fine-tuning until we have rated real data (optional learning experiment only)

## Finance vocabulary

New to the domain? `docs/glossary.md` explains DCF, NAV, 13F, PM, tick and tie, and so on.
