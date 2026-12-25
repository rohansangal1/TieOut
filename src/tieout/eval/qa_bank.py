"""The bank of messy questions (configs/qa_bank.yaml), filled in for a firm with answers from its key.

Evaluation code. Every phrasing is used once per firm, with the company, version, quarter and year drawn by
a seeded generator, so 159 phrasings give over 1,500 questions on the 10 dev firms. Some also get ordinary
typing noise (all lower case, no punctuation, two letters swapped); names, tickers and numbers are left
intact, so the question still means the same thing.

A quarter of the phrasings are held out, chosen by a hash of their text. Do not read their failures while
changing the resolver or the prompt: they show whether a change helps with wording it was not made for.
"""

from __future__ import annotations

import hashlib
import random
import re
import string
from pathlib import Path
from typing import Any

import yaml

from tieout.eval.qa_questions import UNKNOWN, Key, _expected, answer

BANK = Path("configs/qa_bank.yaml")
ANSWERED = ("lineage", "impact", "why_held", "approval", "approval_firm")
KNOWN = (*ANSWERED, "ask_company", "ask_cell", "not_in_files", "unsupported")
FIELDS = {"ask", "text", "who", "cell", "cells", "when", "plan", "trap", "clean", "tags"}
NOISY_SHARE = 0.3


def load(path: Path = BANK) -> list[dict[str, Any]]:
    entries = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    for n, e in enumerate(entries, 1):
        extra = set(e) - FIELDS
        if e.get("ask") not in KNOWN or not isinstance(e.get("text"), str) or extra:
            raise SystemExit(f"{path}, entry {n} ({e.get('text')!r}): unknown `ask` or field {extra or e.get('ask')!r}")
    return entries


def held_out(text: str) -> bool:
    return int(hashlib.sha256(text.encode()).hexdigest(), 16) % 4 == 0


def noisy(template: str, rng: random.Random) -> str:
    """Typing noise outside the blanks, so names, tickers and numbers survive."""
    kind = rng.choice(["lower", "no_punctuation", "swap"])
    parts = re.split(r"(\$?\{\w+\}\S*|\S*[!\d]\S*)", template)  # blanks, addresses and numbers sit at odd places
    if kind == "swap":
        spots = [(i, m) for i in range(0, len(parts), 2) for m in re.finditer(r"\b[a-z]{6,}\b", parts[i])]
        if spots:
            i, m = rng.choice(spots)
            at = m.start() + rng.randrange(1, len(m.group()) - 2)
            p = parts[i]
            parts[i] = p[:at] + p[at + 1] + p[at] + p[at + 2 :]
        return "".join(parts)
    for i in range(0, len(parts), 2):
        if kind == "lower":
            parts[i] = parts[i].lower()
        else:
            parts[i] = parts[i].translate(str.maketrans("", "", ".,?!;"))
    return "".join(parts)


def _candidates(key: Key, who: str) -> list[str]:
    now = key.held(key.quarters[-1])
    trades = {t: key.trades(t) for t in key.tickers}
    return {
        "any": key.tickers,
        "held": now,
        "not_held": [t for t in key.tickers if t not in now],
        "unapproved": [t for t, tr in trades.items() if tr and not all(tr.values())],
        "approved": [t for t, tr in trades.items() if tr and all(tr.values())],
        "broken": sorted({c.split(":")[1] for c in key.no_value}),
    }[who]


def _cells(prefix: str, spec: list[str]) -> list[str]:
    out = []
    for s in spec:
        sheet, ref = s.split("!")
        first, _, last = ref.partition(":")
        row = first.lstrip(string.ascii_uppercase)
        end = (last or first)[0]
        out += [f"{prefix}{sheet}!{chr(c)}{row}" for c in range(ord(first[0]), ord(end) + 1)]
    return sorted(out)


def _show(cell: str, v: float) -> str:
    return f"{v:,.2f}" if cell.endswith("C16") else f"{v:.1%}"


