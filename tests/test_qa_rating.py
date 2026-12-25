"""Rating Q&A answers by hand (eval/qa_rating.py)."""

import csv
import json
from dataclasses import asdict

import pytest

from tieout.eval.qa_rating import HEADER, QA_CRITERIA, USABLE, key_path, make_sheet, score_sheet
from tieout.qa.ask import Answer
from tieout.qa.facts import QAPack


def _row(n, group, right=True, **kw):
    pack = QAPack(group, "answered", "company:AAA", notes=["a note"])
    pack.add("subject", "AAA position", 0.1, "pct", "positions.csv", "position:AAA:2025Q4")
    pack.add("decision", "Decision: hold AAA", None, "text", "notes.md", "decision:2025Q4:AAA")
    a = Answer(f"question {n}", "answered", "It is 10.0% [F1].", {"type": group}, pack.to_dict(), attempts=1)
    row = dict(id=f"q{n}", firm="f", group=group, right=right, problems=[] if right else ["bad"], error=None)
    row |= dict(held_out=False, trap=None, attempts=1, fallback=False, text=f"question {n}", answer=asdict(a))
    return row | kw


@pytest.fixture
def report(tmp_path):
    rows = [_row(n, g, right=n % 3 > 0) for n, g in enumerate(["approval"] * 9 + ["why_held"] * 3)]
    rows += [_row(20, "why_held", trap="it was not sold"), _row(21, "approval", error="HTTP 500")]
    rows += [_row(22, "approval", attempts=0), _row(24, "approval", fallback=True)]
    held_out = _row(23, "approval", held_out=True)
    rows.append({k: v for k, v in held_out.items() if k not in ("text", "answer", "problems")})
    p = tmp_path / "report.json"
    p.write_text(json.dumps({"summary": {"model": "some/model"}, "rows": rows}))
    return p


def _read(p):
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_the_pick_is_spread_out_and_starts_with_false_assumptions(report, tmp_path):
    out = tmp_path / "qa_sheet.csv"
    assert make_sheet(report, out, n=7) == {"items": 7, "available": 13, "left_out": 1}
    items = json.loads(key_path(out).read_text())["items"].values()
    assert sum(bool(i["trap"]) for i in items) == 1
    kinds = [i["group"] for i in items if not i["trap"]]
    assert kinds.count("approval") == kinds.count("why_held") == 3
    assert not {"q21", "q22", "q23", "q24"} & {i["id"] for i in items}
    first = out.read_bytes()
    make_sheet(report, out, n=7)
    assert out.read_bytes() == first


def test_the_sheet_does_not_give_away_the_automatic_verdict(report, tmp_path):
    out = tmp_path / "qa_sheet.csv"
    make_sheet(report, out)
    rows = _read(out)
    assert list(rows[0]) == HEADER and not {"right", "problems", "id"} & set(rows[0])
    assert "bad" not in out.read_text() and "it was not sold" not in out.read_text()
    assert "[F1] AAA position: 10.0% (positions.csv)" in rows[0]["facts"]
    assert "Decision: hold AAA [F2]" in rows[0]["below"] and "a note" in rows[0]["below"]


def test_scores_and_disagreements(report, tmp_path):
    out = tmp_path / "qa_sheet.csv"
    make_sheet(report, out, n=13)
    items = json.loads(key_path(out).read_text())["items"]
    rows = _read(out)
    for r in rows[:-1]:  # agree with the automatic score except once; leave the last one unrated
        r |= {c: "4" for c in QA_CRITERIA} | {USABLE: "y" if items[r["item"]]["right"] else "n"}
    rows[0][USABLE] = "n" if rows[0][USABLE] == "y" else "y"
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, HEADER)
        w.writeheader()
        w.writerows([*rows, dict.fromkeys(HEADER, "")])
    s = score_sheet(out)
    assert (s["answers"], s["judged"], s["model"]) == (13, 12, "some/model")
    assert s["mean_score"]["clear"]["mean"] == 4
    assert [d["item"] for d in s["you_and_the_automatic_score_disagree"]] == ["1"]
    with pytest.raises(SystemExit, match="already has ratings"):
        make_sheet(report, out)


def test_the_key_of_another_sheet_is_never_overwritten(report, tmp_path):
    (tmp_path / "rating_key.json").write_text('{"model": "x", "items": []}')  # the finished blind rating
    make_sheet(report, tmp_path / "a.csv")
    for name in ("rating.csv", "rating_sheet.csv", "a_sheet.csv"):
        with pytest.raises(SystemExit, match="key of another sheet"):
            make_sheet(report, tmp_path / name)
