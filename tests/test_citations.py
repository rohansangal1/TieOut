"""Citation check: every number in an AI comment must come from a cited fact."""

import pytest

from tieout.review.citations import check_comment, numbers

PACK = {
    "facts": [
        {
            "id": "F1",
            "text": "Target price (USD) (Valuation!C16) as the file stands",
            "value": 75.6769,
            "unit": "usd",
            "source": "Valuation!C16@QNTC_model_v3.xlsx",
        },
        {
            "id": "F2",
            "text": "Target price (USD) (Valuation!C16) if fixed",
            "value": 79.466,
            "unit": "usd",
            "source": "recalc",
        },
        {"id": "F3", "text": "Change in target_price if fixed", "value": 0.0501, "unit": "pct", "source": "recalc"},
        {
            "id": "F4",
            "text": "Upside (Valuation!C18) as the file stands",
            "value": 0.0278,
            "unit": "pct",
            "source": "x",
        },
        {"id": "F5", "text": "Upside (Valuation!C18) if fixed", "value": 0.0793, "unit": "pct", "source": "x"},
        {"id": "F6", "text": "Change in upside if fixed", "value": 0.0515, "unit": "pct_points", "source": "x"},
        {
            "id": "F7",
            "text": "Minimum upside to keep holding (risk limits)",
            "value": 0.05,
            "unit": "pct",
            "source": "x",
        },
        {
            "id": "F8",
            "text": "Trade 12 (sell QNTC on 2025-10-05) notional",
            "value": 26870384.94,
            "unit": "usd",
            "source": "trade:12",
        },
        {
            "id": "F9",
            "text": "Enterprise value (Valuation!C12) as the file stands",
            "value": 63152.4739,
            "unit": "number",
            "source": "x",
        },
        {"id": "F10", "text": "Change in equity_value if fixed", "value": -0.016, "unit": "pct", "source": "x"},
    ]
}


def _comment(**over):
    c = {
        "title": "SUM leaves out the final forecast year",
        "severity": "high",
        "explanation": "The SUM in Valuation!C9 stops one column early, so the 2025Q3 model of QNTC (v3) "
        "understates value.",
        "impact": "The target price is $75.68 [F1] instead of $79.47 [F2], a 5.0% difference [F3]. "
        "Upside rises from 2.8% [F4] to 7.9% [F5], 5.2 points [F6], which crosses the 5% hold line [F7]. "
        "Trade 12 sold $26.9m of QNTC on 2025-10-05 [F8].",
        "fix": "Extend the range in Valuation!C9 to include H7.",
        "cited_facts": ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8"],
        "confidence": 0.8,
    }
    c.update(over)
    return c


def test_grounded_comment_passes():
    r = check_comment(_comment(), PACK)
    assert r.status == "pass", r.problems
    assert r.numbers_checked == 8  # "Trade 12" is an identifier, not a quantity


def test_identifiers_are_not_treated_as_numbers():
    text = "Valuation!C9 in QNTC_model_v3.xlsx (v3), 2025Q3, on 2025-10-05, range B3:F3, [F12]"
    assert numbers(text) == []


def test_number_before_a_sheet_reference_keeps_its_decimals():
    # live run 3: the Sheet!A1 pattern took "79 but stops before Valuation!H7" and left "3,886"
    text = "totals 3,886.79 [F1] but stops before Valuation!H7 and 'Cash Flow'!B3, then Data Sheet!C4"
    assert [w.text for w in numbers(text)] == ["3,886.79"]


@pytest.mark.parametrize(
    "impact, problem",
    [
        ("The target price is $79.47.", "'$79.47'"),  # no citation at all
        ("The target price is $79.50 [F2].", "'$79.50'"),  # wrong at the written precision
        ("The target price is $79.47. The file says $75.68 [F1].", "'$79.47'"),  # no cited fact has it
        ("Upside is 7.9% [F2].", "'7.9%'"),  # cites the wrong fact
        ("Value rises by $12m [F9].", "'$12m'"),
    ],
)
def test_ungrounded_numbers_fail(impact, problem):
    r = check_comment(_comment(impact=impact, cited_facts=[]), PACK)
    assert r.status == "fail_uncited_number"
    assert any(problem in p for p in r.problems)


