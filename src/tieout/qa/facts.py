"""Fact packs: everything an answer may say, collected by code for a resolved question.

Each fact has an id (F1, F2, ...), a sentence, a value and unit for the citation check, the graph node it is
about and the file it came from. Fact sentences include text from the fund's files (labels, decision reasons,
memo text). That is data, never instructions: whoever renders a pack into a prompt must wrap it in data tags.

`warnings` are open review findings on the cells, documents and trades an answer relies on. Code attaches
them, so the model cannot leave them out.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from tieout.files import read_text
from tieout.graph.query import lineage, ripple, unapproved_trades, why_held
from tieout.qa.firm import Firm
from tieout.qa.resolve import Plan, Resolved, resolve
from tieout.review.context import _num, _unit

MAX_LABEL = 80
MAX_MEMO = 700


@dataclass
class QAFact:
    id: str
    text: str
    value: Any
    unit: str  # as in review/context.py: usd | pct | number | count | text
    source: str
    node: str | None = None
    role: str = ""  # what the fact is for: subject, input, output, document, decision, trade, ...


@dataclass
class QAPack:
    question_type: str
    outcome: str  # answered | none | not_in_files | cannot_compute | unsupported | ask
    subject: str | None = None
    facts: list[QAFact] = field(default_factory=list)
    options: list[dict] = field(default_factory=list)  # with `ask`
    message: str = ""
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)

    def add(self, role: str, text: str, value: Any, unit: str, source: str, node: str | None = None) -> None:
        self.facts.append(QAFact(f"F{len(self.facts) + 1}", text, value, unit, source, node, role))

    def of(self, *roles: str) -> list[QAFact]:
        return [f for f in self.facts if f.role in roles]

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------- wording of single facts ----------------


def _value(n: dict) -> Any:
    v = n.get("value")
    return None if isinstance(v, str) and v.startswith("#") else v  # "#N/A" and friends are not values


def _cell_unit(n: dict) -> str:
    return _unit({"format": n.get("format"), "label": n.get("name"), "value": _value(n)})


def _show(v: Any, unit: str) -> str:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return str(v)
    return f"${v:,.2f}" if unit == "usd" else f"{v * 100:.1f}%" if unit == "pct" else f"{v:,.6g}"


def _name(n: dict) -> str:
    """Row label, column header and address: "Operating margin, Year 2 (Inputs!E15)"."""
    label = (n.get("name") or "unlabelled")[:MAX_LABEL]
    head = f", {n['column_header']}" if n.get("column_header") else ""
    return f"{label}{head} ({n['sheet']}!{n['addr']})"


def _file(firm: Firm, cell: str) -> str:
    _, ticker, version, ref = cell.split(":", 3)
    return f"{ref}@{firm.versions[ticker][int(version[1:])]['file_name']}"


def _add_cell(pack: QAPack, firm: Firm, nid: str, role: str, before: str = "") -> None:
    n = firm.ix.nodes[nid]
    v = _value(n)
    how = f", formula {n['formula']}" if n.get("formula") and role in ("subject", "step", "broken") else ""
    if role == "subject":  # say which model it is, so an answer can name the version and quarter
        _, ticker, version, _ = nid.split(":", 3)
        quarter = firm.versions[ticker][int(version[1:])].get("quarter")
        how = f" in the {ticker} model {version}{f' ({quarter})' if quarter else ''}{how}"
    if v is None:
        pack.add(role, f"{before}{_name(n)} has no value{how}", None, "text", _file(firm, nid), nid)
    else:
        pack.add(role, f"{before}{_name(n)}{how}", v, _cell_unit(n), _file(firm, nid), nid)


def _add_trade(pack: QAPack, firm: Firm, nid: str) -> None:
    t = firm.ix.nodes[nid]
    decisions = firm.ix.inn[nid].get("RESULTED_IN", [])
    behind = f"decision recorded for {decisions[0].split(':')[1]}" if decisions else "no decision recorded"
    text = f"Trade {nid.split(':')[1]}: {t['side']} {t['shares']:,} {t['ticker']} on {t['date']}"
    if t.get("price") is not None:
        text += f" at ${t['price']:,.2f}"
    pack.add("trade" if decisions else "unapproved", f"{text}, {behind}", None, "text", "portfolio/trades.csv", nid)


def _add_decision(pack: QAPack, firm: Firm, nid: str, before: str, role: str = "decision") -> None:
    d = firm.ix.nodes[nid]
    why = f'. Recorded reason: "{d["rationale"][:200]}"' if d.get("rationale") else ". No reason is recorded"
    text = f"{before}: {d.get('action') or 'action not recorded'} {d['ticker']}, {d['quarter']}{why}"
    notes = [
        n["path"]
        for n in firm.ix.nodes.values()
        if n["label"] == "Document" and n.get("kind") == "committee_note" and n.get("quarter") == d["quarter"]
    ]
    source = notes[0] if d.get("action") and notes else "portfolio/trades.csv"
    pack.add(role, text, None, "text", source, nid)


def _quotes(firm: Firm, src: str, cells: set[str]) -> str:
    parts = []
    for c in sorted(firm.ix.out[src].get("CITES", [])):
        if c in cells and (q := firm.quoted.get((src, c))) is not None:
            n = firm.ix.nodes[c]
            parts.append(f"{(n.get('name') or 'unlabelled')[:MAX_LABEL]} {_show(q, _cell_unit(n))}")
    return ", ".join(parts)


# ---------------- one builder per question type ----------------


def _lineage(pack: QAPack, firm: Firm, nid: str) -> None:
    ix = firm.ix
    _add_cell(pack, firm, nid, "subject")
    res = lineage(ix, nid)
    inputs = [i["id"] for i in res["inputs"] if ix.nodes[i["id"]]["label"] == "Cell"]
    links = [i["id"] for i in res["inputs"] if ix.nodes[i["id"]]["label"] == "ExternalRef"]
    if _value(ix.nodes[nid]) is None:
        pack.outcome = "cannot_compute"
        # where it goes wrong: cells with no value although every cell they read has one
        empty = [
            c for c in [nid, *firm.upstream(nid)] if ix.nodes[c]["label"] == "Cell" and _value(ix.nodes[c]) is None
        ]
        for c in empty:
            reads = [d for d in ix.out[c].get("DEPENDS_ON", []) if ix.nodes[d]["label"] == "Cell"]
            if c != nid and all(_value(ix.nodes[d]) is not None for d in reads):
                _add_cell(pack, firm, c, "broken", "Where the problem starts: ")
    if not res["inputs"]:
        pack.notes.append("This is a typed number, not a formula. The files do not say where it was taken from.")
    for d in ix.out[nid].get("DEPENDS_ON", []):
        if ix.nodes[d]["label"] == "Cell" and d not in inputs:
            _add_cell(pack, firm, d, "step", "Direct input: ")
    for link in links:
        n = ix.nodes[link]
        state = "is in the models folder" if n.get("exists") else "is not in the models folder"
        pack.add("link", f"Link to another file, {n['target']}, which {state}", None, "text", n["target"], link)
    for c in inputs:
        _add_cell(pack, firm, c, "input", "Typed input: ")
    if res["inputs"]:
        pack.add("count", "Formula cells between the inputs and this number", res["cells_in_between"], "count", "graph")


def _impact(pack: QAPack, firm: Firm, nid: str) -> None:
    ix = firm.ix
    res = ripple(ix, nid)
    _add_cell(pack, firm, nid, "subject")
    pack.add("count", "Formula cells that depend on this number", res["downstream_cells"], "count", "graph")
    cells = {nid, *(c for c in ix.walk(nid, "DEPENDS_ON", "in"))}
    for c in res["key_cells"]:
        _add_cell(pack, firm, c["id"], "output", "Affected: ")
    for d in res["documents"]:
        kind = ix.nodes[d["id"]]["kind"].replace("_", " ")
        text = f"{kind.capitalize()} {d['path']} quotes {_quotes(firm, d['id'], cells)}"
        pack.add("document", text, None, "text", d["path"], d["id"])
    for d in res["decisions"]:
        _add_decision(pack, firm, d["id"], f"Decision that quotes {_quotes(firm, d['id'], cells)}")
    for t in res["trades"]:
        _add_trade(pack, firm, t["id"])
    for e in res["emails"]:
        text = f"Email of {e.get('date')}, {(e.get('subject') or 'no subject')[:MAX_LABEL]!r}, quotes "
        pack.add("email", text + _quotes(firm, e["id"], cells), None, "text", "comms/emails.jsonl", e["id"])
    if _value(ix.nodes[nid]) is None:
        # documents are matched by the number they quote, so finding none here means nothing
        pack.outcome = "cannot_compute"
        pack.notes.append(
            "This cell has no value in the file, so documents and decisions that used it cannot be traced."
        )
    elif not (res["downstream_cells"] or res["documents"] or res["decisions"] or res["emails"]):
        pack.outcome = "none"
    elif any(_value(ix.nodes[c]) is None for c in cells if ix.nodes[c]["label"] == "Cell"):
        pack.notes.append(
            "Some affected cells have no value in the file, so documents that quote those cells cannot be traced."
        )


def _why_held(pack: QAPack, firm: Firm, ticker: str, quarter: str) -> None:
    ix = firm.ix
    r = why_held(ix, ticker, quarter)
    name = f"{r['company'].get('name') or ticker} ({ticker})"
    if not r["held"]:
        pack.outcome = "none"
        last = f"; last held in {r['last_held']}" if r["last_held"] else ", nor in any earlier quarter on file"
        text = f"{name} is not held in {quarter}{last}"
        pack.add("subject", text, None, "text", "portfolio/positions.csv", f"company:{ticker}")
        return
    p = r["position"]
    text = f"{name} position in {quarter}, share of NAV"
    if p.get("shares") is not None and p.get("market_value") is not None:
        text += f" ({p['shares']:,} shares, ${p['market_value']:,.2f}, held since {r['held_since']})"
    pack.add("subject", text, p.get("weight"), "pct", "portfolio/positions.csv", p["id"])
    first, latest = r["opening_decision"], r["latest_decision"]
    if first:
        _add_decision(pack, firm, first["id"], "Decision that opened the position", "opening_decision")
    else:
        pack.notes.append(f"No decision is on file for the purchase in {r['held_since']}.")
    if latest and latest != first:
        _add_decision(pack, firm, latest["id"], "Latest decision", "latest_decision")
    for m in r["memos"]:
        body = re.sub(r"\s+", " ", read_text(firm.root / m["path"])).strip()[:MAX_MEMO]
        pack.add("memo", f"Memo for {ticker}, {m['quarter']}, opening text", body, "text", m["path"], m["id"])
    if not r["memos"]:
        pack.notes.append("No memo for this position is on file.")
    if r["model_version"]:
        m = r["model_version"]
        text = f"Model behind the latest decision: {m['file_name']}"
        pack.add("model", text, None, "text", m["file_name"], m["id"])
    for key in ("target_price", "upside"):
        if r[key]:
            _add_cell(pack, firm, r[key]["id"], key, "In that model: ")
    hold = _num(firm.limits.get("min_upside_to_hold_pct"))
    if hold is not None:
        text = "Fund rule: minimum upside to keep holding"
        pack.add("hold_rule", text, hold / 100, "pct", "portfolio/risk_limits.json")
    for t in r["trades"]:
        _add_trade(pack, firm, t["id"])


def _approval(pack: QAPack, firm: Firm, ticker: str | None) -> None:
    trades = [n for n in firm.ix.nodes.values() if n["label"] == "Trade" and ticker in (None, n["ticker"])]
    bad = [t["id"] for t in unapproved_trades(firm.ix) if ticker in (None, t["ticker"])]
    what = f"{ticker} trades" if ticker else "Trades"
    pack.add("count", f"{what} on file", len(trades), "count", "portfolio/trades.csv")
    pack.add("count", f"{what} with no decision recorded", len(bad), "count", "portfolio/trades.csv")
    for t in sorted(bad, key=lambda t: (len(t), t)):
        _add_trade(pack, firm, t)
    pack.outcome = "answered" if bad else "none"
    pack.notes.append('"No decision recorded" means none in these files. It does not prove nobody approved the trade.')


def _warnings(pack: QAPack, firm: Firm, ticker: str | None) -> list[str]:
    """Open review findings on anything the answer relies on."""
    ix = firm.ix
    nodes = {f.node for f in pack.facts if f.node}
    cells = {c for n in nodes if n.startswith("cell:") for c in [n, *firm.upstream(n)]}
    paths = {f.source for f in pack.facts if f.role in ("document", "memo")}
    version_of = {n["file_name"]: i for i, n in ix.nodes.items() if n["label"] == "WorkbookVersion"}
    out = []
    for f in firm.findings:
        if f.rule == "trade_approval":
            continue  # already stated by the trade's own fact
        if f.trade_id:
            hit = f"trade:{f.trade_id}" in nodes
        elif f.cell:
            version = version_of.get(f.file or "")
            hit = bool(version) and f"{version.replace('wbv:', 'cell:', 1)}:{f.cell}" in cells
        else:  # a letter covers many companies: only findings about this one matter
            about = f.evidence.get("ticker")
            hit = f.file in paths and about in (None, ticker)
        if hit:
            out.append(f"{f.file}: {f.message}" if f.file and f.file not in f.message else f.message)
    return out


# ---------------- entry point ----------------


def _option(firm: Firm, option: str) -> dict[str, Any]:
    n = firm.ix.nodes.get(option)
    if n is None:  # a quarter
        return {"id": option, "text": option}
    if n["label"] == "Cell":
        v = _value(n)
        return {"id": option, "text": f"{_name(n)}: {'no value' if v is None else _show(v, _cell_unit(n))}"}
    return {"id": option, "text": f"{n.get('name') or n['ticker']} ({n['ticker']})"}


def build_pack(firm: Firm, plan: Plan, resolved: Resolved | None = None) -> QAPack:
    """The facts for one question, or the reason there are none."""
    r = resolved or resolve(firm, plan)
    pack = QAPack(plan.type, "answered", r.subject, notes=list(r.notes), not_checked=list(firm.not_checked))
    if r.outcome != "found":
        pack.outcome, pack.message = r.outcome, r.message
        pack.options = [_option(firm, o) for o in r.options]
        return pack
    if plan.type == "lineage":
        _lineage(pack, firm, r.subject)
    elif plan.type == "impact":
        _impact(pack, firm, r.subject)
    elif plan.type == "why_held":
        _why_held(pack, firm, r.ticker, r.quarter)
        pack.subject = pack.facts[0].node
    else:
        _approval(pack, firm, r.ticker)
        pack.subject = f"company:{r.ticker}" if r.ticker else None
    pack.warnings = _warnings(pack, firm, r.ticker)
    return pack
