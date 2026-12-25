# Tieout

Tieout builds a living graph of a firm's models, data, positions, documents and decisions, then puts an AI agent at every handoff: it reviews each change, tells every affected role what it means, and answers "where did this number come from?" with sources.

## Status

Early prototype. What exists today:

| Piece | Status |
| --- | --- |
| Repo context and docs | Done |
| Public data pull scripts (SEC EDGAR, 13F, prices, FRED) | Written; run on your own machine |
| Fake Capital synthetic firm generator | Working (offline seed universe, or real EDGAR numbers once pulled) |
| Ground-truth graph and planted-bug answer key | Working |
| Benchmark (dev, test, clean-control splits) | Working |
| Large stress-test models (~45,000 cells) | Working |
| `tieout explore`: interactive HTML view of a firm | Working |
| Excel parser (dependency graph + recalculation) | Working; 100% on the dev split |
| Parser scoring (`tieout eval parser`) | Working |
| Version diff (`tieout diff`) | Working; matches inserted, removed and moved rows and columns, and renamed sheets |
| Rule-based reviewer baseline (`tieout review`, `tieout eval review`) | Working; 110/110 on synthetic dev firms, but only 24% of 50 sampled findings on real files were real problems (one rule since fixed) |
| AI review comments (`tieout review --ai`, `tieout eval ai-review`) | Working; 100% of comments pass the citation check after one retry (3 dev firms); preferred over the rule message 30 of 30 times by one rater |
| Q&A with sources (`tieout ask`, `tieout eval qa`) | Working on a free model; 226 of 239 synthetic questions right, 33 of 41 on messy phrasings not used for tuning (`docs/qa-design.md`) |
| Knowledge graph (`tieout graph`, `tieout eval graph`) | Working, in memory and in Neo4j |
| Rating and labelling page (`tieout rate`): AI comments, Q&A answers, real-file findings | Working |
| Real-file test (`tieout eval realfiles`, Enron spreadsheets) | Working; 616 files: 99.4% open, 99.98% of computed values match saved values |

## Quick start

Requires Python 3.10+. Docker is only needed for the databases (not for generating data).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Generate the synthetic firm (works offline with fictional seed companies)
tieout synth --out data/synthetic/fake_capital --seed 7

# Run the tests (CI fails below 80% coverage) and the formatter/linter
pytest --cov
ruff format src tests && ruff check src tests

# Build the evaluation benchmark: 10 dev, 40 test and 10 clean-control firms (~30 seconds, ~200 MB)
tieout benchmark --out data/benchmark

# One clean-control firm with no planted bugs, and three large stress-test models
tieout synth --no-bugs --out data/synthetic/clean_control
tieout synth --scale large --models 3 --out data/synthetic/stress

# See a firm in your browser: overview, companies, portfolio, lineage graph, answer key
tieout explore data/synthetic/fake_capital

# Parse spreadsheets and score the parser against the answer keys
tieout parse data/synthetic/fake_capital/models
tieout eval parser --benchmark data/benchmark --split dev

# Diff two versions of a model, review a firm, and score the reviewer
tieout diff "data/synthetic/fake_capital/models/<old>.xlsx" "data/synthetic/fake_capital/models/<new>.xlsx"
tieout review data/synthetic/fake_capital
tieout eval review --benchmark data/benchmark --split dev

# AI review comments (OPENROUTER_KEY in .env; calls go through OpenRouter)
tieout review data/synthetic/fake_capital --ai
tieout eval ai-review --benchmark data/benchmark --split dev --max-firms 3 --injection

# Knowledge graph: build and query in memory, or load into Neo4j (pip install -e ".[graph]", docker compose up -d)
tieout graph query data/synthetic/fake_capital ripple --node 'cell:HBVG:v3:Valuation!C9'
tieout graph load data/synthetic/fake_capital
tieout eval graph --benchmark data/benchmark --split dev
```

To use real public-company numbers instead of the fictional seed universe:

```bash
# First: cp .env.example .env and set SEC_USER_AGENT to your contact email (SEC requires it)
tieout pull edgar          # company financials (XBRL) -> data/raw/edgar/
tieout pull holdings       # latest 13F holdings for the reference fund -> data/raw/13f/
tieout pull prices         # daily prices -> data/raw/prices/
tieout pull macro          # FRED rates and FX -> data/raw/macro/
tieout synth --universe real --out data/synthetic/fake_capital_real
```

Start the databases when you begin work on the graph:

```bash
cp .env.example .env
docker compose up -d       # Neo4j only; add --profile app for Postgres, MinIO and Redis (not used yet)
```

## Repo map

```
configs/            universe and fund settings
data/               raw pulls and generated data (git-ignored; see data/README.md)
docs/               product, architecture, data and evaluation docs
src/tieout/data/    public data pullers
src/tieout/synth/   Fake Capital generator (models, portfolio, documents, bugs, answer key)
src/tieout/explore/ `tieout explore`: one self-contained HTML page per firm
src/tieout/parser/  spreadsheet parser (product code; never reads answer keys)
src/tieout/review/  version diff, rule-based reviewer, AI review comments (product code)
src/tieout/llm/     LLM client and response cache
src/tieout/graph/   knowledge graph: build, query, Neo4j loader (product code)
src/tieout/eval/    scoring harnesses (the only code that reads answer keys, besides explore)
tests/              pytest suite
CLAUDE.md           context for AI coding agents working in this repo
```

## Docs

- [Vision and problem](docs/vision.md)
- [Architecture](docs/architecture.md)
- [Graph schema](docs/graph-schema.md)
- [Data sources](docs/data-sources.md)
- [Synthetic data: Fake Capital](docs/synthetic-data.md)
- [Evaluation](docs/evaluation.md)
- [Explore: the firm viewer](docs/explore.md)
- [Parser](docs/parser.md)
- [Review: diff and rule-based reviewer](docs/review.md)
- [AI review comments](docs/ai-review.md) and [design](docs/ai-review-design.md)
- [Knowledge graph](docs/graph.md)
- [Real-file test (Enron)](docs/real-files.md)
- [Roadmap](docs/roadmap.md)
- [Finance glossary for engineers](docs/glossary.md)
- [Decision records](docs/decisions/)

## Principles

1. Proven tools everywhere except the hard parts: parsing messy files, the graph, the agent.
2. Every claim the agent makes links back to a node in the graph.
3. Synthetic data always ships with an answer key, so every change is measured.
4. Client data is never used for training, and every tenant is isolated.
