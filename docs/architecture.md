# Architecture

```
 Sources            Spreadsheets    Code        Market data      People
                    (Excel, VBA)    (Py, SQL)   (EDGAR, prices)  (memos, email)
                         \             |             |             /
 Ingest                  Ingest and parse: formula parsing, code ASTs,
                         LLM labeling, versioned file storage
                                         |
 Graph                   Knowledge graph (Neo4j): cell level + concept level
                                         |
 Agent              Reviewer      Watcher      Librarian      Assistant
                         \             |             |             /
 People                  Analysts, PMs, traders, risk, ops, compliance, IR
```

## Components

| Layer | Choice | Why |
| --- | --- | --- |
| Core language | Python 3.10+ | Finance libraries, LLM SDKs and quants all use it |
| Frontend (later) | TypeScript, Next.js, React Flow with ELK layout | Best tools for interactive graphs and diff views |
| Parsing | `openpyxl` (formulas), `formulas` (recalculation), `tree-sitter` (code), `sqlglot` (SQL), LibreOffice headless for old `.xls` | Read formulas, not just values; one code path for all files |
| Knowledge graph | Neo4j (+ APOC, Graph Data Science) | Path queries in Cypher, community detection, centrality, vector index |
| App data | Postgres (pgvector image) | Users, file versions, review comments, run logs |
| File storage | MinIO locally, S3 in the cloud | Every version kept, content-addressed, never overwritten |
| API | FastAPI | Typed with Pydantic, async |
| Jobs | Redis + `arq` or RQ | Parse big files off the request path |
| Agent | LLM API with tool use; MCP server | The agent explores the graph through tools; outside agents can use the same tools |

## Key design decisions

1. **Two-level graph.** The cell level gives exact tracing and diffs. The concept level ("Revenue build", "WACC", "Target price") is what people and the agent mostly read. Community detection in Neo4j helps group cells into concepts; an LLM names them.
2. **Git-style versions.** Each upload is stored by content hash. A diff between two versions of a model is the "pull request" the reviewer reads.
3. **Tools, not giant prompts.** The agent calls tools such as `get_upstream(node)`, `get_downstream(node)`, `diff_versions(a, b)`, `search(text)` and `evaluate_change(cell, value)` instead of reading the whole graph.
4. **Graph algorithms are features.** Centrality finds critical assumptions and key-person risk. Path finding answers "where did this number come from?"
5. **Security from day one.** A `tenant_id` on every node and row, audit logs, encrypted storage, no training on client data, and everything runnable in a client's own cloud via Docker.

## Agent tools (planned)

| Tool | Returns |
| --- | --- |
| `get_upstream(node, depth)` | Inputs and sources a node depends on |
| `get_downstream(node, depth)` | Everything affected by a node, across roles |
| `diff_versions(workbook, a, b)` | Changed cells: formula, value and concept |
| `evaluate_change(cell, value)` | Recalculated outputs for a what-if |
| `search(text)` | Semantic and keyword hits across nodes |
| `get_context(node)` | Documents, people and decisions linked to a node |

## Out of scope for now

Kafka, microservices, Kubernetes, fine-tuning (see `decisions/0002`).
