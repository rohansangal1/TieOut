"""The check on worded answers (qa/check.py): right answers pass, wrong numbers and identifiers do not."""

import pytest

from tieout.qa.check import check_answer, identifiers, tidy
from tieout.qa.facts import QAPack

COMPANIES = {"QNTC": "Quanta Circuits", "NWAP": "Northwind Apparel", "GRNE": None}


def _fact(fid, text, value=None, unit="text", source="portfolio/trades.csv", node=None, role="trade"):
    return dict(id=fid, text=text, value=value, unit=unit, source=source, node=node, role=role)


PACK = {
    "subject": "position:QNTC:2025Q4",
    "notes": ["No version was given, so this uses the latest, v4 (2025Q4)."],
    "facts": [
        _fact("F1", "Quanta Circuits (QNTC) position in 2025Q4, share of NAV (768,082 shares, since 2025Q1)", 0.105,
              "pct", "portfolio/positions.csv", "position:QNTC:2025Q4", "subject"),
        _fact("F2", 'Decision that opened the position: buy QNTC, 2025Q1. Recorded reason: "upside above hurdle"',
              source="research/committee_2025Q1.md", node="decision:2025Q1:QNTC", role="opening_decision"),
        _fact("F3", "Trade 7: buy 500,285 QNTC on 2025-04-05 at $52.47", node="trade:7"),
        _fact("F4", "Trade 10: buy 117,571 QNTC on 2025-07-05 at $39.80", node="trade:10"),
        _fact("F5", "Target price (USD) (Valuation!C16)", 82.4154, "usd", "Valuation!C16@models/QNTC model v4.xlsx",
              "cell:QNTC:v4:Valuation!C16", "target_price"),
        _fact("F6", "Enterprise value (Valuation!C12)", 22888.4, "number", "Valuation!C12@models/QNTC model v4.xlsx",
              "cell:QNTC:v4:Valuation!C12", "output"),
        _fact("F8", "Target price (Valuation!C16), formula =C14/C15", 82.4154, "usd", "Valuation!C16@models/a.xlsx",
              "cell:QNTC:v4:Valuation!C16"),
        _fact("F9", "Price (Inputs!C26), formula ='[feed 2025.xlsx]Prices'!$B$4", None, "text", "Inputs!C26@a.xlsx",
              "cell:QNTC:v4:Inputs!C26"),
        _fact("F7", "QNTC position (768,082 shares, $24,939,622.54), share of NAV", 0.105, "pct"),
    ],
}  # fmt: skip


def _check(text, listed=()):
    return check_answer({"answer": text, "cited_facts": list(listed)}, PACK, COMPANIES)


@pytest.mark.parametrize(
    "text",
    [
        "QNTC is 10.5% of NAV [F1], opened in 2025Q1 [F2].",
        "Quanta was bought in the first quarter of 2025 [F2].",
        "We opened it in Q1 2025 [F2] and bought 500,285 shares on April 5, 2025 [F3].",
        "Trades 7 and 10 built the position [F3, F4].",
        "The first purchase was on 5 April 2025 at $52.47 [F3].",
        "The target is $82.42, in Valuation!C16 of QNTC model v4.xlsx [F5].",
        "Enterprise value is $22.9 billion [F6].",
        "Enterprise value is 22,888 [F6].",
        "The position is worth $24.9 million [F7].",
        "qntc, or quanta circuits, is 10.5% of NAV [F1].",
        "The target is $82.42 [F5]. This uses the latest version, v4.",
        "The target is Valuation!C14 divided by Valuation!C15, $82.42 [F8].",  # the formula says =C14/C15
        "The price comes from Prices!B4 [F9].",
        "The 2025Q1 committee note records the purchase [F2].",
        "Enterprise value is 22,888 in v4 (2025Q4) [F6].",  # the notes say that v4 is 2025Q4
    ],
)
def test_right_answers_pass(text):
    r = _check(text)
    assert r.ok, r.problems


