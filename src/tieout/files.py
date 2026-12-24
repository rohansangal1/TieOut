"""Reading a fund's plain files (CSV, JSON, text), shared by the review and the graph.

Excel's "CSV UTF-8" export starts the file with a byte-order mark. Read as plain UTF-8, that mark
becomes part of the first column's name ("\\ufefftrade_id"), so every reader here uses utf-8-sig,
which accepts files with or without it.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

ENCODING = "utf-8-sig"


def read_text(path: Path) -> str:
    return Path(path).read_text(encoding=ENCODING)


def read_csv(path: Path) -> list[dict[str, str]]:
    """The rows of a CSV file; an empty list if it is missing or empty."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return []
    with open(path, encoding=ENCODING, newline="") as f:
        return list(csv.DictReader(f))


def read_json(path: Path, default: Any = None) -> Any:
    """The parsed file, or `default` if it does not exist."""
    path = Path(path)
    return json.loads(read_text(path)) if path.exists() else default
