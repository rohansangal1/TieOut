"""Bundle a generated firm into one self-contained HTML page.

The page reads the answer key for display only. Tools under test (parser,
agent) still never read answer_key/.
"""

from __future__ import annotations

import csv
import html as html_lib
import json
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).with_name("template.html")

# How information flows along each relationship: (rel, direction).
#   "dst_to_src": the destination feeds the source (src depends on, cites or is justified by dst)
#   "src_to_dst": the source feeds the destination (a decision results in a trade)
FLOW = {
    "DEPENDS_ON": "dst_to_src",
    "SOURCED_FROM": "dst_to_src",
    "CITES": "dst_to_src",
    "JUSTIFIED_BY": "dst_to_src",
    "ATTACHES": "dst_to_src",
    "PREVIOUS_VERSION": "dst_to_src",
    "RESULTED_IN": "src_to_dst",
    "CHANGES": "src_to_dst",
    "COUNTS_AGAINST": "src_to_dst",
}
# Cells other artifacts care about most, used for the company view
KEY_CELLS = {
    "revenue": "Inputs!C5",
    "operating_income": "Inputs!C6",
    "shares": "Inputs!C9",
    "net_debt": "Inputs!C10",
    "growth_y1": "Inputs!D14",
    "margin_y5": "Inputs!H15",
    "wacc": "Inputs!C24",
    "price": "Inputs!C26",
    "target": "Valuation!C16",
    "upside": "Valuation!C18",
}


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _display_name(n: dict[str, Any]) -> str:
    label, nid = n["label"], n["id"]
    if label == "Cell":
        _, t, v, ref = nid.split(":", 3)
        return f"{t} {v} {ref} · {n.get('name', '')}"
    if label == "Range":
        _, t, v, ref = nid.split(":", 3)
        return f"{t} {v} {ref} (range)"
    if label == "WorkbookVersion":
        return n.get("file_name", nid)
    if label == "Decision":
        _, q, t = nid.split(":")
        return f"{q} {t}: {n.get('action', '')}"
    if label == "Trade":
        return f"Trade {nid.split(':')[1]}: {n.get('side', '')} {n.get('shares', 0):,}"
    if label == "Position":
        _, t, q = nid.split(":")
        return f"{t} position {q}"
    if label == "Document":
        return n.get("path", nid).rsplit("/", 1)[-1]
    if label == "Email":
        return n.get("subject", nid)
    if label in ("Person", "Company", "Firm"):
        return n.get("name", nid)
    if label == "RiskLimit":
        return f"{n.get('kind', nid)} ({n.get('threshold')})"
    return nid


def build_payload(firm: Path) -> dict[str, Any]:
    firm = Path(firm)
    ak = firm / "answer_key"
    graph = json.loads((ak / "graph.json").read_text())
    manifest = json.loads((ak / "manifest.json").read_text())
    bugs = json.loads((ak / "bugs.json").read_text())
    mess = json.loads((ak / "mess.json").read_text())

    nodes = graph["nodes"]
    index = {n["id"]: i for i, n in enumerate(nodes)}
    rels = sorted({e["rel"] for e in graph["edges"]})
    rel_code = {r: i for i, r in enumerate(rels)}
    up: list[list] = [[] for _ in nodes]
    down: list[list] = [[] for _ in nodes]
    ctx: list[list] = [[] for _ in nodes]
    for e in graph["edges"]:
        s, d = index[e["src"]], index[e["dst"]]
        q = e.get("quoted_value")
        direction = FLOW.get(e["rel"])
        if direction == "dst_to_src":
            up[s].append([d, rel_code[e["rel"]], q])
            down[d].append([s, rel_code[e["rel"]], q])
        elif direction == "src_to_dst":
            up[d].append([s, rel_code[e["rel"]], q])
            down[s].append([d, rel_code[e["rel"]], q])
        else:
            ctx[s].append([d, rel_code[e["rel"]], 0])  # 0 = outgoing
            ctx[d].append([s, rel_code[e["rel"]], 1])  # 1 = incoming

    skip = {"id", "label", "cells"}
    compact_nodes = [
        {"id": n["id"], "l": n["label"], "n": _display_name(n), "p": {k: v for k, v in n.items() if k not in skip}}
        for n in nodes
    ]

    # Companies: key cells per model version
    companies = []
    for n in nodes:
        if n["label"] != "Company":
            continue
        t = n["id"].split(":", 1)[1]
        versions = []
        v = 1
        while f"wbv:{t}:v{v}" in index:
            wbv = nodes[index[f"wbv:{t}:v{v}"]]
            row = {"v": v, "quarter": wbv.get("quarter"), "file": wbv.get("file_name"), "node": index[wbv["id"]]}
            for key, cell in KEY_CELLS.items():
                cid = f"cell:{t}:v{v}:{cell}"
                row[key] = nodes[index[cid]].get("value") if cid in index else None
            row["target_node"] = index.get(f"cell:{t}:v{v}:Valuation!C16")
            versions.append(row)
            v += 1
        if versions:
            companies.append(
                {
                    "ticker": t,
                    "name": n.get("name"),
                    "sector": n.get("sector"),
                    "fictional": n.get("fictional"),
                    "versions": versions,
                }
            )

    portfolio = firm / "portfolio"
    exposures = {p.stem.replace("exposure_", ""): _read_csv(p) for p in sorted(portfolio.glob("exposure_*.csv"))}
    trades = _read_csv(portfolio / "trades.csv")
    for t in trades:
        t["node"] = index.get(f"trade:{t['trade_id']}")
        t["decision_node"] = index.get(t.get("decision_id", ""))

    documents = {}
    for n in nodes:
        if n["label"] == "Document" and (firm / n.get("path", "")).is_file():
            documents[n["id"]] = (firm / n["path"]).read_text(encoding="utf-8")
    emails = {}
    emails_path = firm / "comms" / "emails.jsonl"
    if emails_path.exists():
        for line in emails_path.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            emails[e["id"]] = e

    for b in bugs:
        b["node_index"] = index.get(b.get("node"))
        b["impact_index"] = [index[x] for x in b.get("impact", []) if x in index]

    return {
        "firm": firm.name,
        "manifest": manifest,
        "rels": rels,
        "nodes": compact_nodes,
        "up": up,
        "down": down,
        "ctx": ctx,
        "companies": companies,
        "positions": _read_csv(portfolio / "positions.csv"),
        "exposures": exposures,
        "trades": trades,
        "limits": json.loads((portfolio / "risk_limits.json").read_text())
        if (portfolio / "risk_limits.json").exists()
        else {},
        "documents": documents,
        "emails": emails,
        "bugs": bugs,
        "mess": mess,
    }


def build_page(firm: Path, out: Path | None = None) -> Path:
    payload = build_payload(firm)
    data = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    title = html_lib.escape(f"Tieout explore: {Path(firm).name}")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__TIEOUT_TITLE__", title)
    html = html.replace("__TIEOUT_DATA__", data)
    out = Path(out) if out else Path(firm) / "explore.html"
    out.write_text(html, encoding="utf-8")
    return out
