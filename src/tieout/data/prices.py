"""Pull daily close prices for the universe.

Uses yfinance when installed (pip install -e ".[prices]"), otherwise Stooq's CSV
endpoint. Both are unofficial sources: fine for research prototypes, do not
redistribute. Writes data/raw/prices/<TICKER>.csv with columns date, close.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from tieout.config import load_universe, raw_dir
from tieout.data.http import get

STOOQ_URL = "https://stooq.com/q/d/l/?s={symbol}.us&i=d"


def _from_yfinance(ticker: str, start: str) -> list[tuple[str, float]] | None:
    try:
        import yfinance as yf
    except ImportError:
        return None
    frame = yf.download(ticker, start=start, progress=False, auto_adjust=False)
    if frame is None or frame.empty:
        return None
    close = frame["Close"]
    if hasattr(close, "columns"):  # newer yfinance returns a column per ticker
        close = close.iloc[:, 0]
    return [(idx.strftime("%Y-%m-%d"), round(float(v), 4)) for idx, v in close.dropna().items()]


def _from_stooq(ticker: str, start: str) -> list[tuple[str, float]]:
    text = get(STOOQ_URL.format(symbol=ticker.lower())).text
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        if row.get("Date", "") >= start and row.get("Close"):
            rows.append((row["Date"], float(row["Close"])))
    return rows


def pull(root: Path | None = None) -> Path:
    cfg = load_universe(root)
    start = cfg.get("prices", {}).get("start", "2019-01-01")
    out_dir = raw_dir(root) / "prices"
    out_dir.mkdir(parents=True, exist_ok=True)
    for c in cfg["companies"]:
        ticker = c["ticker"]
        rows = _from_yfinance(ticker, start)
        source = "yfinance"
        if not rows:
            rows = _from_stooq(ticker, start)
            source = "stooq"
        with open(out_dir / f"{ticker}.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["date", "close"])
            writer.writerows(rows)
        print(f"prices: {ticker} {len(rows)} days via {source}")
    return out_dir
