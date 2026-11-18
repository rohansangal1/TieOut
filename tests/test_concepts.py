"""Concept grouping: layout, formula-link splits, names, the optional LLM naming, graph and scorer."""

from pathlib import Path

import pytest
from openpyxl import Workbook

from tieout.eval.concept_eval import compare, run
from tieout.graph.build import build_graph
from tieout.graph.concepts import _best_contiguous_split, group_concepts, name_concepts_with_llm
from tieout.llm.client import ScriptedClient
from tieout.parser.workbook import parse_workbook
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]
SECRET = 98765.4321  # a cell value that must never reach the LLM


@pytest.fixture()
def model(tmp_path) -> Path:
    """A small model a person would read as five blocks."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Model"
    ws["A1"] = "ACME model"
    ws["B3"] = "Assumptions (USD)"  # title row: text left of where the numbers start
    ws["B4"], ws["C4"] = "Growth", 0.05
    ws["B5"], ws["C5"] = "Margin", 0.2
    ws["B6"], ws["C6"] = "Base revenue", SECRET
    # rows 8-13: two blocks stacked with no gap, joined by one link (row 11 reads row 10)
    ws["B8"], ws["C8"], ws["D8"] = "Revenue", "=C6", "=C8*(1+C4)"
    ws["B9"], ws["C9"], ws["D9"] = "Revenue growth", None, "=D8/C8-1"
    ws["B10"], ws["C10"], ws["D10"] = "Revenue check", "=C8", "=D8+D9*0"
    ws["B11"], ws["C11"], ws["D11"] = "Operating income", "=C10*C5", "=D10*C5"
    ws["B12"], ws["C12"], ws["D12"] = "Taxes", "=C11*0.25", "=D11*0.25"
    ws["B13"], ws["C13"], ws["D13"] = "NOPAT", "=C11-C12", "=D11-D12"
    ws["B15"] = "Product volumes"  # a list of parallel lines that never read each other
    for i, r in enumerate(range(16, 21)):
        ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = f"Product {i + 1}", 10 + i, f"=C{r}*(1+$C$4)"
    ws["B22"], ws["C22"], ws["D22"] = "Total volume", "=SUM(C16:C20)", "=SUM(D16:D20)"
    path = tmp_path / "ACME_model_v1.xlsx"
    wb.save(path)
    return path


def test_blocks_from_layout_and_links(model):
    groups = group_concepts(parse_workbook(model))
    by_rows = {tuple(g["rows"]): g for g in groups}
    assert set(by_rows) == {(4, 6), (8, 10), (11, 13), (16, 20), (22, 22)}
    assert by_rows[(4, 6)]["name"] == "Assumptions" and by_rows[(4, 6)]["named_by"] == "title"
    # stacked blocks are split where links are weakest and named after the row the model reads most
    assert by_rows[(8, 10)]["name"] == "Revenue check"  # row 11 reads it
    assert by_rows[(11, 13)]["name"] == "NOPAT" and by_rows[(11, 13)]["named_by"] == "output row"
    # parallel lines stay one block under their title
    assert by_rows[(16, 20)]["name"] == "Product volumes" and len(by_rows[(16, 20)]["cells"]) == 10
    assert all(len({c.split("!")[0] for c in g["cells"]}) == 1 for g in groups)


def test_split_is_the_exact_best_and_keeps_unlinked_sections_whole():
    # two triangles joined by one link: the best contiguous split cuts that link
    w = {(0, 1): 1.0, (1, 2): 1.0, (0, 2): 1.0, (2, 3): 1.0, (3, 4): 1.0, (4, 5): 1.0, (3, 5): 1.0}
    assert _best_contiguous_split(6, w) == [(0, 3), (3, 6)]
    assert _best_contiguous_split(4, {}) == [(0, 4)]
    assert _best_contiguous_split(1, {(0, 0): 1.0}) == [(0, 1)]


def test_llm_names_replace_file_names_and_failures_keep_them(model):
    p = parse_workbook(model)
    groups = group_concepts(p)
    seen: list[str] = []

    def respond(request):
        seen.append(request["messages"][0]["content"])
        return {"names": [{"id": groups[1]["id"], "name": "Revenue build"}, {"id": "nope", "name": "Ignored"}]}

    named, err = name_concepts_with_llm(groups, p["cells"], ScriptedClient(respond), "m")
    assert err is None
    assert named[1]["name"] == "Revenue build" and named[1]["named_by"] == "llm"
    assert named[1]["file_name"] == groups[1]["name"]
    assert named[0] == groups[0]  # not named in the reply: unchanged
    assert str(SECRET) not in seen[0] and "98765" not in seen[0]  # labels go out, values never do

    def boom(request):
        raise RuntimeError("network down")

    kept, err = name_concepts_with_llm(groups, p["cells"], ScriptedClient(boom), "m")
    assert kept == groups and err.startswith("RuntimeError")
    kept, err = name_concepts_with_llm(groups, p["cells"], ScriptedClient(lambda r: None), "m")
    assert kept == groups and err


def test_compare_counts_pairs_and_exact_matches():
    truth = [{"name": "A block", "cells": ["S!A1", "S!A2", "S!A3"]}, {"name": "B", "cells": ["S!B1"]}]
    product = [{"name": "Blocks, part one", "cells": ["S!A1", "S!A2"]}, {"name": "B", "cells": ["S!A3", "S!B1"]}]
    r = compare(product, truth)
    assert r["pairs"] == {"true": 1, "key": 3, "product": 2}
    assert r["concepts"]["exact"] == 0 and r["examples"][0]["shares_a_word"] is True
    assert compare(truth, truth)["concepts"]["exact"] == 2


@pytest.fixture(scope="module")
def firm(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("concepts") / "firm"
    generate(out, seed=4, universe="seed", root=ROOT)
    return out


def test_every_cell_in_the_graph_belongs_to_one_concept(firm):
    g = build_graph(firm, tenant="t1")
    cells = {n["id"] for n in g["nodes"] if n["label"] == "Cell"}
    part_of = [e for e in g["edges"] if e["rel"] == "PART_OF"]
    assert {e["src"] for e in part_of} == cells and len(part_of) == len(cells)
    concepts = [n for n in g["nodes"] if n["label"] == "Concept"]
    assert concepts and all(n["tenant_id"] == "t1" and n["name"] for n in concepts)


def test_scores_on_a_generated_firm(firm):
    # A regression guard, not a target: the method was designed before these numbers were seen and
    # must not be tuned to them (every synthetic model shares one layout).
    s = run(firm=firm)
    assert s["pair_precision"] >= 0.95 and s["pair_recall"] >= 0.95
    assert s["recovered_exactly"] >= 0.6
    assert s["cells_missing"] == 0