@pytest.mark.parametrize(
    "text, wrong",
    [
        ("Trade 12 was at $52.47 [F3].", "trade 'Trade 12'"),
        ("Trade 10 was at $52.47 [F3].", "trade 'Trade 10'"),  # a real trade, but not the one cited
        ("Trades 7, 10 and 15 built it [F3, F4].", "trade"),
        ("It was bought on 2025-04-06 [F3].", "date"),
        ("It was bought on 4/5/2025 [F3].", "date"),  # day and month order is unclear
        ("It was bought in May 2025 [F3].", "month"),
        ("We opened it in 2025Q2 [F2].", "quarter"),
        ("The target is Inputs!C14 divided by Valuation!C15 [F8].", "cell 'Inputs!C14'"),
        ("Enterprise value is 22,888 in v4 (2025Q3) [F6].", "quarter"),
        ("The target in v3 is $82.42 [F5].", "version 'v3'"),
        ("The target is $82.42 in Valuation!C18 [F5].", "cell"),
        ("The target is $82.42 in NWAP model v4.xlsx [F5].", "file"),
        ("NWAP is 10.5% of NAV [F1].", "'NWAP'"),
        ("Northwind is 10.5% of NAV [F1].", "company 'Northwind'"),
        ("nwap is 10.5% of NAV [F1].", "company 'nwap'"),
        ("northwind apparel is 10.5% of NAV [F1].", "company 'northwind"),
        ("grne is 10.5% of NAV [F1].", "company 'grne'"),
        ("The target is $82.42 million [F5].", "number"),  # a price per share
        ("The position is worth $25.9 million [F7].", "number"),
        ("TSLA is 10.5% of NAV [F1].", "'TSLA'"),
        ("QNTC is 11.5% of NAV [F1].", "number '11.5%'"),
        ("The target is $39.80 [F5].", "number"),  # in another fact, not the one cited
        ("Enterprise value is $22,888 [F6].", "number"),  # the file shows USD millions
    ],
)
def test_one_wrong_thing_fails(text, wrong):
    r = _check(text)
    assert r.status == "fail_unsupported" and any(wrong in p for p in r.problems), r


def test_answers_without_usable_citations_fail():
    assert check_answer("just text", PACK).status == "fail_schema"
    assert check_answer({"answer": " ", "cited_facts": []}, PACK).status == "fail_schema"
    assert check_answer({"answer": "Held [F1].", "cited_facts": "F1"}, PACK).status == "fail_schema"
    assert _check("We hold it.").status == "fail_no_citation"
    # listing an id without citing it in the text says nothing about which claim it supports
    assert _check("We hold it.", ["F1"]).status == "fail_no_citation"
    assert _check("We hold it [F42].").status == "fail_bad_fact_id"


def test_known_limits_of_the_check():
    """Both answers are wrong and pass. If one starts failing, update the limits in docs/qa-design.md."""
    # the cited fact names both quarters, so swapping them cannot be seen
    assert _check("The position in 2025Q1 was 10.5% of NAV, held since 2025Q4 [F1].").ok
    # the words around a correct number are not checked
    assert _check("QNTC was trimmed at $52.47 [F3].").ok


def test_identifiers_are_read_in_the_forms_people_write():
    found = {
        (k, v) for k, v, _ in identifiers("trades #12, 13 and 14; Q3'25, 3Q25; 'Old DCF'!$C$9; v2; Year 5; Y2E")[0]
    }
    assert found == {("trade", "12"), ("trade", "13"), ("trade", "14"), ("quarter", "2025Q3"), ("cell", "old dcf!C9"),
                     ("version", "2"), ("period", "5"), ("period", "2")}  # fmt: skip
    # a share count after a trade number is a number, not a second trade
    kinds = [k for k, _, _ in identifiers("trade 12 and 500 shares")[0]]
    assert kinds == ["trade"]


def test_company_names_that_are_everyday_words_do_not_trip_the_check():
    companies = {**COMPANIES, "TGT": "Target Corporation", "ALL": "Allstate", "COST": "Costco"}
    reply = {"answer": "All in all, the target is $82.42 at no cost [F5].", "cited_facts": ["F5"]}
    assert check_answer(reply, PACK, companies).ok
    reply = {"answer": "The costco target is $82.42 [F5].", "cited_facts": ["F5"]}
    assert not check_answer(reply, PACK, companies).ok


def test_both_ends_of_a_range_on_another_sheet_keep_their_sheet():
    pack = QAPack("lineage", "answered", "cell:QNTC:v4:Valuation!C10")
    pack.add("subject", "PV (Valuation!C10), formula =SUM(Forecast!D16:H16)", 5.0, "number", "Valuation!C10@m.xlsx",
             "cell:QNTC:v4:Valuation!C10")  # fmt: skip
    ask = lambda cell: check_answer({"answer": f"It adds up to {cell} [F1].", "cited_facts": ["F1"]}, pack).ok  # noqa: E731
    assert ask("Forecast!H16") and ask("Forecast!D16:H16") and not ask("Valuation!H16")


def test_tidy_moves_an_id_only_to_the_sentence_it_belongs_to():
    assert tidy("It is 5%. [F1] Equity is 3. [F2]") == "It is 5% [F1]. Equity is 3 [F2]."
    for same in ("[F1] It is 5%. [F2] Equity is an input.", "Quanta Circuits Inc. [F1] has a target of $5 [F2]."):
        assert tidy(same) == same
