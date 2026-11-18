import json
from pathlib import Path

import openpyxl
import pytest

from tieout.synth.bugs import MODEL_BUG_TYPES
from tieout.synth.formula import references
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]
ALL_BUG_TYPES = set(MODEL_BUG_TYPES) | {
    "memo_model_mismatch",
    "stale_number_in_document",
    "limit_breach",
    "trade_without_approval",
}


@pytest.fixture(scope="module")
def firm(tmp_path_factory):
    out = tmp_path_factory.mktemp("firm") / "fake_capital"
    manifest = generate(out, seed=7, universe="seed", root=ROOT)
    return out, manifest


def load(out, name):
    return json.loads((out / "answer_key" / name).read_text())


def test_layout(firm):
    out, manifest = firm
    for folder in ("models", "portfolio", "documents", "comms", "answer_key"):
        assert (out / folder).is_dir()
    assert manifest["counts"]["workbooks"] == 40
    for file_name in manifest["files"]:
        assert (out / file_name).exists()


def test_every_bug_type_planted_once(firm):
    out, _ = firm
    bugs = load(out, "bugs.json")
    assert sorted(b["type"] for b in bugs) == sorted(ALL_BUG_TYPES)
    for b in bugs:
        assert b["node"], b
        assert (out / b["file"]).exists(), b


def test_model_bugs_are_in_the_files(firm):
    out, _ = firm
    for b in load(out, "bugs.json"):
        if b["artifact"] != "model":
            continue
        ws = openpyxl.load_workbook(out / b["file"])[b["sheet"]]
        written = ws[b["cell"]].value
        if b["type"] == "hardcoded_value":
            assert isinstance(written, (int, float))
        elif b["type"] in ("wrong_reference", "sign_error", "range_omission"):
            assert written != b["expected"] and str(written).startswith("=")
        elif b["type"] == "broken_external_link":
            assert "[Pricing_feed_" in str(written)
        else:  # stale_input, unit_mismatch
            assert abs(float(written) - float(b["expected"])) > 1e-6


def test_model_bugs_reach_downstream_outputs(firm):
    out, _ = firm
    for b in load(out, "bugs.json"):
        if b["artifact"] == "model" and b["type"] != "hardcoded_value":
            assert any(n.endswith("Valuation!C16") or n.endswith("Valuation!C18") for n in b["impact"]), b


def test_graph_edges_match_written_formulas(firm):
    out, manifest = firm
    graph = load(out, "graph.json")
    deps = {}
    for e in graph["edges"]:
        if e["rel"] == "DEPENDS_ON":
            deps.setdefault(e["src"], set()).add(e["dst"])
    checked = 0
    for file_name, wbv in list(manifest["files"].items())[:6]:
        _, ticker, v = wbv.split(":")
        wb = openpyxl.load_workbook(out / file_name)
        for sheet in ("Inputs", "Forecast", "Valuation"):
            for row in wb[sheet].iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("=") and "'[" not in cell.value:
                        node = f"cell:{ticker}:{v}:{sheet}!{cell.coordinate}"
                        expected = {f"cell:{ticker}:{v}:{r}" for r in references(cell.value, sheet)}
                        assert deps.get(node, set()) == expected, node
                        checked += 1
    assert checked > 300


def test_documents_quote_values_they_cite(firm):
    out, _ = firm
    graph = load(out, "graph.json")
    values = {n["id"]: n.get("value") for n in graph["nodes"] if n["label"] == "Cell"}
    mismatches = [e for e in graph["edges"] if e["rel"] == "CITES" and abs(e["quoted_value"] - values[e["dst"]]) > 1e-6]
    memo_bugs = [b for b in load(out, "bugs.json") if b["type"] == "memo_model_mismatch"]
    # The only quote that disagrees with its cell is the planted memo bug
    assert len(mismatches) == 1 and mismatches[0]["src"] == memo_bugs[0]["node"]


def test_trade_without_approval_has_no_decision(firm):
    out, _ = firm
    bug = next(b for b in load(out, "bugs.json") if b["type"] == "trade_without_approval")
    graph = load(out, "graph.json")
    assert not any(e["rel"] == "RESULTED_IN" and e["dst"] == bug["node"] for e in graph["edges"])


def test_deterministic(tmp_path):
    a = generate(tmp_path / "a", seed=3, universe="seed", root=ROOT)
    b = generate(tmp_path / "b", seed=3, universe="seed", root=ROOT)
    assert a["counts"] == b["counts"]
    assert (tmp_path / "a/answer_key/bugs.json").read_text() == (tmp_path / "b/answer_key/bugs.json").read_text()
    assert (tmp_path / "a/answer_key/graph.json").read_text() == (tmp_path / "b/answer_key/graph.json").read_text()


def test_clean_control_firm_has_no_bugs(tmp_path):
    out = tmp_path / "clean"
    manifest = generate(out, seed=7, universe="seed", root=ROOT, plant_bugs=False)
    assert manifest["bugs_planted"] is False
    assert load(out, "bugs.json") == []
    assert load(out, "mess.json"), "mess is still present in clean firms"
    graph = load(out, "graph.json")
    values = {n["id"]: n.get("value") for n in graph["nodes"] if n["label"] == "Cell"}
    assert all(abs(e["quoted_value"] - values[e["dst"]]) < 1e-6 for e in graph["edges"] if e["rel"] == "CITES")
    trades = (out / "portfolio" / "trades.csv").read_text().splitlines()[1:]
    assert all(line.split(",")[8] for line in trades), "every trade has a decision"
    for exposure in (out / "portfolio").glob("exposure_*.csv"):
        assert "True" not in exposure.read_text()


NON_MODEL_BUGS = ("limit_breach", "memo_model_mismatch", "stale_number_in_document", "trade_without_approval")


def test_document_and_trade_bugs_do_not_sit_in_fixed_quarters(tmp_path):
    # They used to land in the same quarter in every firm, so a reviewer could learn "check the Q4
    # trades" instead of finding the problem. Across a few seeds each type should show up in more
    # than one quarter.
    seen: dict[str, set[str]] = {t: set() for t in NON_MODEL_BUGS}
    for seed in range(1, 9):
        out = tmp_path / f"s{seed}"
        generate(out, seed=seed, universe="seed", root=ROOT)
        for b in json.loads((out / "answer_key" / "bugs.json").read_text()):
            if b["type"] in seen:
                seen[b["type"]].add(b["quarter"])
    assert all(len(q) >= 2 for q in seen.values()), seen


def test_stale_letter_numbers_really_are_stale(tmp_path):
    out = tmp_path / "firm"
    generate(out, seed=4, universe="seed", root=ROOT)
    for b in json.loads((out / "answer_key" / "bugs.json").read_text()):
        if b["type"] == "stale_number_in_document":
            current = float(b["expected"])
            quoted = float(b["description"].split("(")[1].split(")")[0])
            assert abs(current - quoted) >= 0.01 * abs(current)
