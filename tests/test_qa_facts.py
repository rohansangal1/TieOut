"""Q&A without a model: words to graph nodes (resolve.py) and fact packs (facts.py)."""

import json
import shutil
from pathlib import Path

import pytest
from openpyxl import load_workbook

from tieout.eval import qa_eval
from tieout.eval import qa_questions as qa
from tieout.qa.facts import QAFact, QAPack, build_pack
from tieout.qa.firm import Firm
from tieout.qa.resolve import Plan, find_company, resolve
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def bench(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("qa_facts")
    firms = ["dev/firm_001", "dev/firm_003"]
    for f in firms:
        generate(root / f, seed=int(f[-3:]), universe="seed", root=ROOT)
    (root / "index.json").write_text(json.dumps({"splits": {"dev": {"firms": firms}}}))
    return root


@pytest.fixture(scope="module")
def firm(bench) -> Firm:
    return Firm(bench / "dev/firm_001")


def _cell(firm, item, **kw):
    return resolve(firm, Plan("lineage", kw.pop("company", "QNTC"), item, **kw))


# ---------------- resolve ----------------


def test_companies_by_ticker_name_or_part_of_it(firm):
    for words in ("QNTC", "qntc", "Quanta Circuits", "quanta", "Quanta Circuits Inc", "Quanta (QNTC)"):
        assert find_company(firm, words) == ["QNTC"], words
    assert find_company(firm, "Tidewell Insurance (TDWL)") == []
    assert find_company(firm, "the company") == []


@pytest.mark.parametrize(
    "item, cell",
    [
        ("target price", "Valuation!C16"),
        ("fair value", "Valuation!C16"),
        ("the WACC", "Inputs!C24"),
        ("discount rate", "Inputs!C24"),
        ("FX rate", "Inputs!C20"),  # not the budget FX rate
        ("terminal growth rate", "Inputs!C25"),
        ("net debt", "Inputs!C10"),  # Valuation!C13 only repeats it (=Inputs!C10)
        ("valuation!$c$16", "Valuation!C16"),
    ],
)
def test_line_items(firm, item, cell):
    assert _cell(firm, item).subject == f"cell:QNTC:v4:{cell}"


def test_years_and_tabs_narrow_a_row(firm):
    assert _cell(firm, "free cash flow", year=5).subject == "cell:QNTC:v4:Forecast!H16"
    assert _cell(firm, "free cash flow", year="Y2E").subject == "cell:QNTC:v4:Forecast!E16"
    assert _cell(firm, "operating margin", year=3, sheet="Inputs tab").subject == "cell:QNTC:v4:Inputs!F15"
    r = _cell(firm, "free cash flow", year=7)
    assert r.outcome == "not_in_files" and "Y5E" in r.message
    r = _cell(firm, "WACC", year=3)
    assert r.subject.endswith("Inputs!C24") and "one number for all years" in r.notes[-1]


def test_it_asks_rather_than_guesses(firm):
    r = _cell(firm, "operating margin")
    assert r.outcome == "ask" and len(r.options) == 10  # five years on two tabs
    assert _cell(firm, "price").outcome == "ask"  # target price or current price
    assert _cell(firm, "operating margin", year=3).outcome == "ask"  # still two tabs
    assert _cell(firm, "target price", company=None).outcome == "ask"
    assert _cell(firm, "target price", quarter="Q3").subject == "cell:QNTC:v3:Valuation!C16"


def test_what_is_not_there_is_said_to_be_missing(firm):
    for kw in (dict(item="EBITDA"), dict(item="target price", version=9), dict(item="target price", quarter="2019Q1")):
        r = _cell(firm, **kw)
        assert r.outcome == "not_in_files" and r.message, kw
    assert resolve(firm, Plan("why_held", "QNTC", quarter="2019Q1")).outcome == "not_in_files"
    assert resolve(firm, Plan("weather")).outcome == "unsupported"


def test_assumptions_are_reported(firm):
    assert "latest, v4" in _cell(firm, "target price").notes[0]
    assert any("Diluted shares" in n for n in _cell(firm, "shares").notes)


def test_an_abandoned_tab_loses_to_the_working_model(bench, tmp_path):
    copy = tmp_path / "firm"
    shutil.copytree(bench / "dev/firm_001", copy)
    path = next((copy / "models").glob("QNTC*v4*"))
    wb = load_workbook(path)
    ws = wb.create_sheet("scratch")  # visible, but nothing links to it
    ws["B2"], ws["C2"] = "Target price (USD)", 999
    wb.save(path)
    f = Firm(copy)
    r = _cell(f, "target price")
    assert r.subject == "cell:QNTC:v4:Valuation!C16" and any("scratch" in n for n in r.notes)
    assert _cell(f, "target price", sheet="scratch").subject == "cell:QNTC:v4:scratch!C2"


# ---------------- fact packs ----------------


def test_every_question_gets_complete_facts(bench):
    s = qa_eval.run(bench, "dev", written=ROOT / qa.WRITTEN)
    assert s["failed"] == [] and s["questions"] > 40
    assert s["links_found"][0] == s["links_found"][1]


def test_the_scorer_notices_missing_and_invented_facts(bench, firm):
    q = next(q for q in qa.template_questions(qa.Key(firm.root)) if q["about"]["type"] == "impact")
    pack = build_pack(firm, Plan(**q["plan"]))
    assert qa_eval.score_question(q, pack)["problems"] == []

    def without(role):
        return QAPack(**{**pack.__dict__, "facts": [f for f in pack.facts if f.role != role]})

    for role in ("subject", "count", "output", "decision"):
        assert qa_eval.score_question(q, without(role))["problems"], role
    assert qa_eval.score_question(q, without("document"))["missing_links"]
    invented = QAFact("F99", "Trade 99", None, "text", "portfolio/trades.csv", "trade:99", "trade")
    more = QAPack(**{**pack.__dict__, "facts": [*pack.facts, invented]})
    assert "extra trade" in qa_eval.score_question(q, more)["problems"][0]


def test_product_code_works_without_the_answer_key(bench, tmp_path):
    copy = tmp_path / "firm"
    shutil.copytree(bench / "dev/firm_001", copy, ignore=shutil.ignore_patterns("answer_key"))
    plan = Plan("why_held", "QNTC")
    assert build_pack(Firm(copy), plan).to_dict() == build_pack(Firm(bench / "dev/firm_001"), plan).to_dict()


def test_a_number_that_cannot_be_computed_points_at_the_broken_link(firm):
    pack = build_pack(firm, Plan("lineage", "NWAP", "upside", version=3))
    assert pack.outcome == "cannot_compute"
    assert [f.node for f in pack.of("broken")] == ["cell:NWAP:v3:Inputs!C26"]
    assert "not in the models folder" in pack.of("link")[0].text


def test_warnings_cover_errors_upstream_of_the_answer(firm):
    # v3 adds capex instead of subtracting it; the target price is what the file says, and wrong
    warned = build_pack(firm, Plan("lineage", "QNTC", "target price", version=3)).warnings
    assert any("Forecast!E16" in w for w in warned)
    assert build_pack(firm, Plan("lineage", "QNTC", "target price", version=1)).warnings == []


def test_letter_warnings_are_only_about_the_company_asked(firm):
    stale = next(f for f in firm.findings if f.rule == "document_number_check" and "letters" in f.file)
    ticker, quarter = stale.evidence["ticker"], stale.file.split("/")[-1][:6]
    for t in firm.companies:
        warnings = build_pack(firm, Plan("impact", t, "target price", quarter=quarter)).warnings
        assert not any("Letter quotes" in w for w in warnings) or t == ticker


def test_files_that_were_not_read_are_reported(bench, tmp_path):
    copy = tmp_path / "firm"
    shutil.copytree(bench / "dev/firm_001", copy)
    (copy / "models" / "QNTC_model_v5.xlsx").write_text("not a workbook")
    pack = build_pack(Firm(copy), Plan("approval"))
    assert any("QNTC_model_v5" in n for n in pack.not_checked)


def test_eval_command(bench, tmp_path, capsys, monkeypatch):
    from tieout.cli import main

    monkeypatch.chdir(ROOT)
    main(["eval", "qa", "--benchmark", str(bench), "--max-firms", "1", "--report", str(tmp_path / "r.json")])
    out = capsys.readouterr().out
    assert "no model" in out and (tmp_path / "r.json").exists()


# ---------------- wording from the question bank ----------------


@pytest.mark.parametrize(
    "item, kw, subject",
    [
        ("PT", {}, "v4:Valuation!C16"),
        ("intrinsic value", {}, "v4:Valuation!C16"),
        ("TV", {}, "v4:Valuation!C10"),
        ("target price", {"quarter": "3Q25"}, "v3:Valuation!C16"),
        ("target price", {"quarter": "Q3'25"}, "v3:Valuation!C16"),
        ("target price", {"version": "previous"}, "v3:Valuation!C16"),
        ("target price", {"version": "first"}, "v1:Valuation!C16"),
        ("C16", {"sheet": "valuation"}, "v4:Valuation!C16"),
    ],
)
def test_the_way_people_really_write_it(firm, item, kw, subject):
    assert _cell(firm, item, **kw).subject == f"cell:QNTC:{subject}"


@pytest.mark.parametrize(
    "item, subject",
    [
        ("LTG assumption", "Inputs!C25"),
        ("TP bridge", "Valuation!C16"),
        ("share count source", "Inputs!C9"),
        ("EURUSD input", "Inputs!C20"),
        ("US Equity intrinsic value", "Valuation!C16"),
        ("terminal value share check", "Valuation!C20"),
        ("share of EV that comes from the terminal value", "Valuation!C20"),
        ("$82.42", "Valuation!C16"),
        ("153.8% upside", "Valuation!C18"),
    ],
)
def test_extra_words_around_the_line_do_not_hide_it(firm, item, subject):
    assert _cell(firm, item).subject == f"cell:QNTC:v4:{subject}"


def test_a_year_inside_the_line_is_read_as_the_year(firm):
    assert _cell(firm, "year 3 operating margin", sheet="Inputs").subject == "cell:QNTC:v4:Inputs!F15"


def test_words_that_change_the_meaning_are_never_dropped(firm):
    for item in ("bear case target", "same-store sales growth", "gross margin", "dividend yield", "$99.99"):
        assert _cell(firm, item).outcome == "not_in_files", item


def test_revenue_for_a_year_asks_between_the_two_revenue_lines(firm):
    # once gave last year's reported revenue, because its label was the closest match
    r = _cell(firm, "revenue", year=4, sheet="Forecast")
    assert r.outcome == "ask" and len(r.options) == 2 and all("!G" in str(o) for o in r.options)


def test_a_broken_cell_is_never_reported_as_affecting_nothing(firm):
    pack = build_pack(firm, Plan("impact", "NWAP", "upside", version=3))
    assert pack.outcome == "cannot_compute" and any("cannot be traced" in n for n in pack.notes)


def _relabel(firm, monkeypatch, old, *new):
    """Copies of the row `old` under other labels, in place of it."""
    cells = firm.cells["QNTC:v4"]
    row = next(n for n in cells if n.get("name") == old)
    copies = [{**row, "name": name, "column_header": None} for name in new]
    monkeypatch.setitem(firm.cells, "QNTC:v4", [n for n in cells if n.get("name") != old] + copies)


def test_a_year_in_the_label_must_be_the_year_asked_for(firm, monkeypatch):
    _relabel(firm, monkeypatch, "Target price (USD)", "FY2024 bookings")
    assert _cell(firm, "FY2023 bookings").outcome == "not_in_files"
    assert _cell(firm, "bookings", year="2023").outcome == "not_in_files"
    r = _cell(firm, "FY2024 bookings")
    assert r.outcome == "found" and not any("all years" in n for n in r.notes)


def _rows(firm, monkeypatch, *names, sheets=None):
    """Undated rows called `names` in place of the target price, each its own cell. Returns {name: node id}."""
    _relabel(firm, monkeypatch, "Target price (USD)", *names)
    ids = {}
    for i, n in enumerate(n for n in firm.cells["QNTC:v4"] if n.get("name") in names):
        n["sheet"] = (sheets or {}).get(n["name"], "Valuation")
        n["id"] = ids[n["name"]] = f"cell:QNTC:v4:{n['sheet']}!C{90 + i}"
        monkeypatch.setitem(firm.ix.nodes, n["id"], n)
        monkeypatch.setitem(firm.ix.out, n["id"], {})
    return ids


def test_a_row_that_names_the_year_beats_an_undated_one(firm, monkeypatch):
    ids = _rows(firm, monkeypatch, "Bookings", "FY2024 bookings", "FY2023 bookings")
    for r in (_cell(firm, "FY2024 bookings"), _cell(firm, "bookings", year="2024")):
        assert r.subject == ids["FY2024 bookings"]
        assert not any("all years" in n for n in r.notes)
    assert not any("called exactly" in n for n in _cell(firm, "FY2024 bookings").notes)
    assert _cell(firm, "bookings").subject == ids["Bookings"]
    r = _cell(firm, "FY2022 bookings")  # only the undated row is left, and the note says so
    assert r.subject == ids["Bookings"] and any("all years" in n for n in r.notes)


@pytest.mark.parametrize("other", ["FY2024 bookings growth", "Bookings growth 2024", "Bookings CAGR 2024-2026"])
def test_a_different_line_that_names_the_year_does_not_win(firm, monkeypatch, other):
    ids = _rows(firm, monkeypatch, "Bookings", other)
    for r in (_cell(firm, "FY2024 bookings"), _cell(firm, "bookings", year="2024")):
        assert r.subject == ids["Bookings"] and any("all years" in n for n in r.notes)


def test_a_dated_row_on_an_abandoned_tab_does_not_win(firm, monkeypatch):
    ids = _rows(firm, monkeypatch, "Bookings", "FY2024 bookings", sheets={"FY2024 bookings": "Old"})
    assert _cell(firm, "FY2024 bookings").subject == ids["Bookings"]


def test_small_words_in_a_label_still_count(firm, monkeypatch):
    _relabel(firm, monkeypatch, "Target price (USD)", "Cash used in operations")
    assert any("No line is called exactly" in n for n in _cell(firm, "cash from operations").notes)
    assert not any("called exactly" in n for n in _cell(firm, "cash used in operations").notes)


def test_words_that_were_ignored_are_mentioned(firm):
    assert any("was read as the line" in n for n in _cell(firm, "TP bridge").notes)
