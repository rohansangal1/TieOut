"""Question set for Q&A: answers come from the key, by a walk that is independent of the product's queries."""

import ast
import json
from collections import Counter
from pathlib import Path

import pytest
import yaml

from tieout.eval import qa_questions as qa
from tieout.graph.build import build_graph
from tieout.graph.query import Index, ripple, why_held
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]
WRITTEN = ROOT / qa.WRITTEN


def _generate(out: Path, seed: int, **kw) -> Path:
    generate(out, seed=seed, universe="seed", root=ROOT, **kw)
    return out


@pytest.fixture(scope="module")
def bench(tmp_path_factory) -> Path:
    """The dev firms the written questions are about, plus firm 6 (a position with no memo)."""
    root = tmp_path_factory.mktemp("qa")
    firms = [f"dev/firm_{s:03d}" for s in (1, 2, 3, 6)]
    for f in firms:
        _generate(root / f, int(f[-3:]))
    (root / "index.json").write_text(json.dumps({"splits": {"dev": {"firms": firms}}}))
    return root


@pytest.fixture(scope="module")
def keys(bench) -> dict[int, qa.Key]:
    return {s: qa.Key(bench / f"dev/firm_{s:03d}") for s in (1, 2, 3, 6)}


def test_the_key_walk_does_not_use_product_code():
    tree = ast.parse(Path(qa.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    # the bank only fills blanks in with this module's own answers (tests/test_qa_bank.py checks its imports)
    assert {m for m in imported if m and m.startswith("tieout")} == {"tieout.eval.qa_bank", "tieout.config"}


def test_every_firm_gets_20_questions_of_the_planned_mix(keys):
    for key in keys.values():
        qs = qa.template_questions(key)
        groups = [q["group"] for q in qs]
        assert {g: groups.count(g) for g in groups} == {
            "lineage": 4,
            "impact": 4,
            "why_held": 4,
            "approval": 3,
            "refuse": 5,
        }
        assert len({q["id"] for q in qs}) == 20
        assert {q["expected"]["outcome"] for q in qs} == {
            "answered",
            "none",
            "not_in_files",
            "cannot_compute",
            "unsupported",
            "ask",
        }
        assert not any("{" in q["text"] for q in qs)


def test_same_firm_gives_the_same_questions(bench, keys):
    assert qa.template_questions(qa.Key(bench / "dev/firm_001")) == qa.template_questions(keys[1])


def test_required_nodes_exist_in_the_key(bench, keys):
    for q in qa.build(bench, "dev", WRITTEN):
        nodes = keys[int(q["firm"][-3:])].nodes
        paths = {n["path"] for n in nodes.values() if n["label"] == "Document"}
        for ref in [*q["expected"]["must_cite"], *q["expected"]["options"]]:
            assert ref in nodes or ref in paths, (q["text"], ref)


def test_impact_agrees_with_what_the_generator_recorded_for_each_bug(keys):
    # bugs.json lists what each planted model bug reaches; it is written by the generator, not by this module
    checked = broken = 0
    for key in keys.values():
        path_of = {i: n.get("path", i) for i, n in key.nodes.items()}
        for b in key.bugs:
            if not (b["node"] or "").startswith("cell:"):
                continue
            _, ticker, version, cell = b["node"].split(":", 3)
            got = qa.impact(key, ticker, cell, int(version[1:]))
            reached = {
                x for name in ("outputs", "documents", "emails", "decisions") for x in got["facts"].get(name, [])
            }
            if got["outcome"] == "cannot_compute":  # no value in the file, so only cells can be followed
                assert b["node"] in key.no_value and reached == set(got["facts"]["outputs"])
                broken += 1
            else:
                assert {path_of[i] for i in b["impact"]} <= reached, b["description"]
            checked += 1
    assert checked == 28 and 0 < broken <= 4  # 7 model bugs in each of 4 firms, at most one a broken link


def test_impact_lists_only_decisions_that_quote_an_affected_number(keys):
    # `ripple` lists every decision based on the model version, even for a cell nothing uses
    key = keys[1]
    dead = qa.impact(key, "QNTC", "Inputs!C7")
    assert dead["outcome"] == "none" and dead["facts"]["decisions"] == [] and dead["facts"]["trades"] == []
    live = qa.impact(key, "QNTC", "Inputs!C24")
    assert live["facts"]["decisions"] == ["decision:2025Q4:QNTC"]


def test_approval_finds_exactly_the_planted_trade(keys):
    for key in keys.values():
        planted = [b for b in key.bugs if b["type"] == "trade_without_approval"]
        assert qa.approval(key)["facts"]["unapproved_trades"] == [b["node"] for b in planted]
        for t in key.tickers:
            expected = "answered" if t == planted[0]["ticker"] else "none"
            assert qa.approval(key, t)["outcome"] == expected


def test_a_number_behind_a_broken_link_cannot_be_computed(keys):
    # the key itself stores a value there (last quarter's price); the file has none
    e = qa.lineage(keys[1], "NWAP", qa.UPSIDE, 3)
    assert e["outcome"] == "cannot_compute" and e["value"] is None
    assert e["facts"]["broken_links"] and "cell:NWAP:v3:Inputs!C26" in e["must_cite"]
    assert qa.lineage(keys[1], "NWAP", qa.TARGET, 3)["outcome"] == "answered"  # the target does not use the price


def test_why_held_covers_missing_memo_unapproved_trade_and_not_held(keys):
    no_memo = qa.why_held(keys[6], "LMCS")
    assert no_memo["outcome"] == "answered" and no_memo["facts"]["memo"] is None
    assert no_memo["facts"]["opening_decision"] == "decision:2025Q3:LMCS"
    assert any(q["about"] == {"type": "why_held", "ticker": "LMCS"} for q in qa.template_questions(keys[6]))
    planted = next(b for b in keys[1].bugs if b["type"] == "trade_without_approval")
    held = qa.why_held(keys[1], planted["ticker"], planted["quarter"])
    assert held["facts"]["unapproved_trades"] == [planted["node"]]
    assert qa.why_held(keys[1], "GRNE")["outcome"] == "none"


def test_names_are_used_only_when_a_document_gives_them(keys):
    # LMCS is never held in firm 1, so no file links "Lumen Cloud Software" to its ticker
    assert "LMCS" not in keys[1].names and keys[1].names["QNTC"] == "Quanta Circuits"
    assert not any("Lumen" in q["text"] for q in qa.template_questions(keys[1]))


def test_a_firm_without_bugs_still_gets_20_questions(tmp_path):
    key = qa.Key(_generate(tmp_path / "firm", 201, plant_bugs=False))
    qs = qa.template_questions(key)
    assert len(qs) == 20
    assert all(q["expected"]["outcome"] == "none" for q in qs if q["group"] == "approval")
    assert all(q["expected"]["outcome"] == "answered" for q in qs if q["group"] == "lineage")


def test_written_questions_all_resolve(bench):
    entries = yaml.safe_load(WRITTEN.read_text())
    qs = qa.written_questions(bench, [f"dev/firm_{s:03d}" for s in (1, 2, 3)], WRITTEN)
    assert len(qs) == len(entries) >= 20
    by_text = {q["about"]["cell"]: q["expected"] for q in qs if q["about"].get("version") == 1 and "Cedar" in q["text"]}
    assert round(by_text[qa.TARGET]["value"], 2) == 112.25  # the wording quotes this number
    granite = next(q for q in qs if "Granite buy" in q["text"])
    assert granite["expected"]["outcome"] == "answered"  # firm 2's unapproved trade is in GRNE


def test_a_mistake_in_the_written_file_names_the_question(bench, tmp_path):
    bad = tmp_path / "q.yaml"
    bad.write_text("- {text: hi, firm: dev/firm_001, about: {type: lineage, ticker: QNTC, cell: Nope!A1}}\n")
    with pytest.raises(SystemExit, match="question 1 .*Nope!A1"):
        qa.written_questions(bench, ["dev/firm_001"], bad)


def test_product_queries_match_the_expected_answers(bench, keys):
    """The graph queries against every question they can answer today, with no model involved."""
    checked = 0
    for s, key in keys.items():
        graph = Index(build_graph(bench / f"dev/firm_{s:03d}"))
        for t, name in key.names.items():
            assert graph.nodes[f"company:{t}"]["name"] == name
        for q in qa.template_questions(key):
            kind, want, facts = q["about"]["type"], q["expected"], q["expected"]["facts"]
            if kind == "impact":
                got = ripple(graph, want["subject"])
                for part in ("decisions", "trades"):
                    assert {x["id"] for x in got[part]} == set(facts[part]), q["text"]
                assert {x["path"] for x in got["documents"]} == set(facts["documents"]), q["text"]
                assert {x["id"] for x in got["emails"]} >= set(facts["emails"]), q["text"]
            elif kind == "why_held":
                got = why_held(graph, q["about"]["ticker"], q["about"].get("quarter"))
                assert got["held"] == (want["outcome"] == "answered"), q["text"]
                if not got["held"]:
                    continue
                for part in ("opening_decision", "latest_decision", "model_version", "upside"):
                    assert got[part]["id"] == facts[part], (part, q["text"])
                assert [m["path"] for m in got["memos"]] == ([facts["memo"]] if facts["memo"] else [])
                assert {t["id"] for t in got["trades"]} == set(facts["trades"])
                assert got["unapproved_trades"] == facts["unapproved_trades"]
            else:
                continue
            checked += 1
    assert checked >= 28


def test_command_writes_the_set(bench, tmp_path, capsys, monkeypatch):
    from tieout.cli import main

    monkeypatch.chdir(ROOT)
    out = tmp_path / "q.jsonl"
    main(["eval", "qa-questions", "--benchmark", str(bench), "--out", str(out)])
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    by = Counter(q["by"] for q in rows)
    assert by["template"] == 4 * 20 and by["claude"] == len(yaml.safe_load(WRITTEN.read_text()))
    assert by["bank"] > 4 * 140
    printed = capsys.readouterr().out
    assert "some of the messy questions" in printed
    # held out means not shown (short ones such as "hi" turn up inside other words)
    assert not [q for q in rows if q.get("held_out") and len(q["text"]) > 12 and q["text"] in printed]


def test_question_files_are_found_from_any_folder_and_never_skipped(bench, tmp_path, monkeypatch):
    n = len(qa.build(bench, "dev", WRITTEN))
    monkeypatch.chdir(ROOT / "docs")
    assert len(qa.build(bench, "dev")) == n
    with pytest.raises(SystemExit, match="not found"):
        qa.build(bench, "dev", tmp_path / "none.yaml")
