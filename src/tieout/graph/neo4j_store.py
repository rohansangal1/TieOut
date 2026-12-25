"""Load a built graph into Neo4j and run three of the product queries in Cypher.

The database client: with src/tieout/data/ and src/tieout/llm/, the only code that opens network
connections (CLAUDE.md rule 8). Needs `pip install -e ".[graph]"` and `docker compose up -d`.

Every node gets the label :Node plus its schema label, a `uid` of "<tenant>|<id>" with a uniqueness
constraint (works on Neo4j Community), and `tenant_id`. Loading a tenant first deletes that tenant's
old graph, so a re-load is a clean replace. Labels and relationship types are checked against the
schema before they are written into a query, since Cypher cannot take them as parameters.
"""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path
from typing import Any

from tieout.config import dotenv_value

LABELS = {
    "Firm",
    "Person",
    "Company",
    "DataSource",
    "Workbook",
    "WorkbookVersion",
    "Sheet",
    "Concept",
    "Cell",
    "Range",
    "ExternalRef",
    "Decision",
    "Trade",
    "Position",
    "RiskLimit",
    "Document",
    "Email",
}
RELS = {
    "DEPENDS_ON",
    "SOURCED_FROM",
    "PART_OF",
    "IN_SHEET",
    "IN_VERSION",
    "VERSION_OF",
    "PREVIOUS_VERSION",
    "MODELS",
    "AUTHORED_BY",
    "JUSTIFIED_BY",
    "MADE_BY",
    "RESULTED_IN",
    "EXECUTED_BY",
    "CHANGES",
    "IN_COMPANY",
    "COUNTS_AGAINST",
    "CITES",
    "ABOUT",
    "ATTACHES",
    "SENT_TO",
}
BATCH = 2000
MAX_DEPTH = 25

LINEAGE = f"""
MATCH (c:Node {{uid: $uid}})-[:DEPENDS_ON*1..{MAX_DEPTH}]->(src:Node)
WHERE NOT (src)-[:DEPENDS_ON]->() AND NOT src:Range
RETURN DISTINCT src.id AS id, src.name AS name, src.value AS value ORDER BY id
"""
RIPPLE = f"""
MATCH (c:Node {{uid: $uid}})<-[:DEPENDS_ON*0..{MAX_DEPTH}]-(x:Cell)
OPTIONAL MATCH (x)<-[:CITES]-(d:Node)
OPTIONAL MATCH (d)-[:RESULTED_IN]->(t:Trade)
RETURN x.id AS cell, x.name AS name, collect(DISTINCT d.id) AS cited_by, collect(DISTINCT t.id) AS trades
ORDER BY cell
"""
UNAPPROVED = """
MATCH (t:Trade {tenant_id: $tenant})
WHERE NOT (:Decision)-[:RESULTED_IN]->(t)
RETURN t.id AS id, t.side AS side, t.ticker AS ticker, t.date AS date ORDER BY id
"""


class GraphStoreError(RuntimeError):
    pass


def settings(root: Path | None = None) -> dict[str, str]:
    def get(k: str, default: str) -> str:
        return os.environ.get(k) or dotenv_value(k, root) or default

    return {
        "uri": get("NEO4J_URI", "bolt://localhost:7687"),
        "user": get("NEO4J_USER", "neo4j"),
        "password": get("NEO4J_PASSWORD", "change-me-please"),
    }


def connect(root: Path | None = None, wait_seconds: float = 120.0):
    """Connect, waiting while Neo4j starts up.

    Right after `docker compose up -d` the port is open but the database is still booting (and, on the
    first start, downloading its plugins), so connections are reset. Retry until `wait_seconds` pass.
    Wrong credentials fail at once.
    """
    import sys
    import time

    try:
        from neo4j import GraphDatabase
        from neo4j.exceptions import AuthError, ServiceUnavailable
    except ImportError as exc:
        raise GraphStoreError('The neo4j driver is not installed. Run: pip install -e ".[graph]"') from exc
    s = settings(root)
    driver = GraphDatabase.driver(s["uri"], auth=(s["user"], s["password"]))
    deadline = time.monotonic() + wait_seconds
    told = False
    while True:
        try:
            driver.verify_connectivity()
            return driver
        except AuthError as exc:
            driver.close()
            raise GraphStoreError(
                f"Neo4j rejected the user name or password ({exc}). The database keeps the password it was first "
                "started with; see docs/graph.md."
            ) from exc
        except (ServiceUnavailable, OSError) as exc:
            if time.monotonic() >= deadline:
                driver.close()
                raise GraphStoreError(
                    f"Cannot reach Neo4j at {s['uri']} after {wait_seconds:.0f}s. Is it running? "
                    f"Check with: docker compose logs neo4j --tail 30 ({exc})"
                ) from exc
            if not told:
                print("Waiting for Neo4j to start (the first start downloads plugins)...", file=sys.stderr)
                told = True
            time.sleep(3)


