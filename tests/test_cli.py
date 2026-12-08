"""`tieout` command line: each offline command runs end to end on a small generated firm.

Every output path is passed explicitly into a temporary folder, so nothing is written under data/.
Network commands (`pull`, `--ai` without a cache) and LibreOffice (`convert-xls`) are not run here.
"""

import json
from pathlib import Path

import pytest

from tieout.cli import main


@pytest.fixture(scope="module")
def firm(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("cli") / "firm"
    main(["synth", "--out", str(out), "--seed", "4"])
    return out


def _model_versions(firm: Path) -> tuple[Path, Path]:
    files = sorted((firm / "models").glob("*_v1_*.xlsx"))
    v1 = files[0]
    ticker = v1.name.split("_")[0]
    v2 = sorted((firm / "models").glob(f"{ticker}_*v2*.xlsx")) or sorted((firm / "models").glob(f"{ticker}*v2*.xlsx"))
    return v1, v2[0]


def test_synth_writes_a_firm(firm, capsys):
    assert (firm / "models").is_dir() and (firm / "answer_key" / "bugs.json").exists()


def test_parse_and_diff(firm, tmp_path, capsys):
    main(["parse", str(firm / "models"), "--out", str(tmp_path / "parsed")])
    out = capsys.readouterr().out
    assert "formulas" in out and f"to {tmp_path / 'parsed'}" in out
    assert any((tmp_path / "parsed").glob("*.json"))

    v1, v2 = _model_versions(firm)
    main(["diff", str(v1), str(v2), "--all"])
    summary = json.loads(capsys.readouterr().out.splitlines()[0])
    assert isinstance(summary, dict)


def test_review_writes_findings(firm, tmp_path, capsys):
    main(["review", str(firm), "--json", str(tmp_path / "f.json")])
    assert "findings" in capsys.readouterr().out
    assert json.loads((tmp_path / "f.json").read_text())


def test_graph_build_and_queries(firm, tmp_path, capsys):
    out = tmp_path / "g.json"
    main(["graph", "build", str(firm), "--out", str(out), "--tenant", "t1"])
    g = json.loads(out.read_text())
    capsys.readouterr()
    main(["graph", "query", str(firm), "unapproved-trades"])
    assert isinstance(json.loads(capsys.readouterr().out), list)

    cell = next(n["id"] for n in g["nodes"] if n["id"].startswith("cell:") and "!" in n["id"])
    for query in ("lineage", "ripple"):
        main(["graph", "query", str(firm), query, "--node", cell])
        assert json.loads(capsys.readouterr().out) is not None
    with pytest.raises(SystemExit):
        main(["graph", "query", str(firm), "ripple"])
    with pytest.raises(SystemExit):
        main(["graph", "query", str(firm), "ripple", "--node", "cell:NOPE:v9:X!A1"])


@pytest.mark.parametrize(
    "target, extra",
    [("review", []), ("graph", []), ("parser", []), ("concepts", [])],
)
def test_eval_on_one_firm(firm, tmp_path, capsys, target, extra):
    report = tmp_path / f"{target}.json"
    main(["eval", target, "--firm", str(firm), "--report", str(report), *extra])
    assert report.exists()
    assert capsys.readouterr().out


def test_realfiles_on_generated_models(firm, tmp_path, capsys):
    report = tmp_path / "real.json"
    main(["eval", "realfiles", str(firm / "models"), "--sample", "3", "--workers", "1", "--report", str(report)])
    assert report.exists() and "full report" in capsys.readouterr().out


def test_explore_without_browser(firm, tmp_path, capsys):
    page = tmp_path / "explore.html"
    main(["explore", str(firm), "--out", str(page), "--no-open"])
    assert page.exists() and "wrote" in capsys.readouterr().out


def test_stress_and_benchmark(tmp_path, capsys):
    main(["synth", "--scale", "large", "--models", "1", "--out", str(tmp_path / "stress")])
    assert any((tmp_path / "stress").rglob("*.xlsx"))
    main(["benchmark", "--out", str(tmp_path / "bench"), "--dev", "1", "--test", "0", "--clean", "1"])
    assert "wrote" in capsys.readouterr().out


def test_rating_score_on_empty_sheet(tmp_path, capsys):
    sheet, key = tmp_path / "sheet.csv", tmp_path / "key.json"
    sheet.write_text("item,better,a_useful,b_useful,notes\n")
    key.write_text("{}")
    main(["eval", "rating-score", "--sheet", str(sheet), "--key", str(key)])
    assert capsys.readouterr().out


def test_unknown_command_exits():
    with pytest.raises(SystemExit):
        main(["no-such-command"])