def fill(key: Key, entry: dict[str, Any], rng: random.Random) -> dict[str, Any] | None:
    """One question, or None if this firm has nothing the phrasing could be about."""
    ask, who = entry["ask"], entry.get("who", "any")
    if entry.get("clean") == "skip" and not key.bugs:
        return None
    when = entry.get("when", "latest")
    if who == "unknown":
        name, ticker = rng.choice(UNKNOWN)
        said = rng.choice([name, ticker, name.split()[0]])
    else:
        pool = _candidates(key, who)
        if when == "quarter" and ask == "why_held":
            quarter = rng.choice(key.quarters[:-1])
            pool = key.held(quarter)
        if not pool:
            return None
        ticker = rng.choice(pool)
        name = key.names.get(ticker)
        said = rng.choice([ticker, ticker.lower(), name, name.split()[0]]) if name else ticker

    version: int | None = None
    versions = sorted(key.versions.get(ticker, {})) or [1]
    if when == "version":
        version = rng.choice(versions[:-1])
    elif when == "previous":
        version = versions[-2]
    elif when == "first":
        version = versions[0]
    elif when == "broken":
        version = min(int(c.split(":")[2][1:]) for c in key.no_value if c.split(":")[1] == ticker)
    elif when == "quarter" and ask != "why_held":
        version = rng.choice(versions[:-1])
        quarter = key.versions[ticker][version]
    if when != "quarter":
        quarter = key.versions.get(ticker, {}).get(version) or key.quarters[-1]
    year = rng.randint(1, 5)
    fields: dict[str, Any] = {
        "co": said,
        "tk": ticker,
        "v": version,
        "y": year,
        "col": "CDEFGH"[year],
        "Q": quarter,
        "q": quarter[4:],
        "qq": f"{quarter[5]}Q{quarter[2:4]}",
        "qa": f"{quarter[4:]}'{quarter[2:4]}",
    }

    about: dict[str, Any]
    expected: dict[str, Any]
    false_value = None
    if ask in ("lineage", "impact"):
        about = {"type": ask, "ticker": ticker, "cell": entry["cell"].format(**fields)}
        if version is not None:
            about["version"] = version
        value = key.value(key.cell(ticker, about["cell"], version))
        if "{val}" in entry["text"] or "{wrong}" in entry["text"]:
            if value is None:
                return None
            fields |= {"val": _show(about["cell"], value), "wrong": _show(about["cell"], value * 1.17 + 0.01)}
    elif ask == "why_held":
        about = {"type": ask, "ticker": ticker, **({"quarter": quarter} if when == "quarter" else {})}
        weight = key.nodes.get(f"position:{ticker}:{quarter}", {}).get("weight")
        if weight is not None:
            fields["wrong"] = _show("", weight * 1.6)
    elif ask in ("approval", "approval_firm"):
        about = {"type": "approval", **({"ticker": ticker} if ask == "approval" else {})}
    else:
        about = {"type": ask}
    if "{wrong}" in entry["text"]:
        false_value = fields["wrong"]

    if ask in ANSWERED:
        expected = answer(key, about)
    elif ask == "ask_company":
        expected = _expected("ask", options=[f"company:{t}" for t in key.tickers])
    elif ask == "ask_cell":
        prefix = f"cell:{ticker}:v{versions[-1]}:"
        expected = _expected("ask", options=_cells(prefix, [c.format(**fields) for c in entry["cells"]]))
    else:
        expected = _expected(ask)

    def words(v: Any) -> Any:
        return v.format(**fields) if isinstance(v, str) else v

    plan: dict[str, Any] = {"type": about["type"] if ask in ANSWERED else "unsupported"}
    if "{co}" in entry["text"] or "{tk}" in entry["text"]:
        plan["company"] = said if "{co}" in entry["text"] else ticker
    if "{v}" in entry["text"]:
        plan["version"] = version
    if "{Q}" in entry["text"]:
        plan["quarter"] = quarter
    plan |= {k: words(v) for k, v in entry.get("plan", {}).items()}

    text, tags = entry["text"], list(entry.get("tags", []))
    if rng.random() < NOISY_SHARE and (changed := noisy(text, rng)) != text:
        text, tags = changed, [*tags, "noisy"]
    return {
        "group": ask if ask in ("lineage", "impact", "why_held") else "approval" if ask in ANSWERED else "refuse",
        "text": text.format(**fields),
        "about": about,
        "plan": plan,
        "expected": expected,
        "tags": tags,
        "trap": entry["trap"].format(**fields) if entry.get("trap") else None,
        "false_value": false_value,
        "held_out": held_out(entry["text"]),
    }


def bank_questions(key: Key, path: Path = BANK) -> list[dict[str, Any]]:
    out = []
    for n, entry in enumerate(load(path), 1):
        # one generator per phrasing: adding an entry does not change the others
        q = fill(key, entry, random.Random(f"bank:{key.seed}:{entry['text']}"))
        if q:
            out.append({"id": f"{key.firm.name}-b{n:03d}", **q, "by": "bank"})
    return out