def _uid(tenant: str, nid: str) -> str:
    return f"{tenant}|{nid}"


def _props(d: dict, skip: tuple[str, ...]) -> dict:
    return {k: v for k, v in d.items() if k not in skip and v is not None}


def statements(graph: dict) -> list[tuple[str, dict[str, Any]]]:
    """The Cypher statements (with parameters) that load `graph`. Separate from running them, for tests."""
    tenant = graph["tenant_id"]
    out: list[tuple[str, dict[str, Any]]] = [
        ("CREATE CONSTRAINT node_uid IF NOT EXISTS FOR (n:Node) REQUIRE n.uid IS UNIQUE", {}),
        ("CREATE INDEX node_tenant IF NOT EXISTS FOR (n:Node) ON (n.tenant_id)", {}),
    ]
    by_label: dict[str, list[dict]] = defaultdict(list)
    for n in graph["nodes"]:
        if n["label"] not in LABELS:
            raise GraphStoreError(f"unknown label {n['label']!r}")
        by_label[n["label"]].append({"uid": _uid(tenant, n["id"]), "props": _props(n, ("label",))})
    for label, rows in sorted(by_label.items()):
        q = f"UNWIND $rows AS row MERGE (n:Node {{uid: row.uid}}) SET n = row.props, n.uid = row.uid SET n:{label}"
        out += [(q, {"rows": rows[i : i + BATCH]}) for i in range(0, len(rows), BATCH)]
    by_rel: dict[str, list[dict]] = defaultdict(list)
    for e in graph["edges"]:
        if e["rel"] not in RELS:
            raise GraphStoreError(f"unknown relationship {e['rel']!r}")
        by_rel[e["rel"]].append(
            {"src": _uid(tenant, e["src"]), "dst": _uid(tenant, e["dst"]), "props": _props(e, ("src", "rel", "dst"))}
        )
    for rel, rows in sorted(by_rel.items()):
        q = (
            "UNWIND $rows AS row MATCH (a:Node {uid: row.src}) MATCH (b:Node {uid: row.dst}) "
            f"MERGE (a)-[r:{rel}]->(b) SET r = row.props"
        )
        out += [(q, {"rows": rows[i : i + BATCH]}) for i in range(0, len(rows), BATCH)]
    return out


def load(driver, graph: dict) -> dict[str, int]:
    """Replace this tenant's graph in Neo4j with `graph`."""
    tenant = graph["tenant_id"]
    with driver.session() as s:
        while True:  # delete the tenant's old graph in batches
            deleted = s.run(
                "MATCH (n:Node {tenant_id: $t}) WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS c", t=tenant
            ).single()["c"]
            if not deleted:
                break
        for q, params in statements(graph):
            s.run(q, **params).consume()
        nodes = s.run("MATCH (n:Node {tenant_id: $t}) RETURN count(n) AS c", t=tenant).single()["c"]
        rels = s.run("MATCH (n:Node {tenant_id: $t})-[r]->() RETURN count(r) AS c", t=tenant).single()["c"]
    return {"nodes": nodes, "edges": rels}


def run_query(driver, name: str, tenant: str, node: str | None = None) -> list[dict]:
    q = {"lineage": LINEAGE, "ripple": RIPPLE, "unapproved-trades": UNAPPROVED}[name]
    with driver.session() as s:
        return [r.data() for r in s.run(q, uid=_uid(tenant, node or ""), tenant=tenant)]
