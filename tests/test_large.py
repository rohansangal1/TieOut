import gzip
import json
import random

from tests.test_modelspec import make_inputs
from tieout.synth.formula import references
from tieout.synth.large import LargeSize, build_large_model, generate_stress
from tieout.synth.modelspec import TARGET_PRICE


def test_large_model_deps_and_tie_out():
    spec = build_large_model(make_inputs(), random.Random(1), LargeSize(segments=3, products=4, cost_lines=5))
    spec.compute()
    assert spec.sheet_order[3:] == ["Seg01", "Seg02", "Seg03"]
    for cell in spec.cells.values():
        if cell.kind == "formula":
            assert set(references(cell.formula, cell.sheet)) == set(cell.deps), cell.id
    # Segments add up to reported revenue in the last actual year
    assert abs(spec.value("Forecast!C18")) < 1e-6
    # Forecast revenue is built from the segment tabs
    assert "Seg01!D" in spec.cells["Forecast!D6"].formula
    assert spec.value(TARGET_PRICE) > 0


def test_generate_stress_writes_models_and_answer_keys(tmp_path):
    summary = generate_stress(tmp_path / "stress", models=2, seed=3, size=LargeSize(2, 3, 4))
    assert len(summary["models"]) == 2
    for m in summary["models"]:
        assert (tmp_path / "stress" / m["file"]).exists()
        with gzip.open(tmp_path / "stress" / m["answer_key"], "rt") as f:
            graph = json.load(f)
        assert sum(1 for n in graph["nodes"] if n["label"] == "Cell") == m["cells"]
