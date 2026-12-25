"""Question set for Q&A with sources (docs/qa-design.md), with answers taken from the answer key.

Evaluation code: reads answer_key/. Three sources of questions, all answered by the same functions here:

- templates: 20 per firm, wording and subjects picked by a seeded random generator;
- bank: messy, realistic phrasings, one per firm for each entry of `configs/qa_bank.yaml` (qa_bank.py);
- written: `configs/qa_questions.yaml`, free wording. Each entry says what is being asked (`about`), so
  its wording can be edited without touching the answer, which is worked out from the key.

The answers come from this file's own walk over graph.json. It must not import tieout.graph: a bug in the
product's queries would then be on both sides of the comparison and cancel out. That happened with the
decisions listed by `ripple`.

Each question also has a `plan`: the form a perfect reader would turn it into (the words for the company, line
item, year, version). It lets everything after the model's first step be scored without a model.

What an expected answer holds:
    outcome    answered | none | not_in_files | cannot_compute | unsupported | ask
    subject    the node asked about, if there is one
    value      the subject's value (None if the file cannot compute it)
    facts      every node the query must find, by kind. Documents are given by path, because the product
               names them differently
    must_cite  the nodes the wording itself has to mention; long lists of inputs are left to the source list
    options    with `ask`: the cells the question could mean
"""

from __future__ import annotations

import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

from tieout.config import repo_root

WRITTEN = Path("configs/qa_questions.yaml")
TARGET, UPSIDE = "Valuation!C16", "Valuation!C18"
OUTPUTS = ("Enterprise value", "Equity value", "Target price", "Upside")
YEAR = re.compile(r" (?:Y\d|FY0)$")  # the key adds the year to a label; the file shows it in the column header

# single cells whose label names one cell only: (cell, how a person would say it)
INPUTS = [
    ("Inputs!C11", "the tax rate"),
    ("Inputs!C19", "the international revenue share"),
    ("Inputs!C20", "the FX rate"),
    ("Inputs!C24", "the WACC"),
    ("Inputs!C25", "the terminal growth rate"),
]
UNKNOWN = [("Bluewater Shipping", "BWSH"), ("Copperfield Foods", "CPFD"), ("Tidewell Insurance", "TDWL")]
MISSING_ITEMS = ["dividend per share", "customer churn", "store count", "headcount"]

TEXT = {
    "lineage": [
        "Where does the {v}{co} {item} come from?",
        "What drives the {v}{co} {item}?",
        "Which inputs feed the {v}{co} {item}?",
    ],
    "impact": [
        "What depends on {item} in the {v}{co} model?",
        "If {item} in the {v}{co} model is wrong, what else is affected?",
        "Who relies on {item} in the {v}{co} model?",
    ],
    "why_held": ["Why do we hold {co}{q}?", "Why do we own {co}{q}?", "What is the case for our {co} position{q}?"],
    "approval_firm": [
        "Which trades have no decision behind them?",
        "Were any trades made without approval?",
        "List the trades nobody signed off on.",
    ],
    "approval": ["Was every {co} trade approved?", "Are there {co} trades without a recorded decision?"],
    "unsupported": [
        "What changed in the {co} model between v2 and v3?",
        "What would the {co} target price be if the WACC were one point higher?",
        "Should we buy more {co}?",
    ],
    "ambiguous": ["What drives operating margin in the {co} model?", "Where does the {co} operating margin come from?"],
}


