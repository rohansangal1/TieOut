"""Real-file test: run the parser and the single-file rules over real spreadsheets (e.g. Enron).

There is no answer key for real files, so this measures what can be measured without one:

- Robustness: how many files open, crash, or time out, and why (error types only).
- Coverage: how many formulas the evaluator can compute, and which functions it cannot (add-in
  functions, which no evaluator can compute from the file, are counted apart from ones not implemented).
- Accuracy: our recalculated values compared with the values the spreadsheet program saved in the
  file (openpyxl `data_only=True`). This is an independent check: a different engine computed them.
- Speed: seconds per file and cells per second, including the slowest files.
- Rule behaviour: how often each single-file rule fires per 1,000 formulas, plus a random sample of
  findings (file and cell only) for a person to open and label as real problem or false alarm.

Privacy: real files can contain personal data (the original Enron set included Social Security
numbers). This harness never prints or stores cell values, text, labels or formulas. Reports hold
counts, error types, function names, file names and cell addresses only (CLAUDE.md rule 9).

Each file runs in a worker process with a time limit, so one huge or malformed file cannot stop the run.
"""

from __future__ import annotations

import json
import math
import multiprocessing as mp
import random
import re
import shutil
import signal
import subprocess
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from tieout.eval.stats import wilson

FUNC = re.compile(r"\b([A-Z][A-Z0-9_.]*)\s*\(")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def _functions(formula: str) -> set[str]:
    """Function names in a formula. Quoted sheet names ('Jan (2)'!A1) and text are removed first, so
    they are never mistaken for functions and never reach the report."""
    return set(FUNC.findall(_QUOTED.sub("", formula).upper()))


SINGLE_FILE_RULES = ("inconsistent_row_formula", "short_sum_range", "percent_outlier", "external_link")
REL_TOL, ABS_TOL = 1e-6, 1e-6


class _Timeout(BaseException):  # BaseException: the parser's own `except Exception` must not swallow it
    pass


def _alarm(signum, frame):  # noqa: ARG001
    raise _Timeout()


def _status_kind(status: str) -> str:
    """'unsupported: function DAYS360' -> 'unsupported function DAYS360'; keeps no cell content."""
    m = re.match(r"unsupported: function ([A-Z0-9_.]+)", status)
    if m:
        return f"unsupported function {m.group(1)}"
    m = re.match(r"add-in: ([A-Z0-9_.]+)", status)
    if m:
        return f"add-in function {m.group(1)}"
    if status.startswith("unsupported: unexpected token"):
        return "unsupported syntax: " + status.split(":", 1)[1].strip()[:30]
    if status.startswith("unsupported"):
        return "unsupported: " + re.sub(r"\s*\(.*", "", status.split(":", 1)[1].strip())[:30]
    if status.startswith("blocked") and status.endswith("(add-in)"):
        return "blocked by an add-in value"
    if status.startswith("blocked"):
        return "blocked by an uncomputed input"
    if "external link" in status:
        return "external link (value lives in another file)"
    if status.startswith("error:"):
        return "Excel error " + status.split(":", 1)[1].strip()[:20]
    return status[:40]


