# Knowledge graph

`tieout graph` builds the firm's knowledge graph from its own files (`docs/graph-schema.md`), answers
the product queries, and loads the graph into Neo4j. It is product code and never reads the
answer key.

Example node ids below are for the default `fake_capital` firm (seed 7), where the short-SUM bug is
in HBVG v3. Other seeds put bugs elsewhere; `tieout review <firm>` lists them.

```bash
tieout graph build data/synthetic/fake_capital                  # writes data/graphs/fake_capital.json
tieout graph query data/synthetic/fake_capital unapproved-trades
tieout graph query data/synthetic/fake_capital why-held --ticker QNTC   # add --quarter 2025Q3 for an earlier one
tieout graph query data/synthetic/fake_capital ripple  --node 'cell:HBVG:v3:Valuation!C9'
tieout graph query data/synthetic/fake_capital lineage --node 'cell:HBVG:v3:Valuation!C16'
tieout eval graph --benchmark data/benchmark --split dev        # score against graph.json

pip install -e ".[graph]" && docker compose up -d                # starts Neo4j only; wait ~1 minute, then:
tieout graph load data/synthetic/fake_capital
tieout graph query data/synthetic/fake_capital ripple --node 'cell:HBVG:v3:Valuation!C9' --neo4j
TIEOUT_NEO4J_TEST=1 pytest tests/test_graph.py                   # Cypher answers = in-memory answers
```

Queries run in memory by default (Python, `graph/query.py`), so they work without Docker. `lineage`,
`ripple` and `unapproved-trades` also exist in Cypher (`graph/neo4j_store.py`) for the database; an opt-in
test checks that both give the same answers. `why-held` runs in memory only.

## What is built, and how

| Layer | Nodes and relationships | How | Confidence |
| --- | --- | --- | --- |
| Models | Company, Workbook, WorkbookVersion, Sheet, Cell, ExternalRef; MODELS, VERSION_OF, PREVIOUS_VERSION, IN_VERSION, DEPENDS_ON | The parser | Exact (parser scored at 100%) |
| Portfolio | Trade, Decision, Position, RiskLimit, Person; RESULTED_IN, JUSTIFIED_BY, EXECUTED_BY, CHANGES, IN_COMPANY, COUNTS_AGAINST | `portfolio/` files | Exact where the files record it. JUSTIFIED_BY uses the trade's `model_version` column, which real blotters rarely have |
| Documents, emails | Document, Email; ABOUT, AUTHORED_BY, SENT_TO, ATTACHES, CITES | Text and table parsing | Inferred; scored below |
| Concepts | Concept; PART_OF, Concept IN_SHEET Sheet | `graph/concepts.py`: layout and formula links (`docs/concepts.md`) | Inferred; scored by `tieout eval concepts` (dev: 64% of concepts exact) |
| Not yet | DataSource, Firm; SOURCED_FROM, MADE_BY | | Cells also keep IN_SHEET to their sheet so queries need not go through concepts |

**How CITES works.** For each dollar amount and percentage in a document line or email, find a cell
in the model version the text refers to (the memo's stated model, the email's attachment, or the latest
version at or before the text's quarter) that shows the same number at the written precision. The match
also has to *mean* the same thing: the words just before the number, or its table column header, must
share a word with the cell's row label. Without that check, "bought at an average $47.77" was
linked to the model's share-price input just because the values were equal. A dollar amount that no
cell of that version shows is looked up in earlier versions, so a letter quoting a stale target is
linked to the version it came from. Cells on hidden sheets are skipped.

**People.** Email accounts are often shortened names ("priya_nataraj" for Priya Natarajan). Two people
are merged only when one id is a prefix of the other, both are at least 8 characters, and the first
names match.

**Starting Neo4j.** `docker compose up -d` returns as soon as the container starts, but the database
needs about a minute longer, more on the first start while it downloads its APOC and Graph Data Science
plugins. `tieout graph load` waits up to 2 minutes. If it still cannot connect, check the database's
log with `docker compose logs neo4j --tail 30`. Neo4j keeps the password it was first started with (in
`.volumes/neo4j`). If you later change `NEO4J_PASSWORD` in `.env`, run `docker compose down` and remove
`.volumes/neo4j` before starting again.

Every node carries `tenant_id`. In Neo4j every node also has the label `:Node` and a unique
`uid` = `<tenant>|<id>` (a uniqueness constraint, which Neo4j Community supports). Loading a tenant
replaces its previous graph.

## Scores (dev split, 10 firms)

| | Truth | Product | Recall | Precision |
| --- | --- | --- | --- | --- |
| All model and portfolio relationships | | | 100% | 100% |
| CITES | 2,577 | 3,193 | 98.0% | 79.1% |
| ABOUT | 281 | 578 | 100% | 48.6% |
| AUTHORED_BY | 1,353 | 913 | 67.5% | 100% |
| Person | 100 | 80 | 80% | 100% |

## Read these scores with care

- **Precision against the answer key understates the product.** Looking at the extras on seed 4: they
  fall into three patterns, and all are true links the answer key does not record. Emails quoting the
  previous target ("now $73.29, was $72.81") are linked to the previous version. Memos quoting the
  current share price are linked to the share-price input. Decisions are linked to their target price
  as well as their upside. ABOUT is low because the answer key links only memos to companies; the
  product also links committee notes and letters to the companies they discuss.
- **The CITES misses are bugs, not parsing failures.** On seed 4 all 5 misses are numbers a planted
  bug makes unmatchable: a memo quoting a wrong upside, and an upside that cannot be computed
  because its share-price link is broken. The answer key links them because it knows what the text
  *meant* to quote.
- **AUTHORED_BY and Person recall** are missing because the files do not say who wrote committee
  notes or model versions. File names carry initials ("(so edits)"), but mapping those to people
  needs a staff list.
- **Synthetic documents are regular.** Real memos are messier: numbers in prose with no nearby label,
  "~$52", "52 dollars", tables pasted as images. Expect CITES to drop on real files. The Enron test
  is the next check.
- **Checked against a running Neo4j (2026-11-17).** `TIEOUT_NEO4J_TEST=1 pytest tests/test_graph.py`
  loads a generated firm (about 5,000 nodes) and confirms the Cypher queries give the same answers
  as the in-memory ones. Run it again after changing the loader or the queries.
