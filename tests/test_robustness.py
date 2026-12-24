"""Files as people really save them: the review must neither crash nor stay silent about what it skipped."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from tieout.cli import main
from tieout.graph.build import build_graph
from tieout.review.rules import review_firm
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def clean_firm(tmp_path):
    firm = tmp_path / "firm"
    generate(firm, seed=4, universe="seed", root=ROOT, plant_bugs=False)
    return firm


def test_files_with_a_byte_order_mark(clean_firm):
    graph = build_graph(clean_firm)["counts"]
    for name in ("portfolio/trades.csv", "portfolio/positions.csv", "portfolio/risk_limits.json", "comms/emails.jsonl"):
        path = clean_firm / name
        path.write_text("\ufeff" + path.read_text(encoding="utf-8"), encoding="utf-8")
    assert review_firm(clean_firm) == []
    assert build_graph(clean_firm)["counts"] == graph


def test_target_price_that_cannot_be_computed_is_noted(clean_firm):
    for path in (clean_firm / "models").glob("*.xlsx"):
        wb = load_workbook(path)
        wb["Valuation"]["C15"] = 0  # shares: the target price becomes #DIV/0!
        wb.save(path)
    notes: list[str] = []
    review_firm(clean_firm, notes=notes)
    assert any("memos/" in n and "no computable target price" in n for n in notes)
    assert any("investor_letters/" in n for n in notes)


def test_unreadable_workbook_is_reported(clean_firm, capsys):
    (clean_firm / "models" / "ZZZ_model_v1.xlsx").write_bytes(b"not a workbook")
    main(["review", str(clean_firm)])
    out = capsys.readouterr().out
    assert "NOT CHECKED (1)" in out and "ZZZ_model_v1.xlsx: not reviewed" in out


@pytest.mark.parametrize("command", [["review"], ["parse"], ["graph", "build"], ["eval", "review", "--firm"]])
def test_missing_folder_is_an_error_not_a_clean_review(tmp_path, command):
    with pytest.raises(SystemExit, match="no such file or folder"):
        main([*command, str(tmp_path / "typo")])
