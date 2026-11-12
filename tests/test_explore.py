import json
import re
from pathlib import Path

from tieout.explore.build import build_page, build_payload
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]


def test_explore_page_builds(tmp_path):
    firm = tmp_path / "firm"
    generate(firm, seed=5, universe="seed", root=ROOT)
    page = build_page(firm)
    html = page.read_text()
    assert page == firm / "explore.html"
    assert "__TIEOUT_DATA__" not in html and "__TIEOUT_TITLE__" not in html
    raw = re.search(r'<script id="tieout-data" type="application/json">(.*?)</script>', html, re.S).group(1)
    data = json.loads(raw.replace("<\\/", "</"))
    assert len(data["nodes"]) == len(data["up"]) == len(data["down"]) == len(data["ctx"])
    assert len(data["bugs"]) == 11 and all(b["node_index"] is not None for b in data["bugs"])


def test_lineage_directions(tmp_path):
    firm = tmp_path / "firm"
    generate(firm, seed=5, universe="seed", root=ROOT)
    p = build_payload(firm)
    idx = {n["id"]: i for i, n in enumerate(p["nodes"])}
    t = p["companies"][0]["ticker"]
    target = idx[f"cell:{t}:v1:Valuation!C16"]
    upside = idx[f"cell:{t}:v1:Valuation!C18"]
    equity = idx[f"cell:{t}:v1:Valuation!C14"]
    assert any(e[0] == equity for e in p["up"][target])  # equity value feeds the target price
    assert any(e[0] == upside for e in p["down"][target])  # the target price feeds the upside
    # Documents and emails that quote the target sit downstream of it
    labels = {p["nodes"][e[0]]["l"] for e in p["down"][target]}
    assert "Email" in labels


def test_explore_handles_clean_firm(tmp_path):
    firm = tmp_path / "clean"
    generate(firm, seed=5, universe="seed", root=ROOT, plant_bugs=False)
    assert build_payload(firm)["bugs"] == []
