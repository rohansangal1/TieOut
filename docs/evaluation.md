# Evaluation

Because we generate Fake Capital, we know the true graph and every planted bug. That makes the parser and the agent measurable on every change.

| Metric | Definition | Compared against |
| --- | --- | --- |
| Edge recall | Share of true `DEPENDS_ON` edges the parser recovers | `graph.json` |
| Edge precision | Share of parser edges that are true | `graph.json` |
| Concept agreement | Overlap between inferred concepts and labelled blocks | `graph.json` concept ranges |
| Bug recall | Planted bugs the reviewer flags (matched by file, cell and type) | `bugs.json` |
| Review precision | Flags that match a real bug; mess items flagged count against it | `bugs.json`, `mess.json` |
| Ripple coverage | Affected downstream nodes (documents, positions, people) correctly alerted | `graph.json` |
| Answer accuracy | Q&A answers that match ground truth and cite the right nodes | Question set built from `graph.json` |
| Robustness | Parser runs without crashing on Enron and Fuse files | Crash and timeout counts |

## Rules

- Tools under test never read `answer_key/`. Only the harness does.
- Report results per seed and across at least three seeds.
- Log every agent run and every thumbs-up or thumbs-down from day one; those logs are future training data.
