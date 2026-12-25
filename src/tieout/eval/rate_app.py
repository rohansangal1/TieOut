"""`tieout rate`: a page on this computer for the jobs only a person can do.

1. Blind rating: rule message against AI comment (rating_sheet.csv, from `tieout eval rating-sheet`).
2. Labelling findings on real spreadsheets as real problems or false alarms (the
   *_findings_to_label.csv file from `tieout eval realfiles`).
3. Rating answers to questions (qa_sheet.csv, from `tieout eval qa-rating-sheet`).

Every click is saved into the CSV at once, so the scoring commands and Excel keep working on the same
files, and the page can be closed and reopened at any time.

- It never opens rating_key.json or qa_key.json, so the ratings stay blind.
- Cells of real spreadsheets are read when a finding is shown and sent only to the page. They are never
  written to disk or printed: those files can hold personal data.
- It listens on 127.0.0.1 only, and every request needs the random token in the page's address, so
  other computers and other web pages cannot read it.
"""

from __future__ import annotations

import csv
import json
import os
import re
import secrets
import threading
from collections import Counter, defaultdict
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from openpyxl.utils.cell import column_index_from_string, get_column_letter

from tieout.eval.qa_rating import QA_CRITERIA, USABLE
from tieout.eval.rating import CRITERIA
from tieout.eval.stats import wilson

PAGE = Path(__file__).with_name("rate.html")
PREFERRED, LABEL, NOTES = "preferred (A/B/tie)", "real_problem (y/n)", "notes"
MAX_NOTE = 2000
MAX_BODY = 20_000
AROUND_ROWS, AROUND_COLS = 6, 4  # cells shown on each side of the flagged one
ALLOWED: dict[str, dict[str, tuple[str, ...] | None]] = {  # None = free text
    "rating": {
        **{f"{side}_{c}": ("", "1", "2", "3", "4", "5") for side in "AB" for c in CRITERIA},
        PREFERRED: ("", "A", "B", "tie"),
        NOTES: None,
    },
    "answers": {
        **{c: ("", "1", "2", "3", "4", "5") for c in QA_CRITERIA},
        USABLE: ("", "y", "n"),
        NOTES: None,
    },
    "labels": {LABEL: ("", "y", "n", "unsure"), NOTES: None},
}


class Sheet:
    """One CSV being filled in. Read again before every save, so edits made elsewhere are kept."""

    def __init__(self, path: Path, kind: str):
        self.path, self.kind = Path(path), kind
        self.lock = threading.Lock()

    def read(self) -> tuple[list[str], list[dict[str, str]]]:
        with open(self.path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        return list(reader.fieldnames or []), rows

    def row_id(self, row: dict) -> str:
        return row["item"] if self.kind != "labels" else "|".join((row["file"], row["cell"], row["rule"]))

    def save(self, row_id: str, values: dict[str, str]) -> None:
        for column, v in values.items():
            choices = ALLOWED[self.kind].get(column, ())
            if not isinstance(v, str) or (choices is not None and v not in choices) or len(v) > MAX_NOTE:
                raise ValueError(f"not allowed: {column}")
        with self.lock:
            header, rows = self.read()
            hits = [r for r in rows if self.row_id(r) == row_id]
            if len(hits) != 1 or not set(values) <= set(header):
                raise ValueError("no such item in the sheet")
            hits[0].update(values)
            tmp = self.path.with_name(self.path.name + ".saving")
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, header)
                w.writeheader()
                w.writerows(rows)
            os.replace(tmp, self.path)  # all or nothing: a crash cannot leave half a file


# ---------------- the cells around a finding ----------------


@lru_cache(maxsize=4)
def _parsed(path: Path) -> dict:
    from tieout.parser.workbook import parse_workbook

    return parse_workbook(path)


def _show(c: dict) -> str:
    from tieout.review.diff import cell_value

    v = c["text"] if "text" in c else cell_value(c)
    if v is None:
        return c.get("status", "")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)[:80]
    v = v or 0  # not "-0"
    if "%" in (c.get("format") or ""):
        return f"{v:.2%}"
    return f"{v:,.0f}" if abs(v) >= 1000 or float(v).is_integer() else f"{v:,.4g}"


def context(path: Path, cell: str, rule: str) -> dict[str, Any]:
    """What a person needs to judge one finding: the rule's message, its evidence and the nearby cells."""
    from tieout.review import rules

    p = _parsed(path)
    if p.get("error"):
        return {"error": p["error"]}
    checks = {
        "inconsistent_row_formula": rules.inconsistent_row_formulas,
        "short_sum_range": rules.short_sum_ranges,
        "percent_outlier": rules.percent_outliers,
        "external_link": lambda x: rules.external_links(x, {x["file"]}),
    }
    found = next((f for f in checks[rule](p) if f.cell == cell), None) if rule in checks else None
    sheet, addr = cell.rsplit("!", 1)
    m = re.fullmatch(r"([A-Z]+)(\d+)", addr)
    if not m:
        return {"error": f"cannot read the address {addr}"}
    col, row = column_index_from_string(m.group(1)), int(m.group(2))
    cells = p["cells"]

    cols = list(range(max(1, col - AROUND_COLS), col + AROUND_COLS + 1))
    rows = list(range(max(1, row - AROUND_ROWS), row + AROUND_ROWS + 1))
    # the row labels and the column header, when they are outside that window
    used = {column_index_from_string(re.match(r"[A-Z]+", c["addr"])[0]) for c in cells.values() if c["sheet"] == sheet}
    labels = [c for c in sorted(used) if c < cols[0] and any("text" in cells.get(_cid(sheet, c, r), {}) for r in rows)][
        :2
    ]
    header = next((r for r in range(rows[0] - 1, 0, -1) if "text" in cells.get(_cid(sheet, col, r), {})), None)
    cols = labels + cols
    rows = ([header] if header else []) + rows

    ev = found.evidence if found else {}
    related = {ev["excluded"]} if "excluded" in ev else set()
    if rule == "inconsistent_row_formula":
        related = {_cid(sheet, col - 1, row), _cid(sheet, col + 1, row)}
    grid = []
    for r in rows:
        line = []
        for c in cols:
            cid = _cid(sheet, c, r)
            x = cells.get(cid)
            mark = "target" if cid == cell else "related" if cid in related else ""
            line.append({"v": _show(x) if x else "", "f": (x or {}).get("formula", "")[:300], "mark": mark})
        grid.append(line)
    return {
        "message": found.message
        if found
        else "The rules no longer report this finding (they changed since the sample).",
        "label": cells.get(cell, {}).get("label"),
        "formulas": [
            {"where": w, "formula": f[:600]}
            for w, f in (
                ("cell to the left", ev.get("left")),
                (f"{addr} (flagged)", cells.get(cell, {}).get("formula")),
                ("cell to the right", ev.get("right")),
            )
            if f
        ],
        "columns": [get_column_letter(c) for c in cols],
        "rows": rows,
        "grid": grid,
    }