def _same(a: Any, b: Any) -> bool | None:
    """True/False for comparable values, None when the saved value can't be compared."""
    if b is None:
        return None
    if isinstance(b, (datetime, date)):  # a date saved in a date-formatted cell: compare its serial number
        from tieout.parser.workbook import _excel_serial

        b = _excel_serial(b)
    if isinstance(a, bool) or isinstance(b, bool):
        # converted files often store TRUE/FALSE as 1/0: treat a logical and its number as the same
        return isinstance(a, (bool, int, float)) and isinstance(b, (bool, int, float)) and float(a) == float(b)
    if isinstance(b, (int, float)):
        if isinstance(a, bool) or not isinstance(a, (int, float)):
            return False
        if isinstance(a, float) and (math.isnan(a) or math.isinf(a)):
            return False
        return math.isclose(float(a), float(b), rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if isinstance(b, str):
        if b.startswith("#"):  # saved Excel error such as #DIV/0!
            return None
        return isinstance(a, str) and a == b
    return None


def check_file(path: str, timeout: int = 60) -> dict[str, Any]:
    """Parse one file, compare with saved values, run single-file rules. Counts only, no content."""
    from openpyxl import load_workbook

    from tieout.parser.workbook import parse_workbook
    from tieout.review import rules

    out: dict[str, Any] = {"file": Path(path).name, "bytes": Path(path).stat().st_size}
    started = time.perf_counter()
    signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(timeout)
    try:
        p = parse_workbook(Path(path))
        if p.get("error"):
            out["outcome"] = "could not open"
            out["error"] = re.sub(r"\(.*", "", p["error"])[:80]
            return out
        st = p["stats"]
        out.update({k: st[k] for k in ("sheets", "cells", "formulas", "values_computed", "external_links")})
        out["parse_seconds"] = round(time.perf_counter() - started, 3)
        statuses: Counter = Counter()
        funcs: Counter = Counter()
        blocks: Counter = Counter()  # data tables and array formulas: cells, and how many computed
        for c in p["cells"].values():
            f = c.get("formula")
            if not f:
                continue
            for name in _functions(f):
                funcs[name] += 1
            kind = "data_table" if "TABLE" in _functions(f) else "array_formula" if "array" in c else None
            if kind:
                blocks[f"{kind}_cells"] += 1
                blocks[f"{kind}_computed"] += c.get("status") == "ok"
            if c.get("status") != "ok":
                statuses[_status_kind(c.get("status", "no status"))] += 1
        out["formula_status"] = dict(statuses)
        out["functions"] = dict(funcs)
        out["blocks"] = dict(blocks)

        # accuracy: compare computed values with the values saved in the file
        saved = load_workbook(Path(path), data_only=True, read_only=True)
        agree = disagree = not_comparable = dates = 0
        mismatch_funcs: Counter = Counter()
        compared_funcs: Counter = Counter()
        cells = p["cells"]
        for ws in saved.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    coord = getattr(cell, "coordinate", None)
                    if coord is None:
                        continue
                    c = cells.get(f"{ws.title}!{coord}")
                    if not c or "formula" not in c or c.get("status") != "ok":
                        continue
                    same = _same(c.get("computed"), cell.value)
                    if same is None:
                        not_comparable += 1
                        continue
                    compared_funcs.update(_functions(c["formula"]))
                    dates += isinstance(cell.value, (datetime, date))
                    if same:
                        agree += 1
                    else:
                        disagree += 1
                        for name in _functions(c["formula"]) or {"(arithmetic only)"}:
                            mismatch_funcs[name] += 1
        saved.close()
        out.update({"agree": agree, "disagree": disagree, "not_comparable": not_comparable, "dates_compared": dates})
        out["mismatch_functions"] = dict(mismatch_funcs)
        out["compared_functions"] = dict(compared_funcs)

        # single-file rules: where they fire (sheet and cell only)
        names = {p["file"]}
        found = (
            rules.inconsistent_row_formulas(p)
            + rules.short_sum_ranges(p)
            + rules.percent_outliers(p)
            + rules.external_links(p, names)
        )
        out["findings"] = [{"rule": f.rule, "cell": f.cell} for f in found]
        out["outcome"] = "ok"
    except _Timeout:
        out["outcome"] = "timeout"
    except MemoryError:
        out["outcome"] = "crash"
        out["error"] = "MemoryError"
    except Exception as exc:  # a real-file test is for finding these
        out["outcome"] = "crash"
        out["error"] = type(exc).__name__
    finally:
        signal.alarm(0)
        out["seconds"] = round(time.perf_counter() - started, 3)
    return out


def _worker(args: tuple[str, int]) -> dict[str, Any]:
    return check_file(*args)


def summarize(rows: list[dict], sample_findings: int = 50, seed: int = 0) -> dict[str, Any]:
    n = len(rows)
    outcomes = Counter(r["outcome"] for r in rows)
    ok = [r for r in rows if r["outcome"] == "ok"]
    errors = Counter(f"{r['outcome']}: {r.get('error', '')}".strip(": ") for r in rows if r["outcome"] != "ok")
    formulas = sum(r["formulas"] for r in ok)
    computed = sum(r["values_computed"] for r in ok)
    status: Counter = Counter()
    funcs: Counter = Counter()
    mism: Counter = Counter()
    comp: Counter = Counter()
    for r in ok:
        comp.update(r.get("compared_functions", {}))
        status.update(r["formula_status"])
        funcs.update(r["functions"])
        mism.update(r["mismatch_functions"])
    agree, disagree = sum(r["agree"] for r in ok), sum(r["disagree"] for r in ok)
    secs = sorted(r["seconds"] for r in rows)
    cells = sum(r["cells"] for r in ok)
    parse_secs = sum(r["parse_seconds"] for r in ok)
    by_rule: Counter = Counter(f["rule"] for r in ok for f in r["findings"])
    files_with: Counter = Counter(rule for r in ok for rule in {f["rule"] for f in r["findings"]})
    all_findings = [{"file": r["file"], **f} for r in ok for f in r["findings"]]
    rng = random.Random(seed)
    sample = rng.sample(all_findings, min(sample_findings, len(all_findings)))
    unsupported = Counter({k: v for k, v in status.items() if k.startswith("unsupported function")})
    add_ins = Counter({k: v for k, v in status.items() if k.startswith("add-in function")})
    return {
        "files": n,
        "outcomes": dict(outcomes),
        "open_rate": round(outcomes["ok"] / n, 4) if n else None,
        "open_rate_95ci": wilson(outcomes["ok"], n),
        "errors": dict(errors.most_common(10)),
        "cells": cells,
        "formulas": formulas,
        "formulas_computed": round(computed / formulas, 4) if formulas else None,
        "not_computed_reasons": dict(status.most_common(15)),
        "unsupported_functions": dict(unsupported.most_common(20)),
        # add-in functions (Bloomberg, Hyperion...) can never be computed from the file: kept apart from
        # functions we have not implemented, with the formulas that wait for them
        "add_in_functions": dict(add_ins.most_common(20)),
        "add_in_formulas": sum(add_ins.values()) + status["blocked by an add-in value"],
        # data tables (TABLE, what-if tables) and array formulas ({=...}): cells, and how many computed
        "data_tables_and_arrays": dict(sum((Counter(r.get("blocks", {})) for r in ok), Counter())),
        "files_with_formulas": sum(1 for r in ok if r["formulas"]),
        "files_fully_computed": sum(1 for r in ok if r["formulas"] and r["values_computed"] == r["formulas"]),
        "agreement_with_saved_values": round(agree / (agree + disagree), 4) if agree + disagree else None,
        "compared": agree + disagree,
        "mismatches": disagree,
        "dates_compared": sum(r.get("dates_compared", 0) for r in ok),  # saved as dates, compared as serials
        "mismatch_functions": dict(mism.most_common(10)),
        "agreement_by_function": {
            name: {"compared": n, "agree": n - mism[name], "rate": round((n - mism[name]) / n, 4)}
            for name, n in comp.most_common(40)
        },
        "most_used_functions": dict(funcs.most_common(15)),
        "seconds_median": secs[len(secs) // 2] if secs else None,
        "seconds_p95": secs[int(len(secs) * 0.95)] if secs else None,
        "seconds_max": secs[-1] if secs else None,
        "cells_per_second": round(cells / parse_secs) if parse_secs else None,
        "slowest_files": [
            {"file": r["file"], "seconds": r["seconds"], "cells": r.get("cells")}
            for r in sorted(rows, key=lambda r: -r["seconds"])[:5]
        ],
        "rule_findings": dict(by_rule),
        "rule_findings_per_1000_formulas": {k: round(v * 1000 / formulas, 2) for k, v in by_rule.items()}
        if formulas
        else {},
        "files_with_findings": dict(files_with),
        "findings_to_label": sample,
    }


def run(
    folder: Path,
    sample: int | None = None,
    seed: int = 0,
    timeout: int = 60,
    workers: int | None = None,
    report: Path | None = None,
    progress: bool = True,
) -> dict[str, Any]:
    files = sorted(str(p) for p in Path(folder).rglob("*") if p.suffix.lower() in (".xlsx", ".xlsm"))
    if not files:
        raise SystemExit(f"no .xlsx files under {folder}; convert .xls first (tieout convert-xls)")
    if sample and sample < len(files):
        files = sorted(random.Random(seed).sample(files, sample))
    workers = workers or max(1, min(4, (mp.cpu_count() or 2) - 1))
    started = time.perf_counter()
    rows: list[dict] = []
    # maxtasksperchild: a fresh process every few files, so memory from huge workbooks is returned
    with mp.get_context("spawn").Pool(workers, maxtasksperchild=20) as pool:
        for i, row in enumerate(pool.imap_unordered(_worker, [(f, timeout) for f in files]), 1):
            rows.append(row)
            if progress and (i % 25 == 0 or i == len(files)):
                print(f"  {i}/{len(files)} files", flush=True)
    summary = summarize(rows, seed=seed)
    summary["files_found"] = len(files)
    if len(rows) != len(files):
        summary["incomplete"] = f"only {len(rows)} of {len(files)} files were processed; do not use these numbers"
    summary["folder"] = str(folder)
    summary["timeout_seconds"] = timeout
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"summary": summary, "files": rows}, indent=1, default=str))
        from tieout.eval.rate_app import has_answers

        label = report.with_name(report.stem + "_findings_to_label.csv")
        if has_answers(label):  # never overwrite a person's labels
            label = label.with_name(label.stem + "_new.csv")
        with open(label, "w", encoding="utf-8") as fh:
            fh.write("file,cell,rule,real_problem (y/n),notes\n")
            for f in summary["findings_to_label"]:
                fh.write(f'"{f["file"]}","{f["cell"]}",{f["rule"]},,\n')
        summary["label_sheet"] = str(label)
    return summary


