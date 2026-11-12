# data/

Everything here except this file and the `.gitkeep` placeholders is git-ignored. Regenerate it with the commands below.

| Folder | Contents | How to create |
| --- | --- | --- |
| `raw/edgar/` | One JSON per company: SEC XBRL company facts, plus `fundamentals.json` (the annual figures the generator uses) | `tieout pull edgar` |
| `raw/13f/` | Latest 13F holdings of the reference fund | `tieout pull holdings` |
| `raw/prices/` | Daily prices per ticker (CSV) | `tieout pull prices` |
| `raw/macro/` | FRED series (CSV) | `tieout pull macro` |
| `external/` | Large third-party corpora you download by hand (Enron spreadsheets, Fuse) | See `docs/data-sources.md` |
| `synthetic/<name>/` | A generated Fake Capital firm | `tieout synth --out data/synthetic/<name>` |
| `synthetic/stress/` | Large stress-test workbooks plus gzipped answer-key graphs | `tieout synth --scale large` |
| `benchmark/` | `dev/`, `test/`, `clean/` firm folders, `index.json`, `bugs.jsonl` (every bug with its split and seed) | `tieout benchmark` |

## Layout of a generated firm

```
fake_capital/
  models/          Excel models, several versions per company (some with messy names)
  portfolio/       positions.csv, trades.csv, risk_limits.json, exposure_<quarter>.csv
  documents/       memos/, committee_notes/, investor_letters/
  comms/           emails.jsonl
  answer_key/      graph.json, bugs.json, mess.json, manifest.json
  explore.html     interactive view (after `tieout explore <firm>`)
```

`answer_key/` is the ground truth. Tools under test must never read it; only the evaluation harness does.

## Licensing notes

- SEC EDGAR and FRED data are public.
- `yfinance` uses Yahoo's unofficial endpoints. Fine for research prototypes; do not redistribute.
- The Enron corpus contains real people's emails. Use it to test parsers; keep names out of demos.