def _cid(sheet: str, col: int, row: int) -> str:
    return f"{sheet}!{get_column_letter(col)}{row}" if col > 0 else ""


# ---------------- server ----------------


class App:
    def __init__(self, rating: Path | None, labels: Path | None, files: Path, answers: Path | None = None):
        paths = (("answers", answers), ("rating", rating), ("labels", labels))
        self.sheets = {kind: Sheet(path, kind) for kind, path in paths if path is not None}
        self.files = Path(files)
        self.token = secrets.token_urlsafe(24)

    def items(self) -> dict[str, list[dict]]:
        return {k: [{"id": s.row_id(r), **r} for r in s.read()[1]] for k, s in self.sheets.items()}

    def context(self, row_id: str) -> dict:
        row = next((r for r in self.sheets["labels"].read()[1] if self.sheets["labels"].row_id(r) == row_id), None)
        if row is None:
            raise ValueError("no such item in the sheet")
        path = self.files / Path(row["file"]).name  # only ever a file directly inside the folder
        if not path.is_file():
            return {"error": f"{path.name} is not in {self.files}"}
        return {**context(path, row["cell"], row["rule"]), "path": str(path)}


def make_server(app: App, port: int = 0) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass  # nothing about the files goes to the terminal

        def _send(self, status: int, body: Any, kind: str = "application/json") -> None:
            data = body.encode() if isinstance(body, str) else json.dumps(body, default=str).encode()
            self.send_response(status)
            for k, v in {
                "Content-Type": f"{kind}; charset=utf-8",
                "Content-Length": str(len(data)),
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
            }.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _handle(self, method: str) -> None:
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            port = self.server.server_address[1]
            token = self.headers.get("X-Token") or query.get("t", [""])[0]
            # the Host check stops another web page from reaching this server under its own name
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or not (
                secrets.compare_digest(token.encode(), app.token.encode())
            ):
                return self._send(403, {"error": "open the address printed by `tieout rate`"})
            try:
                if (method, url.path) == ("GET", "/"):
                    return self._send(200, PAGE.read_text(encoding="utf-8"), "text/html")
                if (method, url.path) == ("GET", "/items"):
                    return self._send(200, app.items())
                if (method, url.path) == ("GET", "/context"):
                    return self._send(200, app.context(query.get("id", [""])[0]))
                if (method, url.path) == ("POST", "/save"):
                    size = int(self.headers.get("Content-Length") or 0)
                    if not 0 < size <= MAX_BODY:
                        raise ValueError("request too large")
                    body = json.loads(self.rfile.read(size))
                    app.sheets[body["sheet"]].save(body["id"], body["values"])
                    return self._send(200, {"ok": True})
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                return self._send(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - show the kind of error only; a message could quote a file
                return self._send(500, {"error": type(exc).__name__})
            return self._send(404, {"error": "not found"})

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


# ---------------- scoring the labels ----------------


def score_labels(path: Path) -> dict[str, Any]:
    """Share of findings a person called real problems, per rule. "unsure" is counted but not scored."""
    _, rows = Sheet(path, "labels").read()
    by_rule: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        answer = {"yes": "y", "no": "n"}.get(r[LABEL].strip().lower(), r[LABEL].strip().lower())
        by_rule[r["rule"]][answer if answer in ("y", "n", "unsure") else "todo"] += 1

    def line(c: Counter) -> dict:
        n = c["y"] + c["n"]
        return {
            "real": c["y"],
            "false_alarm": c["n"],
            "unsure": c["unsure"],
            "not_labelled": c["todo"],
            "precision": round(c["y"] / n, 4) if n else None,
            "precision_95ci": wilson(c["y"], n),
        }

    return {
        "all": line(sum(by_rule.values(), Counter())),
        "per_rule": {k: line(c) for k, c in sorted(by_rule.items())},
        "caveat": "One person's judgement on old Enron files; precision only, says nothing about missed errors.",
    }


def has_answers(path: Path) -> bool:
    """Has anyone started filling in this sheet? Used so a re-run never overwrites a person's work."""
    if not Path(path).exists():
        return False
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    columns = {c for allowed in ALLOWED.values() for c in allowed}
    return any((r.get(c) or "").strip() for r in rows for c in columns)