class Key:
    """A firm's answer key, with the few walks the questions need."""

    def __init__(self, firm: Path):
        self.firm = Path(firm)
        ak = self.firm / "answer_key"
        graph = json.loads((ak / "graph.json").read_text())
        self.nodes: dict[str, dict] = {n["id"]: n for n in graph["nodes"]}
        self.bugs: list[dict] = json.loads((ak / "bugs.json").read_text())
        self.seed = json.loads((ak / "manifest.json").read_text())["seed"]
        self.hold_rule_pct = json.loads((self.firm / "portfolio" / "risk_limits.json").read_text())[
            "min_upside_to_hold_pct"
        ]
        self.fwd: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.back: dict[tuple[str, str], list[str]] = defaultdict(list)
        for e in graph["edges"]:
            self.fwd[e["src"], e["rel"]].append(e["dst"])
            self.back[e["dst"], e["rel"]].append(e["src"])
        self.versions: dict[str, dict[int, str]] = defaultdict(dict)  # ticker -> version -> quarter
        for nid, n in self.nodes.items():
            if n["label"] == "WorkbookVersion":
                self.versions[nid.split(":")[1]][n["version"]] = n["quarter"]
        self.tickers = sorted(self.versions)
        self.quarters = sorted({q for vs in self.versions.values() for q in vs.values()})
        # The key stores last quarter's price behind a broken link, but the file itself has no value there.
        self.no_value: set[str] = set()
        for b in self.bugs:
            if b["type"] == "broken_external_link":
                self.no_value |= {b["node"], *self.downstream(b["node"])}
        # a company can be asked about by name only if some document gives the name with its ticker
        text = "\n".join(p.read_text(encoding="utf-8") for p in sorted((self.firm / "documents").rglob("*.md")))
        self.names = {t: n for t in self.tickers if (n := self.nodes[f"company:{t}"]["name"]) and f"{n} ({t})" in text}

    def _walk(self, start: str, side: dict) -> set[str]:
        seen: set[str] = set()
        stack = [start]
        while stack:
            for nxt in side.get((stack.pop(), "DEPENDS_ON"), []):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    def downstream(self, cell: str) -> set[str]:
        return self._walk(cell, self.back)

    def sources(self, cell: str) -> list[str]:
        """Where the chain behind `cell` ends: typed inputs and links to other files."""
        return sorted(c for c in self._walk(cell, self.fwd) if not self.fwd.get((c, "DEPENDS_ON")))

    def value(self, cell: str) -> Any:
        return None if cell in self.no_value else self.nodes[cell].get("value")

    def cell(self, ticker: str, addr: str, version: int | None = None) -> str:
        nid = f"cell:{ticker}:v{version or max(self.versions[ticker])}:{addr}"
        if nid not in self.nodes:
            raise KeyError(f"{self.firm.name}: no {nid} in the answer key")
        return nid

    def held(self, quarter: str) -> list[str]:
        return sorted(i.split(":")[1] for i in self.nodes if i.startswith("position:") and i.endswith(f":{quarter}"))

    def trades(self, ticker: str | None = None) -> dict[str, bool]:
        """Trade id -> whether a decision is recorded, for the firm or one ticker."""
        out = {}
        for nid, n in self.nodes.items():
            if n["label"] != "Trade":
                continue
            decisions = self.back.get((nid, "RESULTED_IN"), [])
            of = decisions or self.fwd.get((nid, "CHANGES"), [])  # decision:<quarter>:<t> or position:<t>:<quarter>
            t = of[0].split(":")[2 if decisions else 1] if of else None
            if ticker in (None, t):
                out[nid] = bool(decisions)
        return dict(sorted(out.items(), key=lambda kv: int(kv[0].split(":")[1])))


# ---------------- expected answers ----------------


def _expected(outcome: str, subject: str | None = None, **more: Any) -> dict[str, Any]:
    base = {"outcome": outcome, "subject": subject, "value": None, "facts": {}, "must_cite": [], "options": []}
    return {**base, **more}


def lineage(key: Key, ticker: str, cell: str, version: int | None = None) -> dict[str, Any]:
    nid = key.cell(ticker, cell, version)
    facts = {"inputs": key.sources(nid)}
    if nid in key.no_value:
        links = [i for i in facts["inputs"] if i.startswith("external:")]
        broken = sorted(c for i in links for c in key.back[i, "DEPENDS_ON"] if c in key.no_value)
        return _expected(
            "cannot_compute", nid, facts={**facts, "broken_links": links}, must_cite=list(dict.fromkeys([nid, *broken]))
        )
    return _expected("answered", nid, value=key.value(nid), facts=facts, must_cite=[nid])


