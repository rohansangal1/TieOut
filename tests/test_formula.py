from tieout.synth.formula import evaluate, references


def lookup_from(values):
    return lambda cell_id: values[cell_id]


def test_references_expand_ranges_and_sheets():
    refs = references("=SUM(D7:F7)+Inputs!$C$5*B2", "Valuation")
    assert refs == ["Valuation!D7", "Valuation!E7", "Valuation!F7", "Inputs!C5", "Valuation!B2"]


def test_references_ignore_external_links():
    assert references("='[Pricing_feed_2025Q2.xlsx]Prices'!$B$4", "Inputs") == []


def test_evaluate_arithmetic_power_and_sum():
    values = {"S!A1": 2.0, "S!A2": 3.0, "S!B1": 0.1, "T!C1": 4.0}
    assert evaluate("=SUM(A1:A2)*T!C1", "S", lookup_from(values)) == 20.0
    assert abs(evaluate("=1/(1+B1)^A1", "S", lookup_from(values)) - 1 / 1.21) < 1e-12
