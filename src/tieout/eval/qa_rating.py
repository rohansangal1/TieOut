"""Rating Q&A answers by hand: the part no score can judge, whether an answer is true, to the point and clear.

`make_sheet` picks answers from a `tieout eval qa --ai` report: every question that assumes something false first,
then evenly from each kind of question. Answers are picked without looking at whether the automatic score called
them right. That verdict goes into a separate key file, so it cannot sway the rater, and `score_sheet` compares the
two: where they disagree, either the answer or the automatic score is wrong.

Only answers the model was asked to word are picked. Fixed replies ("I can't answer that kind of question yet") are
left out, and so are answers that fell back to a list of facts (their first line says the check failed, which would
give the verdict away; they are counted) and held-out questions, because the report does not contain their text.
"""

from __future__ import annotations

import csv
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.eval.rating import _mean_ci, _num
from tieout.eval.stats import wilson
from tieout.qa.ask import Answer, fact_line, footnotes, understood

QA_CRITERIA = ("accurate", "answers_question", "clear")
USABLE = "usable (y/n)"
HEADER = ["item", "question", "read_as", "answer", "below", "facts", *QA_CRITERIA, USABLE, "notes"]


def key_path(sheet: Path) -> Path:
    return Path(sheet).with_name(Path(sheet).stem.replace("_sheet", "") + "_key.json")


def pick(rows: list[dict[str, Any]], n: int, rng: random.Random) -> list[dict[str, Any]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups["" if r.get("trap") else r["group"]].append(r)  # "" sorts first
    for g in groups.values():
        rng.shuffle(g)
    picked = groups.pop("", [])[:n]
    while len(picked) < n and any(groups.values()):
        for name in sorted(groups):
            if groups[name] and len(picked) < n:
                picked.append(groups[name].pop())
    rng.shuffle(picked)
    return picked


def make_sheet(report: Path, out: Path, n: int = 30, seed: int = 0) -> dict[str, Any]:
    from tieout.eval.rate_app import has_answers

    out = Path(out)
    if has_answers(out):
        raise SystemExit(f"{out} already has ratings in it; choose another file with --out")
    if key_path(out).exists() and json.loads(key_path(out).read_text(encoding="utf-8")).get("sheet") != out.name:
        raise SystemExit(f"{key_path(out)} is the key of another sheet; choose another file with --out")
    data = json.loads(Path(report).read_text(encoding="utf-8"))
    rows = [r for r in data["rows"] if not r["held_out"] and not r["error"] and r["attempts"]]
    fallbacks = sum(r["fallback"] for r in rows)
    rows = [r for r in rows if not r["fallback"]]
    picked = pick(rows, n, random.Random(seed))
    out.parent.mkdir(parents=True, exist_ok=True)
    key: dict[str, Any] = {"sheet": out.name, "model": data["summary"]["model"], "items": {}}
    key["fell_back_to_facts_and_left_out"] = fallbacks
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, HEADER, restval="")
        w.writeheader()
        for i, r in enumerate(picked, 1):
            a = Answer(**r["answer"])
            facts = "\n".join(f"[{f['id']}] {fact_line(f)} ({f['source']})" for f in a.pack["facts"])
            shown = {"read_as": understood(a), "answer": a.text, "below": footnotes(a).strip()}
            w.writerow({"item": i, "question": r["text"], **shown, "facts": facts})
            key["items"][str(i)] = {k: r.get(k) for k in ("id", "firm", "group", "right", "problems", "trap")}
    key_path(out).write_text(json.dumps(key, indent=1), encoding="utf-8")
    return {"items": len(picked), "available": len(rows), "left_out": fallbacks}


def score_sheet(sheet: Path) -> dict[str, Any]:
    key = json.loads(key_path(sheet).read_text(encoding="utf-8"))
    with open(sheet, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    scores: dict[str, list[float]] = {c: [] for c in QA_CRITERIA}
    by_group: dict[str, list[bool]] = defaultdict(list)
    disagree = []
    rows = [r for r in rows if (r["item"] or "").strip()]  # Excel can add empty rows
    for row in rows:
        k = key["items"][row["item"].strip()]
        for c in QA_CRITERIA:
            if (v := _num(row[c])) is not None:
                scores[c].append(v)
        verdict = row[USABLE].strip().lower()[:1]
        if verdict not in ("y", "n"):
            continue
        usable = verdict == "y"
        by_group["false assumption" if k["trap"] else k["group"]].append(usable)
        if usable != k["right"]:
            you = "usable" if usable else "not usable"
            disagree.append({"item": row["item"], "question": row["question"], "you": you, "notes": row["notes"]})
    judged = [u for g in by_group.values() for u in g]
    return {
        "model": key["model"],
        "answers": len(rows),
        "fell_back_to_facts_and_left_out": key["fell_back_to_facts_and_left_out"],
        "judged": len(judged),
        "mean_score": {c: _mean_ci(v) for c, v in scores.items()},
        "usable": f"{sum(judged)}/{len(judged)}",
        "usable_95ci": wilson(sum(judged), len(judged)),
        "usable_by_kind": {g: f"{sum(v)}/{len(v)}" for g, v in sorted(by_group.items())},
        "you_and_the_automatic_score_disagree": disagree,
        "caveat": "One rater, synthetic firms. Questions Tieout declined are not included. "
        "Questions with false assumptions are over-represented. The questions were used to fix "
        "the code, so new ones will do worse.",
    }