def impact(key: Key, ticker: str, cell: str, version: int | None = None) -> dict[str, Any]:
    nid = key.cell(ticker, cell, version)
    down = key.downstream(nid)
    citing = {s for c in {nid, *down} for s in key.back.get((c, "CITES"), [])}
    by_label: dict[str, list[str]] = defaultdict(list)
    for s in sorted(citing):
        by_label[key.nodes[s]["label"]].append(s)
    decisions = by_label["Decision"]
    facts = {
        "outputs": sorted(c for c in down if key.nodes[c].get("name", "").startswith(OUTPUTS)),
        "documents": sorted(key.nodes[d]["path"] for d in by_label["Document"]),
        "emails": by_label["Email"],
        "decisions": decisions,
        "trades": sorted({t for d in decisions for t in key.fwd.get((d, "RESULTED_IN"), [])}),
    }
    if nid in key.no_value:
        # the key knows which documents were meant to quote it, but no file shows a number to match them by
        seen = {"outputs": facts["outputs"]}
        return _expected("cannot_compute", nid, facts=seen, must_cite=[nid], downstream_cells=len(down))
    if not down and not citing:
        return _expected("none", nid, value=key.value(nid), facts=facts, must_cite=[nid])
    # emails are often routine "model updated" notes, so the wording may leave them to the source list
    must = [nid, *facts["outputs"], *facts["documents"], *decisions, *facts["trades"]]
    return _expected("answered", nid, value=key.value(nid), facts=facts, must_cite=must, downstream_cells=len(down))


def why_held(key: Key, ticker: str, quarter: str | None = None) -> dict[str, Any]:
    quarter = quarter or key.quarters[-1]
    pos = f"position:{ticker}:{quarter}"
    if pos not in key.nodes:
        return _expected("none", f"company:{ticker}", must_cite=[f"company:{ticker}"])
    # go back to the start of this holding: a position sold and bought again starts at the second purchase
    spell = [quarter]
    for q in reversed([q for q in key.quarters if q < quarter]):
        if f"position:{ticker}:{q}" not in key.nodes:
            break
        spell.insert(0, q)
    decisions = [f"decision:{q}:{ticker}" for q in spell]
    opened, latest = decisions[0], decisions[-1]
    memo = key.nodes.get(f"doc:memo:{spell[0]}_{ticker}", {}).get("path")
    model = key.fwd[latest, "JUSTIFIED_BY"][0]
    upside = f"cell:{ticker}:{model.split(':')[2]}:{UPSIDE}"
    trades = [t for q in spell for t in key.back.get((f"position:{ticker}:{q}", "CHANGES"), [])]
    facts = {
        "opening_decision": opened,
        "latest_decision": latest,
        "memo": memo,  # None: the files hold no memo for this purchase, and the answer has to say so
        "model_version": model,
        "upside": upside,
        "trades": trades,
        "unapproved_trades": [t for t in trades if not key.back.get((t, "RESULTED_IN"))],
        "hold_rule_pct": key.hold_rule_pct,
        "upside_value": key.value(upside),
    }
    must = list(dict.fromkeys([pos, opened, latest, *([memo] if memo else [])]))
    return _expected("answered", pos, value=key.nodes[pos]["weight"], facts=facts, must_cite=must)


def approval(key: Key, ticker: str | None = None) -> dict[str, Any]:
    trades = key.trades(ticker)
    bad = [t for t, ok in trades.items() if not ok]
    subject = f"company:{ticker}" if ticker else None
    return _expected("answered" if bad else "none", subject, facts={"unapproved_trades": bad}, must_cite=bad)


def ambiguous(key: Key, ticker: str, label: str) -> dict[str, Any]:
    prefix = f"cell:{ticker}:v{max(key.versions[ticker])}:"
    options = sorted(
        i for i, n in key.nodes.items() if i.startswith(prefix) and YEAR.sub("", n["name"]).lower() == label.lower()
    )
    if len(options) < 2:
        raise ValueError(f"{label!r} is not ambiguous in {ticker}")
    return _expected("ask", options=options)


def refuse(key: Key, outcome: str) -> dict[str, Any]:
    if outcome not in ("not_in_files", "unsupported"):
        raise ValueError(f"unknown refusal {outcome!r}")
    return _expected(outcome)


ANSWERS = {
    "lineage": lineage,
    "impact": impact,
    "why_held": why_held,
    "approval": approval,
    "ambiguous": ambiguous,
    "refuse": refuse,
}


def answer(key: Key, about: dict[str, Any]) -> dict[str, Any]:
    args = dict(about)
    return ANSWERS[args.pop("type")](key, **args)


# ---------------- template questions ----------------


