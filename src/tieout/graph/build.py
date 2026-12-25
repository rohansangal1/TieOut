"""Build the knowledge graph (docs/graph-schema.md) from a firm folder.

Inputs, all things a fund has: models/ (parsed workbooks), portfolio/ (trades, positions, risk
limits), documents/ (memos, committee notes, investor letters) and comms/emails.jsonl.

What it builds, and how sure each part is:
- Workbook layer (Company, Workbook, WorkbookVersion, Sheet, Cell, ExternalRef; MODELS, VERSION_OF,
  PREVIOUS_VERSION, IN_VERSION, DEPENDS_ON): exact, from the parser. Cells also get IN_SHEET to their
  sheet, a product extension kept so queries need not go through concepts.
- Concepts (Concept; Cell PART_OF Concept, Concept IN_SHEET Sheet): inferred by graph/concepts.py
  from layout and formula links, named from the file. Scored by `tieout eval concepts`.
- Portfolio layer (Trade, Decision, Position, RiskLimit, Person; RESULTED_IN, JUSTIFIED_BY,
  EXECUTED_BY, CHANGES, IN_COMPANY, COUNTS_AGAINST): exact where the files record it.
  JUSTIFIED_BY uses the trade's model_version column, which real blotters rarely have.
- Documents and emails (Document, Email; ABOUT, AUTHORED_BY, SENT_TO, ATTACHES, CITES): inferred.
  CITES links a number written in the text to the model cell holding that value, in the model
  version the text refers to. It is a best guess and is scored by `tieout eval graph`.
- Not built yet: DataSource, Firm, MADE_BY, SOURCED_FROM.

Every node carries tenant_id (CLAUDE.md rule 9).
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from openpyxl.utils.cell import column_index_from_string

from tieout.files import read_csv, read_json, read_text
from tieout.graph.concepts import group_concepts
from tieout.parser.workbook import parse_path
from tieout.review.diff import cell_value, model_quarter, version_chains

SCHEMA = "docs/graph-schema.md"
DOC_KINDS = {"memos": "memo", "committee_notes": "committee_note", "investor_letters": "investor_letter"}
MONEY = re.compile(r"\$\s?([\d,]+\.\d{2})(?!\d)")
PCT = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)%")
QUARTER = re.compile(r"(20\d\d)\s*Q([1-4])")
WORD = re.compile(r"[a-z]{3,}")
STOP = {"the", "and", "our", "for", "with", "from", "are", "was", "this", "that", "usd", "its", "now", "per", "about"}
MAX_HEADER = 40
CONTEXT_WORDS = 6  # words before a number that say what it is ("target price of $51.60")


def _words(text: str) -> set[str]:
    return set(WORD.findall(text.lower())) - STOP


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def person_id(who: str) -> str:
    return f"person:{slug(who.split('@')[0])}"


def _quarter_of_date(d: str) -> str | None:
    m = re.match(r"(20\d\d)-(\d\d)", d or "")
    return f"{m.group(1)}Q{(int(m.group(2)) - 1) // 3 + 1}" if m else None


def _json_safe(v: Any) -> Any:
    return v if v is None or isinstance(v, (str, int, float, bool)) else str(v)


class Graph:
    def __init__(self, tenant: str):
        self.tenant = tenant
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str, str], dict] = {}
        self.notes: list[str] = []

    def node(self, nid: str, label: str, **props: Any) -> str:
        n = self.nodes.setdefault(nid, {"id": nid, "label": label, "tenant_id": self.tenant})
        n.update({k: _json_safe(v) for k, v in props.items() if v is not None})
        return nid

    def person(self, who: str, **props: Any) -> str:
        """A Person node, reusing an existing one when the names clearly refer to the same person.

        Email accounts are often shortened names ("priya_nataraj" for Priya Natarajan): two ids are
        merged when one is a prefix of the other, both are at least 8 characters, and the first names match.
        """
        nid = person_id(who)
        if nid not in self.nodes:
            key = nid.split(":", 1)[1]
            for other in [k for k, n in self.nodes.items() if n["label"] == "Person"]:
                ok = other.split(":", 1)[1]
                short, long_ = sorted((key, ok), key=len)
                if len(short) >= 8 and long_.startswith(short) and key.split("_")[0] == ok.split("_")[0]:
                    nid = other
                    break
        return self.node(nid, "Person", **props)

    def edge(self, src: str, rel: str, dst: str, **props: Any) -> None:
        if src in self.nodes and dst in self.nodes:
            self.edges.setdefault((src, rel, dst), {}).update({k: _json_safe(v) for k, v in props.items()})

    def to_dict(self) -> dict:
        by_label: dict[str, int] = defaultdict(int)
        by_rel: dict[str, int] = defaultdict(int)
        for n in self.nodes.values():
            by_label[n["label"]] += 1
        for _, rel, _ in self.edges:
            by_rel[rel] += 1
        return {
            "schema": SCHEMA,
            "tenant_id": self.tenant,
            "counts": {
                "nodes": len(self.nodes),
                "edges": len(self.edges),
                "by_label": dict(sorted(by_label.items())),
                "by_rel": dict(sorted(by_rel.items())),
            },
            "nodes": sorted(self.nodes.values(), key=lambda n: n["id"]),
            "edges": [{"src": s, "rel": r, "dst": d, **p} for (s, r, d), p in sorted(self.edges.items())],
            "notes": self.notes,
        }


# ---------------- models ----------------


class _Models:
    """Parsed versions by ticker, with helpers to find the version a text refers to."""

    def __init__(self, g: Graph, parsed: list[dict], folder_files: set[str]):
        self.g = g
        self.by_file: dict[str, dict] = {}
        self.versions: dict[str, list[tuple[int, str | None, dict]]] = defaultdict(list)  # ticker -> (v, q, parsed)
        for ticker, chain in version_chains(parsed).items():
            seen: set[int] = set()
            for p in chain:
                v = p["identity"]["version"]
                if v in seen:
                    g.notes.append(f"{p['file']}: a second file for {ticker} v{v}; kept the first")
                    continue
                seen.add(v)
                self._add_version(ticker, p, folder_files)
            ordered = sorted(self.versions[ticker], key=lambda t: t[0])
            for (_, _, a), (_, _, b) in zip(ordered, ordered[1:], strict=False):
                g.edge(self.wbv(b), "PREVIOUS_VERSION", self.wbv(a))
        for p in parsed:
            if p.get("error"):
                g.notes.append(f"{p['file']}: not parsed ({p['error']})")
            elif not p.get("identity", {}).get("ticker") or p["identity"].get("version") is None:
                g.notes.append(f"{p['file']}: ticker or version not found in the file name; not in the graph")

    @staticmethod
    def wbv(p: dict) -> str:
        return f"wbv:{p['identity']['ticker']}:v{p['identity']['version']}"

    def cell_id(self, p: dict, cid: str) -> str:
        return f"cell:{p['identity']['ticker']}:v{p['identity']['version']}:{cid}"

    def _add_version(self, ticker: str, p: dict, folder_files: set[str]) -> None:
        g, v = self.g, p["identity"]["version"]
        q = model_quarter(p)
        company = g.node(f"company:{ticker}", "Company", ticker=ticker)
        wb = g.node(f"wb:{ticker}", "Workbook", ticker=ticker)
        g.edge(wb, "MODELS", company)
        wbv = g.node(self.wbv(p), "WorkbookVersion", version=v, quarter=q, file_name=p["file"], sha256=p.get("sha256"))
        g.edge(wbv, "VERSION_OF", wb)
        self.by_file[p["file"]] = p
        self.versions[ticker].append((v, q, p))
        for s in p.get("sheets", []):
            sid = g.node(f"sheet:{ticker}:v{v}:{s['name']}", "Sheet", name=s["name"], hidden=s["hidden"])
            g.edge(sid, "IN_VERSION", wbv)
        headers = _column_headers(p)
        for cid, c in p["cells"].items():
            if "text" in c:
                continue
            nid = g.node(
                self.cell_id(p, cid),
                "Cell",
                sheet=c["sheet"],
                addr=c["addr"],
                name=c.get("label"),
                kind="formula" if "formula" in c else "input",
                formula=c.get("formula"),
                value=cell_value(c),
                format=c.get("format"),
                value_source=_value_source(c),
                column_header=headers.get(cid),
            )
            g.edge(nid, "IN_SHEET", f"sheet:{ticker}:v{v}:{c['sheet']}")
        for concept in group_concepts(p):
            cid = g.node(
                f"concept:{ticker}:v{v}:{slug(concept['sheet'])}_r{concept['rows'][0]}",
                "Concept",
                name=concept["name"],
                named_by=concept["named_by"],
                sheet=concept["sheet"],
                section=concept["section"],
                first_row=concept["rows"][0],
                last_row=concept["rows"][1],
                cell_count=len(concept["cells"]),
            )
            g.edge(cid, "IN_SHEET", f"sheet:{ticker}:v{v}:{concept['sheet']}")
            for cell in concept["cells"]:
                g.edge(self.cell_id(p, cell), "PART_OF", cid)
        for src, dst in p.get("edges", []):
            src_id = self.node_for(p, src)
            if dst.startswith("external:"):
                target = dst.split(":", 1)[1]
                book = re.match(r"\[([^\]]+)\]", target)
                g.node(dst, "ExternalRef", target=target, exists=bool(book and book.group(1) in folder_files))
                g.edge(src_id, "DEPENDS_ON", dst)
            elif dst.startswith("whole:"):
                g.edge(src_id, "DEPENDS_ON", self.node_for(p, dst))
            elif "!" in dst and ":" not in dst.split("!")[0][-1:]:
                g.edge(src_id, "DEPENDS_ON", self.cell_id(p, dst))

    def node_for(self, p: dict, ref: str) -> str:
        """The graph id of a parsed edge end: a cell, or a Range node for a whole column, whole row or
        very large range (`whole:Data!B:B`). The range node depends on each cell that exists inside it,
        so lineage and ripple pass through it to the cells it reads."""
        if not ref.startswith("whole:"):
            return self.cell_id(p, ref)
        target = ref.split(":", 1)[1]
        sheet, rng = target.rsplit("!", 1)
        rid = f"range:{p['identity']['ticker']}:v{p['identity']['version']}:{target}"
        if rid not in self.g.nodes:
            ident = p["identity"]
            self.g.node(rid, "Range", sheet=sheet, ref=rng)
            self.g.edge(rid, "IN_SHEET", f"sheet:{ident['ticker']}:v{ident['version']}:{sheet}")
        return rid

    def older(self, p: dict) -> list[dict]:
        """Earlier versions of the same model, newest first."""
        t, v = p["identity"]["ticker"], p["identity"]["version"]
        return [q for (w, _, q) in sorted(self.versions.get(t, []), key=lambda x: -x[0]) if w < v]

    def version_for(self, ticker: str, quarter: str | None) -> dict | None:
        """The latest version of `ticker` dated at or before `quarter` (or the latest if unknown)."""
        vs = sorted(self.versions.get(ticker, []), key=lambda t: t[0])
        if not vs:
            return None
        if quarter:
            ok = [t for t in vs if t[1] and t[1] <= quarter]
            if ok:
                return ok[-1][2]
        return vs[-1][2]


# ---------------- numbers in text -> cells ----------------


def _column_headers(p: dict) -> dict[str, str]:
    """The nearest text above each number in its column ("Year 2", "FY2024A"), if there is any.

    Row labels tell what a number is; this tells which year it is for. Text further up than the section the
    number is in can be picked up by mistake, so it is a description, not proof of the period.
    """
    columns: dict[tuple[str, int], list[tuple[int, str, dict]]] = defaultdict(list)
    for cid, c in p["cells"].items():
        m = re.match(r"([A-Z]+)(\d+)$", c["addr"])
        if m:
            columns[(c["sheet"], column_index_from_string(m.group(1)))].append((int(m.group(2)), cid, c))
    out = {}
    for cells in columns.values():
        above = None
        for _, cid, c in sorted(cells, key=lambda x: x[0]):
            if "text" in c:
                above = str(c["text"]).strip()[:MAX_HEADER] or above
            elif above:
                out[cid] = above
    return out


def _value_source(c: dict) -> str | None:
    """Where a formula cell's value comes from when it is not recalculated: a data feed (add-in) value
    saved in the file. None for inputs and recalculated formulas."""
    if "feed_value" in c and "computed" not in c:
        return f"data feed: {c.get('status', 'add-in').removeprefix('add-in: ')}, value as last saved"
    return None


def _is_money(c: dict) -> bool:
    return "$" in (c.get("format") or "") or bool(re.search(r"USD\)|price", c.get("label") or "", re.I))


def _context(text: str, start: int, header: list[str] | None) -> set[str]:
    """Words that say what the number at `start` is: the words just before it, or its table column header."""
    before = re.findall(r"[A-Za-z]+", text[:start])[-CONTEXT_WORDS:]
    words = _words(" ".join(before))
    if header and text.lstrip().startswith("|"):
        col = text[:start].count("|") - 1
        if 0 <= col < len(header):
            words |= _words(header[col])
    return words


def _cites(
    models: _Models, p: dict, text: str, older: bool = True, header: list[str] | None = None
) -> list[tuple[str, float]]:
    """(cell id, quoted value) for each $ amount and percentage in `text` that a cell of `p` shows.

    A dollar amount that no cell of `p` shows is looked up in earlier versions, newest first: a
    document quoting a stale target price is then linked to the version it came from, which is what
    a ripple needs. Percentages are not, because short ones ("6.0%") match too many old cells.
    """
    if older:
        found = _cites(models, p, text, older=False, header=header)
        quoted = {round(q, 6) for _, q in found}
        for m in MONEY.finditer(text):  # dollar amounts only: short percentages match too many old cells
            val = float(m.group(1).replace(",", ""))
            if round(val, 6) in quoted:
                continue
            for prev in models.older(p):
                hits = [
                    h for h in _cites(models, prev, text, older=False, header=header) if round(h[1], 6) == round(val, 6)
                ]
                if hits:
                    found += hits
                    quoted.add(round(val, 6))
                    break
        return found
    hidden = {s["name"] for s in p.get("sheets", []) if s.get("hidden")}
    cells = [
        (cid, c)
        for cid, c in p["cells"].items()
        if "text" not in c and isinstance(cell_value(c), (int, float)) and c["sheet"] not in hidden
    ]
    out = []
    for kind, pat in (("money", MONEY), ("pct", PCT)):
        for m in pat.finditer(text):
            raw = m.group(1).replace(",", "")
            dec = len(raw.split(".")[1]) if "." in raw else 0
            quoted = float(raw)
            hits = []
            for cid, c in cells:
                v = float(cell_value(c))
                if kind == "money" and _is_money(c) and round(v, 2) == quoted:
                    hits.append((cid, c))
                elif kind == "pct" and "%" in (c.get("format") or "") and round(v * 100, dec) == quoted:
                    hits.append((cid, c))
            # the number must be described like the cell: its context shares a word with the cell's label.
            # Without this, a trade price equal to the model's share-price input would count as a citation.
            context = _context(text, m.start(), header)
            scored = [(len(context & _words(c.get("label") or "")), cid) for cid, c in hits]
            scored = [x for x in scored if x[0] > 0]
            if not scored:
                continue
            best = max(scored, key=lambda x: (x[0], -len(x[1])))[1]
            out.append((models.cell_id(p, best), quoted / 100 if kind == "pct" else quoted))
    return out


# ---------------- portfolio ----------------


def _num(x: str) -> float | int | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return int(v) if v.is_integer() else v


def _portfolio(g: Graph, firm: Path) -> None:
    pf = firm / "portfolio"
    limits = read_json(pf / "risk_limits.json", {})
    position_limits = []
    for key, threshold in limits.items():
        m = re.match(r"(max_(?:single_name|sector))_pct$", key)
        if m:  # limits that apply to a position; cash and hold rules are firm-level
            position_limits.append(g.node(f"limit:{m.group(1)}", "RiskLimit", kind=key, threshold=threshold))
    positions = {}
    for row in read_csv(pf / "positions.csv"):
        pid = g.node(
            f"position:{row['ticker']}:{row['quarter']}",
            "Position",
            shares=_num(row["shares"]),
            market_value=_num(row["market_value"]),
            weight=_num(row["weight"]),
            quarter=row["quarter"],
        )
        company = g.node(f"company:{row['ticker']}", "Company", ticker=row["ticker"], sector=row.get("sector"))
        g.edge(pid, "IN_COMPANY", company)
        for lim in position_limits:
            g.edge(pid, "COUNTS_AGAINST", lim)
        positions[(row["quarter"], row["ticker"])] = pid
    for row in read_csv(pf / "trades.csv"):
        tid = g.node(
            f"trade:{row['trade_id']}",
            "Trade",
            side=row["side"],
            shares=_num(row["shares"]),
            price=_num(row["price"]),
            date=row["date"],
            notional=_num(row.get("notional")),
            ticker=row["ticker"],
        )
        if row.get("trader"):
            g.edge(tid, "EXECUTED_BY", g.person(row["trader"]))
        if (row.get("quarter"), row["ticker"]) in positions:
            g.edge(tid, "CHANGES", positions[(row["quarter"], row["ticker"])])
        if row.get("decision_id"):
            dec = row["decision_id"] if row["decision_id"].startswith("decision:") else f"decision:{row['decision_id']}"
            g.node(dec, "Decision", quarter=row.get("quarter"), ticker=row["ticker"])
            g.edge(dec, "RESULTED_IN", tid)
            if row.get("model_version", "").startswith("wbv:"):
                g.edge(dec, "JUSTIFIED_BY", row["model_version"])


# ---------------- documents and emails ----------------


def _names(text: str, tickers: list[str]) -> list[tuple[str, str]]:
    """(ticker, company name) wherever a heading or a table cell reads "Quanta Circuits (QNTC)".

    Running text is not used: in "we prefer Quanta Circuits (QNTC)" nothing marks where the name starts.
    """
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            parts = [line.lstrip("# ").rsplit(": ", 1)[-1]]
        elif line.startswith("|"):
            parts = line.strip().strip("|").split("|")
        else:
            continue
        for part in parts:
            m = re.fullmatch(r"\s*(.*\w.*?)\s*\(([A-Z][A-Z0-9.\-]*)\)\s*", part)
            if m and m.group(2) in tickers:
                out.append((m.group(2), m.group(1)))
    return out


def _documents(g: Graph, firm: Path, models: _Models) -> None:
    tickers = sorted(models.versions)
    names: dict[str, Counter] = defaultdict(Counter)
    for folder, kind in DOC_KINDS.items():
        d = firm / "documents" / folder
        for path in sorted(d.glob("*.md")) if d.exists() else []:
            text = read_text(path)
            for t, name in _names(text, tickers):
                names[t][name] += 1
            stem = re.sub(r"_(initiation|committee|letter)$", "", path.stem)
            qm = QUARTER.search(path.stem) or QUARTER.search(text)
            quarter = f"{qm.group(1)}Q{qm.group(2)}" if qm else None
            date = re.search(r"\*\*Date:\*\*\s*(\S+)", text)
            did = g.node(
                f"doc:{kind}:{stem}",
                "Document",
                kind=kind,
                path=str(path.relative_to(firm)),
                quarter=quarter,
                date=date.group(1) if date else None,
            )
            author = re.search(r"\*\*(?:Analyst|Prepared by|Author):\*\*\s*(.+)", text)
            if author:
                g.edge(did, "AUTHORED_BY", g.person(author.group(1), name=author.group(1).strip()))
            mentioned = [t for t in tickers if re.search(rf"\b{t}\b", text)]
            for t in mentioned:
                g.edge(did, "ABOUT", f"company:{t}")
            model = re.search(r"\*\*Model:\*\*\s*(.+?)\s*\(version", text)
            header: list[str] | None = None
            for line in text.splitlines():
                if line.startswith("|") and "---" not in line and not re.search(r"\d", line):
                    header = [c.strip() for c in line.strip().strip("|").split("|")]
                elif not line.startswith("|"):
                    header = None
                in_line = [t for t in mentioned if re.search(rf"\b{t}\b", line)]
                if not in_line and kind == "memo" and len(mentioned) == 1:
                    in_line = mentioned  # a memo is about one company; its lines rarely repeat the ticker
                for t in in_line:
                    p = models.by_file.get(model.group(1)) if (model and kind == "memo") else None
                    p = p or models.version_for(t, quarter)
                    if p is None:
                        continue
                    for cell, quoted in _cites(models, p, line, header=header):
                        g.edge(did, "CITES", cell, quoted_value=quoted)
                    if kind == "committee_note" and line.startswith("|"):
                        _decision_row(g, models, line, t, quarter, p, header)
    for t, seen in names.items():  # the most common spelling
        g.node(f"company:{t}", "Company", name=seen.most_common(1)[0][0])


def _decision_row(
    g: Graph, models: _Models, line: str, ticker: str, quarter: str | None, p: dict, header: list[str] | None
) -> None:
    cols = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cols) < 3 or cols[0] != ticker or not quarter:
        return
    action = cols[1].lower()
    if action not in ("buy", "add", "hold", "trim", "sell"):
        return
    dec = g.node(
        f"decision:{quarter}:{ticker}",
        "Decision",
        action=action,
        quarter=quarter,
        ticker=ticker,
        rationale=cols[-1] if len(cols) >= 5 else None,
    )
    cites = _cites(models, p, line, header=header)
    for cell, quoted in cites:
        g.edge(dec, "CITES", cell, quoted_value=quoted)
    if cites:
        g.edge(dec, "JUSTIFIED_BY", models.wbv(p))


def _emails(g: Graph, firm: Path, models: _Models) -> None:
    path = firm / "comms" / "emails.jsonl"
    if not path.exists():
        return
    tickers = sorted(models.versions)
    for n, line in enumerate(read_text(path).splitlines(), 1):
        if not line.strip():
            continue
        e = json.loads(line)
        eid = g.node(str(e.get("id") or f"email:{n}"), "Email", subject=e.get("subject"), date=e.get("date"))
        if e.get("from"):
            g.edge(eid, "AUTHORED_BY", g.person(e["from"], email=e["from"]))
        for to in e.get("to") or []:
            g.edge(eid, "SENT_TO", g.person(to, email=to))
        attached = [models.by_file[Path(a).name] for a in e.get("attachments") or [] if Path(a).name in models.by_file]
        for p in attached:
            g.edge(eid, "ATTACHES", models.wbv(p))
        text = f"{e.get('subject', '')}\n{e.get('body', '')}"
        targets = attached or [
            p
            for t in tickers
            if re.search(rf"\b{t}\b", text)
            if (p := models.version_for(t, _quarter_of_date(e.get("date"))))
        ]
        for p in targets:
            for cell, quoted in _cites(models, p, e.get("body", "")):
                g.edge(eid, "CITES", cell, quoted_value=quoted)


# ---------------- entry point ----------------


def build_graph(firm: Path, tenant: str = "default", parsed: list[dict] | None = None) -> dict:
    """The firm's knowledge graph as {"nodes": [...], "edges": [...], "counts": ..., "notes": [...]}."""
    firm = Path(firm)
    g = Graph(tenant)
    parsed = parsed if parsed is not None else parse_path(firm / "models")
    folder_files = {p["file"] for p in parsed}
    models = _Models(g, parsed, folder_files)
    _emails(g, firm, models)  # first: email accounts give the canonical person ids
    _portfolio(g, firm)
    _documents(g, firm, models)
    return g.to_dict()
