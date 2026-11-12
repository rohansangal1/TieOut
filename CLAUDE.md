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

Prototype. Built: data pullers, the Fake Capital synthetic generator, and its answer key. Next: Excel parser into Neo4j, then the review agent. See `docs/roadmap.md`.

## Layout

| Path | What lives there |
| --- | --- |
| `src/tieout/cli.py` | `tieout` command (`pull ...`, `synth`) |
| `src/tieout/data/` | Public data pullers (SEC EDGAR, 13F, prices, FRED). Network calls only here. |
| `src/tieout/synth/` | Fake Capital generator |
| `src/tieout/synth/modelspec.py` | Declarative spec for each Excel model. Every formula cell declares its inputs, which is how the ground-truth graph is built. |
| `src/tieout/synth/workbook.py` | Writes specs to `.xlsx` with live formulas |
| `src/tieout/synth/bugs.py` | Planted bugs and deliberate "mess" |
| `src/tieout/synth/firm.py` | Portfolio, trades, risk, memos, emails, investor letter |
| `src/tieout/synth/answer_key.py` | Ground-truth graph and bug list |
| `src/tieout/synth/benchmark.py` | Dev, test and clean-control splits from fixed seed ranges |
| `src/tieout/synth/large.py` | Large multi-tab stress-test models (segment tabs feeding the DCF) |
| `src/tieout/explore/` | `build.py` bundles a firm into JSON; `template.html` is the page (plain JS, no external libraries). Reads the answer key for display only |
| `configs/` | `universe.yaml` (companies, fund, SEC contact), `fund.yaml` (Fake Capital settings) |
| `data/` | Git-ignored outputs. `data/raw/` = pulled; `data/synthetic/` = generated |
| `docs/` | Product and engineering docs; `docs/decisions/` holds decision records |

## Commands

```bash
pip install -e ".[dev]"
tieout synth --out data/synthetic/fake_capital --seed 7
tieout synth --no-bugs --out data/synthetic/clean_control
tieout synth --scale large --models 3 --out data/synthetic/stress
tieout benchmark --out data/benchmark
tieout explore data/synthetic/fake_capital          # writes <firm>/explore.html and opens it
pytest
ruff check src tests
docker compose up -d
```

## Rules

1. **Ground truth comes from declarations, never from parsing.** The answer key is built from `modelspec` declarations. Do not derive it by parsing the generated `.xlsx`, or the parser would be graded against itself.
2. **Determinism.** Same `--seed` gives byte-identical answer keys. Use the seeded `random.Random` passed around; never the global `random` module or the current time.
3. **Every planted bug is recorded** in `answer_key/bugs.json` with its file, version, sheet, cell and type. A bug that is not recorded is a test failure.
4. **Mess is not a bug.** Messy file names, scratch tabs and formatting quirks are recorded separately in `answer_key/mess.json` and should not be flagged as errors.
5. **Fictional vs real.** The offline seed universe uses fictional companies; never present its numbers as real. Real numbers only come from `data/raw/` pulls.
6. **No licensed data** (Bloomberg, FactSet, Capital IQ) in this repo.
7. **Network access lives only in `src/tieout/data/`.** Generators and tests must run offline.
8. **Security habits now:** every future table and graph node carries a `tenant_id`; never log file contents.
9. Keep dependencies few. Ask before adding a heavy one.
10. **Never tune on the test split.** Work on `dev` (seeds 1..), score `test` (seeds 101..) only at checkpoints, and treat any flag on `clean` (seeds 201..) as a false alarm.

## Stack decisions (see `docs/decisions/`)

- Python 3.10+ backend, TypeScript/Next.js frontend (later)
- Neo4j for the knowledge graph, Postgres for app data, MinIO/S3 for file versions, Redis for jobs
- LLM through an API with tool use; no fine-tuning until we have rated real data (optional learning experiment only)

## Finance vocabulary

New to the domain? `docs/glossary.md` explains DCF, NAV, 13F, PM, tick and tie, and so on.