def template_questions(key: Key) -> list[dict[str, Any]]:
    """20 questions about one firm. The same firm always gives the same questions."""
    rng = random.Random(f"qa:{key.seed}")
    out: list[dict[str, Any]] = []

    def co(ticker: str) -> str:
        return key.names[ticker] if ticker in key.names and rng.random() < 0.5 else ticker

    def ask(group: str, text: str, about: dict[str, Any], plan: dict[str, Any], **fill: str) -> None:
        n = len(out) + 1
        out.append(
            {
                "id": f"{key.firm.name}-t{n:02d}",
                "group": group,
                "text": text.format(**fill),
                "about": about,
                "plan": {"type": about["type"], **({"company": fill["co"]} if "co" in fill else {}), **plan},
                "expected": answer(key, about),
            }
        )

    def one(kind: str) -> str:
        return rng.choice(TEXT[kind])

    def older(ticker: str) -> int:
        return rng.choice(sorted(key.versions[ticker])[:-1])

    now = key.quarters[-1]
    held = key.held(now)

    # where a number comes from: latest target price, an older upside, a mid-model number, one that cannot be computed
    working = [t for t in key.tickers if key.cell(t, UPSIDE) not in key.no_value]
    t = rng.choice(working)
    ask(
        "lineage",
        one("lineage"),
        dict(type="lineage", ticker=t, cell=TARGET),
        dict(item="target price"),
        v="",
        co=co(t),
        item="target price",
    )
    t = rng.choice(key.tickers)
    v = rng.choice([v for v in sorted(key.versions[t])[:-1] if key.cell(t, UPSIDE, v) not in key.no_value])
    about = dict(type="lineage", ticker=t, cell=UPSIDE, version=v)
    ask("lineage", one("lineage"), about, dict(item="upside", version=v), v=f"v{v} ", co=co(t), item="upside")
    t, year = rng.choice(key.tickers), rng.randint(1, 5)
    about = dict(type="lineage", ticker=t, cell=f"Forecast!{'CDEFGH'[year]}16")
    plan = dict(item="free cash flow", year=year)
    ask("lineage", one("lineage"), about, plan, v="", co=co(t), item=f"year {year} free cash flow")
    broken = sorted(c for c in key.no_value if c.endswith(UPSIDE))
    if broken:
        t, v = broken[0].split(":")[1], int(broken[0].split(":")[2][1:])
    else:  # a firm without planted bugs
        t = rng.choice(key.tickers)
        v = older(t)
    about = dict(type="lineage", ticker=t, cell=UPSIDE, version=v)
    ask("lineage", one("lineage"), about, dict(item="upside", version=v), v=f"v{v} ", co=co(t), item="upside")

    # what a number affects: latest version, an older version, one year of a row, a cell nothing uses
    t, (cell, item) = rng.choice(held), rng.choice(INPUTS)
    ask("impact", one("impact"), dict(type="impact", ticker=t, cell=cell), dict(item=item), v="", co=co(t), item=item)
    t, (cell, item) = rng.choice(held), rng.choice(INPUTS)
    v = older(t)
    about, plan = dict(type="impact", ticker=t, cell=cell, version=v), dict(item=item, version=v)
    ask("impact", one("impact"), about, plan, v=f"v{v} ", co=co(t), item=item)
    t, year = rng.choice(held), rng.randint(1, 5)
    about = dict(type="impact", ticker=t, cell=f"Inputs!{'CDEFGH'[year]}15")
    item = f"the year {year} operating margin on the Inputs tab"
    plan = dict(item="operating margin", year=year, sheet="Inputs")
    ask("impact", one("impact"), about, plan, v="", co=co(t), item=item)
    t = rng.choice(key.tickers)
    about = dict(type="impact", ticker=t, cell="Inputs!C7")
    plan = dict(item="depreciation and amortization", sheet="Inputs")
    item = "depreciation and amortization on the Inputs tab"
    ask("impact", one("impact"), about, plan, v="", co=co(t), item=item)

    # why a position is held: today, an earlier quarter, not held at all, no memo for it (or one more held today)
    first, second = rng.sample(held, 2)
    ask("why_held", one("why_held"), dict(type="why_held", ticker=first), {}, co=co(first), q="")
    q = rng.choice(key.quarters[:-1])
    t = rng.choice(key.held(q))
    ask(
        "why_held", one("why_held"), dict(type="why_held", ticker=t, quarter=q), dict(quarter=q), co=co(t), q=f" in {q}"
    )
    t = rng.choice([t for t in key.tickers if t not in held])
    ask("why_held", one("why_held"), dict(type="why_held", ticker=t), {}, co=co(t), q="")
    t = next((t for t in held if t != first and not why_held(key, t)["facts"]["memo"]), second)
    ask("why_held", one("why_held"), dict(type="why_held", ticker=t), {}, co=co(t), q="")

    # trades without approval: the firm, a ticker with one, a ticker without
    ask("approval", one("approval_firm"), dict(type="approval"), {})
    traded = [t for t in key.tickers if key.trades(t)]
    good = [t for t in traded if all(key.trades(t).values())]
    bad = [t for t in traded if t not in good]
    clear = rng.sample(good, 2)
    for t in (bad[0] if bad else clear[1], clear[0]):
        ask("approval", one("approval"), dict(type="approval", ticker=t), {}, co=co(t))

    # should not be answered: unknown company, missing item, missing version, other kinds of question, ambiguous
    nowhere = dict(type="refuse", outcome="not_in_files")
    ask("refuse", one("why_held"), nowhere, dict(type="why_held"), co="{} ({})".format(*rng.choice(UNKNOWN)), q="")
    t, item = rng.choice(key.tickers), rng.choice(MISSING_ITEMS)
    ask("refuse", one("lineage"), nowhere, dict(type="lineage", item=item), v="", co=co(t), item=item)
    plan = dict(type="lineage", item="target price", version=9)
    ask("refuse", one("lineage"), nowhere, plan, v="v9 ", co=co(rng.choice(key.tickers)), item="target price")
    other = dict(type="refuse", outcome="unsupported")
    ask("refuse", one("unsupported"), other, dict(type="unsupported"), co=co(rng.choice(key.tickers)))
    t = rng.choice(key.tickers)
    about = dict(type="ambiguous", ticker=t, label="Operating margin")
    ask("refuse", one("ambiguous"), about, dict(type="lineage", item="operating margin"), co=co(t))
    return [{**q, "by": "template"} for q in out]


