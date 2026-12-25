"""Knowledge graph: build from files, score against the answer key, queries in memory and Cypher."""

import csv
import json
import os
from pathlib import Path

import pytest

from tieout.eval.graph_eval import run as eval_graph
from tieout.graph.build import Graph, _names, build_graph
from tieout.graph.neo4j_store import GraphStoreError, statements
from tieout.graph.query import Index, lineage, ripple, unapproved_trades, why_held
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def firm(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("graph") / "firm"
    generate(out, seed=4, universe="seed", root=ROOT)
    return out


@pytest.fixture(scope="module")
def graph(firm) -> dict:
    return build_graph(firm, tenant="t1")


def test_every_node_has_a_tenant_and_edges_point_at_nodes(graph):
    ids = {n["id"] for n in graph["nodes"]}
    assert all(n["tenant_id"] == "t1" for n in graph["nodes"])
    assert all(e["src"] in ids and e["dst"] in ids for e in graph["edges"])


def test_graph_matches_answer_key_where_files_record_it(firm):
    s = eval_graph(firm=firm)
    exact = [
        "DEPENDS_ON",
        "VERSION_OF",
        "PREVIOUS_VERSION",
        "IN_VERSION",
        "RESULTED_IN",
        "EXECUTED_BY",
        "CHANGES",
        "IN_COMPANY",
        "COUNTS_AGAINST",
        "SENT_TO",
        "ATTACHES",
        "JUSTIFIED_BY",
    ]
    for rel in exact:
        assert s["edges"][rel]["recall"] == 1.0 and s["edges"][rel]["precision"] == 1.0, rel
    for label in ("Cell", "WorkbookVersion", "Trade", "Decision", "Document", "Email", "Position"):
        assert s["nodes"][label]["recall"] == 1.0, label
    assert s["edges"]["CITES"]["recall"] >= 0.95  # misses are numbers that planted bugs make unmatchable
    assert s["nodes"]["Person"]["precision"] == 1.0  # "priya_nataraj" and "Priya Natarajan" are one person
    assert "Concept" in s["scored_elsewhere"] and "PART_OF" in s["scored_elsewhere"]


def test_execution_emails_do_not_cite_the_share_price_input(graph):
    # "bought at an average $47.77" equals the model's share price, but is not a citation of it
    cites = [e for e in graph["edges"] if e["rel"] == "CITES" and e["src"].startswith("email:")]
    nodes = {n["id"]: n for n in graph["nodes"]}
    executed = {
        n["id"] for n in nodes.values() if n["label"] == "Email" and (n.get("subject") or "").startswith("Executed")
    }
    assert executed and not any(e["src"] in executed for e in cites)


def _trade_ids(firm: Path, quarter: str, ticker: str) -> set[str]:
    with open(firm / "portfolio" / "trades.csv", newline="") as f:
        return {
            f"trade:{r['trade_id']}" for r in csv.DictReader(f) if r["quarter"] == quarter and r["ticker"] == ticker
        }


def test_queries_follow_the_qntc_bug_to_the_sale(firm, graph):
    # trade ids depend on where the generator put its bugs, so they are looked up, not hard-coded
    ix = Index(graph)
    r = ripple(ix, "cell:QNTC:v3:Valuation!C9")
    assert {c["name"].split(" (")[0] for c in r["key_cells"]} >= {"Target price", "Upside"}
    assert "documents/committee_notes/2025Q3_committee.md" in [d["path"] for d in r["documents"]]
    qntc_q3 = _trade_ids(firm, "2025Q3", "QNTC")
    assert qntc_q3 and qntc_q3 <= {t["id"] for t in r["trades"]}
    lin = lineage(ix, "cell:QNTC:v3:Valuation!C16")
    assert any(i.get("name") == "WACC" for i in lin["inputs"])
    planted = [
        b for b in json.loads((firm / "answer_key" / "bugs.json").read_text()) if b["type"] == "trade_without_approval"
    ]
    assert [t["id"] for t in unapproved_trades(ix)] == [b["node"] for b in planted]
    with pytest.raises(KeyError):
        ripple(ix, "cell:NOPE:v1:A!A1")


def test_ripple_leaves_out_decisions_that_do_not_quote_an_affected_number(graph):
    # nothing in the model reads this input, though a decision was based on the same model version
    r = ripple(graph, "cell:QNTC:v3:Inputs!C7")
    assert Index(graph).inn["wbv:QNTC:v3"].get("JUSTIFIED_BY")
    assert r["downstream_cells"] == 0 and r["decisions"] == [] and r["trades"] == []


def test_company_names_come_from_headings_and_table_cells_only():
    text = (
        "# Investment memo: Quanta Circuits (QNTC)\n"
        "We prefer Harborview Grocers (HBVG) to its peers.\n"
        "| Johnson & Johnson (JNJ) | 10.5% |\n"
        "| WALT DISNEY CO/ (DIS) | up (EPS) |\n"
    )
    assert _names(text, ["QNTC", "HBVG", "JNJ", "DIS"]) == [
        ("QNTC", "Quanta Circuits"),
        ("JNJ", "Johnson & Johnson"),
        ("DIS", "WALT DISNEY CO/"),
    ]


def _tiny_holding() -> dict:
    """One company bought, sold, and bought again, with gaps in the records."""
    g = Graph("t1")
    g.node("company:AAA", "Company", ticker="AAA")
    g.node("company:BBB", "Company", ticker="BBB")
    for q in ("2025Q1", "2025Q3", "2025Q4"):
        g.edge(g.node(f"position:AAA:{q}", "Position", quarter=q), "IN_COMPANY", "company:AAA")
    g.edge(g.node("position:BBB:2025Q2", "Position", quarter="2025Q2"), "IN_COMPANY", "company:BBB")
    for q in ("2025Q1", "2025Q3"):
        g.edge(g.node(f"doc:memo:{q}", "Document", kind="memo", quarter=q), "ABOUT", "company:AAA")
    g.node("decision:2025Q4:AAA", "Decision", ticker="AAA", quarter="2025Q4", action="hold")
    g.node("wbv:AAA:v4", "WorkbookVersion")
    g.edge("decision:2025Q4:AAA", "JUSTIFIED_BY", "wbv:AAA:v4")
    for sheet in ("Valuation", "old_DCF"):
        g.node(f"cell:AAA:v4:{sheet}!C18", "Cell", name="Upside", sheet=sheet, value=0.1)
    g.node("cell:AAA:v4:Valuation!C16", "Cell", name="Target price (USD)", sheet="Valuation", value=50.0)
    g.edge(g.node("trade:9", "Trade", date="2025-10-05"), "CHANGES", "position:AAA:2025Q3")
    return g.to_dict()


def test_why_held_starts_at_the_current_holding_and_leaves_gaps_empty():
    r = why_held(_tiny_holding(), "AAA")
    assert r["held"] and r["held_since"] == "2025Q3"  # the 2025Q1 purchase was sold
    assert [m["id"] for m in r["memos"]] == ["doc:memo:2025Q3"]
    assert r["opening_decision"] is None and r["latest_decision"]["action"] == "hold"
    assert r["unapproved_trades"] == ["trade:9"]
    assert r["upside"] is None  # two tabs have an "Upside" row and nothing says which is current
    assert r["target_price"]["value"] == 50.0
    g = _tiny_holding()
    # quoting the upside itself, or only the target price on the same tab, settles it
    for quoted in ("C18", "C16"):
        edge = {"src": "decision:2025Q4:AAA", "rel": "CITES", "dst": f"cell:AAA:v4:Valuation!{quoted}"}
        got = why_held({**g, "edges": [*g["edges"], edge]}, "AAA")
        assert got["upside"]["id"] == "cell:AAA:v4:Valuation!C18"


def test_why_held_when_not_held():
    r = why_held(_tiny_holding(), "BBB")
    assert not r["held"] and r["quarter"] == "2025Q4" and r["last_held"] == "2025Q2"
    assert not why_held(_tiny_holding(), "AAA", "2025Q2")["held"]
    with pytest.raises(KeyError):
        why_held(_tiny_holding(), "ZZZ")


def test_person_merge_needs_a_clear_match():
    g = Graph("t")
    a = g.person("priya_nataraj@fund.example")
    assert g.person("Priya Natarajan") == a  # shortened email account
    assert g.person("Priya Patel") != a  # same first name, different person
    assert g.person("Sam Ok") != g.person("sam_okafor@fund.example")  # too short to trust


def test_cypher_statements_are_batched_and_label_checked(graph):
    st = statements(graph)
    assert st[0][0].startswith("CREATE CONSTRAINT")
    loaded = sum(len(p["rows"]) for q, p in st if "MERGE (n:Node" in q)
    assert loaded == len(graph["nodes"])
    assert sum(len(p["rows"]) for q, p in st if "MERGE (a)-[r:" in q) == len(graph["edges"])
    assert all(len(p.get("rows", [])) <= 2000 for _, p in st)
    with pytest.raises(GraphStoreError):
        statements({**graph, "nodes": [{"id": "x", "label": "Evil`) DETACH DELETE n //", "tenant_id": "t1"}]})


@pytest.mark.skipif(os.environ.get("TIEOUT_NEO4J_TEST") != "1", reason="set TIEOUT_NEO4J_TEST=1 with Neo4j running")
def test_neo4j_round_trip_matches_memory_queries(graph):
    from tieout.graph.neo4j_store import connect, load, run_query

    with connect(ROOT) as driver:
        counts = load(driver, graph)
        assert counts["nodes"] == len(graph["nodes"]) and counts["edges"] == len(graph["edges"])
        ix = Index(graph)
        trades = run_query(driver, "unapproved-trades", "t1")
        assert [t["id"] for t in trades] == [t["id"] for t in unapproved_trades(ix)]
        node = "cell:QNTC:v3:Valuation!C16"
        cy = sorted(r["id"] for r in run_query(driver, "lineage", "t1", node))
        assert cy == sorted(i["id"] for i in lineage(ix, node)["inputs"])
        # a cell that feeds the target price, an input, and an input nothing uses
        for node in ("cell:QNTC:v3:Valuation!C9", "cell:QNTC:v3:Inputs!C24", "cell:QNTC:v3:Inputs!C7"):
            rows, mem = run_query(driver, "ripple", "t1", node), ripple(ix, node)
            assert len(rows) - 1 == mem["downstream_cells"]
            cited = {d for r in rows for d in r["cited_by"]}
            assert cited == {d["id"] for k in ("documents", "emails", "decisions") for d in mem[k]}
            assert {t for r in rows for t in r["trades"]} == {t["id"] for t in mem["trades"]}
        assert mem["decisions"] == []
