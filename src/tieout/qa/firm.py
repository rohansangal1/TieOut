"""Everything about a firm that answering questions needs, loaded once."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.files import read_json
from tieout.graph.build import build_graph
from tieout.graph.query import Index
from tieout.parser.workbook import parse_path
from tieout.review.rules import Finding, review_firm


class Firm:
    def __init__(self, root: Path, tenant: str = "default"):
        self.root = Path(root)
        parsed = parse_path(self.root / "models")
        graph = build_graph(self.root, tenant=tenant, parsed=parsed)
        self.ix = Index(graph)
        self.not_checked: list[str] = []  # files that could not be read or compared (CLAUDE.md rule 12)
        self.findings: list[Finding] = review_firm(self.root, parsed, self.not_checked)
        self.not_checked = list(dict.fromkeys([*self.not_checked, *graph["notes"]]))
        self.limits: dict[str, Any] = read_json(self.root / "portfolio" / "risk_limits.json", {})
        self.quoted = {(e["src"], e["dst"]): e.get("quoted_value") for e in graph["edges"] if e["rel"] == "CITES"}

        self.companies: dict[str, str | None] = {}  # ticker -> name, if a document gives it
        self.versions: dict[str, dict[int, dict]] = defaultdict(dict)  # ticker -> version -> node
        self.cells: dict[str, list[dict]] = defaultdict(list)  # "TICKER:v3" -> cell nodes
        self.hidden: set[str] = set()  # sheet ids
        self.linked: set[str] = set()  # sheet ids that read from or feed another sheet
        for nid, n in self.ix.nodes.items():
            if n["label"] == "Company":
                self.companies[n["ticker"]] = n.get("name")
            elif n["label"] == "WorkbookVersion":
                self.versions[nid.split(":")[1]][n["version"]] = n
            elif n["label"] == "Cell":
                self.cells[":".join(nid.split(":")[1:3])].append(n)
            elif n["label"] == "Sheet" and n.get("hidden"):
                self.hidden.add(nid)
        for cells in self.cells.values():
            for n in cells:
                here = self.sheet_id(n["id"])
                for dst in self.ix.out[n["id"]].get("DEPENDS_ON", []):
                    if dst.startswith(("cell:", "range:")) and (there := self.sheet_id(dst)) != here:
                        self.linked |= {here, there}
        self.quarters = sorted({n["quarter"] for n in self.ix.nodes.values() if n["label"] == "Position"})

    def sheet_id(self, cell: str) -> str:
        _, ticker, version, ref = cell.split(":", 3)
        return f"sheet:{ticker}:{version}:{ref.rsplit('!', 1)[0]}"

    def upstream(self, cell: str) -> list[str]:
        return self.ix.walk(cell, "DEPENDS_ON", "out")