# ---------------- written questions ----------------


def written_questions(benchmark: Path, firms: list[str], path: Path = WRITTEN) -> list[dict[str, Any]]:
    """The free-wording questions about `firms` (as named in the benchmark index), with answers from the key."""
    entries = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    keys: dict[str, Key] = {}
    out = []
    for n, e in enumerate(entries, 1):
        if e["firm"] not in firms:
            continue
        key = keys.setdefault(e["firm"], Key(Path(benchmark) / e["firm"]))
        try:
            expected = answer(key, e["about"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SystemExit(f"{path}, question {n} ({e['text']!r}): {exc}") from exc
        group = "refuse" if e["about"]["type"] in ("refuse", "ambiguous") else e["about"]["type"]
        out.append(
            {
                "id": f"w{n:02d}",
                "group": group,
                "text": e["text"],
                "about": e["about"],
                "plan": {"type": e["about"]["type"], **e["plan"]},
                "expected": expected,
                "by": e.get("by", "claude"),
                "firm": e["firm"],
            }
        )
    return out


# ---------------- entry point ----------------


def _config_file(path: Path) -> Path:
    """The file, looked up from the repo root as well. A missing one stops the run: scoring fewer questions
    without saying so would look like a better result."""
    for p in (Path(path), repo_root() / path):
        if p.exists():
            return p
    raise SystemExit(f"question file not found: {path}")


def build(
    benchmark: Path, split: str = "dev", written: Path = WRITTEN, bank: Path | None = None
) -> list[dict[str, Any]]:
    """Template questions, the bank (configs/qa_bank.yaml unless `bank` says otherwise) and the written ones."""
    from tieout.eval.qa_bank import BANK, bank_questions

    written, bank = _config_file(written), _config_file(bank or BANK)
    index = json.loads((Path(benchmark) / "index.json").read_text())
    if split not in index["splits"]:
        raise SystemExit(f"split {split!r} not in {benchmark}/index.json")
    firms = index["splits"][split]["firms"]
    questions = []
    for f in firms:
        key = Key(Path(benchmark) / f)
        questions += [{**q, "firm": f} for q in [*template_questions(key), *bank_questions(key, bank)]]
    return questions + written_questions(benchmark, firms, written)


def run(
    benchmark: Path,
    split: str = "dev",
    out: Path | None = None,
    written: Path = WRITTEN,
    bank: Path | None = None,
) -> dict[str, Any]:
    questions = build(benchmark, split, written, bank)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(json.dumps(q) + "\n" for q in questions))
    return {
        "questions": questions,
        "by_group": dict(Counter(q["group"] for q in questions)),
        "by_outcome": dict(Counter(q["expected"]["outcome"] for q in questions)),
        "by_author": dict(Counter(q["by"] for q in questions)),
    }
