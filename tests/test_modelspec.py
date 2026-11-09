from tieout.synth.formula import references
from tieout.synth.modelspec import TARGET_PRICE, UPSIDE, ModelInputs, build_model


def make_inputs(**overrides):
    base = dict(
        ticker="TEST",
        name="Test Co",
        sector="Industrials",
        fy0="FY2024",
        revenue=10000.0,
        operating_income=1200.0,
        dna=400.0,
        capex=450.0,
        shares=300.0,
        net_debt=1500.0,
        tax_rate=0.21,
        growth=[0.06, 0.055, 0.05, 0.045, 0.04],
        margin=[0.12, 0.125, 0.13, 0.13, 0.13],
        dna_pct=0.04,
        capex_pct=0.045,
        nwc_pct=0.1,
        intl_share=0.3,
        fx_rate=1.08,
        budget_fx=1.08,
        wacc=0.085,
        terminal_growth=0.025,
        price=40.0,
        sources={},
        version=1,
        quarter="2025Q1",
        as_of="2025-03-31",
        author="Analyst",
    )
    base.update(overrides)
    return ModelInputs(**base)


def test_declared_deps_match_formula_text():
    spec = build_model(make_inputs())
    for cell in spec.cells.values():
        if cell.kind == "formula":
            assert set(references(cell.formula, cell.sheet)) == set(cell.deps), cell.id


def test_values_follow_the_dcf():
    spec = build_model(make_inputs())
    spec.compute()
    # With FX at budget the adjustment factor is exactly 1
    assert spec.value("Forecast!D5") == 1.0
    assert abs(spec.value("Forecast!D7") - 10600.0) < 1e-9
    equity = spec.value("Valuation!C12") - 1500.0
    assert abs(spec.value(TARGET_PRICE) - equity / 300.0) < 1e-9
    assert abs(spec.value(UPSIDE) - (spec.value(TARGET_PRICE) / 40.0 - 1)) < 1e-12


def test_every_cell_has_a_concept():
    spec = build_model(make_inputs())
    assert all(cell.concept for cell in spec.cells.values())
