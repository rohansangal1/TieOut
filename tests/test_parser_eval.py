from pathlib import Path

from tieout.eval.parser_eval import run
from tieout.synth.generate import generate
from tieout.synth.large import LargeSize, generate_stress

ROOT = Path(__file__).resolve().parents[1]


def test_parser_scores_on_a_firm(tmp_path):
    firm = tmp_path / "firm"
    generate(firm, seed=9, universe="seed", root=ROOT)
    s = run(firm=firm, report=tmp_path / "report.json")
    assert s["edge_precision"] == 1.0 and s["edge_recall"] == 1.0
    assert s["value_accuracy"] == 1.0 and s["values_unknown_unexpected"] == 0
    assert s["values_unknown_expected"] == 2  # the planted broken link and the cell that uses it
    assert s["identity_accuracy"] == 1.0
    assert s["duplicates_found"] == "1/1 (false: 0)"
    assert (tmp_path / "report.json").exists()


def test_parser_scores_on_stress_models(tmp_path):
    generate_stress(tmp_path / "stress", models=1, seed=2, size=LargeSize(3, 4, 5))
    s = run(stress=tmp_path / "stress")
    assert s["edge_recall"] == 1.0 and s["value_accuracy"] == 1.0
    assert s["identity_accuracy"] is None  # stress files carry no version in their names
