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
| Answer accuracy | Q&A answers that match ground truth and cite the right nodes | Question set built from `graph.json` (`tieout eval qa-questions`, `tieout eval qa`, `docs/qa-design.md`) |
| Robustness | Parser runs without crashing on Enron and Fuse files | Crash and timeout counts |

## Benchmark

`tieout benchmark --out data/benchmark` builds three splits from fixed seed ranges, so everyone gets the same benchmark:

| Split | Seeds | Firms | Planted bugs | Use |
| --- | --- | --- | --- | --- |
| dev | 1 to 10 | 10 | 110 (10 per type) | Day-to-day work; inspect freely |
| test | 101 to 140 | 40 | 440 (40 per type) | Score only at checkpoints |
| clean | 201 to 210 | 10 | 0 | False-alarm rate: every flag is wrong |

Why these sizes: one firm holds one bug of each type, which says nothing about a catch rate. About 40 to 50 examples per type gives a catch-rate estimate within roughly ±10 to 12 points (95% interval at an 80% rate). Generating all 60 firms takes about 30 seconds and 200 MB.

`bugs.jsonl` lists every bug with its split, seed and firm folder; `index.json` holds per-split counts.

## Which data scores what

| Tier | Data | Answer key | Scores |
| --- | --- | --- | --- |
| Fully synthetic | Benchmark splits | Complete | Bug recall and precision, edge accuracy, ripple coverage |
| Semi-synthetic | `--universe real` firms | Complete | Same metrics on realistic numbers |
| Stress | `--scale large` models | Complete graph | Parser speed and memory, edge accuracy at scale |
| Real files | Enron and Fuse samples (~1,000), about 50 labelled by hand | Partial | Crash rate; edge accuracy on the labelled set |
| Design partners (later) | 20 to 50 real models reviewed by finance staff | Human labels | Becomes the headline score |

Report each tier separately. Never blend them into one number: the gap between synthetic and real scores is the most important result.

## Rules

- Tools under test never read `answer_key/`. Only the harness does.
- Report results per seed and across at least three seeds.
- Log every agent run and every thumbs-up or thumbs-down from day one; those logs are future training data.