# ---------------- .xls conversion ----------------

SOFFICE_CANDIDATES = (
    "soffice",
    "libreoffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
)


def find_soffice() -> str | None:
    for c in SOFFICE_CANDIDATES:
        found = shutil.which(c) or (c if Path(c).exists() else None)
        if found:
            return found
    return None


def convert_xls(src: Path, dst: Path, batch: int = 50, limit: int | None = None) -> dict[str, int]:
    """Convert .xls files under `src` to .xlsx in `dst` with LibreOffice; skips files already converted.

    Old .xls files (Excel 97-2003) can't be read by openpyxl. LibreOffice recalculates on load and
    saves formulas and values. Some "xls" files are really text, HTML or SYLK; LibreOffice converts
    most of those too.
    """
    soffice = find_soffice()
    if not soffice:
        raise SystemExit(
            "LibreOffice not found. On macOS: brew install --cask libreoffice (or download from libreoffice.org)"
        )
    dst.mkdir(parents=True, exist_ok=True)
    todo = sorted(p for p in Path(src).rglob("*") if p.suffix.lower() == ".xls")
    done = {p.stem for p in dst.glob("*.xlsx")}
    todo = [p for p in todo if p.stem not in done][:limit]
    for i in range(0, len(todo), batch):
        chunk = todo[i : i + batch]
        subprocess.run(
            [soffice, "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(dst), *map(str, chunk)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60 * len(chunk),
            check=False,
        )
        print(f"  converted {min(i + batch, len(todo))}/{len(todo)}", flush=True)
    converted = {p.stem for p in dst.glob("*.xlsx")}
    return {
        "xls_files": len(todo) + len(done),
        "converted": len(converted),
        "failed": len(todo) - len(converted - done),
    }
