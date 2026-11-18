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
- [ ] Load parsed graphs into Neo4j
- [ ] Concept grouping (community detection + LLM naming)

## Phase 2 checklist

- [x] AI review design approved (`docs/ai-review-design.md`)
- [x] Context packs: facts, ripple, what-if impact (`review/context.py`)
- [x] Citation checker (`review/citations.py`)
- [x] LLM client, prompt, cache, `tieout review --ai`
- [x] Injection test and AI review eval (`tieout eval ai-review`)
- [x] Blind rating sheet and scorer (`tieout eval rating-sheet`, `rating-score`)
- [ ] First live dev run (user, needs API key)
- [ ] Blind rating done and results written up in `docs/ai-review.md`

## Open questions

- Who pays at a small fund: the PM, COO or CFO?
- Which review checkpoint will users accept first: upload, save, or before sending?
- Where do small funds keep models today: SharePoint, Google Drive or local disks?
- Which finance rules should the reviewer encode first?
