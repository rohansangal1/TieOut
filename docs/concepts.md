# Concept grouping

A concept is a named block of cells, the way a person reads a model: "Revenue build", "Terminal
value", "Equity bridge". The knowledge graph links every cell to one concept (Cell `PART_OF`
Concept `IN_SHEET` Sheet), so the agent and people can talk about blocks instead of addresses.

Code: `src/tieout/graph/concepts.py`. Scorer: `src/tieout/eval/concept_eval.py`.

```bash
tieout eval concepts --benchmark data/benchmark --split dev
tieout eval concepts --stress data/synthetic/stress
tieout eval concepts --firm data/synthetic/fake_capital --ai      # LLM names; needs .[ai] and a key
```

## How it works

1. **Rows first.** In a finance model a row is one line item across periods, so cells are grouped by row.
2. **Layout.** Each sheet is cut into sections at blank rows and title rows (text only, left of where
   the numbers start, such as "Forecast assumptions").
3. **Formula links.** Inside a section, rows are split where links between them are weakest. This is
   community detection (it maximizes modularity, the same measure Louvain uses) with one constraint:
   a group must be a run of adjacent rows. Under that constraint the best split is found exactly by a
   short dynamic program, with no library and no random seed.
   - A row's links to itself ("last year times growth") are ignored: they say nothing about blocks.
   - Rows with no links to other rows in the section (a list of 40 product volumes) join the group
     above instead of each becoming its own group, which plain modularity would do.
4. **Names** come from the file: the section title if the section stays whole, otherwise the label of
   the group's output row (the row the rest of the model reads most). `--ai` asks the LLM for better
   names. Only labels and titles are sent, never values; any failure keeps the file names.

Decisions (2026-11-18): no new dependency (networkx and Neo4j GDS were the alternatives); names from
labels, LLM naming optional.

## Results (dev split, 10 firms, 400 model versions; stress: 2 large models)

| Measure | Dev | Stress |
| --- | --- | --- |
| Pairs of cells grouped as the key groups them: precision / recall | 99.1% / 97.8% | 100.0% / 99.9% |
| Key concepts recovered exactly | 63.9% (of 4,400) | 79.2% (of 384) |
| Recovered nearly (overlap at least 0.8) | 73.0% | 79.7% |
| Names sharing a word with the key's name | 81.6% | 80.2% |

## Read these results with care

- **Pair scores flatter.** Big blocks (forecast rows, segment lists) hold most cell pairs and come out
  right; "recovered exactly" is the honest number.
- **What it gets wrong:** the one-column Valuation stack (terminal value, equity bridge, target price)
  is a chain of formulas with no layout break, and the split falls in the wrong places. The key also
  puts "Sum of PV" with Discounting across a blank row, a judgment layout cannot recover.
- **Names are rough.** "NOPAT" for "Operating profit" is a reasonable name the word check counts as a
  miss; "Terminal value share of EV (check)" for "Checks" counts as a hit. Read the examples.
- **One layout.** Every synthetic model shares one layout, so these numbers say the method works on
  this layout. The method was designed before scoring and not tuned to the key; real files have no
  concept labels at all, so the next real test is a person judging groups on Enron files.
