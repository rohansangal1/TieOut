# tieout explore

`tieout explore <firm folder>` turns a generated firm into one self-contained HTML page (`<firm>/explore.html`) and opens it. No server, database or internet connection is needed.

```bash
tieout explore data/synthetic/fake_capital
tieout explore data/synthetic/fake_capital_real --no-open   # write only
```

| Tab | What it shows |
| --- | --- |
| Overview | Fund value by quarter, counts, companies (real or fictional) and data notes |
| Companies | Each model version's key numbers, target price vs share price, links into the lineage view |
| Portfolio | Positions and weights, exposure against limits (breaches in red), every trade with its decision and model version |
| Lineage | Pick any node. Left: what feeds it. Right: what it feeds. Click to move; 1 to 4 steps; search box; back button |
| Answer key | Hidden until revealed. Planted bugs (each with a "Show" link) and deliberate mess |

## How lineage direction works

Edges in the graph are oriented by how information flows:

| Relationship | Flow |
| --- | --- |
| `DEPENDS_ON`, `SOURCED_FROM`, `CITES`, `JUSTIFIED_BY`, `ATTACHES`, `PREVIOUS_VERSION` | destination feeds source |
| `RESULTED_IN`, `CHANGES`, `COUNTS_AGAINST` | source feeds destination |
| Others (`AUTHORED_BY`, `PART_OF`, ...) | shown as context in the side panel |

## Links

The page supports shareable links: `explore.html#tab=portfolio`, `#lineage=<node id>`, and `&reveal` to open with the answer key revealed.

## Rules

The page reads `answer_key/` for display only. The parser and agent under test must still never read it.