@pytest.mark.parametrize(
    "impact",
    [
        "The target is about $79.5 [F2].",  # coarser rounding is fine
        "Equity value falls 1.6% [F10].",  # sign carried by the verb
        "Equity value changes by -1.6% [F10].",
        "Enterprise value is 63,152 [F9], written in millions as $63,152m [F9].",
        "Upside moves 515 bps [F6].",
        "With the fix, the stock clears the hold threshold of 5% [F7]; trade 12 [F8] was a sale.",
    ],
)
def test_rounding_signs_and_units(impact):
    r = check_comment(_comment(impact=impact, cited_facts=["F2"]), PACK)
    assert r.status == "pass", r.problems


def test_restatements_trade_ids_and_text_values_pass():
    pack = {
        "facts": PACK["facts"]
        + [{"id": "F11", "text": "Proposed fix", "value": "divide by 100", "unit": "text", "source": "computed"}]
    }
    c = _comment(
        impact="Upside rises to 7.9% [F5], above the 5% hold line [F7].",
        fix="Keep upside above 5% from now on. Recheck trade 12 and trades 14. The fix is to divide by 100 [F11].",
        cited_facts=["F5", "F7", "F11"],
    )
    r = check_comment(c, pack)
    assert r.status == "pass", r.problems


def test_real_slips_from_the_first_live_run_still_fail():
    # the model wrote 0.27% for an upside of 0.272 (27.2%), and "0.1 points" for a 10-point gap
    assert not check_comment(_comment(impact="Upside falls to about 0.27% [F5].", cited_facts=[]), PACK).ok
    assert not check_comment(_comment(impact="A gap of about 0.1 percentage points [F6].", cited_facts=[]), PACK).ok


def test_title_numbers_need_some_cited_fact():
    assert check_comment(_comment(title="Target understated by 5.0%"), PACK).ok
    r = check_comment(_comment(title="Target understated by 9%"), PACK)
    assert r.status == "fail_uncited_number"


def test_bad_fact_id_and_schema():
    assert check_comment(_comment(cited_facts=["F99"]), PACK).status == "fail_bad_fact_id"
    assert check_comment(_comment(impact="Off by $1 [F42]."), PACK).status == "fail_bad_fact_id"
    assert check_comment(_comment(severity="urgent"), PACK).status == "fail_schema"
    assert check_comment(_comment(confidence=2), PACK).status == "fail_schema"
    assert check_comment("not a dict", PACK).status == "fail_schema"


@pytest.mark.parametrize(
    "impact, ok",
    [
        ("Upside falls 16% [F1].", False),  # 16 is only in the address Valuation!C16
        ("The target is $16 [F1].", False),
        ("It drops 4% [F1].", False),  # 4 is only in the file name (v4)
        ("Output rises if the input is 1% higher [F2].", True),  # stated by the fact
        ("Output rises if the input is $1 higher [F2].", False),
        ("Divide by 100 [F3].", True),
        ("Trades 11 and 12 rely on it [F4] [F5].", True),
    ],
)
def test_a_number_in_a_facts_identifiers_is_not_support(impact, ok):
    def fact(i, text, value, unit, source="computed"):
        return {"id": i, "text": text, "value": value, "unit": unit, "source": source}

    pack = {
        "facts": [
            fact("F1", "Target price (Valuation!C16), current value", 89.06, "usd", "Valuation!C16@ABC_model_v4.xlsx"),
            fact("F2", "Upside (Valuation!C18) if FX were 1% higher", 0.25, "pct"),
            fact("F3", "Proposed fix", "enter the number as a percentage (divide by 100)", "text"),
            fact("F4", "Trade 11 (buy ABC on 2025-07-05) notional", 5000.0, "usd"),
            fact("F5", "Trade 12 (buy ABC on 2025-07-09) notional", 7000.0, "usd"),
        ]
    }
    comment = {"title": "t", "severity": "low", "explanation": "x", "impact": impact, "fix": "y", "confidence": 0.5}
    assert check_comment({**comment, "cited_facts": []}, pack).ok is ok
