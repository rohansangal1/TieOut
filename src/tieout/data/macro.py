"""Pull macro series from FRED as CSV (no API key needed).

Writes data/raw/macro/<SERIES>.csv with columns date, value (missing days dropped).
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from tieout.config import load_universe, raw_dir
from tieout.data.http import get

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"


def parse_fred_csv(text: str) -> list[tuple[str, float]]:
    reader = csv.reader(io.StringIO(text))
    next(reader, None)  # header: observation_date (or DATE), <SERIES>
    rows = []
    for row in reader:
        if len(row) < 2 or row[1] in ("", "."):
            continue
        rows.append((row[0], float(row[1])))
    return rows


def pull(root: Path | None = None) -> Path:
    cfg = load_universe(root)
    out_dir = raw_dir(root) / "macro"
    out_dir.mkdir(parents=True, exist_ok=True)
    for series, label in cfg["macro"]["fred_series"].items():
        rows = parse_fred_csv(get(FRED_CSV.format(series=series)).text)
        with open(out_dir / f"{series}.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["date", "value"])
            writer.writerows(rows)
        print(f"macro: {series} ({label}) {len(rows)} observations")
    return out_dir
